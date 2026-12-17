"""Executor central (Camada 4).

Recebe uma ``Order`` já validada, escolhe a engine correta, executa e devolve um
``TaskReport`` com status, saída e artefatos. Toda exceção é convertida em
relatório — o watcher nunca morre por causa de uma ordem ruim.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import socket
import subprocess
import sys
import time
import traceback
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator
from urllib.parse import urlparse

from .config import Config
from .events import (
    CancelledTaskError,
    check_cancelled,
    clear_cancel,
    engine_label_for_tipo,
    get_event_bus,
)
from .llm import LLMClient
from .logging_setup import get_logger
from .reporter import Reporter, TaskReport
from .schemas import Order
from .security import safe_filename, validate_script_args
from .tasks import (
    ACOES_SUPORTADAS,
    criar_documento_docx,
    enviar_whatsapp_direto,
    rodar_browser_autonomo,
    rodar_harness_desenvolvimento,
    rodar_script_local,
    rodar_system_shell,
)
from .tasks.code import destino_do_projeto
from .token_optimizer import (
    ECONOMIA_BYPASS_ESTIMADA,
    TIPOS_LLM,
    Plano,
    executar_bypass,
    obter_telemetria,
    planejar,
    registrar_economia,
    zerar_telemetria,
)

log = get_logger("executor")

_RE_LOCALHOST_URL = re.compile(
    r"https?://(?:localhost|127\.0\.0\.1|\[::1\]):(\d{2,5})",
    re.IGNORECASE,
)


def _porta_aberta(host: str, porta: int) -> bool:
    try:
        with socket.create_connection((host, porta), timeout=0.35):
            return True
    except OSError:
        return False


def _encerrar_arvore_processo(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            capture_output=True,
            check=False,
        )
    else:  # pragma: no cover
        import signal

        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except OSError:
            pass
    try:
        proc.terminate()
    except OSError:
        pass
    try:
        proc.wait(timeout=4)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
            proc.wait(timeout=2)
        except OSError:
            pass
    for fluxo in (proc.stdout, proc.stderr):
        if fluxo is not None:
            try:
                fluxo.close()
            except Exception:  # noqa: BLE001
                pass


def _detectar_servidor_hibrido(
    projeto: Path,
    ordem: Order,
) -> tuple[list[str], str, int] | None:
    """Resolve comando/host/porta de dev server temporário para ordens ``hibrido``."""
    porta = int(getattr(ordem, "porta_servidor", 0) or 0)
    host = "127.0.0.1"
    m = _RE_LOCALHOST_URL.search(ordem.instrucao_browser or "")
    if m:
        parsed = urlparse(m.group(0))
        host = parsed.hostname or "127.0.0.1"
        if not porta and parsed.port:
            porta = int(parsed.port)

    cmd_raw = (getattr(ordem, "comando_servidor", "") or "").strip()
    if cmd_raw:
        args = shlex.split(cmd_raw, posix=(os.name != "nt"))
        if args and args[0].lower() in {"python", "python3", "py"}:
            args[0] = sys.executable
        return args, host, (porta or 8000)

    if not porta or not projeto.exists() or _porta_aberta(host, porta):
        return None

    pkg = projeto / "package.json"
    if pkg.exists():
        try:
            scripts = (json.loads(pkg.read_text(encoding="utf-8")) or {}).get("scripts") or {}
            if "dev" in scripts:
                return ["npm", "run", "dev"], host, porta
            if "start" in scripts:
                return ["npm", "start"], host, porta
        except Exception:  # noqa: BLE001
            pass

    for nome_py in ("server.py", "servidor.py", "app.py", "main.py"):
        if (projeto / nome_py).is_file():
            return [sys.executable, str(projeto / nome_py)], host, porta

    if (projeto / "index.html").is_file():
        return [sys.executable, "-m", "http.server", str(porta)], host, porta

    return None


@contextmanager
def _servidor_temporario_hibrido(
    projeto: Path,
    ordem: Order,
    *,
    timeout_boot_s: float = 15.0,
) -> Iterator[int | None]:
    """Inicia servidor temporário se aplicável, aguarda porta e encerra no ``finally``."""
    spec = _detectar_servidor_hibrido(projeto, ordem)
    if spec is None:
        yield None
        return

    cmd, host, porta = spec
    env = dict(os.environ)
    env["PORT"] = str(porta)
    env["PYTHONIOENCODING"] = "utf-8"

    kwargs: dict[str, object] = {
        "cwd": str(projeto),
        "env": env,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
            subprocess, "CREATE_NO_WINDOW", 0
        )
    else:
        kwargs["start_new_session"] = True

    log.info("Híbrido: iniciando servidor temporário %s em %s:%d", cmd, host, porta)
    proc = subprocess.Popen(cmd, **kwargs)  # type: ignore[arg-type]  # noqa: S603
    try:
        limite = time.monotonic() + max(2.0, float(timeout_boot_s))
        while time.monotonic() < limite:
            if proc.poll() is not None:
                _, stderr = proc.communicate(timeout=2)
                raise RuntimeError(
                    f"Servidor temporário ({' '.join(cmd)}) encerrou antes de responder na porta {porta}: "
                    f"{(stderr or '')[:800]}"
                )
            if _porta_aberta(host, porta):
                break
            time.sleep(0.15)
        else:
            raise TimeoutError(
                f"Servidor temporário não respondeu em {host}:{porta} após {timeout_boot_s:.0f}s."
            )
        yield proc.pid
    finally:
        _encerrar_arvore_processo(proc)
        log.info("Híbrido: servidor temporário (pid=%s) encerrado.", proc.pid)


class Executor:
    """Despachante de tarefas. Uma instância por processo."""

    def __init__(self, config: Config, llm: LLMClient | None = None, reporter: Reporter | None = None) -> None:
        self.config = config
        self.llm = llm or LLMClient(config)
        self.reporter = reporter or Reporter(config)

    # ------------------------------------------------------------------ #

    def executar(self, ordem: Order, *, tentativa: int = 1) -> TaskReport:
        """Executa a ordem e persiste o relatório. Nunca levanta exceção."""
        inicio = datetime.now()
        zerar_telemetria()
        relatorio = TaskReport(
            ordem_id=ordem.id,
            tipo=ordem.tipo,
            modelo=ordem.modelo,
            status="ERRO",
            inicio=inicio,
            tentativa=tentativa,
            meta={"dry_run": ordem.dry_run, "prioridade": ordem.prioridade},
        )

        log.info("Executando %s (tentativa %d)", ordem.resumo, tentativa)

        plano: Plano | None = None
        gravador = None
        artefatos: list[str] = []
        bus = get_event_bus()
        engine_label = engine_label_for_tipo(ordem.tipo)

        try:
            # 1) Planejamento de economia (antes de qualquer chamada de LLM)
            plano = planejar(ordem, self.config, self.llm)
            if plano.zero_token:
                engine_label = "Fast-Path"
            if plano.zero_token or plano.forcou_local:
                log.info("Economia de tokens: %s", plano.descrever())
                relatorio.meta["economia"] = plano.descrever()

            modelo_efetivo = self._modelo_efetivo(ordem, plano)
            relatorio.modelo = modelo_efetivo
            relatorio.meta["engine"] = engine_label
            bus.emit_started(
                ordem.id,
                tipo=ordem.tipo,
                modelo=modelo_efetivo,
                engine=engine_label,
                tentativa=tentativa,
            )

            check_cancelled(ordem.id)

            # 2) Gravação de vídeo como sub-etapa (se pedida)
            if ordem.gravar_video and not ordem.dry_run:
                from .media_capture import GravadorVideo

                gravador = GravadorVideo(
                    self.config, ordem.id, fps=12, janela=ordem.janela or ""
                )
                gravador.iniciar()

            # 3) Bypass zero-token ou despacho normal
            prazo = time.monotonic() + (ordem.timeout_s or self.config.task_timeout_s)
            resultado_bypass = executar_bypass(ordem, self.config, plano)
            if resultado_bypass is not None:
                saida, artefatos = resultado_bypass
                relatorio.meta["zero_token"] = True
                economia_confirmada = True
            else:
                saida, artefatos = self._despachar(ordem, plano, prazo)
                # Tipos que por desenho não chamam esta API confirmam a economia;
                # um bypass de URL que falhou e caiu no agente, não.
                economia_confirmada = bool(plano and plano.zero_token and ordem.tipo not in TIPOS_LLM)

            if economia_confirmada and plano is not None:
                registrar_economia(ECONOMIA_BYPASS_ESTIMADA, plano.motivo or "zero-token")

            relatorio.status = "SUCESSO"
            relatorio.detalhes = saida
            relatorio.artefatos = artefatos
            relatorio.sumario = self._sumarizar(ordem, saida)
        except Exception as exc:  # noqa: BLE001 - qualquer falha vira relatório
            if isinstance(exc, CancelledTaskError):
                relatorio.meta["cancelled"] = True
            status_exc = getattr(exc, "status", None)
            if status_exc not in {"ERRO", "PARCIAL", "TIMEOUT"}:
                status_exc = "TIMEOUT" if "timeout" in type(exc).__name__.lower() else "ERRO"
            relatorio.status = status_exc
            relatorio.erro = f"{type(exc).__name__}: {exc}"
            saida_exc = getattr(exc, "saida", None)
            relatorio.detalhes = (
                saida_exc if isinstance(saida_exc, str) and saida_exc else traceback.format_exc()
            )
            artefatos_exc = getattr(exc, "artefatos", None)
            if isinstance(artefatos_exc, list):
                relatorio.artefatos = list(dict.fromkeys([*artefatos, *artefatos_exc]))
            else:
                relatorio.artefatos = artefatos
            log.exception("Falha na ordem %s", ordem.id)
        finally:
            # Fecha a gravação mesmo em erro, preservando a evidência.
            if gravador is not None:
                try:
                    caminho = gravador.parar()
                    if caminho:
                        artefatos.append(str(caminho))
                        relatorio.artefatos = list(dict.fromkeys(artefatos))
                except Exception:  # noqa: BLE001
                    log.exception("Falha ao finalizar gravação de %s", ordem.id)

            # Telemetria de tokens (gasta vs. economizada)
            try:
                relatorio.tokens = obter_telemetria().resumo()
            except Exception:  # noqa: BLE001
                relatorio.tokens = {}

            relatorio.fim = datetime.now()
            try:
                self.reporter.save(relatorio)
            except Exception:  # noqa: BLE001
                log.exception("Não foi possível salvar o relatório de %s", ordem.id)

            try:
                bus.emit_finished(
                    ordem.id,
                    tipo=ordem.tipo,
                    status=relatorio.status,
                    modelo=relatorio.modelo,
                    duracao_s=relatorio.duracao_s,
                    sumario=relatorio.sumario,
                    erro=relatorio.erro,
                    detalhes=relatorio.detalhes,
                    artefatos=relatorio.artefatos,
                    tokens=relatorio.tokens,
                    engine=str(relatorio.meta.get("engine") or engine_label),
                )
            except Exception:  # noqa: BLE001
                pass
            clear_cancel(ordem.id)

        log.info(
            "Ordem %s finalizada: %s em %.1fs (%d tokens, %d economizados)",
            ordem.id, relatorio.status, relatorio.duracao_s,
            relatorio.tokens.get("tokens_totais", 0),
            relatorio.tokens.get("tokens_economizados", 0),
        )
        return relatorio

    # ------------------------------------------------------------------ #

    @staticmethod
    def _modelo_efetivo(ordem: Order, plano: Plano | None) -> str:
        if plano is not None and plano.modelo:
            return plano.modelo
        return ordem.modelo

    # ------------------------------------------------------------------ #

    def _despachar(
        self, ordem: Order, plano: Plano | None = None, prazo: float | None = None
    ) -> tuple[str, list[str]]:
        tipo = ordem.tipo
        artefatos: list[str] = []
        cfg = self.config
        modelo = self._modelo_efetivo(ordem, plano)
        economia = bool(plano.modo_economia) if plano else False

        if tipo == "browser":
            resultado = rodar_browser_autonomo(
                ordem.instrucao,
                cfg,
                self.llm,
                modelo=modelo,
                max_steps=cfg.max_browser_steps,
                ordem_id=ordem.id,
                dry_run=ordem.dry_run,
                usar_perfil_principal=ordem.usar_perfil_principal,
                modo_economia=economia,
                prazo=prazo,
                allowed_domains=ordem.allowed_domains,
            )
            if not resultado.sucesso:
                # "finish" não é sinônimo de sucesso: login wall/models que
                # admitem fracasso precisam virar ERRO no relatório.
                from .tasks.browser import BrowserError

                raise BrowserError(
                    "Navegação NÃO concluiu o objetivo.\n\n" + resultado.resumo()
                )
            return resultado.resumo(), artefatos + resultado.screenshots

        if tipo == "codigo":
            restante = max(1, int(prazo - time.monotonic())) if prazo else ordem.timeout_s
            saida = rodar_harness_desenvolvimento(
                ordem.instrucao,
                cfg,
                modelo=modelo,
                pasta_projeto=ordem.pasta_projeto,
                usar_rea=ordem.usar_rea,
                publicar_git=ordem.publicar_git,
                nome_repo=ordem.nome_repo,
                timeout_s=restante,
                dry_run=ordem.dry_run,
                llm=self.llm,
                backend_codigo=getattr(ordem, "backend_codigo", "auto"),
                modo_git=getattr(ordem, "modo_git", "auto"),
                branch_pr=getattr(ordem, "branch_pr", ""),
                max_code_steps=getattr(ordem, "max_steps", 0) or cfg.max_code_steps,
                deadline=prazo,
            )
            projeto = destino_do_projeto(ordem.pasta_projeto, cfg)
            return saida, artefatos + ([str(projeto)] if projeto.exists() else [])

        if tipo == "system_shell":
            restante = max(1, int(prazo - time.monotonic())) if prazo else None
            saida, artefatos = rodar_system_shell(ordem, cfg, timeout_s=restante)
            return saida, artefatos

        if tipo == "desktop_jarvis":
            from .tasks.desktop_jarvis import executar_desktop_jarvis

            return executar_desktop_jarvis(
                ordem, cfg, self.llm, modelo=modelo, modo_economia=economia, prazo=prazo
            )

        if tipo == "captura_midia":
            from .media_capture import executar_captura_midia

            return executar_captura_midia(ordem, cfg)

        if tipo == "gerenciar_contas_google":
            from .google_accounts import executar_gerenciar_contas

            return executar_gerenciar_contas(ordem, cfg)

        if tipo == "system_guardian":
            from .system_guardian import executar_system_guardian

            restante = max(1, int(prazo - time.monotonic())) if prazo else None
            return executar_system_guardian(ordem, cfg, timeout_s=restante)

        if tipo == "pc_assistant":
            from .tasks.pc_assistant import executar_pc_assistant

            return executar_pc_assistant(ordem, cfg)

        if tipo == "agendamento":
            from .scheduler import executar_agendamento

            return executar_agendamento(ordem, cfg)

        if tipo == "script_local":
            # Valida cedo, antes de qualquer efeito colateral
            validate_script_args(ordem.args)
            saida = rodar_script_local(
                ordem.alvo, cfg, ordem.args, modelo=ordem.modelo
            )
            return saida, artefatos

        if tipo == "whatsapp_direto":
            if ordem.dry_run:
                return (
                    "[DRY-RUN] Envio de WhatsApp não executado.\n"
                    f"Destinatário: {ordem.destinatario}\n"
                    f"Mensagem: {ordem.mensagem[:500]}\n"
                    f"Anexo: {ordem.anexo or '(nenhum)'}",
                    artefatos,
                )
            restante = max(1, int(prazo - time.monotonic())) if prazo else 90
            saida = enviar_whatsapp_direto(
                destinatario=ordem.destinatario,
                mensagem=ordem.mensagem,
                config=cfg,
                caminho_anexo=ordem.anexo or None,
                timeout_s=min(90, restante),
                usar_perfil_principal=ordem.usar_perfil_principal,
            )
            return saida, artefatos

        if tipo == "docx_e_whatsapp":
            caminho_doc = ordem.caminho_doc or str(
                cfg.logs_dir / "docs" / f"doc_{safe_filename(ordem.id)}.docx"
            )
            if ordem.dry_run:
                return (
                    "[DRY-RUN] Nada foi criado nem enviado.\n"
                    f"Documento que seria gerado: {caminho_doc}\n"
                    f"Título: {ordem.titulo_doc}\n"
                    f"Parágrafos: {len(ordem.paragrafos)}\n"
                    f"Destinatário: {ordem.destinatario}\n"
                    f"Mensagem: {ordem.mensagem[:300]}",
                    [],
                )
            doc_path = criar_documento_docx(
                caminho_doc, ordem.titulo_doc, ordem.paragrafos, cfg, subtitulo=ordem.id
            )
            artefatos.append(str(doc_path))
            saida_zap = enviar_whatsapp_direto(
                destinatario=ordem.destinatario,
                mensagem=ordem.mensagem or "Documento enviado pelo Climo.",
                config=cfg,
                caminho_anexo=doc_path,
                usar_perfil_principal=ordem.usar_perfil_principal,
            )
            return f"Documento salvo em: {doc_path}\n{saida_zap}", artefatos

        if tipo == "hibrido":
            saida_codigo = rodar_harness_desenvolvimento(
                ordem.instrucao_codigo,
                cfg,
                modelo=modelo,
                pasta_projeto=ordem.pasta_projeto,
                usar_rea=ordem.usar_rea,
                publicar_git=ordem.publicar_git,
                nome_repo=ordem.nome_repo,
                timeout_s=ordem.timeout_s,
                dry_run=ordem.dry_run,
                llm=self.llm,
                backend_codigo=getattr(ordem, "backend_codigo", "auto"),
                modo_git=getattr(ordem, "modo_git", "auto"),
                branch_pr=getattr(ordem, "branch_pr", ""),
                max_code_steps=getattr(ordem, "max_steps", 0) or cfg.max_code_steps,
                deadline=prazo,
            )
            projeto = destino_do_projeto(ordem.pasta_projeto, cfg)
            if projeto.exists():
                artefatos.append(str(projeto))

            if ordem.dry_run:
                return (
                    "--- ETAPA CÓDIGO (dry-run) ---\n" + saida_codigo,
                    artefatos,
                )

            with _servidor_temporario_hibrido(projeto, ordem):
                resultado_browser = rodar_browser_autonomo(
                    ordem.instrucao_browser,
                    cfg,
                    self.llm,
                    modelo=modelo,
                    max_steps=cfg.max_browser_steps,
                    ordem_id=ordem.id,
                    usar_perfil_principal=ordem.usar_perfil_principal,
                    modo_economia=economia,
                    prazo=prazo,
                    allowed_domains=ordem.allowed_domains,
                )
            artefatos += resultado_browser.screenshots
            if not resultado_browser.sucesso:
                from .tasks.browser import BrowserError

                raise BrowserError(
                    "Etapa de navegação do hibrido NÃO concluiu o objetivo.\n\n"
                    + resultado_browser.resumo()
                )
            return (
                "--- ETAPA CÓDIGO ---\n"
                + saida_codigo
                + "\n\n--- ETAPA BROWSER ---\n"
                + resultado_browser.resumo(),
                artefatos,
            )

        raise ValueError(f"Tipo de tarefa inválido: {tipo}")

    # ------------------------------------------------------------------ #

    @staticmethod
    def _sumarizar(ordem: Order, saida: str) -> str:
        """Primeira linha útil da saída, para o status_geral.md."""
        for linha in saida.splitlines():
            linha = linha.strip()
            if linha and not linha.startswith(("[", "```")):
                return linha[:300]
        return f"Ordem {ordem.tipo} executada."


# --------------------------------------------------------------------------- #
# API funcional (compatibilidade com o documento original)
# --------------------------------------------------------------------------- #

def processar_ordem(ordem: Order | dict, config: Config | None = None) -> TaskReport:
    """Executa uma ordem (objeto ou dict bruto) e devolve o relatório."""
    from .config import get_config

    cfg = config or get_config()
    if isinstance(ordem, dict):
        ordem = Order.parse(ordem)
    return Executor(cfg).executar(ordem)
