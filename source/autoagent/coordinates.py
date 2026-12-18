"""Serviço unificado de coordenadas DPI-aware e geometria multi-monitor.

Centraliza a ativação de ``Per-Monitor DPI Awareness v2`` no Windows e provê
conversões explícitas entre coordenadas locais (de janela, região recortada ou
imagem redimensionada para VLM/SoM) e coordenadas absolutas do desktop virtual
(suportando monitores secundários à esquerda ou acima com X/Y negativos).
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .logging_setup import get_logger

log = get_logger("coordinates")

_DPI_ATIVADO = False
_DPI_MODO = "non-windows"


def ensure_dpi_awareness() -> str:
    """Ativa DPI awareness per-monitor v2 no Windows (idempotente).

    Retorna o modo aplicado para diagnóstico/telemetria.
    """
    global _DPI_ATIVADO, _DPI_MODO
    if _DPI_ATIVADO:
        return _DPI_MODO

    if os.name != "nt":
        _DPI_ATIVADO = True
        _DPI_MODO = "non-windows"
        return _DPI_MODO

    try:
        import ctypes

        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (DPI_AWARENESS_CONTEXT)-4
        user32 = getattr(ctypes.windll, "user32", None)
        if user32 is not None and hasattr(user32, "SetProcessDpiAwarenessContext"):
            try:
                if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                    _DPI_ATIVADO = True
                    _DPI_MODO = "per-monitor-v2"
                    return _DPI_MODO
            except Exception:  # noqa: BLE001
                pass

        shcore = getattr(ctypes.windll, "shcore", None)
        if shcore is not None and hasattr(shcore, "SetProcessDpiAwareness"):
            try:
                # 2 = PROCESS_PER_MONITOR_DPI_AWARE
                hr = int(shcore.SetProcessDpiAwareness(2))
                if hr in (0, -2147024891):  # S_OK ou E_ACCESSDENIED (já configurado)
                    _DPI_ATIVADO = True
                    _DPI_MODO = "per-monitor-v1"
                    return _DPI_MODO
            except Exception:  # noqa: BLE001
                pass

        if user32 is not None and hasattr(user32, "SetProcessDPIAware"):
            user32.SetProcessDPIAware()
            _DPI_ATIVADO = True
            _DPI_MODO = "system-dpi-aware"
            return _DPI_MODO
    except Exception as exc:  # noqa: BLE001
        log.debug("Falha ao ativar DPI awareness: %s", exc)

    _DPI_ATIVADO = True
    _DPI_MODO = "unavailable"
    return _DPI_MODO


def _detectar_escala_monitor_windows(index: int, left: int, top: int, width: int, height: int) -> float:
    """Consulta fator de escala (ex.: 1.0, 1.25, 1.5, 2.0) no Windows quando disponível."""
    if os.name != "nt" or index == 0:
        return 1.0
    try:
        import ctypes
        from ctypes import wintypes

        ensure_dpi_awareness()
        user32 = ctypes.windll.user32
        shcore = ctypes.windll.shcore
        pt = wintypes.POINT(left + max(1, width // 2), top + max(1, height // 2))
        MONITOR_DEFAULTTONEAREST = 2
        hmon = user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
        if not hmon:
            return 1.0
        dpi_x = wintypes.UINT()
        dpi_y = wintypes.UINT()
        # MDT_EFFECTIVE_DPI = 0
        if shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)) == 0:
            if dpi_x.value > 0:
                return round(float(dpi_x.value) / 96.0, 2)
    except Exception:  # noqa: BLE001
        pass
    return 1.0


@dataclass(frozen=True, slots=True)
class MonitorInfo:
    """Metadados de um monitor físico (ou do desktop virtual com ``index=0``)."""

    index: int
    left: int
    top: int
    width: int
    height: int
    scale: float = 1.0
    is_primary: bool = False

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height

    @property
    def center(self) -> tuple[int, int]:
        return self.left + self.width // 2, self.top + self.height // 2

    def contains(self, x: float | int, y: float | int) -> bool:
        return self.left <= x < self.right and self.top <= y < self.bottom

    def as_mss_rect(self) -> dict[str, int]:
        return {
            "left": int(self.left),
            "top": int(self.top),
            "width": max(1, int(self.width)),
            "height": max(1, int(self.height)),
        }

    def as_bbox(self) -> dict[str, int]:
        return {
            "x": int(self.left),
            "y": int(self.top),
            "width": max(1, int(self.width)),
            "height": max(1, int(self.height)),
        }


def _normalizar_rect(
    rect: MonitorInfo | Mapping[str, Any] | Sequence[int | float],
) -> tuple[int, int, int, int]:
    if isinstance(rect, MonitorInfo):
        return rect.left, rect.top, rect.width, rect.height
    if isinstance(rect, (tuple, list)):
        if len(rect) < 4:
            raise ValueError(f"Retângulo inválido (precisa de 4 itens): {rect!r}")
        return int(round(rect[0])), int(round(rect[1])), int(round(rect[2])), int(round(rect[3]))
    if isinstance(rect, Mapping):
        x = rect.get("left", rect.get("x"))
        y = rect.get("top", rect.get("y"))
        w = rect.get("width", rect.get("w"))
        h = rect.get("height", rect.get("h"))
        if w is None and "right" in rect and x is not None:
            w = float(rect["right"]) - float(x)
        if h is None and "bottom" in rect and y is not None:
            h = float(rect["bottom"]) - float(y)
        if x is None or y is None or w is None or h is None:
            raise ValueError(f"Retângulo incompleto: {rect!r}")
        return int(round(float(x))), int(round(float(y))), int(round(float(w))), int(round(float(h)))
    raise TypeError(f"Tipo de retângulo não suportado: {type(rect).__name__}")


class ScreenGeometry:
    """Geometria multi-monitor DPI-aware derivada de ``mss.monitors``."""

    def __init__(
        self,
        monitors: Sequence[MonitorInfo],
        virtual: MonitorInfo | None = None,
    ) -> None:
        if not monitors and virtual is None:
            raise ValueError("ScreenGeometry precisa de ao menos um monitor.")
        self._monitors: tuple[MonitorInfo, ...] = tuple(monitors)
        if virtual is not None:
            self._virtual = virtual
        else:
            left = min(m.left for m in self._monitors)
            top = min(m.top for m in self._monitors)
            right = max(m.right for m in self._monitors)
            bottom = max(m.bottom for m in self._monitors)
            self._virtual = MonitorInfo(
                index=0,
                left=left,
                top=top,
                width=max(1, right - left),
                height=max(1, bottom - top),
                scale=1.0,
                is_primary=False,
            )
        if not self._monitors:
            self._monitors = (
                MonitorInfo(
                    index=1,
                    left=self._virtual.left,
                    top=self._virtual.top,
                    width=self._virtual.width,
                    height=self._virtual.height,
                    scale=self._virtual.scale,
                    is_primary=True,
                ),
            )

    @classmethod
    def from_mss(
        cls,
        mss_monitors: Sequence[Mapping[str, Any] | MonitorInfo],
        *,
        scales: Mapping[int, float] | None = None,
    ) -> ScreenGeometry:
        """Constrói ``ScreenGeometry`` a partir de ``sct.monitors`` do ``mss``.

        Suporta ``monitors[0]`` como desktop virtual (mesmo com X/Y negativos) e
        ``monitors[1..]`` como monitores físicos.
        """
        if not mss_monitors:
            raise ValueError("Lista mss.monitors vazia.")

        scales = scales or {}
        virtual: MonitorInfo | None = None
        fisicos: list[MonitorInfo] = []

        for idx, raw in enumerate(mss_monitors):
            if isinstance(raw, MonitorInfo):
                info = raw
            else:
                left, top, width, height = _normalizar_rect(raw)
                escala = float(scales.get(idx) or raw.get("scale") or 0.0)
                if escala <= 0.0:
                    escala = _detectar_escala_monitor_windows(idx, left, top, width, height)
                info = MonitorInfo(
                    index=idx,
                    left=left,
                    top=top,
                    width=max(1, width),
                    height=max(1, height),
                    scale=escala,
                    is_primary=(idx == 1) or (left == 0 and top == 0 and idx > 0),
                )

            if idx == 0 and len(mss_monitors) > 1:
                virtual = info
            elif idx == 0:
                virtual = info
                fisicos.append(
                    MonitorInfo(
                        index=1,
                        left=info.left,
                        top=info.top,
                        width=info.width,
                        height=info.height,
                        scale=float(scales.get(1) or info.scale or 1.0),
                        is_primary=True,
                    )
                )
            else:
                fisicos.append(info)

        return cls(fisicos, virtual=virtual)

    @classmethod
    def current(cls) -> ScreenGeometry:
        """Captura a geometria atual dos monitores via ``mss`` (ativa DPI awareness)."""
        ensure_dpi_awareness()
        from .media_capture import _abrir_mss

        with _abrir_mss() as sct:
            return cls.from_mss(sct.monitors)

    @property
    def monitors(self) -> tuple[MonitorInfo, ...]:
        return self._monitors

    def virtual_bounds(self) -> MonitorInfo:
        """Limites completos do desktop virtual (``monitors[0]``, aceita X/Y < 0)."""
        return self._virtual

    def monitor_info(self, monitor_index: int = 1) -> MonitorInfo:
        """Retorna ``MonitorInfo`` para ``monitor_index`` (0 = virtual, 1..N = físico)."""
        idx = int(monitor_index)
        if idx == 0:
            return self._virtual
        for m in self._monitors:
            if m.index == idx:
                return m
        # Fallback para primário ou primeiro físico
        for m in self._monitors:
            if m.is_primary:
                return m
        return self._monitors[0]

    def monitor_rect(self, monitor_index: int = 1) -> dict[str, int]:
        return self.monitor_info(monitor_index).as_mss_rect()

    def monitor_for_point(self, x: float | int, y: float | int) -> MonitorInfo:
        """Identifica o monitor que contém ``(x, y)`` (ou o mais próximo)."""
        px, py = float(x), float(y)
        for m in self._monitors:
            if m.contains(px, py):
                return m

        def dist2(m: MonitorInfo) -> float:
            cx = min(max(px, m.left), m.right - 1)
            cy = min(max(py, m.top), m.bottom - 1)
            return (px - cx) ** 2 + (py - cy) ** 2

        return min(self._monitors, key=dist2)

    def monitor_for_window(
        self,
        rect: MonitorInfo | Mapping[str, Any] | Sequence[int | float],
    ) -> MonitorInfo:
        """Identifica o monitor com maior interseção sobre o retângulo da janela."""
        rx, ry, rw, rh = _normalizar_rect(rect)
        rx2, ry2 = rx + max(1, rw), ry + max(1, rh)

        melhor = None
        melhor_area = 0
        for m in self._monitors:
            ix1 = max(rx, m.left)
            iy1 = max(ry, m.top)
            ix2 = min(rx2, m.right)
            iy2 = min(ry2, m.bottom)
            area = max(0, ix2 - ix1) * max(0, iy2 - iy1)
            if area > melhor_area:
                melhor_area = area
                melhor = m

        if melhor is not None:
            return melhor
        return self.monitor_for_point(rx + rw / 2.0, ry + rh / 2.0)

    def clamp_to_screen(
        self,
        x: float | int,
        y: float | int,
        *,
        margin: int = 0,
        bounds: MonitorInfo | Mapping[str, Any] | Sequence[int | float] | None = None,
    ) -> tuple[int, int]:
        """Limita ``(x, y)`` aos limites reais do desktop virtual (aceitando X/Y < 0)."""
        if bounds is None:
            bx, by, bw, bh = _normalizar_rect(self._virtual)
        else:
            bx, by, bw, bh = _normalizar_rect(bounds)

        m = max(0, int(margin))
        min_x = bx + min(m, max(0, (bw - 1) // 2))
        max_x = bx + max(0, bw - 1) - min(m, max(0, (bw - 1) // 2))
        min_y = by + min(m, max(0, (bh - 1) // 2))
        max_y = by + max(0, bh - 1) - min(m, max(0, (bh - 1) // 2))

        ix = int(round(float(x)))
        iy = int(round(float(y)))
        return max(min_x, min(max_x, ix)), max(min_y, min(max_y, iy))

    def to_screen_xy(
        self,
        local_x: float | int,
        local_y: float | int,
        *,
        region: MonitorInfo | Mapping[str, Any] | Sequence[int | float] | None = None,
        scale_from_image: float = 1.0,
        dpi_scale: float | None = None,
        clamp: bool = True,
        margin: int = 0,
    ) -> tuple[int, int]:
        """Converte coordenada relativa à região/imagem para o desktop virtual absoluto.

        Args:
            local_x, local_y: coordenada na imagem/janela recortada.
            region: retângulo de origem (por padrão usa o monitor primário se ``None``).
            scale_from_image: razão ``região_real / imagem_enviada`` quando a captura
                foi redimensionada (ex.: ``max_lado=1280``).
            dpi_scale: fator de escala lógico -> físico quando a origem estava em
                pixels lógicos (ex.: ``1.5`` para 150% -> divide quando ``dpi_scale``
                converte para físico, ou usa diretamente conforme especificado).
                Por padrão ``1.0`` (``SetProcessDpiAwarenessContext`` já unifica em px físicos).
        """
        if region is None:
            rx, ry, _, _ = _normalizar_rect(self.monitor_info(1))
        else:
            rx, ry, _, _ = _normalizar_rect(region)

        fator = float(scale_from_image or 1.0)
        if dpi_scale is not None and dpi_scale > 0:
            fator *= float(dpi_scale)

        sx = rx + float(local_x) * fator
        sy = ry + float(local_y) * fator
        if clamp:
            return self.clamp_to_screen(sx, sy, margin=margin)
        return int(round(sx)), int(round(sy))

    def from_screen_xy(
        self,
        screen_x: float | int,
        screen_y: float | int,
        *,
        region: MonitorInfo | Mapping[str, Any] | Sequence[int | float] | None = None,
        scale_to_image: float = 1.0,
    ) -> tuple[int, int]:
        """Converte coordenada absoluta do desktop virtual para relativa à região."""
        if region is None:
            rx, ry, _, _ = _normalizar_rect(self.monitor_info(1))
        else:
            rx, ry, _, _ = _normalizar_rect(region)

        fator = float(scale_to_image or 1.0)
        return int(round((float(screen_x) - rx) * fator)), int(round((float(screen_y) - ry) * fator))

    def window_region(
        self,
        rect: MonitorInfo | Mapping[str, Any] | Sequence[int | float],
        *,
        min_width: int = 320,
        min_height: int = 240,
    ) -> dict[str, int] | None:
        """Recorta o retângulo de uma janela contra o desktop virtual (aceita X/Y < 0)."""
        x, y, largura, altura = _normalizar_rect(rect)
        if largura < min_width or altura < min_height:
            return None

        vb = self._virtual
        # Se a janela cobre praticamente todo o monitor onde está, captura esse monitor
        mon = self.monitor_for_window((x, y, largura, altura))
        if largura >= mon.width - 8 and altura >= mon.height - 8:
            return mon.as_mss_rect()

        x1 = max(vb.left, x)
        y1 = max(vb.top, y)
        x2 = min(vb.right, x + largura)
        y2 = min(vb.bottom, y + altura)
        if x2 <= x1 or y2 <= y1:
            return None
        return {
            "left": int(x1),
            "top": int(y1),
            "width": int(x2 - x1),
            "height": int(y2 - y1),
        }


def get_screen_geometry() -> ScreenGeometry:
    """Atalho para obter ``ScreenGeometry`` atual com DPI awareness ativo."""
    return ScreenGeometry.current()
