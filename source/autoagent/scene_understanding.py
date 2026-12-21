"""Compreensão semântica de tela (``ScreenScene``) e grounding de intenção PT-BR.

Evolui ``vision_som.py`` (contornos OpenCV, ``calcular_iou``, ``mesclar_candidatos``
e ``diff_perceptual``) para uma camada semântica que:

1. Funde candidatos UIA/DOM + OCR + OpenCV sem duplicatas em um grafo tipado
   (``button``, ``input``, ``alert``, ``menu``, ``hud_bar``, ``chat_msg``, ...).
2. Classifica ``scene_type`` (``desktop_app``, ``browser``, ``terminal``, ``game``,
   ``modal``, ``paint_canvas``, ``unknown``), extrai ``alerts`` e ``hud_metrics``.
3. Mantém cache instantâneo por ``frame_hash`` / ``diff_perceptual``.
4. Gera ``summary_compact`` (< 250 tokens) com mascaramento automático de segredos
   via ``security.redact_sensitive`` + redação textual de tokens/senhas/chaves.
5. Resolve intenções naturais PT-BR via ``IntentVisualGrounder`` (sinônimos,
   posição relativa, cor e detecção de ambiguidade), evitando chamadas VLM quando
   confiança >= 0.72 e devolvendo ROI focado (``crop_roi``) caso contrário.
"""

from __future__ import annotations

import hashlib
import io
import math
import re
import time
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .logging_setup import get_logger
from .security import redact_sensitive
from .vision_som import (
    calcular_iou,
    detectar_regioes_visuais_opencv,
    diff_perceptual,
    extrair_bbox,
    mesclar_candidatos,
)

log = get_logger("scene_understanding")

SCENE_TYPES = (
    "desktop_app",
    "browser",
    "terminal",
    "game",
    "modal",
    "paint_canvas",
    "unknown",
)

AUTO_EXECUTE_THRESHOLD = 0.72
AMBIGUITY_MARGIN = 0.08
SUMMARY_CHAR_BUDGET = 920  # ~230 tokens (seguro abaixo de 250 tokens)


# --------------------------------------------------------------------------- #
# Mascaramento de segredos em texto livre + dicts
# --------------------------------------------------------------------------- #

_SECRET_TEXT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_\-]{12,}\b"), "[REDACTED_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b"), "[REDACTED_KEY]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b"), "[REDACTED_TOKEN]"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9\-_\.=]{12,}\b", re.IGNORECASE), "Bearer [REDACTED]"),
    (re.compile(r"\beyJ[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\b"), "[REDACTED_JWT]"),
    (
        re.compile(
            r"(?i)\b(senha|password|passwd|secret|segredo|api[_-]?key|token|chave|authorization|cookie)"
            r"(\s*[:=]\s*)([^\s,;|\"']{4,})"
        ),
        r"\1\2[REDACTED]",
    ),
)


def redact_text_secrets(text: str) -> str:
    """Mascara chaves de API, tokens JWT/Bearer e pares ``senha=...`` em texto livre."""
    if not text:
        return ""
    out = str(text)
    for pattern, repl in _SECRET_TEXT_PATTERNS:
        out = pattern.sub(repl, out)
    return out


def estimate_tokens(text: str) -> int:
    """Estimativa conservadora de tokens (~4 caracteres por token)."""
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 4))


def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", (text or "").strip().lower())
    clean = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", clean)


def _tokenize(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", _norm(text)) if len(t) >= 2}


# --------------------------------------------------------------------------- #
# Dataclasses públicas
# --------------------------------------------------------------------------- #

@dataclass
class SceneElement:
    id: str
    role: str
    label: str
    text: str
    bbox: dict[str, int]  # {x, y, width, height}
    center: tuple[int, int]
    source: str  # "uia" | "ocr" | "cv" | "vlm"
    confidence: float
    interactive: bool
    color_hint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "role": self.role,
            "label": self.label,
            "text": self.text,
            "bbox": dict(self.bbox),
            "center": [int(self.center[0]), int(self.center[1])],
            "source": self.source,
            "confidence": round(float(self.confidence), 3),
            "interactive": bool(self.interactive),
            "color_hint": self.color_hint,
        }


@dataclass
class ScreenScene:
    frame_hash: str
    width: int
    height: int
    scene_type: str
    elements: list[SceneElement] = field(default_factory=list)
    alerts: list[dict[str, Any]] = field(default_factory=list)
    hud_metrics: dict[str, str] = field(default_factory=dict)
    summary_compact: str = ""
    cached: bool = False
    raw_count: int = 0
    dedup_count: int = 0
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return redact_sensitive(
            {
                "frame_hash": self.frame_hash,
                "width": self.width,
                "height": self.height,
                "scene_type": self.scene_type,
                "elements": [el.to_dict() for el in self.elements],
                "alerts": list(self.alerts),
                "hud_metrics": dict(self.hud_metrics),
                "summary_compact": self.summary_compact,
                "cached": self.cached,
                "raw_count": self.raw_count,
                "dedup_count": self.dedup_count,
                "created_at": self.created_at,
            }
        )


@dataclass
class GroundingResult:
    resolved: bool
    element: SceneElement | None
    confidence: float
    ambiguous: bool = False
    candidates: list[dict[str, Any]] = field(default_factory=list)
    action_hint: str = "click"
    crop_roi: dict[str, int] | None = None
    used_vlm_fallback: bool = False
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "resolved": self.resolved,
            "element": self.element.to_dict() if self.element else None,
            "confidence": round(float(self.confidence), 3),
            "ambiguous": self.ambiguous,
            "candidates": list(self.candidates),
            "action_hint": self.action_hint,
            "crop_roi": dict(self.crop_roi) if self.crop_roi else None,
            "used_vlm_fallback": self.used_vlm_fallback,
            "reason": self.reason,
        }


# --------------------------------------------------------------------------- #
# Classificação de cores, papéis, cena e HUD
# --------------------------------------------------------------------------- #

_COLOR_KEYWORDS: dict[str, tuple[str, ...]] = {
    "vermelho": ("vermelho", "vermelha", "red", "danger", "erro", "alerta", "critico", "fechar", "perigo"),
    "azul": ("azul", "blue", "primary", "info"),
    "verde": ("verde", "green", "success", "sucesso", "confirmar", "ok", "salvar", "online"),
    "amarelo": ("amarelo", "amarela", "yellow", "amber", "ambar", "aviso", "warning", "atencao"),
    "laranja": ("laranja", "orange"),
    "roxo": ("roxo", "roxa", "violeta", "purple"),
    "cinza": ("cinza", "gray", "grey", "desabilitado"),
    "preto": ("preto", "preta", "dark", "black"),
    "branco": ("branco", "branca", "light", "white"),
}

_ROLE_UI_MAP: dict[str, str] = {
    "button": "button",
    "splitbutton": "button",
    "botao": "button",
    "edit": "input",
    "document": "input",
    "combobox": "input",
    "input": "input",
    "textbox": "input",
    "campo": "input",
    "menuitem": "menu",
    "menu": "menu",
    "tabitem": "tab",
    "tab": "tab",
    "hyperlink": "link",
    "link": "link",
    "checkbox": "checkbox",
    "radiobutton": "checkbox",
    "slider": "slider",
    "progressbar": "hud_bar",
    "statusbar": "hud_bar",
    "hud_bar": "hud_bar",
    "alert": "alert",
    "dialog": "alert",
    "canvas": "canvas",
    "chat_msg": "chat_msg",
    "icone": "icon",
    "icon": "icon",
}

_INTERACTIVE_ROLES = frozenset({"button", "input", "menu", "tab", "link", "checkbox", "slider", "icon", "alert"})


def _classify_rgb_color(rgb: tuple[int, int, int]) -> str:
    r, g, b = rgb
    mx = max(r, g, b)
    mn = min(r, g, b)
    diff = mx - mn
    if mx < 45:
        return "preto"
    if mn > 215 and diff < 25:
        return "branco"
    if diff < 28:
        return "cinza"
    if r >= g and r >= b:
        if g > 140 and b < 90:
            return "laranja" if g < 200 else "amarelo"
        if b > 140 and g < 110:
            return "roxo"
        return "vermelho"
    if g >= r and g >= b:
        if r > 170 and b < 100:
            return "amarelo"
        return "verde"
    if r > 120 and g < 110:
        return "roxo"
    return "azul"


def _sample_dom_color(image: Any, bbox: Mapping[str, int]) -> str:
    """Amostra cor dominante no ROI quando Pillow está disponível; vazio se não."""
    if image is None:
        return ""
    try:
        from PIL import Image

        if isinstance(image, (bytes, bytearray)):
            with Image.open(io.BytesIO(bytes(image))) as im:
                rgb_im = im.convert("RGB")
        elif hasattr(image, "convert") and hasattr(image, "crop"):
            rgb_im = image.convert("RGB")
        else:
            return ""
        w, h = rgb_im.size
        x0 = max(0, min(w - 1, int(bbox["x"])))
        y0 = max(0, min(h - 1, int(bbox["y"])))
        x1 = max(x0 + 1, min(w, int(bbox["x"] + bbox["width"])))
        y1 = max(y0 + 1, min(h, int(bbox["y"] + bbox["height"])))
        crop = rgb_im.crop((x0, y0, x1, y1)).resize((8, 8))
        pixels = list(crop.getdata())
        if not pixels:
            return ""
        # Média simples ponderando pixels mais saturados (evita só o fundo branco/cinza)
        sat_pixels = [p for p in pixels if (max(p) - min(p)) >= 35] or pixels
        mr = int(sum(p[0] for p in sat_pixels) / len(sat_pixels))
        mg = int(sum(p[1] for p in sat_pixels) / len(sat_pixels))
        mb = int(sum(p[2] for p in sat_pixels) / len(sat_pixels))
        return _classify_rgb_color((mr, mg, mb))
    except Exception:  # noqa: BLE001
        return ""


def _infer_color_hint(item: Mapping[str, Any], label: str, image: Any, bbox: Mapping[str, int]) -> str:
    explicit = _norm(str(item.get("color") or item.get("cor") or item.get("color_hint") or ""))
    if explicit:
        for canonical, words in _COLOR_KEYWORDS.items():
            if explicit == canonical or explicit in words:
                return canonical
        return explicit
    sampled = _sample_dom_color(image, bbox)
    if sampled:
        return sampled
    low = _norm(label)
    for canonical, words in _COLOR_KEYWORDS.items():
        if any(re.search(rf"\b{re.escape(w)}\b", low) for w in words):
            return canonical
    return ""


def infer_element_role(
    raw_role: str,
    label: str,
    source: str,
    bbox: Mapping[str, int],
    scene_w: int,
    scene_h: int,
) -> str:
    role_norm = _norm(raw_role)
    if role_norm in _ROLE_UI_MAP:
        mapped = _ROLE_UI_MAP[role_norm]
        if mapped != "text":
            return mapped

    low = _norm(label)
    bw = max(1, int(bbox["width"]))
    bh = max(1, int(bbox["height"]))

    # Detecção de alerta / modal inline
    if any(k in low for k in ("aviso", "alerta", "warning", "erro", "error", "atencao", "falha critica", "session expired")):
        return "alert"

    # Detecção de barra de HUD (vida/HP/mana/XP/energia/progresso)
    if any(k in low for k in ("hp", "vida", "health", "mana", "energia", "stamina", "escudo", "xp", "progresso", "barra de")):
        return "hud_bar"
    if bw >= max(80, int(scene_w * 0.08)) and 4 <= bh <= 30 and (bbox["y"] < scene_h * 0.16 or bbox["y"] > scene_h * 0.82):
        if "%" in low or re.search(r"\d+\s*/\s*\d+", low):
            return "hud_bar"

    # Chat message
    if any(k in low for k in ("disse:", "enviou", "mensagem", "digitando", "online ha")) or re.search(r"\b\d{1,2}:\d{2}\b", low) and bw > 140:
        return "chat_msg"

    # Campo de busca/entrada
    if any(k in low for k in ("pesquisar", "buscar", "search", "digite", "senha", "email", "usuario", "url")):
        return "input"

    # Botões comuns
    if any(
        k in low
        for k in ("salvar", "fechar", "cancelar", "confirmar", "ok", "enviar", "entrar", "abrir", "aplicar", "aceitar", "excluir", "deletar", "continuar")
    ) or low in {"x", "×", "+"}:
        return "button"

    if source == "cv":
        return "icon"
    return "text"


def classify_scene_type(
    *,
    window_title: str = "",
    active_app: str = "",
    elements: Sequence[SceneElement] = (),
) -> str:
    header = _norm(f"{window_title} {active_app}")
    joined_text = _norm(" ".join(f"{e.label} {e.text}" for e in elements[:40]))
    combined = f"{header} {joined_text}"

    # Modal sobreposto tem prioridade visual se houver alerta + confirmar/cancelar
    has_alert = any(e.role == "alert" for e in elements)
    has_modal_btns = any(w in joined_text for w in ("confirmar", "cancelar", "ok", "deseja realmente", "tem certeza"))
    if ("modal" in header or "dialog" in header or "caixa de dialogo" in header) or (has_alert and has_modal_btns):
        return "modal"

    if any(k in header for k in ("paint", "canvas", "photoshop", "gimp", "krita", "excalidraw", "figma")) or (
        any(e.role == "canvas" for e in elements) or all(w in combined for w in ("pincel", "borracha"))
    ):
        return "paint_canvas"

    if any(k in header for k in ("powershell", "cmd.exe", "terminal", "bash", "wsl", "konsole", "prompt de comando")) or any(
        tok in joined_text for tok in ("ps c:\\", "c:\\users\\", "root@", "ubuntu@")
    ):
        return "terminal"

    if any(k in header for k in ("chrome", "edge", "firefox", "brave", "opera", "safari", "navegador")) or (
        "https://" in joined_text or "http://" in joined_text or "nova guia" in joined_text
    ):
        return "browser"

    hud_count = sum(1 for e in elements if e.role == "hud_bar")
    if hud_count >= 1 or any(
        k in combined for k in ("fps", "hp ", "vida ", "municao", "ammo", "score", "pontuacao", "respawn", "inventory", "inventario")
    ):
        return "game"

    if elements or header.strip():
        return "desktop_app"
    return "unknown"


_HUD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("hp", re.compile(r"(?i)\b(?:hp|vida|health)\s*[:=]?\s*(\d{1,4}\s*/\s*\d{1,4}|\d{1,3}%)")),
    ("mana", re.compile(r"(?i)\b(?:mana|mp|energia|stamina)\s*[:=]?\s*(\d{1,4}\s*/\s*\d{1,4}|\d{1,3}%)")),
    ("xp", re.compile(r"(?i)\bxp\s*[:=]?\s*(\d{1,6}\s*/\s*\d{1,6}|\d{1,3}%)")),
    ("ammo", re.compile(r"(?i)\b(?:ammo|municao)\s*[:=]?\s*(\d{1,4}\s*/\s*\d{1,4}|\d{1,4})")),
    ("score", re.compile(r"(?i)\b(?:score|pontos|pontuacao)\s*[:=]?\s*(\d{1,9})")),
    ("fps", re.compile(r"(?i)\b(\d{2,3})\s*fps\b")),
    ("timer", re.compile(r"\b(\d{1,2}:\d{2}(?::\d{2})?)\b")),
)


def extract_hud_metrics(elements: Sequence[SceneElement]) -> dict[str, str]:
    metrics: dict[str, str] = {}
    for el in elements:
        sample = _norm(f"{el.label} {el.text}")
        if not sample:
            continue
        for key, pattern in _HUD_PATTERNS:
            if key in metrics:
                continue
            m = pattern.search(sample)
            if m:
                metrics[key] = m.group(1).replace(" ", "")
    return metrics


def compute_frame_hash(image: Any) -> str:
    """Hash rápido do quadro para cache instantâneo em tela parada."""
    if image is None:
        return "no_image"
    h = hashlib.sha256()
    if isinstance(image, (bytes, bytearray, memoryview)):
        raw = memoryview(image)
        if len(raw) <= 65536:
            h.update(raw)
        else:
            step = max(1, len(raw) // 8192)
            h.update(bytes(raw[::step]))
            h.update(str(len(raw)).encode("ascii"))
        return h.hexdigest()[:16]
    if hasattr(image, "tobytes") and hasattr(image, "size"):
        try:
            small = image.convert("L").resize((16, 16))
            h.update(small.tobytes())
            return h.hexdigest()[:16]
        except Exception:  # noqa: BLE001
            pass
    h.update(repr(image)[:1024].encode("utf-8", errors="ignore"))
    return h.hexdigest()[:16]


# --------------------------------------------------------------------------- #
# Construtor do grafo semântico de cena (SceneGraphBuilder)
# --------------------------------------------------------------------------- #

class SceneGraphBuilder:
    """Constrói e faz cache de ``ScreenScene`` fundindo UIA/DOM + OCR + OpenCV."""

    def __init__(
        self,
        *,
        iou_threshold: float = 0.55,
        diff_threshold: float = 0.015,
        summary_char_budget: int = SUMMARY_CHAR_BUDGET,
        cv_detector: Callable[[Any], list[dict[str, Any]]] | None = None,
        diff_fn: Callable[[Any, Any], float] | None = None,
    ) -> None:
        self.iou_threshold = float(iou_threshold)
        self.diff_threshold = float(diff_threshold)
        self.summary_char_budget = max(120, int(summary_char_budget))
        self._cv_detector = cv_detector or detectar_regioes_visuais_opencv
        self._diff_fn = diff_fn or diff_perceptual

        self._last_hash: str | None = None
        self._last_image: Any | None = None
        self._last_scene: ScreenScene | None = None
        self._last_inputs_sig: str | None = None
        self.cache_hits: int = 0
        self.cv_runs: int = 0

    def reset_cache(self) -> None:
        self._last_hash = None
        self._last_image = None
        self._last_scene = None
        self._last_inputs_sig = None

    def _normalize_source_items(
        self,
        items: Sequence[Mapping[str, Any]] | None,
        default_source: str,
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if not items:
            return out
        for idx, item in enumerate(items):
            parsed = extrair_bbox(item)
            if parsed is None:
                continue
            x, y, w, h, _orig, rotulo = parsed
            text_val = str(item.get("text") or item.get("texto") or item.get("value") or rotulo or "").strip()
            raw_role = str(item.get("role") or item.get("tipo") or item.get("control_type") or "")
            raw_conf = item.get("confidence", item.get("confianca", 0.9 if default_source == "uia" else 0.78 if default_source == "ocr" else 0.52))
            color = str(item.get("color_hint") or item.get("cor") or item.get("color") or "").strip()
            out.append(
                {
                    "x": x,
                    "y": y,
                    "width": w,
                    "height": h,
                    "origem": f"{default_source}:{idx}",
                    "source": default_source,
                    "rotulo": rotulo or text_val,
                    "text": text_val,
                    "role": raw_role,
                    "confidence": float(raw_conf),
                    "color_hint": color,
                }
            )
        return out

    def _inputs_signature(
        self,
        window_title: str,
        active_app: str,
        uia_norm: Sequence[Mapping[str, Any]],
        ocr_norm: Sequence[Mapping[str, Any]],
    ) -> str:
        parts = [window_title, active_app, str(len(uia_norm)), str(len(ocr_norm))]
        for item in list(uia_norm[:20]) + list(ocr_norm[:20]):
            parts.append(f"{item['x']},{item['y']},{item['rotulo'][:24]}")
        return hashlib.sha1("|".join(parts).encode("utf-8", errors="ignore")).hexdigest()[:12]

    def build(
        self,
        *,
        image: Any = None,
        width: int = 1920,
        height: int = 1080,
        uia_elements: Sequence[Mapping[str, Any]] | None = None,
        ocr_items: Sequence[Mapping[str, Any]] | None = None,
        cv_regions: Sequence[Mapping[str, Any]] | None = None,
        window_title: str = "",
        active_app: str = "",
        enable_cv: bool = True,
        force_refresh: bool = False,
    ) -> ScreenScene:
        uia_norm = self._normalize_source_items(uia_elements, "uia")
        ocr_norm = self._normalize_source_items(ocr_items, "ocr")
        inputs_sig = self._inputs_signature(window_title, active_app, uia_norm, ocr_norm)
        frame_hash = compute_frame_hash(image) if image is not None else f"txt-{inputs_sig}"

        # Cache instantâneo por frame_hash ou diff_perceptual baixo
        if not force_refresh and self._last_scene is not None and inputs_sig == self._last_inputs_sig:
            same_frame = image is not None and frame_hash == self._last_hash
            if not same_frame and image is not None and self._last_image is not None:
                try:
                    delta = self._diff_fn(self._last_image, image)
                    same_frame = delta <= self.diff_threshold
                except Exception:  # noqa: BLE001
                    same_frame = False
            if same_frame or (image is None and frame_hash == self._last_hash):
                self.cache_hits += 1
                cached_scene = ScreenScene(
                    frame_hash=self._last_scene.frame_hash,
                    width=self._last_scene.width,
                    height=self._last_scene.height,
                    scene_type=self._last_scene.scene_type,
                    elements=list(self._last_scene.elements),
                    alerts=list(self._last_scene.alerts),
                    hud_metrics=dict(self._last_scene.hud_metrics),
                    summary_compact=self._last_scene.summary_compact,
                    cached=True,
                    raw_count=self._last_scene.raw_count,
                    dedup_count=self._last_scene.dedup_count,
                    created_at=self._last_scene.created_at,
                )
                return cached_scene

        # Detecção OpenCV apenas quando não houver cache válido
        if cv_regions is not None:
            cv_raw = list(cv_regions)
        elif enable_cv and image is not None:
            self.cv_runs += 1
            try:
                cv_raw = self._cv_detector(image)
            except Exception as exc:  # noqa: BLE001
                log.debug("OpenCV indisponível em SceneGraphBuilder: %s", exc)
                cv_raw = []
        else:
            cv_raw = []
        cv_norm = self._normalize_source_items(cv_raw, "cv")

        raw_count = len(uia_norm) + len(ocr_norm) + len(cv_norm)

        # Fusão reutilizando mesclar_candidatos + calcular_iou de vision_som.py
        base_uia_ocr = mesclar_candidatos(uia_norm, ocr_norm, iou_limiar=self.iou_threshold)
        merged_all = mesclar_candidatos(base_uia_ocr, cv_norm, iou_limiar=self.iou_threshold)

        # Índice de metadados ricos para re-associar source/role/confiança/cor após dedup
        all_candidates = uia_norm + ocr_norm + cv_norm
        elements: list[SceneElement] = []
        for idx, m in enumerate(merged_all, start=1):
            bbox = {
                "x": int(m["x"]),
                "y": int(m["y"]),
                "width": int(m["width"]),
                "height": int(m["height"]),
            }
            best_meta: Mapping[str, Any] = m
            best_iou = -1.0
            for cand in all_candidates:
                iou = calcular_iou(bbox, cand)
                if iou > best_iou:
                    best_iou = iou
                    best_meta = cand
                elif iou == best_iou and iou > 0.0:
                    # Prefere fonte mais estruturada (uia > ocr > cv)
                    prio = {"uia": 3, "ocr": 2, "cv": 1}
                    if prio.get(str(cand.get("source")), 0) > prio.get(str(best_meta.get("source")), 0):
                        best_meta = cand

            source = str(best_meta.get("source") or "cv")
            if source not in {"uia", "ocr", "cv", "vlm"}:
                source = "uia" if source.startswith("uia") else "ocr" if source.startswith("ocr") else "cv"
            raw_label = str(best_meta.get("rotulo") or m.get("rotulo") or "").strip()
            raw_text = str(best_meta.get("text") or raw_label).strip()
            role = infer_element_role(
                str(best_meta.get("role") or ""),
                raw_label or raw_text,
                source,
                bbox,
                width,
                height,
            )
            conf = float(best_meta.get("confidence", 0.9 if source == "uia" else 0.78 if source == "ocr" else 0.52))
            color_hint = _infer_color_hint(best_meta, f"{raw_label} {raw_text}", image, bbox)
            cx = int(bbox["x"] + bbox["width"] // 2)
            cy = int(bbox["y"] + bbox["height"] // 2)
            elements.append(
                SceneElement(
                    id=f"el_{idx}",
                    role=role,
                    label=redact_text_secrets(raw_label),
                    text=redact_text_secrets(raw_text),
                    bbox=bbox,
                    center=(cx, cy),
                    source=source,
                    confidence=max(0.0, min(1.0, conf)),
                    interactive=role in _INTERACTIVE_ROLES,
                    color_hint=color_hint,
                )
            )

        scene_type = classify_scene_type(
            window_title=window_title,
            active_app=active_app,
            elements=elements,
        )
        alerts = [
            {
                "id": el.id,
                "label": el.label[:100],
                "color_hint": el.color_hint,
                "center": list(el.center),
            }
            for el in elements
            if el.role == "alert"
        ]
        hud_metrics = extract_hud_metrics(elements)
        summary_compact = self._build_summary(
            scene_type=scene_type,
            window_title=window_title,
            elements=elements,
            alerts=alerts,
            hud_metrics=hud_metrics,
        )

        scene = ScreenScene(
            frame_hash=frame_hash,
            width=int(width),
            height=int(height),
            scene_type=scene_type,
            elements=elements,
            alerts=alerts,
            hud_metrics=hud_metrics,
            summary_compact=summary_compact,
            cached=False,
            raw_count=raw_count,
            dedup_count=len(elements),
        )
        self._last_hash = frame_hash
        self._last_image = image
        self._last_scene = scene
        self._last_inputs_sig = inputs_sig
        return scene

    def _build_summary(
        self,
        *,
        scene_type: str,
        window_title: str,
        elements: Sequence[SceneElement],
        alerts: Sequence[Mapping[str, Any]],
        hud_metrics: Mapping[str, str],
    ) -> str:
        safe_title = redact_text_secrets(window_title).strip()[:80]
        parts = [f"cena={scene_type}"]
        if safe_title:
            parts.append(f"janela={safe_title}")
        if hud_metrics:
            hud_txt = ", ".join(f"{k}={v}" for k, v in list(hud_metrics.items())[:6])
            parts.append(f"hud=[{hud_txt}]")
        if alerts:
            al_txt = "; ".join(redact_text_secrets(str(a["label"]))[:40] for a in alerts[:3])
            parts.append(f"alertas=[{al_txt}]")

        linhas = [" | ".join(parts)]
        # Prioriza interativos e com rótulo legível
        ordenados = sorted(
            elements,
            key=lambda e: (not e.interactive, not bool(e.label), -e.confidence),
        )
        budget = self.summary_char_budget
        cur_len = len(linhas[0])
        for el in ordenados[:28]:
            lbl = redact_text_secrets(el.label or el.text or "sem_rotulo")[:36]
            cor = f",{el.color_hint}" if el.color_hint else ""
            linha = f"- {el.id}[{el.role}{cor}] '{lbl}' @({el.center[0]},{el.center[1]})"
            if cur_len + len(linha) + 1 > budget:
                break
            linhas.append(linha)
            cur_len += len(linha) + 1

        resumo = redact_text_secrets("\n".join(linhas))
        if len(resumo) > budget:
            resumo = resumo[: budget - 3] + "..."
        return resumo


# --------------------------------------------------------------------------- #
# Grounding de intenção em linguagem natural PT-BR
# --------------------------------------------------------------------------- #

_SYNONYM_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"fechar", "fecha", "feche", "close", "sair", "dispensar", "dismiss", "x"}),
    frozenset({"confirmar", "confirma", "confirme", "ok", "aceitar", "sim", "concordo", "confirm", "aplicar", "apply"}),
    frozenset({"cancelar", "cancela", "cancele", "cancel", "nao", "voltar", "recusar"}),
    frozenset({"salvar", "salva", "salve", "save", "gravar", "guardar"}),
    frozenset({"buscar", "busca", "busque", "pesquisar", "pesquisa", "pesquise", "procurar", "procura", "search", "find", "lupa"}),
    frozenset({"enviar", "envia", "envie", "mandar", "manda", "submit", "send", "publicar"}),
    frozenset({"abrir", "abra", "abre", "open", "entrar", "iniciar", "launch"}),
    frozenset({"apagar", "apaga", "excluir", "exclui", "deletar", "deleta", "remover", "remove", "delete", "lixeira"}),
    frozenset({"configuracoes", "configuracao", "configurar", "ajustes", "settings", "opcoes", "engrenagem"}),
    frozenset({"vida", "hp", "health", "saude"}),
    frozenset({"aviso", "alerta", "erro", "warning", "alert", "error", "notificacao"}),
    frozenset({"campo", "input", "caixa", "barra", "textbox", "edit"}),
    frozenset({"botao", "button", "btn"}),
    frozenset({"pincel", "brush", "lapis", "pen", "caneta"}),
    frozenset({"borracha", "eraser", "limpar"}),
    frozenset({"menu", "opcoes", "lista"}),
    frozenset({"aba", "tab", "guia"}),
)

_STOPWORDS_PT = frozenset(
    {
        "de", "do", "da", "dos", "das", "no", "na", "nos", "nas", "em", "um", "uma",
        "o", "a", "os", "as", "e", "ou", "por", "para", "com", "esse", "essa", "este",
        "esta", "aquele", "aquela", "que", "clica", "clicar", "clique", "aperta", "apertar",
        "pressiona", "le", "ler", "ve", "ver", "olha", "olhar", "mostra", "meu", "minha",
        "canto", "superior", "inferior", "esquerda", "direita", "topo", "cima", "baixo",
        "embaixo", "acima", "abaixo", "rodape", "centro", "meio", "lado", "tela",
    }
)

_POS_HINTS: tuple[tuple[str, str], ...] = (
    ("canto superior direito", "top_right"),
    ("canto superior esquerdo", "top_left"),
    ("canto inferior direito", "bottom_right"),
    ("canto inferior esquerdo", "bottom_left"),
    ("no topo", "top"),
    ("em cima", "top"),
    ("acima", "top"),
    ("parte superior", "top"),
    ("embaixo", "bottom"),
    ("abaixo", "bottom"),
    ("rodape", "bottom"),
    ("parte inferior", "bottom"),
    ("a esquerda", "left"),
    ("lado esquerdo", "left"),
    ("esquerda", "left"),
    ("a direita", "right"),
    ("lado direito", "right"),
    ("direita", "right"),
    ("no centro", "center"),
    ("no meio", "center"),
    ("centro", "center"),
)

_ROLE_INTENT_HINTS: tuple[tuple[str, str], ...] = (
    ("barra de vida", "hud_bar"),
    ("barra de", "hud_bar"),
    ("hud", "hud_bar"),
    ("campo de", "input"),
    ("caixa de texto", "input"),
    ("input", "input"),
    ("botao", "button"),
    ("aviso", "alert"),
    ("alerta", "alert"),
    ("erro", "alert"),
    ("mensagem", "chat_msg"),
    ("aba", "tab"),
    ("menu", "menu"),
    ("link", "link"),
    ("icone", "icon"),
)


def _expand_synonyms(tokens: set[str]) -> set[str]:
    expanded = set(tokens)
    for group in _SYNONYM_GROUPS:
        if expanded & group:
            expanded |= group
    return expanded


def _parse_intent_hints(instruction: str) -> dict[str, Any]:
    norm_q = _norm(instruction)
    tokens = _tokenize(instruction) - _STOPWORDS_PT

    # Captura também o alvo de 1 letra "x" quando usado como fechar ("clica no X")
    if re.search(r"\b(x|×)\b", norm_q):
        tokens.add("x")

    position = ""
    for phrase, code in _POS_HINTS:
        if phrase in norm_q:
            position = code
            break

    color = ""
    for canonical, words in _COLOR_KEYWORDS.items():
        if canonical in norm_q or any(re.search(rf"\b{re.escape(w)}\b", norm_q) for w in words[:3]):
            color = canonical
            break

    role = ""
    for phrase, rcode in _ROLE_INTENT_HINTS:
        if phrase in norm_q:
            role = rcode
            break

    action = "read" if re.search(r"\b(le|ler|quanto|qual|mostra|verifique|status)\b", norm_q) else "click"
    if re.search(r"\b(fecha|fechar|feche|close|dispensa|dispensar)\b", norm_q):
        action = "close"
        # Quando o usuário diz "fecha esse aviso", o alvo clicável é o botão Fechar/X, não o banner.
        if role == "alert":
            role = "button"
        tokens.add("fechar")

    return {
        "norm": norm_q,
        "tokens": tokens,
        "expanded": _expand_synonyms(tokens),
        "position": position,
        "color": color,
        "role": role,
        "action": action,
    }


def _position_match_score(el: SceneElement, position: str, width: int, height: int) -> float:
    if not position:
        return 0.0
    nx = el.center[0] / max(1.0, float(width))
    ny = el.center[1] / max(1.0, float(height))
    checks = {
        "top_right": nx >= 0.60 and ny <= 0.35,
        "top_left": nx <= 0.40 and ny <= 0.35,
        "bottom_right": nx >= 0.60 and ny >= 0.65,
        "bottom_left": nx <= 0.40 and ny >= 0.65,
        "top": ny <= 0.35,
        "bottom": ny >= 0.65,
        "left": nx <= 0.40,
        "right": nx >= 0.60,
        "center": 0.25 <= nx <= 0.75 and 0.25 <= ny <= 0.75,
    }
    return 1.0 if checks.get(position, False) else -0.25


def _roi_from_position(position: str, width: int, height: int) -> dict[str, int]:
    w, h = max(1, int(width)), max(1, int(height))
    rois = {
        "top_right": (w // 2, 0, w - w // 2, h // 2),
        "top_left": (0, 0, w // 2, h // 2),
        "bottom_right": (w // 2, h // 2, w - w // 2, h - h // 2),
        "bottom_left": (0, h // 2, w // 2, h - h // 2),
        "top": (0, 0, w, h // 2),
        "bottom": (0, h // 2, w, h - h // 2),
        "left": (0, 0, w // 2, h),
        "right": (w // 2, 0, w - w // 2, h),
        "center": (w // 4, h // 4, w // 2, h // 2),
    }
    x, y, rw, rh = rois.get(position, (0, 0, w, h))
    return {"left": x, "top": y, "width": max(1, rw), "height": max(1, rh)}


def _expand_crop_roi(bbox: Mapping[str, int], width: int, height: int, margin: int = 80) -> dict[str, int]:
    x0 = max(0, int(bbox["x"]) - margin)
    y0 = max(0, int(bbox["y"]) - margin)
    x1 = min(int(width), int(bbox["x"] + bbox["width"]) + margin)
    y1 = min(int(height), int(bbox["y"] + bbox["height"]) + margin)
    return {"left": x0, "top": y0, "width": max(1, x1 - x0), "height": max(1, y1 - y0)}


class IntentVisualGrounder:
    """Resolve intenções naturais PT-BR sobre ``ScreenScene`` antes de acionar VLM."""

    def __init__(
        self,
        *,
        auto_execute_threshold: float = AUTO_EXECUTE_THRESHOLD,
        ambiguity_margin: float = AMBIGUITY_MARGIN,
        vlm_fallback_fn: Callable[[str, dict[str, int], ScreenScene], Mapping[str, Any] | None] | None = None,
    ) -> None:
        self.auto_execute_threshold = float(auto_execute_threshold)
        self.ambiguity_margin = float(ambiguity_margin)
        self.vlm_fallback_fn = vlm_fallback_fn

    def _score_element(self, el: SceneElement, hints: Mapping[str, Any], scene: ScreenScene) -> float:
        label_norm = _norm(f"{el.label} {el.text}")
        el_tokens = _tokenize(f"{el.label} {el.text}")
        if re.fullmatch(r"\s*(x|×)\s*", _norm(el.label)):
            el_tokens.add("x")
        el_expanded = _expand_synonyms(el_tokens)

        score = 0.0
        has_semantic_hit = False

        # 1) Correspondência lexical / sinônimos
        q_tokens: set[str] = hints["tokens"]
        q_expanded: set[str] = hints["expanded"]
        if q_tokens:
            direct_overlap = len(q_tokens & el_tokens)
            syn_overlap = len(q_expanded & el_expanded)
            if direct_overlap > 0:
                score += min(0.62, 0.36 + 0.14 * direct_overlap)
                has_semantic_hit = True
                # Bônus de cobertura exata do rótulo do elemento (ex.: "clica em salvar" -> botão "Salvar")
                if el_tokens and el_tokens <= q_tokens:
                    score += 0.22
                elif label_norm and label_norm in hints["norm"]:
                    score += 0.18
            elif syn_overlap > 0:
                score += min(0.56, 0.36 + 0.10 * syn_overlap)
                has_semantic_hit = True
                if el_tokens and (el_tokens <= q_expanded):
                    score += 0.16

        # Caso especial: "fecha esse aviso vermelho" → botão X/Fechar, não o corpo do alerta
        if hints["action"] == "close":
            if el.role == "button" and ("x" in el_tokens or "fechar" in el_expanded):
                score += 0.35 if scene.alerts else 0.20
                has_semantic_hit = True
            elif el.role == "alert":
                score -= 0.35

        # 2) Papel / tipo de elemento
        desired_role = hints["role"]
        if desired_role:
            if el.role == desired_role:
                score += 0.24
                has_semantic_hit = True
            elif desired_role == "button" and el.role in {"icon", "alert"}:
                score += 0.05

        # 3) Cor
        desired_color = hints["color"]
        if desired_color:
            if el.color_hint == desired_color:
                score += 0.22
                has_semantic_hit = True
            elif el.color_hint and el.color_hint != desired_color:
                score -= 0.15

        # 4) Posição relativa
        pos_score = _position_match_score(el, hints["position"], scene.width, scene.height)
        if hints["position"]:
            score += 0.22 * pos_score if has_semantic_hit or pos_score < 0 else 0.12 * pos_score

        # 5) Qualidade da fonte (UIA > OCR > CV)
        if has_semantic_hit:
            if el.source == "uia":
                score += 0.10
            elif el.source == "ocr":
                score += 0.06

        # Penaliza elementos puramente decorativos quando a query pede texto/ação específica
        if q_tokens and not has_semantic_hit:
            score *= 0.4

        return max(0.0, min(1.0, score))

    def ground(self, instruction: str, scene: ScreenScene, *, allow_vlm_fallback: bool = True) -> GroundingResult:
        hints = _parse_intent_hints(instruction)
        if not scene.elements:
            crop = _roi_from_position(hints["position"], scene.width, scene.height)
            return self._handle_low_confidence(
                instruction,
                scene,
                best_el=None,
                best_score=0.0,
                candidates=[],
                crop_roi=crop,
                action_hint=hints["action"],
                reason="sem_elementos_na_cena",
                allow_vlm_fallback=allow_vlm_fallback,
            )

        scored: list[tuple[float, SceneElement]] = [
            (self._score_element(el, hints, scene), el) for el in scene.elements
        ]
        scored.sort(key=lambda pair: (-pair[0], -pair[1].confidence))

        top_score, top_el = scored[0]
        top_candidates = [
            {
                "id": el.id,
                "label": el.label,
                "role": el.role,
                "color_hint": el.color_hint,
                "center": list(el.center),
                "score": round(sc, 3),
                "source": el.source,
            }
            for sc, el in scored[:4]
            if sc >= 0.20
        ]

        # Detecção de ambiguidade: dois candidatos muito próximos acima do piso útil
        if len(scored) >= 2:
            second_score, _second_el = scored[1]
            if top_score >= 0.55 and (top_score - second_score) < self.ambiguity_margin:
                return GroundingResult(
                    resolved=False,
                    element=None,
                    confidence=top_score,
                    ambiguous=True,
                    candidates=top_candidates[:3],
                    action_hint=hints["action"],
                    crop_roi=None,
                    used_vlm_fallback=False,
                    reason="candidatos_ambiguos",
                )

        # Resolução direta (zero VLM extra!)
        if top_score >= self.auto_execute_threshold:
            return GroundingResult(
                resolved=True,
                element=top_el,
                confidence=top_score,
                ambiguous=False,
                candidates=top_candidates,
                action_hint=hints["action"],
                crop_roi=None,
                used_vlm_fallback=False,
                reason="grounding_direto_ptbr",
            )

        # Confiança < 0.72 → gera ROI focado (crop) para acionar VLM barato
        if top_score >= 0.25:
            crop_roi = _expand_crop_roi(top_el.bbox, scene.width, scene.height)
        else:
            crop_roi = _roi_from_position(hints["position"], scene.width, scene.height)

        return self._handle_low_confidence(
            instruction,
            scene,
            best_el=top_el if top_score >= 0.25 else None,
            best_score=top_score,
            candidates=top_candidates,
            crop_roi=crop_roi,
            action_hint=hints["action"],
            reason="confianca_abaixo_limiar",
            allow_vlm_fallback=allow_vlm_fallback,
        )

    def _handle_low_confidence(
        self,
        instruction: str,
        scene: ScreenScene,
        *,
        best_el: SceneElement | None,
        best_score: float,
        candidates: list[dict[str, Any]],
        crop_roi: dict[str, int],
        action_hint: str,
        reason: str,
        allow_vlm_fallback: bool,
    ) -> GroundingResult:
        if allow_vlm_fallback and self.vlm_fallback_fn is not None:
            vlm_res = self.vlm_fallback_fn(instruction, crop_roi, scene)
            if vlm_res and ("x" in vlm_res and "y" in vlm_res):
                vx, vy = int(vlm_res["x"]), int(vlm_res["y"])
                el = SceneElement(
                    id="vlm_1",
                    role=str(vlm_res.get("role") or "button"),
                    label=redact_text_secrets(str(vlm_res.get("label") or instruction[:40])),
                    text=redact_text_secrets(str(vlm_res.get("text") or "")),
                    bbox={
                        "x": int(vlm_res.get("left", max(0, vx - 20))),
                        "y": int(vlm_res.get("top", max(0, vy - 12))),
                        "width": int(vlm_res.get("width", 40)),
                        "height": int(vlm_res.get("height", 24)),
                    },
                    center=(vx, vy),
                    source="vlm",
                    confidence=float(vlm_res.get("confidence", 0.85)),
                    interactive=True,
                )
                return GroundingResult(
                    resolved=True,
                    element=el,
                    confidence=el.confidence,
                    ambiguous=False,
                    candidates=candidates,
                    action_hint=action_hint,
                    crop_roi=crop_roi,
                    used_vlm_fallback=True,
                    reason="vlm_crop_fallback",
                )

        return GroundingResult(
            resolved=False,
            element=best_el,
            confidence=best_score,
            ambiguous=False,
            candidates=candidates,
            action_hint=action_hint,
            crop_roi=crop_roi,
            used_vlm_fallback=False,
            reason=reason,
        )
