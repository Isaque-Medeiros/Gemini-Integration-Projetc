"""Adaptadores web determinísticos para aplicações complexas (Fase 2).

Fornece suporte especializado para:
  * **Google Chat** (``chat.google.com`` / ``mail.google.com/chat``): detecção de
    conversas já visíveis em Recentes dentro de qualquer ``<iframe>``, prevenção
    de busca duplicada, anexo via ``input[type="file"]`` / ``file_chooser`` com
    espera de miniatura e verificação no thread de mensagens.
  * **Apps de Desenho / Canvas**: localização do ``<canvas>`` principal ativo,
    cálculo de área segura de desenho, geração de traços contínuos por forma e
    validação pós-ação via ``vision_som.diff_perceptual``.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import Config
from ..logging_setup import get_logger
from ..security import assert_within, normalizar_contato

log = get_logger("task.web_adapters")


# --------------------------------------------------------------------------- #
# Detecção de domínio / intenção
# --------------------------------------------------------------------------- #

_GOOGLE_CHAT_HOSTS = ("chat.google.com", "mail.google.com")
_CANVAS_APP_HINTS = (
    "excalidraw.com",
    "jspaint.app",
    "sketch.io",
    "kleki.com",
    "autodraw.com",
    "aggie.io",
    "tldraw.com",
    "canvas",
)
_RE_INTENCAO_DESENHO = re.compile(
    r"\b(desenh\w*|pincel|brush|rabisc\w*|esbo[çc]\w*|pint[ae]\w*|canvas|tra[çc]o)\b",
    re.IGNORECASE,
)


def eh_google_chat(url: str, instrucao: str = "") -> bool:
    baixo_url = (url or "").lower()
    if "chat.google.com" in baixo_url or "mail.google.com/chat" in baixo_url:
        return True
    if "google chat" in (instrucao or "").lower() and any(h in baixo_url for h in _GOOGLE_CHAT_HOSTS):
        return True
    return False


def eh_app_desenho(url: str, instrucao: str = "", elementos: Sequence[Mapping[str, Any]] | None = None) -> bool:
    baixo_url = (url or "").lower()
    if any(hint in baixo_url for hint in _CANVAS_APP_HINTS):
        return True
    if _RE_INTENCAO_DESENHO.search(instrucao or ""):
        return True
    if elementos:
        for el in elementos:
            if el.get("eh_canvas") or str(el.get("tag") or "").lower() == "canvas":
                bbox = el.get("bbox") or {}
                if float(bbox.get("width", 0)) >= 120 and float(bbox.get("height", 0)) >= 120:
                    return True
    return False


def detectar_adaptador(
    url: str,
    instrucao: str = "",
    elementos: Sequence[Mapping[str, Any]] | None = None,
) -> str:
    """Retorna ``'google_chat'``, ``'canvas_drawing'`` ou ``''``."""
    if eh_google_chat(url, instrucao):
        return "google_chat"
    if eh_app_desenho(url, instrucao, elementos):
        return "canvas_drawing"
    return ""


# --------------------------------------------------------------------------- #
# Adaptador Google Chat
# --------------------------------------------------------------------------- #

def _rotulo_elemento(item: Any) -> str:
    if isinstance(item, Mapping):
        return str(item.get("rotulo") or item.get("texto") or item.get("nome") or "").strip()
    return str(getattr(item, "rotulo", "") or "").strip()


def _tag_elemento(item: Any) -> str:
    if isinstance(item, Mapping):
        return str(item.get("tag") or "").lower()
    return str(getattr(item, "tag", "") or "").lower()


def _tipo_elemento(item: Any) -> str:
    if isinstance(item, Mapping):
        return str(item.get("tipo") or "").lower()
    return str(getattr(item, "tipo", "") or "").lower()


def _role_elemento(item: Any) -> str:
    if isinstance(item, Mapping):
        return str(item.get("role") or "").lower()
    return str(getattr(item, "role", "") or "").lower()


def _bbox_elemento(item: Any) -> dict[str, float]:
    if isinstance(item, Mapping):
        bbox = item.get("bbox") or {}
        if isinstance(bbox, Mapping):
            return {
                "x": float(bbox.get("x", 0)),
                "y": float(bbox.get("y", 0)),
                "width": float(bbox.get("width", 0)),
                "height": float(bbox.get("height", 0)),
            }
    else:
        bbox = getattr(item, "bbox", None)
        if isinstance(bbox, Mapping):
            return {
                "x": float(bbox.get("x", 0)),
                "y": float(bbox.get("y", 0)),
                "width": float(bbox.get("width", 0)),
                "height": float(bbox.get("height", 0)),
            }
    return {"x": 0.0, "y": 0.0, "width": 0.0, "height": 0.0}


def _visivel_elemento(item: Any) -> bool:
    if isinstance(item, Mapping):
        return bool(item.get("visivel", True))
    return bool(getattr(item, "visivel", True))


def _roots_upload(config: Config | None) -> list[Path]:
    if config is None:
        return [Path.home()]
    raizes = [
        config.base_dir,
        config.queue_dir,
        config.reports_dir,
        config.projects_dir,
        config.logs_dir,
        Path.home() / "Desktop",
        Path.home() / "Documents",
        Path.home() / "Downloads",
        Path.home() / "Pictures",
    ]
    return [r for r in raizes if r]


@dataclass(slots=True)
class ResultadoEnvioChat:
    """Resultado estruturado de envio via Google Chat."""

    destinatario: str
    conversa_aberta: bool
    mensagem_enviada: bool
    anexo_enviado: bool
    confirmado_no_thread: bool
    usou_recentes: bool = False
    buscas_realizadas: int = 0
    detalhe: str = ""


class GoogleChatAdapter:
    """Helpers determinísticos para operar Google Chat com iframes e upload."""

    SELETORES_BUSCA: tuple[str, ...] = (
        'input[aria-label*="Pesquisar"]',
        'input[aria-label*="Search"]',
        'input[placeholder*="Pesquisar"]',
        'input[placeholder*="Search"]',
        'input[type="search"]',
    )
    SELETORES_COMPOSITOR: tuple[str, ...] = (
        '[role="textbox"][contenteditable="true"]',
        'div[contenteditable="true"][aria-label]',
        'textarea[aria-label]',
        'div[contenteditable="true"]',
    )
    SELETORES_BOTAO_ANEXO: tuple[str, ...] = (
        'button[aria-label*="Fazer upload"]',
        'button[aria-label*="Upload"]',
        'button[aria-label*="Anexar"]',
        'button[aria-label*="Attach"]',
        'button[aria-label*="imagem"]',
        'button[aria-label*="image"]',
        'button[aria-label*="arquivo"]',
        'button[aria-label*="file"]',
    )
    SELETORES_PREVIEW_ANEXO: tuple[str, ...] = (
        'img[src^="blob:"]',
        'img[src^="data:image"]',
        '[data-attachment-id]',
        '[aria-label*="Remover anexo"]',
        '[aria-label*="Remove attachment"]',
        '[role="listitem"] img',
    )
    SELETORES_BOTAO_ENVIAR: tuple[str, ...] = (
        'button[aria-label*="Enviar"]',
        'button[aria-label*="Send"]',
        'button[data-tooltip*="Enviar"]',
        'button[data-tooltip*="Send"]',
    )
    SELETORES_CABECALHO: tuple[str, ...] = (
        '[role="banner"] h1',
        '[role="heading"]',
        'header [role="button"]',
        'h2',
        'h1',
    )

    @staticmethod
    def encontrar_conversa_em_recentes(
        elementos: Sequence[Any],
        destinatario: str,
    ) -> Any | None:
        """Procura conversa já visível em Recentes/lista sem precisar pesquisar."""
        alvo = normalizar_contato(destinatario)
        if not alvo:
            return None

        candidatos_exatos: list[Any] = []
        candidatos_parciais: list[Any] = []

        for item in elementos:
            if not _visivel_elemento(item):
                continue
            tag = _tag_elemento(item)
            if tag in {"input", "textarea", "canvas"}:
                continue
            rotulo = _rotulo_elemento(item)
            if not rotulo:
                continue
            norm = normalizar_contato(rotulo)
            if not norm:
                continue

            role = _role_elemento(item)
            tipo = _tipo_elemento(item)
            # Evita clicar no próprio campo de busca ou botões de sistema genéricos
            if tipo == "search" or norm in {"pesquisar", "search", "enviar", "send"}:
                continue

            eh_item_lista = role in {"row", "option", "listitem", "link", "button"} or tag in {"a", "div", "span", "li", "button"}
            if not eh_item_lista:
                continue

            if norm == alvo:
                candidatos_exatos.append(item)
            elif alvo in norm or (len(norm) >= 4 and norm in alvo):
                candidatos_parciais.append(item)

        if candidatos_exatos:
            return candidatos_exatos[0]
        if candidatos_parciais:
            return candidatos_parciais[0]
        return None

    @staticmethod
    def encontrar_input_arquivo(elementos: Sequence[Any]) -> Any | None:
        """Localiza ``<input type="file">`` (mesmo oculto) nos elementos observados."""
        for item in elementos:
            eh_file = item.get("eh_file_input") if isinstance(item, Mapping) else getattr(item, "eh_file_input", False)
            if eh_file or _tipo_elemento(item) == "file_input":
                return item
        return None

    @staticmethod
    def encontrar_botao_anexo(elementos: Sequence[Any]) -> Any | None:
        """Localiza botão de clipe/upload de imagem quando não há input file direto."""
        chaves = ("upload", "anex", "attach", "imagem", "image", "foto", "arquivo", "file", "clipe")
        for item in elementos:
            if not _visivel_elemento(item):
                continue
            rot = _rotulo_elemento(item).lower()
            if any(k in rot for k in chaves):
                return item
        return None

    @classmethod
    def _frames_pagina(cls, page) -> list[Any]:
        frames = getattr(page, "frames", None)
        if callable(frames):
            frames = frames()
        if not frames:
            return [page]
        return list(frames)

    @classmethod
    def _primeiro_locator_nos_frames(cls, page, seletores: Sequence[str], *, apenas_visivel: bool = True):
        for frame in cls._frames_pagina(page):
            for sel in seletores:
                try:
                    loc = frame.locator(sel)
                    total = loc.count()
                    if total <= 0:
                        continue
                    for idx in range(min(total, 5)):
                        cand = loc.nth(idx)
                        if not apenas_visivel:
                            return frame, cand
                        try:
                            if cand.is_visible():
                                return frame, cand
                        except Exception:  # noqa: BLE001
                            return frame, cand
                except Exception:  # noqa: BLE001
                    continue
        return None, None

    @classmethod
    def conversa_ativa_corresponde(cls, page, destinatario: str) -> bool:
        """Confirma se o cabeçalho da conversa aberta corresponde ao destinatário."""
        alvo = normalizar_contato(destinatario)
        if not alvo:
            return False
        for frame in cls._frames_pagina(page):
            for sel in cls.SELETORES_CABECALHO:
                try:
                    loc = frame.locator(sel)
                    total = loc.count()
                    for idx in range(min(total, 4)):
                        txt = (loc.nth(idx).inner_text() or "").strip()
                        if txt and alvo in normalizar_contato(txt):
                            return True
                except Exception:  # noqa: BLE001
                    continue
        return False

    @classmethod
    def _item_visivel_nos_frames(cls, page, destinatario: str):
        """Procura item clicável (Recentes ou resultados da busca) nos frames."""
        alvo = normalizar_contato(destinatario)
        if not alvo:
            return None, None
        seletor = '[role="row"],[role="option"],[role="listitem"],a[href],[data-hovercard-id],[tabindex]'
        melhor = None
        for frame in cls._frames_pagina(page):
            try:
                loc = frame.locator(seletor)
                total = loc.count()
                for idx in range(min(total, 80)):
                    cand = loc.nth(idx)
                    try:
                        if hasattr(cand, "is_visible") and not cand.is_visible():
                            continue
                        txt = (cand.inner_text() or "").strip()
                    except Exception:  # noqa: BLE001
                        continue
                    if not txt:
                        continue
                    norm = normalizar_contato(txt)
                    if norm == alvo:
                        return frame, cand
                    if melhor is None and (alvo in norm or (len(norm) >= 4 and norm in alvo)):
                        melhor = (frame, cand)
            except Exception:  # noqa: BLE001
                continue
        return melhor if melhor is not None else (None, None)

    @classmethod
    def _aguardar_preview_anexo(cls, page, timeout_ms: int = 10_000) -> bool:
        """Aguarda miniatura/chip de anexo aparecer após selecionar arquivo."""
        prazo = time.monotonic() + max(0.5, timeout_ms / 1000.0)
        while time.monotonic() < prazo:
            _, loc = cls._primeiro_locator_nos_frames(page, cls.SELETORES_PREVIEW_ANEXO, apenas_visivel=True)
            if loc is not None:
                return True
            if hasattr(page, "wait_for_timeout"):
                page.wait_for_timeout(200)
            else:  # pragma: no cover
                time.sleep(0.2)
        return False

    @classmethod
    def _confirmar_no_thread(cls, page, mensagem: str = "", teve_anexo: bool = False, timeout_ms: int = 6_000) -> bool:
        """Verifica se a mensagem ou anexo apareceu no histórico de mensagens."""
        alvo_msg = normalizar_contato(mensagem)[:40] if mensagem.strip() else ""
        seletor_msgs = '[data-message-id], [role="listitem"], [role="log"] div'
        prazo = time.monotonic() + max(0.5, timeout_ms / 1000.0)

        while time.monotonic() < prazo:
            for frame in cls._frames_pagina(page):
                try:
                    loc = frame.locator(seletor_msgs)
                    total = loc.count()
                    inicio = max(0, total - 10)
                    for idx in range(inicio, total):
                        item = loc.nth(idx)
                        if alvo_msg:
                            txt = normalizar_contato(item.inner_text() or "")
                            if alvo_msg in txt:
                                return True
                        elif teve_anexo:
                            if item.locator("img").count() > 0:
                                return True
                except Exception:  # noqa: BLE001
                    continue
            if hasattr(page, "wait_for_timeout"):
                page.wait_for_timeout(250)
            else:  # pragma: no cover
                time.sleep(0.25)
        return False

    @classmethod
    def buscar_e_abrir_conversa(
        cls,
        page,
        destinatario: str,
        *,
        elementos_observados: Sequence[Any] | None = None,
    ) -> tuple[bool, bool, int]:
        """Abre a conversa priorizando Recentes e evitando buscas duplicadas.

        Retorna ``(aberta, usou_recentes, buscas_realizadas)``.
        """
        if cls.conversa_ativa_corresponde(page, destinatario):
            return True, True, 0

        # 1. Tenta localizar diretamente nos frames/Recentes antes de buscar
        _, item_recente = cls._item_visivel_nos_frames(page, destinatario)
        if item_recente is not None:
            item_recente.click()
            if hasattr(page, "wait_for_timeout"):
                page.wait_for_timeout(400)
            return True, True, 0

        # 2. Um scroll curto caso a lista de recentes esteja rolada
        if hasattr(page, "mouse") and hasattr(page.mouse, "wheel"):
            page.mouse.wheel(0, 320)
            if hasattr(page, "wait_for_timeout"):
                page.wait_for_timeout(300)
            _, item_apos_scroll = cls._item_visivel_nos_frames(page, destinatario)
            if item_apos_scroll is not None:
                item_apos_scroll.click()
                return True, True, 0

        # 3. Se o campo de busca já tem o termo digitado, não redigita (evita busca duplicada)
        _, campo_busca = cls._primeiro_locator_nos_frames(page, cls.SELETORES_BUSCA, apenas_visivel=True)
        if campo_busca is None:
            return False, False, 0

        valor_atual = ""
        try:
            valor_atual = (campo_busca.input_value() or "").strip()
        except Exception:  # noqa: BLE001
            valor_atual = ""

        buscas = 0
        if normalizar_contato(valor_atual) != normalizar_contato(destinatario):
            campo_busca.click()
            campo_busca.fill(destinatario)
            buscas = 1
            if hasattr(page, "wait_for_timeout"):
                page.wait_for_timeout(600)

        _, item_resultado = cls._item_visivel_nos_frames(page, destinatario)
        if item_resultado is None:
            return False, False, buscas

        item_resultado.click()
        if hasattr(page, "wait_for_timeout"):
            page.wait_for_timeout(400)
        return True, False, buscas

    @classmethod
    def enviar_mensagem_e_anexo(
        cls,
        page,
        destinatario: str,
        *,
        mensagem: str = "",
        anexo: str | Path | None = None,
        config: Config | None = None,
    ) -> ResultadoEnvioChat:
        """Fluxo completo no Google Chat: abrir conversa -> anexar -> esperar preview -> enviar -> validar."""
        arquivo_validado: Path | None = None
        if anexo is not None and str(anexo).strip():
            arquivo_validado = assert_within(str(anexo).strip(), _roots_upload(config))
            if not arquivo_validado.exists() or not arquivo_validado.is_file():
                raise FileNotFoundError(f"Arquivo de anexo não encontrado: {arquivo_validado}")

        aberta, usou_recentes, buscas = cls.buscar_e_abrir_conversa(page, destinatario)
        if not aberta:
            return ResultadoEnvioChat(
                destinatario=destinatario,
                conversa_aberta=False,
                mensagem_enviada=False,
                anexo_enviado=False,
                confirmado_no_thread=False,
                usou_recentes=usou_recentes,
                buscas_realizadas=buscas,
                detalhe=f"Conversa '{destinatario}' não encontrada em Recentes nem na busca.",
            )

        anexo_ok = False
        if arquivo_validado is not None:
            # Tenta input[type="file"] direto nos frames primeiro (inclusive oculto)
            _, file_input = cls._primeiro_locator_nos_frames(
                page, ('input[type="file"]',), apenas_visivel=False
            )
            if file_input is not None:
                file_input.set_input_files(str(arquivo_validado))
            else:
                _, btn_anexo = cls._primeiro_locator_nos_frames(
                    page, cls.SELETORES_BOTAO_ANEXO, apenas_visivel=True
                )
                if btn_anexo is None:
                    return ResultadoEnvioChat(
                        destinatario=destinatario,
                        conversa_aberta=True,
                        mensagem_enviada=False,
                        anexo_enviado=False,
                        confirmado_no_thread=False,
                        usou_recentes=usou_recentes,
                        buscas_realizadas=buscas,
                        detalhe="Nenhum input file nem botão de anexo localizado no Google Chat.",
                    )
                with page.expect_file_chooser(timeout=8_000) as fc_info:
                    btn_anexo.click()
                fc_info.value.set_files(str(arquivo_validado))

            preview_ok = cls._aguardar_preview_anexo(page, timeout_ms=10_000)
            if not preview_ok:
                return ResultadoEnvioChat(
                    destinatario=destinatario,
                    conversa_aberta=True,
                    mensagem_enviada=False,
                    anexo_enviado=False,
                    confirmado_no_thread=False,
                    usou_recentes=usou_recentes,
                    buscas_realizadas=buscas,
                    detalhe="Anexo enviado ao input, porém o preview/miniatura não apareceu antes do envio.",
                )
            anexo_ok = True

        msg_ok = False
        if mensagem.strip():
            _, compositor = cls._primeiro_locator_nos_frames(page, cls.SELETORES_COMPOSITOR, apenas_visivel=True)
            if compositor is None:
                return ResultadoEnvioChat(
                    destinatario=destinatario,
                    conversa_aberta=True,
                    mensagem_enviada=False,
                    anexo_enviado=anexo_ok,
                    confirmado_no_thread=False,
                    usou_recentes=usou_recentes,
                    buscas_realizadas=buscas,
                    detalhe="Compositor de mensagem do Google Chat não encontrado.",
                )
            compositor.click()
            try:
                compositor.fill(mensagem)
            except Exception:  # noqa: BLE001
                page.keyboard.type(mensagem, delay=15)
            msg_ok = True

        # Envio via botão dedicado (preferencial quando há anexo) ou Enter
        _, btn_enviar = cls._primeiro_locator_nos_frames(page, cls.SELETORES_BOTAO_ENVIAR, apenas_visivel=True)
        if btn_enviar is not None:
            btn_enviar.click()
        elif mensagem.strip() or anexo_ok:
            page.keyboard.press("Enter")

        confirmado = cls._confirmar_no_thread(
            page,
            mensagem=mensagem,
            teve_anexo=anexo_ok,
            timeout_ms=6_000,
        )
        return ResultadoEnvioChat(
            destinatario=destinatario,
            conversa_aberta=True,
            mensagem_enviada=msg_ok or anexo_ok,
            anexo_enviado=anexo_ok,
            confirmado_no_thread=confirmado,
            usou_recentes=usou_recentes,
            buscas_realizadas=buscas,
            detalhe="ok" if confirmado else "Mensagem enviada, aguardando confirmação no thread.",
        )


# --------------------------------------------------------------------------- #
# Adaptador Canvas / Apps de Desenho
# --------------------------------------------------------------------------- #

class CanvasDrawingAdapter:
    """Helpers para localizar ``<canvas>``, calcular área segura e validar traços."""

    @staticmethod
    def encontrar_canvas_principal(elementos: Sequence[Any]) -> dict[str, Any] | None:
        """Retorna o maior ``<canvas>`` visível e ativo na página."""
        melhor: dict[str, Any] | None = None
        maior_area = 0.0

        for item in elementos:
            if not _visivel_elemento(item):
                continue
            eh_canvas = (
                item.get("eh_canvas") if isinstance(item, Mapping) else getattr(item, "eh_canvas", False)
            ) or _tag_elemento(item) == "canvas"
            if not eh_canvas:
                continue
            bbox = _bbox_elemento(item)
            area = bbox["width"] * bbox["height"]
            if bbox["width"] < 40 or bbox["height"] < 40:
                continue
            if area > maior_area:
                maior_area = area
                indice = item.get("indice") if isinstance(item, Mapping) else getattr(item, "indice", None)
                melhor = {
                    "indice": indice,
                    "x": int(round(bbox["x"])),
                    "y": int(round(bbox["y"])),
                    "width": int(round(bbox["width"])),
                    "height": int(round(bbox["height"])),
                    "area": int(round(area)),
                }
        return melhor

    @staticmethod
    def area_segura_desenho(
        canvas_bbox: Mapping[str, Any],
        margem_pct: float = 0.15,
    ) -> dict[str, int]:
        """Calcula retângulo interno seguro dentro do canvas para evitar bordas/toolbars."""
        x = int(round(float(canvas_bbox["x"])))
        y = int(round(float(canvas_bbox["y"])))
        w = max(20, int(round(float(canvas_bbox["width"]))))
        h = max(20, int(round(float(canvas_bbox["height"]))))

        m_pct = max(0.0, min(0.4, float(margem_pct)))
        mx = int(round(w * m_pct))
        my = int(round(h * m_pct))
        sw = max(10, w - 2 * mx)
        sh = max(10, h - 2 * my)
        sx = x + mx
        sy = y + my
        return {
            "x": sx,
            "y": sy,
            "width": sw,
            "height": sh,
            "cx": sx + sw // 2,
            "cy": sy + sh // 2,
        }

    @staticmethod
    def gerar_traco_forma(
        forma: str,
        area: Mapping[str, Any],
        *,
        passos_circulo: int = 24,
    ) -> list[list[int]]:
        """Gera lista de pontos ``[[x, y], ...]`` para formas comuns dentro de ``area``."""
        x = int(round(float(area["x"])))
        y = int(round(float(area["y"])))
        w = max(10, int(round(float(area["width"]))))
        h = max(10, int(round(float(area["height"]))))
        cx = x + w // 2
        cy = y + h // 2
        nome = (forma or "linha").strip().lower()

        if nome in {"retangulo", "quadrado", "rect"}:
            return [
                [x, y],
                [x + w, y],
                [x + w, y + h],
                [x, y + h],
                [x, y],
            ]

        if nome in {"triangulo", "triangle"}:
            return [
                [cx, y],
                [x + w, y + h],
                [x, y + h],
                [cx, y],
            ]

        if nome in {"casa", "house"}:
            topo_telhado = y
            base_telhado = y + int(h * 0.4)
            base_casa = y + h
            esq = x + int(w * 0.15)
            dir_ = x + int(w * 0.85)
            return [
                [esq, base_telhado],
                [cx, topo_telhado],
                [dir_, base_telhado],
                [esq, base_telhado],
                [esq, base_casa],
                [dir_, base_casa],
                [dir_, base_telhado],
            ]

        if nome in {"circulo", "circle"}:
            raio = max(8, min(w, h) // 2)
            n = max(12, passos_circulo)
            pontos: list[list[int]] = []
            for k in range(n + 1):
                ang = (2.0 * math.pi * k) / n
                px = int(round(cx + raio * math.cos(ang)))
                py = int(round(cy + raio * math.sin(ang)))
                pontos.append([px, py])
            return pontos

        # Padrão: linha diagonal na área segura
        return [[x, cy], [x + w, cy]]

    @staticmethod
    def validar_traco_canvas(
        img_antes: Any,
        img_depois: Any,
        canvas_bbox: Mapping[str, Any] | None = None,
        *,
        limiar: float = 0.0005,
    ) -> tuple[bool, float]:
        """Confirma visualmente se os pixels da região do ``<canvas>`` mudaram."""
        from ..vision_som import diff_perceptual

        delta = diff_perceptual(img_antes, img_depois, regiao=canvas_bbox)
        return delta > limiar, delta
