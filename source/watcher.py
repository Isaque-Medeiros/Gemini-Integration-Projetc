"""Vigilante da fila (Camada 2) — serviço que roda junto com o Windows.

Combina dois mecanismos para não perder ordens:
  * **watchdog** — reage na hora em que o Google Drive Desktop (ou o usuário)
    cria/renomeia um ``.json`` na pasta da fila.
  * **polling** — varredura periódica, porque a sincronização do Drive nem
    sempre emite eventos de sistema de arquivos.

O processamento usa ``BackgroundJobPool`` com ``MAX_PARALLEL=3`` por padrão
(configurável no ``.env``/``settings.json``) e locks por recurso: tarefas de
tela/mouse (``screen``) e do mesmo perfil do Chrome (``browser:<perfil>``) são
serializadas automaticamente, enquanto código/pesquisa/autodesempenho rodam em
paralelo.

Uso:
    python watcher.py            # serviço (Ctrl+C para sair)
    python watcher.py --once     # processa o que está na fila e sai
"""

from __future__ import annotations

import argparse
import json
import os
import queue as queue_lib
import signal
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from autoagent.background_pool import BackgroundJobPool, JobContext, resource_lock_for_order
from autoagent.config import get_config
from autoagent.logging_setup import get_logger, setup_logging
from autoagent.queue import QueueProcessor, SingleInstance

log = get_logger("watcher")

BANNER = r"""
+---------------------------------------------------------------+
|   CLIMO - AUTO AGENT PARA WINDOWS                             |
|   Escutando a fila de ordens e executando no seu PC           |
+---------------------------------------------------------------+
"""


class FileEventHandler:
    """Handler do watchdog que só empurra caminhos para a fila interna."""

    def __init__(self, destino: "queue_lib.Queue[Path]") -> None:
        self._fila = destino
        self._vistos: dict[str, float] = {}
        self._lock = threading.Lock()

    def _enfileirar(self, caminho_str: str) -> None:
        caminho = Path(caminho_str)
        if caminho.suffix.lower() != ".json" or caminho.name.startswith("~"):
            return
        chave = str(caminho).lower()
        agora = time.monotonic()
        with self._lock:
            if agora - self._vistos.get(chave, 0) < 5:  # debounce de eventos duplicados
                return
            self._vistos[chave] = agora
            if len(self._vistos) > 500:
                self._vistos.clear()
        try:
            from autoagent.events import get_event_bus

            get_event_bus().emit_queued(caminho.stem, resumo=caminho.name, source="watcher")
        except Exception:  # noqa: BLE001
            pass
        self._fila.put(caminho)


def _criar_observer(destino: "queue_lib.Queue[Path]", pasta: Path):
    from watchdog.events import FileSystemEventHandler
    from watchdog.observers import Observer

    class _Handler(FileSystemEventHandler):
        def __init__(self) -> None:
            super().__init__()
            self.ponte = FileEventHandler(destino)

        def on_created(self, event):  # noqa: D102
            if not event.is_directory:
                self.ponte._enfileirar(event.src_path)

        def on_moved(self, event):  # noqa: D102
            if not event.is_directory:
                self.ponte._enfileirar(event.dest_path)

    observer = Observer()
    observer.schedule(_Handler(), str(pasta), recursive=False)
    return observer


def _ler_lock_arquivo(caminho: Path) -> tuple[str, str]:
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        if isinstance(dados, dict):
            lock_key = resource_lock_for_order(dados)
            titulo = str(dados.get("instrucao") or dados.get("tipo") or caminho.stem)[:80]
            return lock_key, titulo
    except (OSError, json.JSONDecodeError):
        pass
    return "general", caminho.stem


def _worker(
    fila: "queue_lib.Queue[Path | None]",
    processador: QueueProcessor,
    parar: threading.Event,
    pool: BackgroundJobPool | None = None,
) -> None:
    em_voo: set[str] = set()
    em_voo_lock = threading.Lock()

    while not parar.is_set():
        try:
            caminho = fila.get(timeout=1.0)
        except queue_lib.Empty:
            continue
        if caminho is None:
            break
        if pool is None:
            try:
                processador.processar_arquivo(caminho)
            except Exception:  # noqa: BLE001 - o worker não pode morrer
                log.exception("Erro inesperado ao processar %s", caminho)
            finally:
                fila.task_done()
            continue

        chave_arq = str(caminho.resolve()).lower()
        with em_voo_lock:
            if chave_arq in em_voo:
                fila.task_done()
                continue
            em_voo.add(chave_arq)

        lock_key, titulo = _ler_lock_arquivo(caminho)

        def _run_item(
            ctx: JobContext,
            target: Path = caminho,
            dedup_key: str = chave_arq,
        ) -> None:
            try:
                ctx.check_state()
                processador.processar_arquivo(target)
            except Exception:  # noqa: BLE001 - o pool não pode morrer
                log.exception("Erro inesperado ao processar %s", target)
            finally:
                with em_voo_lock:
                    em_voo.discard(dedup_key)

        try:
            pool.submit(
                titulo,
                _run_item,
                task_id=caminho.stem,
                category="queue",
                resource_lock=lock_key,
            )
        except Exception:  # noqa: BLE001
            with em_voo_lock:
                em_voo.discard(chave_arq)
            log.exception("Falha ao despachar %s no pool", caminho)
        finally:
            fila.task_done()


def _polling_loop(processador: QueueProcessor, fila: "queue_lib.Queue[Path]", parar: threading.Event, intervalo: int) -> None:
    avisados: set[str] = set()

    def checar_estranhos() -> None:
        try:
            processador.avisar_arquivos_ignorados(avisados)
        except Exception:  # noqa: BLE001 - aviso nunca derruba o watcher
            log.exception("Falha ao avisar sobre arquivos não-JSON na fila")

    checar_estranhos()  # avisa já no boot (o arquivo pode estar esperando)
    while not parar.wait(intervalo):
        try:
            for arquivo in processador.pendentes():
                fila.put(arquivo)
        except Exception:  # noqa: BLE001 - polling não pode morrer
            log.exception("Falha na varredura periódica da fila")
        checar_estranhos()


def _heartbeat(config, parar: threading.Event, estado: dict) -> None:
    """Marca presença a cada 30s — e uma vez no boot (para o doctor ver na hora)."""
    destino = config.state_dir / "watcher_heartbeat.json"
    batidas = 0
    try:
        destino.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

    while True:
        batidas += 1
        payload = {
            **estado,
            "vivo_em": datetime.now().isoformat(timespec="seconds"),
            "pid": os.getpid(),
            "fila": str(config.queue_dir),
            "batidas": batidas,
            "pendentes": len(
                [p for p in config.queue_dir.glob("*.json") if not p.name.startswith("~")]
            )
            if config.queue_dir.exists()
            else 0,
        }
        texto = json.dumps(payload, ensure_ascii=False, indent=2)
        temp = destino.with_name(f".{destino.name}.{os.getpid()}.tmp")
        try:
            temp.write_text(texto, encoding="utf-8")
            try:
                temp.replace(destino)
            except PermissionError:
                # O Drive/antivírus pode segurar o arquivo; grava direto.
                destino.write_text(texto, encoding="utf-8")
                temp.unlink(missing_ok=True)
        except OSError:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass

        if parar.wait(30):
            return


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Vigilante da fila do Climo")
    parser.add_argument("--once", action="store_true", help="processa a fila atual e sai")
    parser.add_argument("--poll", type=int, default=10, help="intervalo do polling em segundos (padrão: 10)")
    parser.add_argument("--queue", type=str, default="", help="sobrepõe QUEUE_DIR")
    args = parser.parse_args(argv)

    config = get_config()
    if args.queue:
        config.queue_dir = Path(args.queue).expanduser().resolve()
        config.done_dir = config.queue_dir / "Concluidos"
        config.failed_dir = config.queue_dir / "Falhas"
        config.processing_dir = config.queue_dir / "Processando"
        config.reports_dir = config.queue_dir / "Relatorios"

    setup_logging(config.logs_dir)

    # O Google Drive pode montar DEPOIS do logon. Sem esta espera, o watcher
    # morreria no primeiro boot tentando criar pastas em G:\ que ainda não existe.
    prazo = time.time() + config.fila_espera_s
    avisou = False
    while True:
        try:
            config.ensure_dirs()
            break
        except OSError as exc:
            if time.time() >= prazo:
                log.error(
                    "Fila indisponível após %ss (%s). Verifique se o Google Drive "
                    "está montado e se QUEUE_DIR aponta para a pasta certa.",
                    config.fila_espera_s, exc,
                )
                raise
            if not avisou:
                log.warning(
                    "Fila ainda indisponível (%s). Aguardando o Drive montar por até %ss...",
                    exc, config.fila_espera_s,
                )
                avisou = True
            time.sleep(10)

    log.info(BANNER)
    log.info("Fila monitorada: %s", config.queue_dir)
    log.info("Relatórios em:   %s", config.reports_dir)

    # Higiene de disco: o sistema roda 24/7 (prints e histórico com teto).
    try:
        from autoagent.housekeeping import executar as higiene

        resumo = higiene(config).resumo()
        log.info("Higiene: %s", resumo)
    except Exception:  # noqa: BLE001 - nunca impedir o boot por limpeza
        log.exception("Falha na higiene de disco (seguindo normalmente).")

    for aviso in config.warnings():
        log.warning(aviso)

    # A trava é adquirida ANTES do --once para que um processamento avulso
    # nunca dispute a mesma fila com o watcher que já está em execução.
    trava = SingleInstance(config.state_dir / "watcher.lock", config.queue_dir)
    if not trava.acquire():
        log.error(
            "Já existe outro watcher rodando nesta fila (%s). Encerrando. "
            "Se tiver certeza de que não há outro, encerre os processos python.exe órfãos.",
            config.queue_dir,
        )
        return 2

    processador = QueueProcessor(config)

    if args.once:
        try:
            recuperadas = processador.recuperar_em_processamento()
            total = processador.drenar()
            log.info("Processamento único concluído (%d recuperadas, %d executadas).", recuperadas, total)
            return 0
        finally:
            trava.release()

    parar = threading.Event()
    fila: "queue_lib.Queue[Path | None]" = queue_lib.Queue()

    def _encerrar(*_args):  # noqa: ANN002
        log.info("Sinal de encerramento recebido; finalizando com segurança...")
        parar.set()
        fila.put(None)

    signal.signal(signal.SIGINT, _encerrar)
    try:
        signal.signal(signal.SIGTERM, _encerrar)
    except (AttributeError, ValueError):  # pragma: no cover
        pass

    try:
        recuperadas = processador.recuperar_em_processamento()
        if recuperadas:
            log.info("%d ordem(ns) recuperada(s) de execução anterior.", recuperadas)

        # Pool multitarefa configurável (MAX_PARALLEL=3 por padrão) com locks por recurso
        pool = BackgroundJobPool(
            config.state_dir / "background_jobs.json",
            max_workers=max(1, config.max_parallel),
        )
        log.info("BackgroundJobPool ativo (max_workers=%d).", pool.max_workers)

        # O dispatcher NÃO é daemon: no encerramento esperamos as tarefas em andamento
        # terminarem antes de liberar o mutex, para não reexecutar efeitos parciais.
        worker = threading.Thread(
            target=_worker,
            args=(fila, processador, parar, pool),
            name="worker-dispatcher",
        )
        worker.start()

        polling = threading.Thread(
            target=_polling_loop, args=(processador, fila, parar, max(2, args.poll)), name="polling", daemon=True
        )
        polling.start()

        heartbeat = threading.Thread(target=_heartbeat, args=(config, parar, {"pendentes": 0}), name="heartbeat", daemon=True)
        heartbeat.start()

        observer = None
        try:
            observer = _criar_observer(fila, config.queue_dir)
            observer.start()
            log.info("watchdog ativo (eventos em tempo real) + polling a cada %ss.", args.poll)
        except Exception:  # noqa: BLE001 - sem watchdog, o polling cobre
            log.exception("watchdog indisponível; operando somente com polling.")

        # Ordem já existentes na fila no boot
        for arquivo in processador.pendentes():
            fila.put(arquivo)

        log.info("Pronto. Aguardando ordens... (Ctrl+C para encerrar)")
        while not parar.is_set():
            parar.wait(1.0)

        if observer is not None:
            observer.stop()
            observer.join(timeout=5)

        if worker.is_alive():
            log.info("Aguardando o dispatcher encerrar...")
            worker.join()
        pool.wait_all(timeout=60.0)
        pool.shutdown(wait=True)
    finally:
        trava.release()
        log.info("Watcher encerrado.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
