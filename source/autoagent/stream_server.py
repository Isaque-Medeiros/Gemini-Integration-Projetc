"""Transmissão de tela ao vivo (Streaming) e controle remoto seguro do Climo (Fase 6).

Fornece:
* ``ScreenStreamer`` — captura de tela de baixa latência priorizando ``dxcam``
  (Desktop Duplication API via DirectX no Windows) com fallback automático para
  ``mss``; suporte multi-monitor via ``coordinates.py``, detecção de frames
  duplicados (delta zero), FPS configurável (5–30) e escala (50%–100%).
* Telemetria leve em overlay — posição do cursor do Climo, caixas SoM ativas e
  passo atual em execução.
* Controle remoto interativo opcional (desligado por padrão; exige ativação
  explícita + token autenticado) mapeando coordenadas proporcionais do player
  para o desktop virtual via ``ScreenGeometry``.
* Canal WebRTC opcional (``aiortc``) quando instalado, com fallback universal via
  WebSocket binário ``/ws/stream``.
"""

from __future__ import annotations

import hashlib
import io
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .config import Config
from .coordinates import MonitorInfo, ScreenGeometry, ensure_dpi_awareness
from .logging_setup import get_logger
from .security import safe_filename

log = get_logger("stream_server")

try:  # pragma: no cover - opcional no Windows
    import dxcam  # type: ignore[import-not-found]

    DXCAM_AVAILABLE = True
except Exception:  # noqa: BLE001
    dxcam = None  # type: ignore[assignment]
    DXCAM_AVAILABLE = False

try:  # pragma: no cover - opcional para WebRTC
    import aiortc  # type: ignore[import-not-found]

    WEBRTC_AVAILABLE = True
except Exception:  # noqa: BLE001
    aiortc = None  # type: ignore[assignment]
    WEBRTC_AVAILABLE = False


class StreamError(RuntimeError):
    """Erro operacional no servidor de streaming ou controle remoto."""


def _clamp_fps(fps: int | float) -> int:
    try:
        val = int(round(float(fps)))
    except (TypeError, ValueError):
        val = 12
    return max(5, min(30, val))


def _clamp_scale(scale: float | int) -> float:
    try:
        val = float(scale)
    except (TypeError, ValueError):
        val = 0.75
    return round(max(0.5, min(1.0, val)), 2)


def _clamp_quality(quality: int | float) -> int:
    try:
        val = int(round(float(quality)))
    except (TypeError, ValueError):
        val = 70
    return max(30, min(95, val))


@dataclass(slots=True)
class StreamTelemetry:
    """Metadados leves sobrepostos ao stream no navegador."""

    cursor_x: int | None = None
    cursor_y: int | None = None
    active_task_id: str = ""
    active_step: str = ""
    active_action: str = ""
    som_boxes: list[dict[str, Any]] = field(default_factory=list)
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "cursor_x": self.cursor_x,
            "cursor_y": self.cursor_y,
            "active_task_id": self.active_task_id,
            "active_step": self.active_step,
            "active_action": self.active_action,
            "som_boxes": list(self.som_boxes),
            "updated_at": self.updated_at,
        }


def _default_geometry() -> ScreenGeometry:
    """Obtém geometria atual via mss/coordinates ou fallback seguro headless."""
    ensure_dpi_awareness()
    try:
        return ScreenGeometry.current()
    except Exception:  # noqa: BLE001
        return ScreenGeometry(
            [MonitorInfo(index=1, left=0, top=0, width=1920, height=1080, scale=1.0, is_primary=True)]
        )


def _encode_rgb_frame(
    rgb_bytes_or_img: Any,
    *,
    width: int,
    height: int,
    scale: float = 0.75,
    quality: int = 70,
    fmt: str = "jpeg",
) -> tuple[bytes, int, int]:
    """Comprime frame RGB em JPEG/WebP redimensionado.

    Aceita ``PIL.Image.Image``, array numpy ``(H, W, 3)`` ou bytes RGB crus.
    """
    try:
        from PIL import Image
    except ImportError as exc:  # pragma: no cover
        raise StreamError("Pillow não instalado para codificar frames do stream.") from exc

    if hasattr(rgb_bytes_or_img, "convert") and hasattr(rgb_bytes_or_img, "size"):
        img = rgb_bytes_or_img.convert("RGB")
    elif isinstance(rgb_bytes_or_img, (bytes, bytearray)):
        img = Image.frombytes("RGB", (max(1, int(width)), max(1, int(height))), bytes(rgb_bytes_or_img))
    else:
        img = Image.fromarray(rgb_bytes_or_img, mode="RGB")

    src_w, src_h = img.size
    if scale < 0.999:
        dst_w = max(2, int(round(src_w * scale)))
        dst_h = max(2, int(round(src_h * scale)))
        resampling = getattr(getattr(Image, "Resampling", Image), "BILINEAR", Image.BILINEAR)
        img = img.resize((dst_w, dst_h), resampling)
    else:
        dst_w, dst_h = src_w, src_h

    buf = io.BytesIO()
    codec = "WEBP" if str(fmt).lower() == "webp" else "JPEG"
    save_kwargs: dict[str, Any] = {"quality": _clamp_quality(quality)}
    if codec == "JPEG":
        save_kwargs["optimize"] = False
    img.save(buf, format=codec, **save_kwargs)
    return buf.getvalue(), dst_w, dst_h


def _frame_signature(raw_frame: Any, width: int, height: int) -> bytes:
    """Calcula assinatura rápida do frame para pular quadros idênticos (delta zero)."""
    if isinstance(raw_frame, (bytes, bytearray)):
        data = bytes(raw_frame)
    elif hasattr(raw_frame, "tobytes"):
        data = raw_frame.tobytes()
    else:
        data = bytes(str(raw_frame), "utf-8")

    # Amostragem uniforme quando o buffer for grande (> 512 KB) para manter baixa CPU
    if len(data) > 512 * 1024:
        stride = max(1, len(data) // (64 * 1024))
        sample = data[::stride]
    else:
        sample = data
    h = hashlib.blake2b(digest_size=16)
    h.update(f"{width}x{height}:".encode("ascii"))
    h.update(sample)
    return h.digest()


class _MssCaptureBackend:
    """Backend portátil baseado em ``mss``."""

    name = "mss"

    def __init__(self) -> None:
        self._sct = None

    def _ensure(self):
        if self._sct is None:
            from .media_capture import _abrir_mss

            self._sct = _abrir_mss()
        return self._sct

    def grab_rgb(self, rect: dict[str, int]) -> tuple[Any, int, int]:
        import numpy as np

        sct = self._ensure()
        raw = sct.grab(rect)
        arr = np.asarray(raw)[:, :, :3][:, :, ::-1]
        return arr, int(arr.shape[1]), int(arr.shape[0])

    def close(self) -> None:
        if self._sct is not None:
            try:
                self._sct.close()
            except Exception:  # noqa: BLE001
                pass
            self._sct = None


class _DxcamCaptureBackend:
    """Backend Windows de baixíssima latência via DirectX Desktop Duplication."""

    name = "dxcam"

    def __init__(self, output_idx: int = 0) -> None:
        if not DXCAM_AVAILABLE or dxcam is None:
            raise StreamError("dxcam indisponível")
        self._cam = dxcam.create(output_idx=max(0, output_idx), output_color="RGB")
        if self._cam is None:
            raise StreamError("dxcam.create retornou None")

    def grab_rgb(self, rect: dict[str, int]) -> tuple[Any, int, int]:
        region = (
            int(rect["left"]),
            int(rect["top"]),
            int(rect["left"] + rect["width"]),
            int(rect["top"] + rect["height"]),
        )
        frame = self._cam.grab(region=region)
        if frame is None:
            raise StreamError("dxcam retornou frame vazio")
        return frame, int(frame.shape[1]), int(frame.shape[0])

    def close(self) -> None:
        try:
            del self._cam
        except Exception:  # noqa: BLE001
            pass


class ScreenStreamer:
    """Orquestra captura de tela ao vivo, deduplicação de frames, telemetria e input remoto."""

    def __init__(
        self,
        config: Config,
        *,
        capture_fn: Callable[[dict[str, int]], tuple[Any, int, int]] | None = None,
        encode_fn: Callable[..., tuple[bytes, int, int]] | None = None,
        geometry_provider: Callable[[], ScreenGeometry] | None = None,
        input_executor: Callable[[str, Mapping[str, Any], ScreenGeometry, int], dict[str, Any]] | None = None,
    ) -> None:
        self.config = config
        self._capture_fn = capture_fn
        self._encode_fn = encode_fn or _encode_rgb_frame
        self._geometry_provider = geometry_provider or _default_geometry
        self._input_executor = input_executor

        self._lock = threading.RLock()
        self.monitor_index: int = 1
        self.fps: int = _clamp_fps(getattr(config, "stream_fps", 12))
        self.scale: float = _clamp_scale(getattr(config, "stream_scale", 0.75))
        self.quality: int = _clamp_quality(getattr(config, "stream_quality", 70))
        self.image_format: str = "jpeg"
        self.remote_control_enabled: bool = bool(getattr(config, "stream_remote_control", False))

        self._backend: Any | None = None
        self._backend_name: str = "custom" if capture_fn is not None else "pending"
        self._last_sig: bytes | None = None
        self._last_encoded: bytes | None = None
        self._last_dims: tuple[int, int] = (0, 0)
        self._last_capture_ms: float = 0.0

        self.frames_captured: int = 0
        self.frames_sent: int = 0
        self.frames_skipped: int = 0
        self._telemetry = StreamTelemetry()

    def _select_backend(self, monitor_index: int):
        if self._capture_fn is not None:
            return None
        if self._backend is not None:
            return self._backend
        if os.name == "nt" and DXCAM_AVAILABLE and monitor_index >= 1:
            try:
                self._backend = _DxcamCaptureBackend(output_idx=max(0, monitor_index - 1))
                self._backend_name = "dxcam"
                return self._backend
            except Exception as exc:  # noqa: BLE001
                log.debug("dxcam indisponível, caindo para mss: %s", exc)
        self._backend = _MssCaptureBackend()
        self._backend_name = "mss"
        return self._backend

    def get_geometry(self) -> ScreenGeometry:
        return self._geometry_provider()

    def configure(
        self,
        *,
        monitor_index: int | None = None,
        fps: int | None = None,
        scale: float | None = None,
        quality: int | None = None,
        image_format: str | None = None,
        remote_control_enabled: bool | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if monitor_index is not None:
                new_idx = max(0, int(monitor_index))
                if new_idx != self.monitor_index:
                    self.monitor_index = new_idx
                    self._last_sig = None
                    if self._backend is not None:
                        self._backend.close()
                        self._backend = None
            if fps is not None:
                self.fps = _clamp_fps(fps)
            if scale is not None:
                self.scale = _clamp_scale(scale)
                self._last_sig = None
            if quality is not None:
                self.quality = _clamp_quality(quality)
                self._last_sig = None
            if image_format is not None:
                fmt = str(image_format).strip().lower()
                if fmt in {"jpeg", "webp"}:
                    self.image_format = fmt
                    self._last_sig = None
            if remote_control_enabled is not None:
                self.remote_control_enabled = bool(remote_control_enabled)
        return self.status()

    def update_telemetry(
        self,
        *,
        cursor_x: int | None = None,
        cursor_y: int | None = None,
        active_task_id: str | None = None,
        active_step: str | None = None,
        active_action: str | None = None,
        som_boxes: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if cursor_x is not None:
                self._telemetry.cursor_x = int(cursor_x)
            if cursor_y is not None:
                self._telemetry.cursor_y = int(cursor_y)
            if active_task_id is not None:
                self._telemetry.active_task_id = str(active_task_id)
            if active_step is not None:
                self._telemetry.active_step = str(active_step)
            if active_action is not None:
                self._telemetry.active_action = str(active_action)
            if som_boxes is not None:
                self._telemetry.som_boxes = list(som_boxes[:40])
            self._telemetry.updated_at = time.time()
            return self._telemetry.to_dict()

    def get_telemetry(self) -> dict[str, Any]:
        with self._lock:
            return self._telemetry.to_dict()

    def status(self) -> dict[str, Any]:
        geom = self.get_geometry()
        monitors = [
            {
                "index": 0,
                "label": f"Todos os monitores ({geom.virtual_bounds().width}x{geom.virtual_bounds().height})",
                "left": geom.virtual_bounds().left,
                "top": geom.virtual_bounds().top,
                "width": geom.virtual_bounds().width,
                "height": geom.virtual_bounds().height,
                "scale": 1.0,
                "is_primary": False,
            }
        ]
        for m in geom.monitors:
            monitors.append(
                {
                    "index": m.index,
                    "label": f"Monitor {m.index} ({m.width}x{m.height})" + (" · Principal" if m.is_primary else ""),
                    "left": m.left,
                    "top": m.top,
                    "width": m.width,
                    "height": m.height,
                    "scale": m.scale,
                    "is_primary": m.is_primary,
                }
            )
        with self._lock:
            return {
                "monitor_index": self.monitor_index,
                "fps": self.fps,
                "scale": self.scale,
                "quality": self.quality,
                "image_format": self.image_format,
                "remote_control_enabled": self.remote_control_enabled,
                "backend": self._backend_name,
                "dxcam_available": DXCAM_AVAILABLE,
                "webrtc_available": WEBRTC_AVAILABLE,
                "frames_captured": self.frames_captured,
                "frames_sent": self.frames_sent,
                "frames_skipped": self.frames_skipped,
                "last_capture_ms": round(self._last_capture_ms, 2),
                "last_dimensions": {"width": self._last_dims[0], "height": self._last_dims[1]},
                "monitors": monitors,
                "telemetry": self._telemetry.to_dict(),
            }

    def grab_raw_frame(
        self,
        roi: Mapping[str, int] | tuple[int, int, int, int] | None = None,
        *,
        monitor_index: int | None = None,
    ) -> tuple[Any, int, int, dict[str, int]]:
        """Captura um quadro RGB bruto (sem compressão JPEG/WebP) para loops reativos.

        Reutiliza o backend ativo (``dxcam`` com fallback automático para ``mss``).
        Quando ``roi`` é informado — ``(left, top, width, height)`` ou
        ``{"left", "top", "width", "height"}`` — recorta o retângulo aos limites
        do monitor alvo para minimizar latência.
        """
        t0 = time.perf_counter()
        with self._lock:
            mon_idx = self.monitor_index if monitor_index is None else max(0, int(monitor_index))

        geom = self.get_geometry()
        base = geom.monitor_rect(mon_idx)
        base_left = int(base["left"])
        base_top = int(base["top"])
        base_w = max(1, int(base["width"]))
        base_h = max(1, int(base["height"]))

        if roi is None:
            rect = {"left": base_left, "top": base_top, "width": base_w, "height": base_h}
        else:
            if isinstance(roi, Mapping):
                rx = int(roi.get("left", roi.get("x", base_left)))
                ry = int(roi.get("top", roi.get("y", base_top)))
                rw = int(roi.get("width", roi.get("w", base_w)))
                rh = int(roi.get("height", roi.get("h", base_h)))
            else:
                rx, ry, rw, rh = (int(v) for v in roi)
            left = max(base_left, min(rx, base_left + base_w - 1))
            top = max(base_top, min(ry, base_top + base_h - 1))
            right = max(left + 1, min(rx + max(1, rw), base_left + base_w))
            bottom = max(top + 1, min(ry + max(1, rh), base_top + base_h))
            rect = {
                "left": left,
                "top": top,
                "width": right - left,
                "height": bottom - top,
            }

        if self._capture_fn is not None:
            raw_frame, raw_w, raw_h = self._capture_fn(rect)
        else:
            backend = self._select_backend(mon_idx)
            try:
                raw_frame, raw_w, raw_h = backend.grab_rgb(rect)
            except Exception as exc:
                if getattr(backend, "name", "") == "dxcam":
                    log.warning("Falha no dxcam (%s), alternando para mss.", exc)
                    with self._lock:
                        backend.close()
                        self._backend = _MssCaptureBackend()
                        self._backend_name = "mss"
                        backend = self._backend
                    raw_frame, raw_w, raw_h = backend.grab_rgb(rect)
                else:
                    raise

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        with self._lock:
            self.frames_captured += 1
            self._last_capture_ms = elapsed_ms
        return raw_frame, int(raw_w), int(raw_h), rect

    def capture_frame_if_changed(self, *, force: bool = False) -> tuple[bytes | None, dict[str, Any]]:
        """Captura um quadro do monitor ativo e pula se for idêntico ao anterior.

        Retorna ``(encoded_bytes | None, metadata)``. Quando ``encoded_bytes`` é
        ``None``, significa que o quadro foi pulado por delta zero (``skipped=True``).
        """
        t0 = time.perf_counter()
        with self._lock:
            mon_idx = self.monitor_index
            scale = self.scale
            quality = self.quality
            fmt = self.image_format

        geom = self.get_geometry()
        rect = geom.monitor_rect(mon_idx)

        if self._capture_fn is not None:
            raw_frame, raw_w, raw_h = self._capture_fn(rect)
        else:
            backend = self._select_backend(mon_idx)
            try:
                raw_frame, raw_w, raw_h = backend.grab_rgb(rect)
            except Exception as exc:
                # Fallback automático dxcam -> mss em tempo de execução
                if getattr(backend, "name", "") == "dxcam":
                    log.warning("Falha no dxcam (%s), alternando para mss.", exc)
                    with self._lock:
                        backend.close()
                        self._backend = _MssCaptureBackend()
                        self._backend_name = "mss"
                        backend = self._backend
                    raw_frame, raw_w, raw_h = backend.grab_rgb(rect)
                else:
                    raise

        sig = _frame_signature(raw_frame, raw_w, raw_h)
        with self._lock:
            self.frames_captured += 1
            if not force and self._last_sig is not None and sig == self._last_sig:
                self.frames_skipped += 1
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                self._last_capture_ms = elapsed_ms
                return None, {
                    "skipped": True,
                    "monitor_index": mon_idx,
                    "capture_ms": round(elapsed_ms, 2),
                    "frames_captured": self.frames_captured,
                    "frames_sent": self.frames_sent,
                    "frames_skipped": self.frames_skipped,
                }

        encoded, out_w, out_h = self._encode_fn(
            raw_frame,
            width=raw_w,
            height=raw_h,
            scale=scale,
            quality=quality,
            fmt=fmt,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        with self._lock:
            self._last_sig = sig
            self._last_encoded = encoded
            self._last_dims = (out_w, out_h)
            self._last_capture_ms = elapsed_ms
            self.frames_sent += 1
            meta = {
                "skipped": False,
                "monitor_index": mon_idx,
                "width": out_w,
                "height": out_h,
                "format": fmt,
                "size_bytes": len(encoded),
                "capture_ms": round(elapsed_ms, 2),
                "frames_captured": self.frames_captured,
                "frames_sent": self.frames_sent,
                "frames_skipped": self.frames_skipped,
                "telemetry": self._telemetry.to_dict(),
            }
        return encoded, meta

    def map_remote_xy(
        self,
        *,
        nx: float | None = None,
        ny: float | None = None,
        x: float | None = None,
        y: float | None = None,
        viewport_w: float | None = None,
        viewport_h: float | None = None,
        monitor_index: int | None = None,
    ) -> tuple[int, int]:
        """Converte coordenada proporcional/viewport do player para o desktop virtual."""
        geom = self.get_geometry()
        idx = self.monitor_index if monitor_index is None else max(0, int(monitor_index))
        mon = geom.monitor_info(idx)

        if nx is not None and ny is not None:
            rx = max(0.0, min(1.0, float(nx)))
            ry = max(0.0, min(1.0, float(ny)))
            local_x = rx * max(0, mon.width - 1)
            local_y = ry * max(0, mon.height - 1)
        elif x is not None and y is not None:
            vw = float(viewport_w or mon.width or 1)
            vh = float(viewport_h or mon.height or 1)
            rx = max(0.0, min(1.0, float(x) / max(1.0, vw)))
            ry = max(0.0, min(1.0, float(y) / max(1.0, vh)))
            local_x = rx * max(0, mon.width - 1)
            local_y = ry * max(0, mon.height - 1)
        else:
            raise StreamError("Informe coordenadas (nx, ny) ou (x, y) para controle remoto.")

        return geom.to_screen_xy(local_x, local_y, region=mon, clamp=True)

    def handle_remote_input(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Executa evento remoto (mouse/teclado) somente se toggle estiver ativo."""
        with self._lock:
            enabled = self.remote_control_enabled
            mon_idx = self.monitor_index

        if not enabled:
            raise StreamError("Controle remoto desativado. Ative o toggle na Central Web primeiro.")
        if bool(self.config.seguranca_restrita):
            raise StreamError("SEGURANCA_RESTRITA=true: controle remoto interativo bloqueado.")

        action = str(payload.get("action") or payload.get("acao") or "").strip().lower()
        if not action:
            raise StreamError("Ação de controle remoto ausente.")

        geom = self.get_geometry()
        req_mon = payload.get("monitor_index")
        target_mon = mon_idx if req_mon is None else max(0, int(req_mon))

        if self._input_executor is not None:
            return self._input_executor(action, payload, geom, target_mon)

        ensure_dpi_awareness()
        try:
            import pyautogui
        except ImportError as exc:  # pragma: no cover
            raise StreamError("pyautogui não instalado para controle remoto.") from exc

        pyautogui.FAILSAFE = bool(self.config.gui_failsafe)

        if action in {"move", "click", "double_click", "right_click", "mouse_down", "mouse_up", "scroll"}:
            sx, sy = self.map_remote_xy(
                nx=payload.get("nx"),
                ny=payload.get("ny"),
                x=payload.get("x"),
                y=payload.get("y"),
                viewport_w=payload.get("viewport_w"),
                viewport_h=payload.get("viewport_h"),
                monitor_index=target_mon,
            )
            self.update_telemetry(cursor_x=sx, cursor_y=sy, active_action=f"remote:{action}")

            if action == "move":
                pyautogui.moveTo(sx, sy)
            elif action == "click":
                btn = str(payload.get("button") or "left")
                pyautogui.click(sx, sy, button=btn)
            elif action == "double_click":
                pyautogui.doubleClick(sx, sy)
            elif action == "right_click":
                pyautogui.rightClick(sx, sy)
            elif action == "mouse_down":
                pyautogui.mouseDown(sx, sy, button=str(payload.get("button") or "left"))
            elif action == "mouse_up":
                pyautogui.mouseUp(sx, sy, button=str(payload.get("button") or "left"))
            elif action == "scroll":
                pyautogui.moveTo(sx, sy)
                delta = int(payload.get("delta_y") or payload.get("amount") or -240)
                pyautogui.scroll(delta)
            return {"ok": True, "action": action, "x": sx, "y": sy}

        if action == "type":
            text = str(payload.get("text") or "")
            if not text:
                raise StreamError("Texto vazio para digitação remota.")
            pyautogui.write(text, interval=0.01)
            return {"ok": True, "action": action, "length": len(text)}

        if action == "key":
            key = str(payload.get("key") or "").strip().lower()
            if not key:
                raise StreamError("Tecla ausente para controle remoto.")
            pyautogui.press(key)
            return {"ok": True, "action": action, "key": key}

        if action == "hotkey":
            keys = payload.get("keys") or []
            if isinstance(keys, str):
                keys = [k.strip() for k in keys.replace("+", " ").split() if k.strip()]
            if not keys:
                raise StreamError("Lista de teclas ausente para hotkey.")
            pyautogui.hotkey(*[str(k).lower() for k in keys])
            return {"ok": True, "action": action, "keys": list(keys)}

        raise StreamError(f"Ação remota não suportada: {action!r}")

    def capture_instant_snapshot(self, monitor_index: int | None = None) -> dict[str, Any]:
        """Salva print instantâneo em ``REPORTS_DIR`` e devolve metadados de mídia."""
        self.config.reports_dir.mkdir(parents=True, exist_ok=True)
        idx = self.monitor_index if monitor_index is None else max(0, int(monitor_index))
        carimbo = datetime.now().strftime("%Y%m%d_%H%M%S")
        destino = self.config.reports_dir / safe_filename(f"stream_print_{carimbo}.png")

        if self._capture_fn is not None:
            from PIL import Image

            rect = self.get_geometry().monitor_rect(idx)
            raw_frame, raw_w, raw_h = self._capture_fn(rect)
            if hasattr(raw_frame, "save"):
                img = raw_frame.convert("RGB")
            elif isinstance(raw_frame, (bytes, bytearray)):
                img = Image.frombytes("RGB", (raw_w, raw_h), bytes(raw_frame))
            else:
                img = Image.fromarray(raw_frame, mode="RGB")
            img.save(destino, format="PNG", optimize=True)
        else:
            from .media_capture import capturar_print

            destino = capturar_print(self.config, "stream", destino=destino, monitor_index=idx)

        st = destino.stat()
        return {
            "name": destino.name,
            "kind": "image",
            "size_bytes": st.st_size,
            "modified_at": datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds"),
            "url": f"/api/media/{destino.name}",
        }

    def record_clip(self, duration_s: float = 5.0, monitor_index: int | None = None) -> dict[str, Any]:
        """Grava um clipe curto do monitor atual em ``REPORTS_DIR``."""
        from .media_capture import gravar_video

        self.config.reports_dir.mkdir(parents=True, exist_ok=True)
        idx = self.monitor_index if monitor_index is None else max(0, int(monitor_index))
        dur = max(1.0, min(60.0, float(duration_s or 5.0)))
        carimbo = datetime.now().strftime("%Y%m%d_%H%M%S")
        destino = self.config.reports_dir / safe_filename(f"stream_clipe_{carimbo}.mp4")
        caminho = gravar_video(
            self.config,
            "stream_clipe",
            duracao_s=dur,
            fps=min(15, self.fps),
            destino=destino,
            monitor_index=idx,
        )
        st = caminho.stat()
        return {
            "name": caminho.name,
            "kind": "video",
            "size_bytes": st.st_size,
            "modified_at": datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds"),
            "url": f"/api/media/{caminho.name}",
        }

    def close(self) -> None:
        with self._lock:
            if self._backend is not None:
                self._backend.close()
                self._backend = None


async def negotiate_webrtc_offer(
    streamer: ScreenStreamer,
    sdp: str,
    sdp_type: str = "offer",
) -> dict[str, Any]:
    """Negocia sessão WebRTC (``aiortc``) quando disponível no ambiente."""
    if not WEBRTC_AVAILABLE or aiortc is None:
        return {
            "ok": False,
            "webrtc": False,
            "fallback": "/ws/stream",
            "reason": "aiortc não instalado; usando fallback WebSocket /ws/stream.",
        }

    import numpy as np
    from aiortc import RTCPeerConnection, RTCSessionDescription, VideoStreamTrack  # type: ignore[import-not-found]
    from av import VideoFrame  # type: ignore[import-not-found]
    from PIL import Image

    class _StreamerVideoTrack(VideoStreamTrack):
        async def recv(self):
            pts, time_base = await self.next_timestamp()
            encoded, _meta = streamer.capture_frame_if_changed(force=True)
            if encoded is None:
                arr = np.zeros((360, 640, 3), dtype=np.uint8)
            else:
                with Image.open(io.BytesIO(encoded)) as im:
                    arr = np.asarray(im.convert("RGB"))
            vf = VideoFrame.from_ndarray(arr, format="rgb24")
            vf.pts = pts
            vf.time_base = time_base
            return vf

    pc = RTCPeerConnection()
    pc.addTrack(_StreamerVideoTrack())
    offer = RTCSessionDescription(sdp=sdp, type=sdp_type)
    await pc.setRemoteDescription(offer)
    answer = await pc.createAnswer()
    await pc.setLocalDescription(answer)
    return {
        "ok": True,
        "webrtc": True,
        "sdp": pc.localDescription.sdp,
        "type": pc.localDescription.type,
    }
