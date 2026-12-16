"""Fila de ordens: reivindicação, idempotência, retentativas (Camadas 2 e 5).

Garantias:
  * **Idempotência**: cada ``id`` é registrado em ``state/ledger.json``. Reenviar
    o mesmo arquivo não reexecuta a tarefa (gera relatório "DUPLICADA").
  * **Reivindicação atômica**: o arquivo é movido para ``Processando/`` antes de
    executar, então uma queda no meio do caminho não deixa a ordem "presa" sem
    rastro — no próximo boot ela volta para a fila.
  * **Escrita em curso**: o Google Drive Desktop grava um ``.tmp`` e renomeia;
    além disso o arquivo pode aparecer antes do conteúdo estar completo. Por
    isso esperamos o tamanho estabilizar e o JSON abrir antes de processar.
  * **Retentativas**: erros transitórios ganham ``MAX_RETRIES`` novas tentativas
    com backoff exponencial.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import Config
from .events import get_event_bus, is_cancelled
from .executor import Executor
from .logging_setup import get_logger
from .reporter import Reporter, TaskReport
from .schemas import Order, OrderValidationError
from .security import (
    redact_json_text,
    redact_sensitive,
    safe_filename,
    strip_sensitive,
)

log = get_logger("queue")


class SingleInstance:
    """Trava de instância única por fila.

    No Windows usa um **mutex nomeado** (``CreateMutexW``) — confiável entre
    processos, ao contrário do lock de arquivo adotado antes, que permitia dois
    watchers subirem juntos e disputarem a mesma fila. O nome do mutex deriva do
    caminho da fila, então filas diferentes podem ter watchers diferentes.

    Em plataformas sem Win32 cai para lock de arquivo (``fcntl``).
    """

    PREFIXO = "Local\\AutoAgentWatcher"

    def __init__(self, lock_path: Path, fila: Path | None = None) -> None:
        self.lock_path = lock_path
        semente = str(fila or lock_path.parent).lower()
        digest = hashlib.sha1(semente.encode("utf-8")).hexdigest()[:12]  # noqa: S324 - não é criptográfico
        self.nome_mutex = f"{self.PREFIXO}_{digest}"
        self._handle: Any = None
        self._arquivo: Any = None

    # -- Windows ------------------------------------------------------------

    def _acquire_mutex(self) -> bool:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE

        handle = kernel32.CreateMutexW(None, False, self.nome_mutex)
        if not handle:
            return False

        ERROR_ALREADY_EXISTS = 183
        if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            return False

        self._handle = handle
        self._kernel32 = kernel32
        return True

    def _release_mutex(self) -> None:
        if self._handle is None:
            return
        try:
            self._kernel32.CloseHandle(self._handle)
        finally:
            self._handle = None

    # -- API ----------------------------------------------------------------

    def acquire(self) -> bool:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)

        if os.name == "nt":
            if not self._acquire_mutex():
                return False
            # Registro do PID só para diagnóstico (o mutex é a trava de fato).
            try:
                self.lock_path.write_text(f"pid={os.getpid()}\nmutex={self.nome_mutex}\n", encoding="utf-8")
            except OSError:
                pass
            return True

        # Fallback POSIX (não usado no Windows) -----------------------------
        import fcntl

        try:
            self._arquivo = open(self.lock_path, "a+", encoding="utf-8")  # noqa: SIM115
        except OSError:
            return False
        try:
            fcntl.flock(self._arquivo.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self._arquivo.close()
            self._arquivo = None
            return False

    def release(self) -> None:
        if os.name == "nt":
            self._release_mutex()
            return
        if self._arquivo is not None:
            try:
                import fcntl

                fcntl.flock(self._arquivo.fileno(), fcntl.LOCK_UN)
            finally:
                self._arquivo.close()
                self._arquivo = None


# --------------------------------------------------------------------------- #
# Processador
# --------------------------------------------------------------------------- #

class JsonInvalido(ValueError):
    """Arquivo estável em disco, mas o conteúdo não é JSON válido."""


DICA_BARRAS = (
    "Dica: em JSON, caminhos do Windows precisam de barra dupla "
    "(C:\\\\pasta\\\\arquivo.txt) ou barra normal (C:/pasta/arquivo.txt). "
    "Um caminho como C:\\pasta vira o escape inválido \\p."
)


class QueueProcessor:
    """Transforma arquivos ``.json`` da pasta da fila em relatórios."""

    def __init__(
        self,
        config: Config,
        executor: Executor | None = None,
        reporter: Reporter | None = None,
    ) -> None:
        self.config = config
        self.reporter = reporter or Reporter(config)
        self.executor = executor or Executor(config, reporter=self.reporter)
        self._ledger_path = config.state_dir / "ledger.json"
        self._ledger_backup = config.state_dir / "ledger.json.bak"
        self._ledger_lock = threading.Lock()

    # -- ledger -------------------------------------------------------------

    def _ler_ledger(self) -> dict[str, Any]:
        if not self._ledger_path.exists():
            return {}
        try:
            return json.loads(self._ledger_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            log.error("Ledger de idempotência ilegível (%s).", exc)
            # Preserva o arquivo problemático para investigação e tenta o backup.
            try:
                shutil.copy2(
                    self._ledger_path,
                    self._ledger_path.with_name(f"ledger.corrupt.{int(time.time())}.json"),
                )
            except OSError:
                pass
            if self._ledger_backup.exists():
                try:
                    backup = json.loads(self._ledger_backup.read_text(encoding="utf-8"))
                    log.warning("Usando backup do ledger: %s", self._ledger_backup.name)
                    return backup
                except (json.JSONDecodeError, OSError):
                    log.error("Backup do ledger também está ilegível: %s", self._ledger_backup)
            log.critical(
                "Sem ledger legível: ordens antigas com o mesmo id podem ser "
                "reexecutadas. Verifique %s.",
                self._ledger_path,
            )
            return {}

    def _gravar_ledger(self, dados: dict[str, Any]) -> None:
        temp = self._ledger_path.with_suffix(".tmp")
        temp.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
        if self._ledger_path.exists():
            try:
                shutil.copy2(self._ledger_path, self._ledger_backup)
            except OSError:
                log.warning("Não consegui atualizar o backup do ledger.")
        temp.replace(self._ledger_path)

    def ja_processada(self, ordem_id: str) -> dict[str, Any] | None:
        with self._ledger_lock:
            return self._ler_ledger().get(ordem_id)

    def _registrar(self, ordem_id: str, info: dict[str, Any]) -> None:
        """Grava o registro de idempotência, mantendo o arquivo com teto.

        O ledger é reescrito inteiro a cada ordem e consultado antes de cada
        execução: sem poda, o custo cresce junto com o histórico e uma instalação
        de uso diário degradaria com o tempo.
        """
        with self._ledger_lock:
            dados = self._ler_ledger()
            dados[ordem_id] = info

            limite = max(100, self.config.ledger_max)
            if len(dados) > limite:
                mais_recentes = sorted(
                    dados.items(), key=lambda kv: str(kv[1].get("quando", "")), reverse=True
                )[:limite]
                dados = dict(mais_recentes)

            self._gravar_ledger(dados)

    # -- leitura estável ----------------------------------------------------

    def _ler_json_estavel(self, arquivo: Path, tentativas: int = 12, intervalo: float = 1.0) -> dict[str, Any] | None:
        """Lê o arquivo, rápido no caso normal e paciente no caso de escrita parcial.

        A leitura otimista vem primeiro: o Drive e o inbox publicam o arquivo de
        uma vez, então o caminho comum é uma única leitura + ``json.loads``
        (~1 ms). Antes, toda ordem pagava pelo menos 1 s de espera de
        "estabilização" antes mesmo de começar.

        Só quando o arquivo ainda está sendo escrito (leitura falha ou JSON
        incompleto) é que entramos no ciclo de estabilização. Se o tamanho ficar
        parado e o JSON continuar inválido, é malformado: levanta ``JsonInvalido``
        para ir a ``Falhas`` em vez de ficar em laço na fila.
        """
        # -- caminho rápido ---------------------------------------------------
        try:
            return json.loads(arquivo.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError):
            pass  # arquivo sumiu ou está sendo escrito
        except json.JSONDecodeError:
            pass  # pode estar incompleto

        # -- caminho paciente -------------------------------------------------
        anterior = -1
        estavel_vezes = 0
        ultimo_erro: Exception | None = None

        for _ in range(tentativas):
            try:
                tamanho = arquivo.stat().st_size
            except OSError:
                return None

            if tamanho > 0 and tamanho == anterior:
                estavel_vezes += 1
                texto: str | None = None
                try:
                    texto = arquivo.read_text(encoding="utf-8-sig")
                except (OSError, UnicodeDecodeError) as exc:
                    ultimo_erro = exc

                if texto is not None:
                    try:
                        return json.loads(texto)
                    except json.JSONDecodeError as exc:
                        ultimo_erro = exc

                # Estável demais para ser "ainda escrevendo": está malformado.
                if estavel_vezes >= 3:
                    raise JsonInvalido(str(ultimo_erro))

            anterior = tamanho
            time.sleep(intervalo)
        return None

    # -- processamento ------------------------------------------------------

    def processar_arquivo(self, caminho: Path, *, tentativa: int = 1) -> TaskReport | None:
        """Processa um arquivo da fila. Devolve ``None`` se não for elegível."""
        if not caminho.exists() or caminho.is_dir():
            return None
        if caminho.suffix.lower() != ".json" or caminho.name.startswith("~"):
            return None
        if caminho.parent.resolve() != self.config.queue_dir.resolve():
            return None

        try:
            dados = self._ler_json_estavel(caminho)
        except JsonInvalido as exc:
            log.warning("JSON malformado em %s: %s", caminho.name, exc)
            return self._falhar_validacao(
                caminho,
                [f"JSON malformado: {exc}", DICA_BARRAS],
            )

        if dados is None:
            log.warning("Ignorando %s: ainda não é JSON válido/estável.", caminho.name)
            return None

        # -- validação ------------------------------------------------------
        try:
            ordem = Order.parse(dados)
        except OrderValidationError as exc:
            return self._falhar_validacao(caminho, exc.erros)

        # -- assinatura ------------------------------------------------------
        if self.config.strict_signature:
            if not ordem.verify(self.config.queue_secret):
                return self._falhar_validacao(
                    caminho,
                    ["Assinatura HMAC ausente ou inválida."],
                    ordem_id=ordem.id,
                )

        # -- idempotência ----------------------------------------------------
        anterior = self.ja_processada(ordem.id)
        if anterior and anterior.get("status") in {"SUCESSO", "PARCIAL"}:
            log.warning("Ordem %s já processada (%s); movendo sem reexecutar.", ordem.id, anterior.get("status"))
            destino = self._arquivar_seguro(caminho, self.config.done_dir)
            # Não sobrescreve o relatório original: usa um id próprio para a
            # evidência de duplicidade.
            relatorio = TaskReport(
                ordem_id=f"{ordem.id}__duplicada_{int(time.time())}",
                tipo=ordem.tipo,
                modelo=ordem.modelo,
                status="DUPLICADA",
                sumario=f"Ordem original {ordem.id} já executada em {anterior.get('quando', '?')}.",
                detalhes=f"Arquivo duplicado arquivado em {destino}",
            )
            self.reporter.save(relatorio)
            return relatorio

        # -- reivindicar -----------------------------------------------------
        reivindicado = self._mover(caminho, self.config.processing_dir)
        # O arquivo em Processando pode sobreviver a uma queda. Remove dele os
        # segredos (senha/token) mantendo a assinatura para permitir recuperação.
        self._sanitizar_arquivo(reivindicado, dados, remover=True)
        get_event_bus().emit_queued(
            ordem.id,
            tipo=ordem.tipo,
            modelo=ordem.modelo,
            resumo=ordem.resumo,
            source="queue",
        )
        log.info("Ordem %s reivindicada: %s", ordem.id, reivindicado.name)

        # -- executar (com retentativas para falhas transitórias) -------------
        tentativa_atual = tentativa
        while True:
            relatorio = self.executor.executar(ordem, tentativa=tentativa_atual)
            if (
                relatorio.status == "ERRO"
                and "CancelledTaskError" not in (relatorio.erro or "")
                and not is_cancelled(ordem.id)
                and tentativa_atual <= self.config.max_retries
                and self._transitorio(relatorio)
            ):
                espera = self.config.retry_backoff_s * tentativa_atual
                log.warning(
                    "Ordem %s falhou (tentativa %d/%d). Nova tentativa em %ss.",
                    ordem.id, tentativa_atual, self.config.max_retries + 1, espera,
                )
                time.sleep(espera)
                tentativa_atual += 1
                continue
            break

        # -- arquivar --------------------------------------------------------
        destino_dir = self.config.done_dir if relatorio.status == "SUCESSO" else self.config.failed_dir
        if reivindicado.exists():
            self._arquivar_seguro(
                reivindicado, destino_dir, nome=f"{safe_filename(ordem.id)}.json"
            )

        self._registrar(
            ordem.id,
            {
                "status": relatorio.status,
                "tipo": ordem.tipo,
                "quando": datetime.now().isoformat(timespec="seconds"),
                "tentativas": tentativa_atual,
                "erro": relatorio.erro[:500] if relatorio.erro else "",
                "arquivo": caminho.name,
            },
        )
        return relatorio

    # -- helpers ------------------------------------------------------------

    # Erros que NUNCA são repetidos: a ação já produziu efeito colateral ou o
    # erro é determinístico (repetir só gasta token e pode duplicar efeito).
    # A decisão é por CLASSE porque checar substring falhava: o erro real
    # "DesktopError: 'tecla' obrigatório para press." não casava com nenhum
    # marcador e a ordem era reexecutada (visto em produção em 12/12).
    CLASSES_PERMANENTES = (
        "DesktopError",
        "SystemShellError",
        "SystemShellCommandError",
        "SystemShellTimeout",
        "BrowserError",
        "BrowserTimeout",
        "MediaError",
        "ChromeError",
        "GoogleAccountsError",
        "GuardianError",
        "GuardianTimeout",
        "CodeEngineError",
        "CodeEngineTimeout",
        "CancelledTaskError",
        "OrderValidationError",
        "PathNotAllowed",
        "WhatsAppError",
    )

    def _transitorio(self, relatorio: TaskReport) -> bool:
        """Só repete o que parece falha passageira (rede, modelo, Drive)."""
        erro = (relatorio.erro or "").strip()
        if not erro:
            return False

        classe = erro.split(":", 1)[0].strip()
        if classe in self.CLASSES_PERMANENTES:
            return False

        baixo = erro.lower()
        permanentes = (
            "nenhum cadastrado",
            "não está em allowed_recipients",
            "caminho bloqueado",
            "argumento recusado",
            "dependência ausente",
            "não configurad",
            "inválido",
            "systemshellerror",
            "system_shell",
            "desktop_jarvis",
            "objetivo não concluído",
            "não concluiu",
            "ação repetida",
            "não autenticad",
            "sem sessão",
        )
        if any(marca in baixo for marca in permanentes):
            return False
        return True

    def _recriar_na_fila(self, ordem: Order, dados: dict[str, Any]) -> Path:
        """(Reservado) Reenfileira uma ordem para nova tentativa."""
        nome = f"{safe_filename(ordem.id)}__retry_{int(time.time())}.json"
        destino = self.config.queue_dir / nome
        destino.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
        return destino
    def _mover(self, origem: Path, destino_dir: Path, nome: str | None = None) -> Path:
        destino_dir.mkdir(parents=True, exist_ok=True)
        base = nome or origem.name
        destino = destino_dir / f"{datetime.now():%Y%m%d_%H%M%S}_{base}"
        try:
            shutil.move(str(origem), str(destino))
        except OSError as exc:
            log.warning("Falha ao mover %s (%s); copiando e removendo.", origem.name, exc)
            shutil.copy2(origem, destino)
            origem.unlink(missing_ok=True)
        return destino

    def _sanitizar_arquivo(
        self, caminho: Path, dados: dict[str, Any] | None = None, *, remover: bool = False
    ) -> None:
        """Redige (ou remove) segredos gravados em um arquivo de ordem."""
        if not caminho.exists():
            return
        try:
            if dados is not None:
                conteudo = strip_sensitive(dados) if remover else redact_sensitive(dados)
                texto = json.dumps(conteudo, ensure_ascii=False, indent=2)
            else:
                texto = redact_json_text(
                    caminho.read_text(encoding="utf-8", errors="replace")
                )
            temp = caminho.with_name(f".{caminho.name}.{os.getpid()}.tmp")
            temp.write_text(texto, encoding="utf-8")
            temp.replace(caminho)
        except (OSError, TypeError, ValueError) as exc:
            log.warning("Não consegui sanitizar %s: %s", caminho.name, exc)

    def _arquivar_seguro(
        self,
        origem: Path,
        destino_dir: Path,
        nome: str | None = None,
    ) -> Path:
        """Sanitiza antes de arquivar, para que senhas não fiquem no Drive."""
        self._sanitizar_arquivo(origem)
        return self._mover(origem, destino_dir, nome=nome)

    def _falhar_validacao(
        self,
        caminho: Path,
        erros: list[str],
        *,
        ordem_id: str = "",
    ) -> TaskReport:
        ident = ordem_id or f"invalida_{int(time.time())}"
        log.warning("Ordem rejeitada (%s): %s", caminho.name, "; ".join(erros))
        # Tipo/motivo explícitos: antes ia como "?" e poluía o painel de métricas
        # (uma linha "? / 1 execução" sem significado).
        relatorio = TaskReport(
            ordem_id=ident,
            tipo="validacao",
            modelo="-",
            status="VALIDACAO",
            erro="\n".join(f"- {e}" for e in erros),
            sumario="Ordem recusada pela validação de schema.",
            detalhes=f"Arquivo: {caminho.name}",
        )
        self.reporter.save(relatorio)
        destino = self._arquivar_seguro(caminho, self.config.failed_dir)
        with destino.with_suffix(".erro.txt").open("w", encoding="utf-8") as fh:
            fh.write("\n".join(erros))
        return relatorio

    # -- varredura ----------------------------------------------------------

    def pendentes(self) -> list[Path]:
        """Arquivos elegíveis na fila, do mais antigo para o mais novo."""
        try:
            arquivos = [
                p
                for p in self.config.queue_dir.iterdir()
                if p.is_file() and p.suffix.lower() == ".json" and not p.name.startswith("~")
            ]
        except OSError:
            return []
        datados: list[tuple[float, Path]] = []
        for caminho in arquivos:
            try:
                datados.append((caminho.stat().st_mtime, caminho))
            except OSError:
                # O worker/watchdog pode mover o arquivo entre iterdir e stat.
                continue
        return [caminho for _, caminho in sorted(datados, key=lambda par: par[0])]

    def arquivos_nao_ordem(self) -> list[Path]:
        """Arquivos na fila que não são ordens JSON (.gdoc, .md, .txt...)."""
        try:
            itens = [
                p
                for p in self.config.queue_dir.iterdir()
                if p.is_file()
                and p.suffix.lower() != ".json"
                and not p.name.startswith(("~", "."))
            ]
        except OSError:
            return []
        return sorted(itens, key=lambda p: p.name.lower())

    def avisar_arquivos_ignorados(self, ja_avisados: set[str]) -> list[Path]:
        """Avisa (uma vez por arquivo) por que nada aconteceu com um arquivo estranho.

        Motivo real: o usuário pôs um **Google Docs** (`.gdoc`, um atalho) na
        pasta da fila e concluiu que "o sistema não leu". O watcher só executa
        `.json` — sem feedback, a falha é invisível.
        """
        novos = [p for p in self.arquivos_nao_ordem() if str(p).lower() not in ja_avisados]
        if not novos:
            return []

        for arquivo in novos:
            ja_avisados.add(str(arquivo).lower())

        linhas = [
            "# Arquivo na fila que NÃO é uma ordem",
            "",
            f"_Detectado em {datetime.now():%d/%m/%Y %H:%M:%S}_",
            "",
            "A fila executa apenas arquivos `.json` (o schema de ordem). Estes foram ignorados:",
            "",
        ]
        for arquivo in novos:
            try:
                tamanho = f"{arquivo.stat().st_size} bytes"
            except OSError:
                tamanho = "arquivo indisponível localmente"
            linhas.append(f"- `{arquivo.name}` ({tamanho})")

        linhas += [
            "",
            "## Como resolver",
            "",
            "- Um **Google Docs** aparece como `.gdoc`: é um atalho, não o conteúdo. "
            "Crie a ordem como `.json` ou cole o JSON na página do inbox.",
            "- Um `.md`/`.txt` com instruções precisa ser convertido para o schema JSON.",
            '- Exemplo mínimo: `{"id":"tarefa_1","tipo":"system_shell","comando":"Get-Date"}`',
            "",
        ]

        destino = self.config.reports_dir / "aviso_arquivo_ignorado.md"
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text("\n".join(linhas), encoding="utf-8")
        log.warning(
            "Arquivo(s) na fila ignorado(s) por não serem .json: %s",
            ", ".join(p.name for p in novos),
        )
        return novos

    def recuperar_em_processamento(self) -> int:
        """Devolve ordens órfãs de uma execução anterior para a fila."""
        if not self.config.processing_dir.exists():
            return 0
        devolvidas = 0
        for arquivo in self.config.processing_dir.glob("*.json"):
            try:
                shutil.move(str(arquivo), str(self.config.queue_dir / arquivo.name))
                devolvidas += 1
            except OSError:
                log.exception("Não foi possível recuperar %s", arquivo)
        if devolvidas:
            log.warning("%d ordem(ns) recuperada(s) da pasta Processando.", devolvidas)
        return devolvidas

    def drenar(self) -> int:
        """Processa tudo que estiver na fila agora. Devolve quantas ordens rodaram."""
        processadas = 0
        for arquivo in self.pendentes():
            resultado = self.processar_arquivo(arquivo)
            if resultado is not None:
                processadas += 1
        return processadas
