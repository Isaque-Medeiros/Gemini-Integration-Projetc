"""Perfil do Chrome para automação.

Dois modos:

* **dedicado** (padrão) — ``<pasta do Climo>\\ChromeProfile``. Sessões próprias,
  isoladas do navegador do dia a dia. É o modo seguro contra interferência.
* **perfil principal** (``usar_perfil_principal: true`` na ordem) — aponta para
  ``%LOCALAPPDATA%\\Google\\Chrome\\User Data``, o perfil real do usuário. Todas
  as contas já logadas (Google, Gemini, GitHub, WhatsApp Web, portais, bancos)
  ficam disponíveis sem novo login.

Por que é preciso encerrar o Chrome antes: o Chrome usa um *singleton lock* no
diretório de perfil. Com ele aberto, o Playwright falha com ``ProcessSingleton``.
O encerramento é feito em duas etapas — primeiro pedindo fechamento normal
(``taskkill`` sem ``/F``), depois forçando se necessário — e o que aconteceu vai
para o relatório da tarefa.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

from ..config import Config
from ..logging_setup import get_logger

log = get_logger("task.chrome")


class ChromeError(RuntimeError):
    """Falha ao preparar o perfil/navegador."""


def mensagem_erro_playwright(exc: BaseException) -> str:
    """Traduz erro do Playwright em algo acionável para o relatório.

    Sem isso, o usuário recebe um stack trace de ``TargetClosedError`` e não
    entende que basta fechar/reabrir o Chrome.
    """
    texto = str(exc) or type(exc).__name__
    baixo = texto.lower()

    if "targetclosed" in baixo or "has been closed" in baixo or "browser has been closed" in baixo:
        return (
            "O navegador foi fechado durante a tarefa (a janela do Chrome foi fechada "
            "ou derrubada). A tarefa foi interrompida — rode de novo com o Chrome livre."
        )
    if "processsingleton" in baixo or "already in use" in baixo:
        return (
            "O perfil do Chrome está em uso por outra janela. Feche o Chrome ou permita "
            "ENCERRAR_CHROME=true no .env."
        )
    if "timeout" in baixo:
        return f"Tempo esgotado esperando o navegador: {texto[:300]}"
    if "net::err" in baixo:
        return f"Falha de rede ao carregar a página: {texto[:300]}"
    if "executable doesn't exist" in baixo or "browsertype.launch" in baixo:
        return (
            "Navegador não encontrado. Rode: "
            r".\venv\Scripts\python.exe -m playwright install chromium"
        )
    return f"Erro do navegador: {texto[:400]}"


# --------------------------------------------------------------------------- #
# Processos
# --------------------------------------------------------------------------- #

def chrome_em_execucao() -> list[int]:
    """PIDs de ``chrome.exe`` em execução (lista vazia se nenhum)."""
    try:
        saida = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq chrome.exe", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding="cp850",
            errors="replace",
            timeout=20,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []

    pids: list[int] = []
    for linha in (saida or "").splitlines():
        partes = [p.strip('"') for p in linha.split('","')]
        if len(partes) >= 2 and partes[0].lower() == "chrome.exe":
            try:
                pids.append(int(partes[1]))
            except ValueError:
                continue
    return pids


def _normalizar_caminho(valor: str | Path) -> str:
    return str(valor).replace("/", "\\").lower().rstrip("\\")


def _perfil_chrome_padrao() -> Path | None:
    local = os.getenv("LOCALAPPDATA")
    if not local:
        return None
    return Path(local) / "Google" / "Chrome" / "User Data"


def _processos_chrome(perfil: Path | None = None) -> list[tuple[object, str]]:
    """Chrome.exe pertencentes ao perfil solicitado (ou todos, se ``perfil=None``)."""
    try:
        import psutil
    except ImportError as exc:  # pragma: no cover
        raise ChromeError(
            "psutil não instalado; não consigo identificar com segurança os processos "
            "do Chrome. Rode: pip install psutil"
        ) from exc

    alvo = _normalizar_caminho(perfil) if perfil else None
    padrao = _perfil_chrome_padrao()
    eh_padrao = bool(alvo and padrao and _normalizar_caminho(padrao) == alvo)
    encontrados: list[tuple[object, str]] = []
    for processo in psutil.process_iter(["name", "cmdline"]):
        try:
            if (processo.info.get("name") or "").lower() != "chrome.exe":
                continue
            linha = " ".join(processo.info.get("cmdline") or [])
            linha_normalizada = _normalizar_caminho(linha)
        except (psutil.Error, OSError):
            continue
        if alvo is None or (alvo and alvo in linha_normalizada):
            encontrados.append((processo, linha_normalizada))
        elif eh_padrao and "--user-data-dir" not in linha_normalizada:
            encontrados.append((processo, linha_normalizada))
    return encontrados


def _taskkill(pid: int, *, forcar: bool = False, arvore: bool = True) -> None:
    comando = ["taskkill", "/PID", str(pid)]
    if arvore:
        comando.append("/T")
    if forcar:
        comando.append("/F")
    try:
        subprocess.run(comando, capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        pass


def encerrar_chrome(
    espera_s: int = 20,
    forcar_se_preciso: bool = True,
    *,
    perfil: Path | None = None,
) -> str:
    """Fecha apenas as janelas do Chrome do perfil indicado.

    Sem ``perfil`` mantém o comportamento antigo (todos os chrome.exe). Com
    perfil, identifica os processos pelo ``--user-data-dir`` — o Chrome pessoal
    em outro perfil não é afetado.
    """
    alvos = _processos_chrome(perfil)
    if not alvos:
        return "Chrome do perfil não estava em execução; perfil livre."

    # Processos principais não têm "--type="; fechar só eles (com /T) evita
    # derrubar renderers de outros perfis e pede fechamento normal primeiro.
    principais = [(p, linha) for p, linha in alvos if "--type=" not in linha]
    para_fechar = principais or alvos
    log.warning(
        "Fechando %d processo(s) Chrome do perfil (%s).", len(para_fechar), perfil or "todos"
    )
    for processo, _ in para_fechar:
        _taskkill(processo.pid, arvore=True)

    fim = time.time() + espera_s
    while time.time() < fim:
        if not _processos_chrome(perfil):
            return f"Chrome fechado normalmente ({len(para_fechar)} processo(s))."
        time.sleep(1.0)

    if not forcar_se_preciso:
        raise ChromeError(
            "O Chrome do perfil não fechou a tempo e o encerramento forçado está "
            "desativado. Feche o navegador manualmente e tente novamente."
        )

    restantes = _processos_chrome(perfil)
    log.warning("Forçando encerramento de %d processo(s) do perfil.", len(restantes))
    for processo, _ in restantes:
        _taskkill(processo.pid, forcar=True, arvore=True)
    time.sleep(2.0)

    if _processos_chrome(perfil):
        raise ChromeError(
            "Não foi possível encerrar o Chrome do perfil. Feche-o manualmente "
            "(ou desative ENCERRAR_CHROME no .env e use o perfil dedicado)."
        )
    return f"Chrome encerrado à força ({len(alvos)} processo(s) do perfil)."


# --------------------------------------------------------------------------- #
# Perfil
# --------------------------------------------------------------------------- #

def resolver_perfil(config: Config, usar_principal: bool) -> Path:
    """Devolve o diretório de perfil a usar, criando o dedicado se necessário."""
    if usar_principal:
        perfil = Path(config.chrome_user_data).expanduser()
        if not perfil.exists():
            raise ChromeError(
                f"Perfil principal do Chrome não encontrado em {perfil}. "
                "Ajuste CHROME_USER_DATA no .env ou use o perfil dedicado."
            )
        return perfil

    config.chrome_profile.mkdir(parents=True, exist_ok=True)
    return config.chrome_profile


def preparar_perfil(config: Config, usar_principal: bool) -> tuple[Path, str]:
    """Resolve o perfil e, se for o principal, encerra o Chrome em conflito."""
    perfil = resolver_perfil(config, usar_principal)

    if not usar_principal:
        return perfil, "perfil dedicado (ChromeProfile)"

    if not config.encerrar_chrome_automatico:
        if _processos_chrome(perfil):
            raise ChromeError(
                "O perfil principal foi solicitado, mas o Chrome desse perfil está aberto e "
                "ENCERRAR_CHROME=false. Feche o navegador e tente novamente, ou "
                "permita o encerramento automático."
            )
        return perfil, "perfil principal (Chrome já fechado)"

    detalhe = encerrar_chrome(perfil=perfil)
    return perfil, f"perfil principal — {detalhe}"


# --------------------------------------------------------------------------- #
# Contexto Playwright
# --------------------------------------------------------------------------- #

_ARGS_BASE = [
    "--disable-blink-features=AutomationControlled",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-features=Translate,OptimizationHints",
    "--hide-crash-restore-bubble",
]


def abrir_contexto(
    playwright,
    config: Config,
    *,
    usar_perfil_principal: bool = False,
    headless: bool = False,
    args_extra: list[str] | None = None,
    viewport: dict | None = None,
    locale: str = "pt-BR",
    tentar_reabrir: bool = True,
):
    """Abre um ``launch_persistent_context`` já apontando para o perfil correto.

    Quando o perfil principal é usado, o Chrome é encerrado antes (ver
    ``preparar_perfil``). Em caso de ``ProcessSingleton`` (lock residual), tenta
    encerrar e reabrir uma vez.
    """
    from playwright.sync_api import Error as PlaywrightError

    perfil, detalhe = preparar_perfil(config, usar_perfil_principal)
    log.info("Chrome: %s (%s)", perfil, detalhe)

    chrome = config.chrome_path if Path(config.chrome_path).exists() else None
    args = list(_ARGS_BASE) + list(args_extra or [])
    pref_channel = (getattr(config, "browser_channel", "auto") or "auto").strip().lower()

    def _abrir(channel_name: str | None = None, exec_path: str | None = chrome):
        kwargs = {
            "user_data_dir": str(perfil),
            "headless": headless,
            "args": args,
            "viewport": viewport or {"width": 1366, "height": 900},
            "locale": locale,
        }
        if exec_path:
            kwargs["executable_path"] = exec_path
        elif channel_name:
            kwargs["channel"] = channel_name
        return playwright.chromium.launch_persistent_context(**kwargs)

    def _abrir_com_canal():
        if chrome and pref_channel in {"auto", ""}:
            return _abrir(exec_path=chrome)
        if pref_channel in {"msedge", "chrome"}:
            return _abrir(channel_name=pref_channel, exec_path=None)
        if pref_channel == "bundled":
            return _abrir(exec_path=None)
        # Modo auto sem Chrome no caminho padrão: prioriza Edge/Chrome do Windows antes de Chromium embutido
        for ch in ("msedge", "chrome", None):
            try:
                return _abrir(channel_name=ch, exec_path=None)
            except PlaywrightError:
                if ch is None:
                    raise
        return _abrir(exec_path=None)

    try:
        return _abrir_com_canal()
    except PlaywrightError as exc:
        texto = str(exc)
        conflito = "ProcessSingleton" in texto or "already in use" in texto.lower() or "user data directory is already in use" in texto.lower()
        if not conflito or not tentar_reabrir or not usar_perfil_principal:
            if conflito:
                raise ChromeError(
                    "O perfil do Chrome já está em uso por outra janela. Feche todas as "
                    "janelas com esse perfil (ou permita ENCERRAR_CHROME=true) e tente de novo."
                ) from exc
            raise ChromeError(f"Não foi possível abrir o Chrome com o perfil: {texto}") from exc

        log.warning("Perfil ocupado; encerrando Chrome e tentando novamente.")
        encerrar_chrome(perfil=perfil)
        try:
            return _abrir_com_canal()
        except PlaywrightError as exc2:
            raise ChromeError(
                f"Perfil continua bloqueado após encerrar o Chrome: {exc2}"
            ) from exc2


def pagina_de_trabalho(contexto):
    """Devolve uma aba nova e controlada (evita abas restauradas do perfil)."""
    page = contexto.new_page()
    try:
        page.bring_to_front()
    except Exception:  # noqa: BLE001 - headless não tem frente
        pass
    return page
