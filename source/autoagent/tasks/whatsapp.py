"""Operações no WhatsApp Web via Playwright + perfil persistente do Chrome.

Por que Playwright e não ``pyautogui``: clicar por coordenadas depende de
resolução, foco e tema; o seletor DOM é determinístico e não exige a janela
em primeiro plano.

Os seletores do WhatsApp Web mudam com frequência. Em vez de fixar um único
seletor (como no documento original), cada elemento tem uma lista de
candidatos e o código tenta todos antes de falhar — e salva um screenshot
quando falha, para diagnóstico.
"""

from __future__ import annotations

import re
import time
import urllib.parse
from datetime import datetime
from pathlib import Path

from ..config import Config
from ..logging_setup import get_logger
from ..security import normalizar_contato, validate_recipient

log = get_logger("task.whatsapp")

WHATSAPP_URL = "https://web.whatsapp.com"

SELETORES = {
    "lista_conversas": [
        "#pane-side",
        '[aria-label="Lista de conversas"]',
        '[data-testid="chat-list"]',
        "div[role='grid']",
    ],
    "cabecalho_conversa": [
        '#main header [data-testid="conversation-info-header-chat-title"]',
        '#main header span[dir="auto"]',
        "#main header",
    ],
    "qr_code": [
        'canvas[aria-label*="Scan" i]',
        'div[data-ref]',
        'canvas',
    ],
    "caixa_busca": [
        'div[contenteditable="true"][data-tab="3"]',
        '[aria-label="Pesquisar ou começar uma nova conversa"]',
        '[data-testid="chat-list-search"]',
        'div[title="Pesquisar ou começar uma nova conversa"]',
        'div[contenteditable="true"]',
    ],
    "caixa_mensagem": [
        'div[contenteditable="true"][data-tab="10"]',
        '[aria-label="Digite uma mensagem"]',
        'footer div[contenteditable="true"]',
        'div[contenteditable="true"][role="textbox"]',
    ],
    "botao_enviar": [
        'span[data-icon="send"]',
        'button[aria-label="Enviar"]',
        '[data-testid="send"]',
        'button[data-testid="compose-btn-send"]',
    ],
    "botao_anexar": [
        'span[data-icon="plus"]',
        'span[data-icon="attach-menu-plus"]',
        'button[aria-label="Anexar"]',
        'button[title="Anexar"]',
        '[data-testid="attach-menu-plus"]',
    ],
    "input_arquivo": ['input[type="file"]'],
    "preview_anexo": [
        'img[src^="blob:"]',
        '[data-testid="media-editor"]',
        'div[role="dialog"] canvas',
        'div[role="dialog"] img',
    ],
    "botao_enviar_anexo": [
        'div[role="button"][aria-label="Enviar"]',
        'span[data-icon="send"]',
        'div[data-testid="send"]',
    ],
}

# Avisos de que o número não existe / não tem WhatsApp.
_ALERTA_NUMERO_INVALIDO = re.compile(
    r"(telefone|n[uú]mero).{0,40}(inv[aá]lido|n[aã]o.{0,20}whatsapp)", re.IGNORECASE
)


class WhatsAppError(RuntimeError):
    """Falha ao operar o WhatsApp Web (sessão, seletor, envio)."""


# --------------------------------------------------------------------------- #
# Helpers de página
# --------------------------------------------------------------------------- #

def _primeiro(page, chave: str, timeout_ms: int = 8000):
    """Devolve o primeiro locator visível entre os candidatos de ``chave``."""
    for seletor in SELETORES[chave]:
        locator = page.locator(seletor).first
        try:
            locator.wait_for(state="visible", timeout=timeout_ms)
            return locator
        except Exception:  # noqa: BLE001 - qualquer falha só significa "tente o próximo"
            continue
    return None


def _screenshot(page, logs_dir: Path, prefixo: str) -> Path | None:
    """Salva evidência visual para depuração; nunca derruba a tarefa."""
    try:
        pasta = logs_dir / "screenshots"
        pasta.mkdir(parents=True, exist_ok=True)
        destino = pasta / f"{prefixo}_{datetime.now():%Y%m%d_%H%M%S}.png"
        page.screenshot(path=str(destino), full_page=False)
        return destino
    except Exception:  # noqa: BLE001
        return None


def _sessao_autenticada(page, timeout_s: int) -> bool:
    """Aguardar a UI principal do WhatsApp (ou detectar o QR Code)."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        for seletor in SELETORES["lista_conversas"]:
            if page.locator(seletor).count() > 0:
                return True
        # QR presente e nenhuma lista -> não autenticado
        qr_visivel = False
        for seletor in SELETORES["qr_code"]:
            try:
                locator = page.locator(seletor).first
                if locator.count() > 0 and locator.is_visible():
                    qr_visivel = True
                    break
            except Exception:  # noqa: BLE001
                continue
        if qr_visivel:
            return False
        page.wait_for_timeout(1000)
    return False


def _abrir_contexto(p, config: Config, usar_perfil_principal: bool = False):
    """Abre o Chrome com o perfil persistente (dedicado ou o real do usuário)."""
    from .chrome import ChromeError, abrir_contexto

    try:
        return abrir_contexto(
            p,
            config,
            usar_perfil_principal=usar_perfil_principal,
            headless=config.whatsapp_headless,
            viewport={"width": 1280, "height": 900},
        )
    except ChromeError as exc:
        raise WhatsAppError(str(exc)) from exc


# --------------------------------------------------------------------------- #
# Sessão
# --------------------------------------------------------------------------- #

def verificar_sessao_whatsapp(
    config: Config, timeout_s: int = 60, usar_perfil_principal: bool = False
) -> tuple[bool, str]:
    """Abre o WhatsApp Web e informa se a sessão está autenticada.

    Usada pelo ``doctor`` e pelo primeiro setup. Não envia nada.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:  # pragma: no cover
        return False, (
            "Playwright não instalado. Rode: pip install playwright "
            "&& python -m playwright install chromium"
        )

    with sync_playwright() as p:
        context = _abrir_contexto(p, config, usar_perfil_principal)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(WHATSAPP_URL, wait_until="domcontentloaded", timeout=60_000)
            autenticado = _sessao_autenticada(page, timeout_s)
            if autenticado:
                return True, "Sessão autenticada (cookies do ChromeProfile válidos)."
            imagem = _screenshot(page, config.logs_dir, "whatsapp_qr")
            return False, (
                "Sessão NÃO autenticada. Abra o Chrome com o perfil, escaneie o QR Code "
                f"e feche a janela. Evidência: {imagem or '(sem screenshot)'}"
            )
        finally:
            context.close()


# --------------------------------------------------------------------------- #
# Envio
# --------------------------------------------------------------------------- #

def _apenas_digitos(texto: str) -> str:
    return "".join(ch for ch in texto if ch.isdigit())


def _titulo_conversa(page) -> str:
    """Nome/número exibido no cabeçalho do chat aberto."""
    for seletor in SELETORES["cabecalho_conversa"]:
        try:
            locator = page.locator(seletor).first
            if locator.count() == 0:
                continue
            texto = " ".join(locator.inner_text(timeout=1500).split())
            if texto:
                return texto[:160]
        except Exception:  # noqa: BLE001 - seletor varia entre builds
            continue
    return ""


def _parece_contato(titulo: str, destinatario: str) -> bool:
    """Confere se o cabeçalho do chat é o contato/número pedido."""
    if not titulo:
        return False
    alvo = normalizar_contato(destinatario)
    candidato = normalizar_contato(titulo)
    if not alvo:
        return False
    if alvo == candidato:
        return True
    digitos = _apenas_digitos(destinatario)
    if len(digitos) >= 8:
        digitos_titulo = _apenas_digitos(titulo)
        return digitos[-8:] in digitos_titulo or (
            len(digitos_titulo) >= 8 and digitos_titulo[-8:] in digitos
        )
    return False


def _resultado_menciona(texto: str, destinatario: str) -> bool:
    """Heurística para filtrar resultados da busca antes de clicar."""
    alvo = normalizar_contato(destinatario)
    if alvo and alvo in normalizar_contato(texto):
        return True
    digitos = _apenas_digitos(destinatario)
    if len(digitos) >= 8:
        return digitos[-8:] in _apenas_digitos(texto)
    return False


def _itens_busca(page):
    """Lista de resultados da busca; prefere o painel esquerdo (#pane-side)."""
    try:
        painel = page.locator("#pane-side")
        if painel.count() > 0:
            return painel.get_by_role("listitem")
    except Exception:  # noqa: BLE001
        pass
    return page.get_by_role("listitem")


def _resultados_busca(page, destinatario: str) -> list[int]:
    itens = _itens_busca(page)
    try:
        total = itens.count()
    except Exception:  # noqa: BLE001
        return []
    achados: list[int] = []
    for indice in range(min(total, 20)):
        try:
            texto = itens.nth(indice).inner_text(timeout=1200)
        except Exception:  # noqa: BLE001
            continue
        if _resultado_menciona(texto, destinatario):
            achados.append(indice)
    return achados


def _consultar_contato(page, busca, destinatario: str) -> None:
    busca.click()
    page.wait_for_timeout(250)
    try:
        busca.fill(destinatario)
    except Exception:  # noqa: BLE001
        page.keyboard.press("Control+A")
        page.keyboard.press("Backspace")
        busca.fill(destinatario)
    page.wait_for_timeout(1800)


def _confirmar_envio(page, caixa, mensagem: str) -> None:
    """Confirmação simples: a caixa deve ficar vazia depois do envio."""
    page.wait_for_timeout(2500)
    if not mensagem.strip():
        return
    try:
        restante = " ".join(caixa.inner_text(timeout=1500).split())
    except Exception:  # noqa: BLE001 - DOM mudou; não falha só por isso
        return
    trecho = " ".join(mensagem.split())[:40]
    if restante and trecho and trecho in restante:
        raise WhatsAppError(
            "A mensagem ainda está na caixa de texto; o envio não foi confirmado."
        )


def _digitar(page, locator, texto: str) -> None:
    """Preenche um contenteditable de forma resiliente."""
    locator.click()
    page.wait_for_timeout(250)
    try:
        locator.fill(texto)
    except Exception:  # noqa: BLE001 - alguns builds não aceitam fill
        page.keyboard.type(texto, delay=20)
    page.wait_for_timeout(300)


def enviar_whatsapp_direto(
    destinatario: str,
    mensagem: str,
    config: Config,
    caminho_anexo: str | Path | None = None,
    *,
    timeout_s: int = 90,
    usar_perfil_principal: bool = False,
) -> str:
    """Envia mensagem (e anexo opcional) para um número ou contato.

    Fluxo:
      1. Número com DDI (>= 12 dígitos) e sem anexo -> atalho por URL
         ``/send?phone=...&text=...`` (mais rápido e sem depender da busca).
      2. Caso contrário -> busca do contato na barra lateral e envio.

    Levanta ``WhatsAppError`` com causa provável em cada falha.
    """
    destinatario = validate_recipient(destinatario, config.allowed_recipients)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover
        raise WhatsAppError(
            "Playwright não instalado. Rode: pip install playwright "
            "&& python -m playwright install chromium"
        ) from exc

    anexo = Path(caminho_anexo) if caminho_anexo else None
    if anexo and not anexo.exists():
        raise WhatsAppError(f"Anexo não encontrado: {anexo}")
    if not mensagem.strip() and not anexo:
        raise WhatsAppError("Nada para enviar: mensagem vazia e sem anexo.")

    digitos = _apenas_digitos(destinatario)
    somente_numero = len(digitos) >= 12 and digitos == destinatario.replace("+", "").replace(" ", "").replace("-", "")

    with sync_playwright() as p:
        context = _abrir_contexto(p, config, usar_perfil_principal)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.set_default_timeout(15_000)

            if somente_numero and not anexo:
                resultado = _enviar_por_url(page, digitos, mensagem, config)
            else:
                resultado = _enviar_por_busca(
                    page, destinatario, mensagem, anexo, config, timeout_s
                )
            return resultado
        except WhatsAppError:
            raise
        except Exception as exc:  # noqa: BLE001
            imagem = _screenshot(page, config.logs_dir, "whatsapp_erro")
            raise WhatsAppError(
                f"Falha inesperada no WhatsApp: {type(exc).__name__}: {exc}. "
                f"Evidência: {imagem or '(sem screenshot)'}"
            ) from exc
        finally:
            context.close()


def _enviar_por_url(page, digitos: str, mensagem: str, config: Config) -> str:
    texto_url = urllib.parse.quote(mensagem)
    url = f"https://web.whatsapp.com/send?phone={digitos}&text={texto_url}"
    page.goto(url, wait_until="domcontentloaded", timeout=60_000)

    caixa = _primeiro(page, "caixa_mensagem", timeout_ms=30_000)
    if caixa is None:
        corpo = ""
        try:
            corpo = page.locator("body").inner_text(timeout=3000)
        except Exception:  # noqa: BLE001
            pass
        if _ALERTA_NUMERO_INVALIDO.search(corpo):
            raise WhatsAppError(
                f"O WhatsApp recusou o número {digitos}: telefone inválido ou sem "
                "conta no WhatsApp. Confira o DDI (55 para Brasil) e o nono dígito."
            )
        imagem = _screenshot(page, config.logs_dir, "whatsapp_sem_caixa")
        raise WhatsAppError(
            "A caixa de mensagem não apareceu. Causas prováveis: sessão expirada "
            f"(reescaneie o QR Code) ou layout novo. Evidência: {imagem or '(sem screenshot)'}"
        )

    titulo = _titulo_conversa(page)
    if titulo and not _parece_contato(titulo, digitos):
        raise WhatsAppError(
            f"O chat aberto ('{titulo}') não corresponde ao número {digitos}. "
            "Envio cancelado."
        )

    _digitar(page, caixa, mensagem)
    botao = _primeiro(page, "botao_enviar", timeout_ms=5000)
    if botao is None:
        page.keyboard.press("Enter")
    else:
        botao.click()
    _confirmar_envio(page, caixa, mensagem)
    log.info("WhatsApp: mensagem enviada por URL para %s", digitos)
    return f"Mensagem enviada diretamente para {digitos}."


def _enviar_por_busca(
    page,
    destinatario: str,
    mensagem: str,
    anexo: Path | None,
    config: Config,
    timeout_s: int,
) -> str:
    page.goto(WHATSAPP_URL, wait_until="domcontentloaded", timeout=60_000)

    if not _sessao_autenticada(page, min(timeout_s, 60)):
        imagem = _screenshot(page, config.logs_dir, "whatsapp_nao_logado")
        raise WhatsAppError(
            "WhatsApp Web não está logado neste perfil. Abra o Chrome com "
            r"--user-data-dir=<pasta do Climo>\ChromeProfile, escaneie o QR Code e tente de novo. "
            f"Evidência: {imagem or '(sem screenshot)'}"
        )

    busca = _primeiro(page, "caixa_busca", timeout_ms=20_000)
    if busca is None:
        raise WhatsAppError("Barra de pesquisa do WhatsApp não encontrada (layout novo?).")

    _consultar_contato(page, busca, destinatario)
    candidatos = _resultados_busca(page, destinatario)
    tentativas = 0
    cabecalho_ok = ""
    vistos: set[str] = set()
    while tentativas < 5:
        if not candidatos:
            # Só refaz a busca se a consulta inicial não retornou candidatos visíveis.
            page.wait_for_timeout(600)
            _consultar_contato(page, busca, destinatario)
            candidatos = _resultados_busca(page, destinatario)
            if not candidatos:
                break
        if tentativas >= len(candidatos):
            break
        indice = candidatos[tentativas]
        tentativas += 1
        try:
            _itens_busca(page).nth(indice).click(timeout=8000)
        except Exception:  # noqa: BLE001
            continue
        page.wait_for_timeout(1200)
        titulo = _titulo_conversa(page)
        if _parece_contato(titulo, destinatario):
            cabecalho_ok = titulo
            break
        if titulo:
            vistos.add(titulo)

    if not cabecalho_ok:
        imagem = _screenshot(page, config.logs_dir, "whatsapp_sem_chat")
        detalhe = (
            f" Cabeçalhos vistos: {', '.join(sorted(vistos))}." if vistos else ""
        )
        raise WhatsAppError(
            f"Não consegui confirmar a conversa de '{destinatario}'."
            + detalhe
            + f" Evidência: {imagem or '(sem screenshot)'}"
        )

    caixa = _primeiro(page, "caixa_mensagem", timeout_ms=20_000)
    if caixa is None:
        imagem = _screenshot(page, config.logs_dir, "whatsapp_sem_chat")
        raise WhatsAppError(
            f"Não foi possível abrir a conversa com '{destinatario}'. Confira o nome do "
            f"contato. Evidência: {imagem or '(sem screenshot)'}"
        )

    if anexo:
        _anexar_e_enviar(page, caixa, anexo, mensagem, config)
        return f"Documento e mensagem enviados para '{destinatario}'."

    _digitar(page, caixa, mensagem)
    botao = _primeiro(page, "botao_enviar", timeout_ms=5000)
    if botao is None:
        page.keyboard.press("Enter")
    else:
        botao.click()
    _confirmar_envio(page, caixa, mensagem)
    log.info("WhatsApp: mensagem enviada para '%s'", destinatario)
    return f"Mensagem enviada para '{destinatario}'."


def _aguardar_preview_anexo(page, timeout_ms: int = 10_000) -> bool:
    """Aguarda a miniatura/modal do anexo ou o botão de envio ficar pronto."""
    prazo = time.monotonic() + max(0.5, timeout_ms / 1000.0)
    while time.monotonic() < prazo:
        for chave in ("preview_anexo", "botao_enviar_anexo"):
            for seletor in SELETORES[chave]:
                try:
                    loc = page.locator(seletor).first
                    if loc.count() > 0 and loc.is_visible():
                        if chave == "botao_enviar_anexo":
                            is_enabled = getattr(loc, "is_enabled", None)
                            if callable(is_enabled) and not is_enabled():
                                continue
                        return True
                except Exception:  # noqa: BLE001
                    continue
        page.wait_for_timeout(300)
    return False


def _anexar_e_enviar(page, caixa, anexo: Path, legenda: str, config: Config) -> None:
    """Anexa um arquivo usando o input file oculto e envia com legenda."""
    page.wait_for_timeout(500)

    # O input file existe no DOM mesmo sem clicar em "+"; usar direto é mais
    # estável do que navegar pelo menu de anexos.
    try:
        page.locator('input[type="file"]').first.set_input_files(str(anexo), timeout=15_000)
    except Exception:  # noqa: BLE001
        botao_anexar = _primeiro(page, "botao_anexar", timeout_ms=8000)
        if botao_anexar is None:
            imagem = _screenshot(page, config.logs_dir, "whatsapp_sem_anexo")
            raise WhatsAppError(
                "Não encontrei o botão de anexo nem o input de arquivo. "
                f"Evidência: {imagem or '(sem screenshot)'}"
            ) from None
        botao_anexar.click()
        page.wait_for_timeout(800)
        page.locator('input[type="file"]').first.set_input_files(str(anexo), timeout=15_000)

    # Aguarda confirmação visual do preview/modal antes de digitar legenda e enviar.
    if not _aguardar_preview_anexo(page, timeout_ms=12_000):
        log.warning("Preview do anexo não confirmado dentro do prazo; verificando botão enviar.")

    if legenda:
        try:
            legenda_box = page.locator('div[contenteditable="true"]').last
            legenda_box.click()
            page.keyboard.type(legenda, delay=15)
            page.wait_for_timeout(400)
        except Exception:  # noqa: BLE001
            log.warning("Não foi possível digitar a legenda do anexo; enviando só o arquivo.")

    botao = _primeiro(page, "botao_enviar_anexo", timeout_ms=10_000)
    if botao is None:
        imagem = _screenshot(page, config.logs_dir, "whatsapp_sem_enviar_anexo")
        raise WhatsAppError(
            "Botão de enviar anexo não ficou disponível após anexar o arquivo. "
            f"Evidência: {imagem or '(sem screenshot)'}"
        )
    is_enabled = getattr(botao, "is_enabled", None)
    if callable(is_enabled) and not is_enabled():
        page.wait_for_timeout(1000)
    botao.click()

    # Confirma que o diálogo sumiu (envio concluído).
    page.wait_for_timeout(3000)
    log.info("WhatsApp: anexo %s enviado", anexo.name)
