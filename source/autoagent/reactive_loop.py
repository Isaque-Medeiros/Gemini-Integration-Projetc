"""Motor de controle reativo em tempo real (nível jogo) desacoplado da LLM.

Arquitetura:
- **Loop rápido (20–60 FPS)**: captura ``grab_raw_frame(roi)`` direto do
  ``ScreenStreamer`` (sem encode JPEG/base64), rastreia o alvo via
  ``ROITracker`` (OpenCV quando disponível, ou fallback RGB puro em Python)
  e comanda o ``LowLevelInputDriver``. **Zero chamadas de LLM no loop rápido.**
- **Estratégia lenta (opcional)**: um ``strategy_updater`` separado pode
  ajustar parâmetros/ROI em baixa frequência sem travar o loop rápido.
- **Segurança (``SafetyGuard``)**: verifica ``Screen Shield``, ``cancel_token``,
  failsafe e **user-override** (se o mouse físico se mover além do limiar em
  relação ao esperado, o loop para imediatamente e solta todas as teclas).
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .input_driver import LowLevelInputDriver
from .logging_setup import get_logger
from .screen_shield import screen_shield_ativo

log = get_logger("reactive_loop")

try:
    import numpy as np  # type: ignore[import-not-found]
except Exception:  # noqa: BLE001
    np = None  # type: ignore[assignment]

try:
    import cv2  # type: ignore[import-not-found]
except Exception:  # noqa: BLE001
    cv2 = None  # type: ignore[assignment]


@dataclass(frozen=True)
class ROI:
    left: int
    top: int
    width: int
    height: int

    def to_rect(self) -> dict[str, int]:
        return {
            "left": int(self.left),
            "top": int(self.top),
            "width": max(1, int(self.width)),
            "height": max(1, int(self.height)),
        }

    @property
    def center(self) -> tuple[float, float]:
        return (self.left + self.width / 2.0, self.top + self.height / 2.0)


@dataclass(frozen=True)
class TrackedTarget:
    cx: float
    cy: float
    area: int
    bbox: tuple[int, int, int, int]  # (x, y, w, h) relativo ao ROI
    vx: float = 0.0
    vy: float = 0.0
    confidence: float = 1.0


@dataclass
class ReactiveStats:
    frames_processed: int = 0
    targets_detected: int = 0
    moves_issued: int = 0
    llm_calls_in_fast_loop: int = 0
    strategy_updates: int = 0
    elapsed_s: float = 0.0
    effective_fps: float = 0.0
    stop_reason: str = "completed"
    released_inputs: int = 0
    history: list[tuple[float, float]] = field(default_factory=list)


class ROITracker:
    """Detecta e estima velocidade de um alvo dentro de um quadro RGB bruto.

    Suporta:
    - Cor alvo RGB com tolerância (ex.: mira, barra, inimigo destacado).
    - OpenCV (``cv2`` + ``numpy``) quando instalado para máximo FPS.
    - Fallback puro em Python (listas aninhadas, ``bytes`` RGB ou buffer com
      dimensões explícitas) para rodar em qualquer ambiente/teste.
    """

    def __init__(
        self,
        *,
        target_rgb: tuple[int, int, int] = (255, 0, 0),
        tolerance: int = 45,
        min_area: int = 1,
    ) -> None:
        self.target_rgb = tuple(int(c) for c in target_rgb)
        self.tolerance = max(1, int(tolerance))
        self.min_area = max(1, int(min_area))
        self._last_pos: tuple[float, float] | None = None
        self._last_ts: float | None = None

    def reset(self) -> None:
        self._last_pos = None
        self._last_ts = None

    def detect(self, frame: Any, width: int, height: int, *, timestamp: float | None = None) -> TrackedTarget | None:
        ts = time.monotonic() if timestamp is None else float(timestamp)
        result = self._detect_cv2(frame) if (cv2 is not None and np is not None and hasattr(frame, "shape")) else None
        if result is None:
            result = self._detect_python(frame, int(width), int(height))
        if result is None:
            self._last_pos = None
            self._last_ts = ts
            return None

        cx, cy, area, bbox = result
        vx = 0.0
        vy = 0.0
        if self._last_pos is not None and self._last_ts is not None:
            dt = max(1e-4, ts - self._last_ts)
            vx = (cx - self._last_pos[0]) / dt
            vy = (cy - self._last_pos[1]) / dt

        self._last_pos = (cx, cy)
        self._last_ts = ts
        conf = min(1.0, area / max(1.0, float(self.min_area) * 4.0))
        return TrackedTarget(cx=cx, cy=cy, area=area, bbox=bbox, vx=vx, vy=vy, confidence=conf)

    def _detect_cv2(self, frame: Any) -> tuple[float, float, int, tuple[int, int, int, int]] | None:
        assert np is not None and cv2 is not None
        r, g, b = self.target_rgb
        tol = self.tolerance
        lower = np.array([max(0, r - tol), max(0, g - tol), max(0, b - tol)], dtype=np.uint8)
        upper = np.array([min(255, r + tol), min(255, g + tol), min(255, b + tol)], dtype=np.uint8)
        mask = cv2.inRange(frame, lower, upper)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return None
        largest = max(contours, key=cv2.contourArea)
        area = int(cv2.contourArea(largest))
        if area < self.min_area:
            return None
        x, y, w, h = cv2.boundingRect(largest)
        moments = cv2.moments(largest)
        if moments["m00"] > 0:
            cx = float(moments["m10"] / moments["m00"])
            cy = float(moments["m01"] / moments["m00"])
        else:
            cx = x + w / 2.0
            cy = y + h / 2.0
        return (cx, cy, area, (int(x), int(y), int(w), int(h)))

    def _detect_python(self, frame: Any, width: int, height: int) -> tuple[float, float, int, tuple[int, int, int, int]] | None:
        tr, tg, tb = self.target_rgb
        tol = self.tolerance

        sum_x = 0
        sum_y = 0
        count = 0
        min_x, min_y = width, height
        max_x, max_y = -1, -1

        def _hit(r: int, g: int, b: int) -> bool:
            return abs(r - tr) <= tol and abs(g - tg) <= tol and abs(b - tb) <= tol

        if isinstance(frame, (bytes, bytearray, memoryview)):
            buf = memoryview(frame)
            expected = width * height * 3
            if len(buf) < expected:
                return None
            idx = 0
            for y in range(height):
                for x in range(width):
                    if _hit(buf[idx], buf[idx + 1], buf[idx + 2]):
                        sum_x += x
                        sum_y += y
                        count += 1
                        if x < min_x:
                            min_x = x
                        if x > max_x:
                            max_x = x
                        if y < min_y:
                            min_y = y
                        if y > max_y:
                            max_y = y
                    idx += 3
        else:
            # Sequência 2D (height x width x 3) — listas/tuplas/ndarray sem cv2
            for y in range(min(height, len(frame))):
                row = frame[y]
                for x in range(min(width, len(row))):
                    px = row[x]
                    if _hit(int(px[0]), int(px[1]), int(px[2])):
                        sum_x += x
                        sum_y += y
                        count += 1
                        if x < min_x:
                            min_x = x
                        if x > max_x:
                            max_x = x
                        if y < min_y:
                            min_y = y
                        if y > max_y:
                            max_y = y

        if count < self.min_area:
            return None
        cx = sum_x / float(count)
        cy = sum_y / float(count)
        bbox = (min_x, min_y, max(1, max_x - min_x + 1), max(1, max_y - min_y + 1))
        return (cx, cy, count, bbox)


class SafetyGuard:
    """Portão de segurança do loop reativo (Shield, cancel, failsafe e user-override)."""

    def __init__(
        self,
        *,
        config: Any | None = None,
        cancel_token: threading.Event | Callable[[], bool] | None = None,
        failsafe_checker: Callable[[], bool] | None = None,
        cursor_provider: Callable[[], tuple[int, int] | None] | None = None,
        override_threshold_px: int = 35,
    ) -> None:
        self.config = config
        self.cancel_token = cancel_token
        self.failsafe_checker = failsafe_checker
        self.cursor_provider = cursor_provider
        self.override_threshold_px = max(5, int(override_threshold_px))
        self._last_expected: tuple[int, int] | None = None

    def set_expected_cursor(self, pos: tuple[int, int] | None) -> None:
        self._last_expected = pos

    def check_stop_reason(self) -> str | None:
        # 1) Cancel token explícito
        if self.cancel_token is not None:
            if isinstance(self.cancel_token, threading.Event):
                if self.cancel_token.is_set():
                    return "cancelled"
            elif callable(self.cancel_token) and bool(self.cancel_token()):
                return "cancelled"

        # 2) Screen Shield lógico ativo
        if self.config is not None:
            try:
                if screen_shield_ativo(self.config):
                    return "screen_shield_active"
            except Exception:  # noqa: BLE001
                pass

        # 3) Failsafe externo (hotkey/canto da tela)
        if self.failsafe_checker is not None:
            try:
                if bool(self.failsafe_checker()):
                    return "failsafe_triggered"
            except Exception:  # noqa: BLE001
                return "failsafe_error"

        # 4) User-override: usuário moveu o mouse físico além do limiar esperado
        if self.cursor_provider is not None and self._last_expected is not None:
            atual = self.cursor_provider()
            if atual is not None:
                dx = atual[0] - self._last_expected[0]
                dy = atual[1] - self._last_expected[1]
                if math.hypot(dx, dy) > self.override_threshold_px:
                    return "user_override"

        return None


class ReactiveControlEngine:
    """Executa tracking e micro-ajustes em alta frequência sem chamar LLM no loop."""

    def __init__(
        self,
        streamer: Any,
        driver: LowLevelInputDriver,
        *,
        tracker: ROITracker | None = None,
        safety_guard: SafetyGuard | None = None,
        target_fps: float = 30.0,
        gain: float = 0.65,
        deadzone_px: float = 2.0,
        prediction_s: float = 0.0,
        strategy_updater: Callable[[TrackedTarget | None, ReactiveStats], Mapping[str, Any] | None] | None = None,
        strategy_interval_s: float = 0.5,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.streamer = streamer
        self.driver = driver
        self.tracker = tracker or ROITracker()
        self.safety_guard = safety_guard or SafetyGuard(cursor_provider=driver.cursor_pos)
        self.target_fps = max(1.0, min(120.0, float(target_fps)))
        self.gain = max(0.05, min(2.0, float(gain)))
        self.deadzone_px = max(0.0, float(deadzone_px))
        self.prediction_s = max(0.0, min(0.2, float(prediction_s)))
        self.strategy_updater = strategy_updater
        self.strategy_interval_s = max(0.05, float(strategy_interval_s))
        self._sleep = sleep_fn
        self._clock = clock_fn

    def run(
        self,
        roi: ROI | Sequence[int] | Mapping[str, int] | None = None,
        *,
        duration_s: float = 2.0,
        max_frames: int | None = None,
        hold_key: str | int | None = None,
        on_target: Callable[[TrackedTarget, tuple[int, int]], None] | None = None,
    ) -> ReactiveStats:
        """Executa o loop reativo e **sempre** solta teclas/botões ao sair."""
        stats = ReactiveStats()
        frame_budget_s = 1.0 / self.target_fps
        roi_arg: Any = roi.to_rect() if isinstance(roi, ROI) else roi
        t_start = self._clock()
        t_deadline = t_start + max(0.01, float(duration_s))
        last_strategy_at = t_start

        # Sincroniza expectativa inicial do cursor para detectar user-override real
        self.safety_guard.set_expected_cursor(self.driver.cursor_pos())

        try:
            if hold_key is not None:
                self.driver.key_down(hold_key)

            while True:
                stop_reason = self.safety_guard.check_stop_reason()
                if stop_reason is not None:
                    stats.stop_reason = stop_reason
                    break

                now = self._clock()
                if now >= t_deadline:
                    stats.stop_reason = "duration_reached"
                    break
                if max_frames is not None and stats.frames_processed >= max_frames:
                    stats.stop_reason = "max_frames_reached"
                    break

                t_frame = now
                raw_frame, width, height, rect = self.streamer.grab_raw_frame(roi_arg)
                stats.frames_processed += 1

                stop_mid = self.safety_guard.check_stop_reason()
                if stop_mid is not None:
                    stats.stop_reason = stop_mid
                    break

                target = self.tracker.detect(raw_frame, width, height, timestamp=t_frame)
                if target is not None:
                    stats.targets_detected += 1
                    stats.history.append((round(target.cx, 2), round(target.cy, 2)))

                    center_x = width / 2.0
                    center_y = height / 2.0
                    pred_x = target.cx + target.vx * self.prediction_s
                    pred_y = target.cy + target.vy * self.prediction_s
                    err_x = pred_x - center_x
                    err_y = pred_y - center_y

                    if math.hypot(err_x, err_y) > self.deadzone_px:
                        dx = int(round(err_x * self.gain))
                        dy = int(round(err_y * self.gain))
                        if dx != 0 or dy != 0:
                            moved = self.driver.move_rel(dx, dy)
                            stats.moves_issued += 1
                            self.safety_guard.set_expected_cursor(self.driver.snapshot().last_expected_pos)
                            if on_target is not None:
                                on_target(target, moved)

                # Atualização estratégica opcional (fora da cadência crítica por frame)
                if self.strategy_updater is not None and (t_frame - last_strategy_at) >= self.strategy_interval_s:
                    last_strategy_at = t_frame
                    stats.strategy_updates += 1
                    self.strategy_updater(target, stats)

                # Verifica cancel/override antes de dormir para parar em < 100 ms
                stop_after = self.safety_guard.check_stop_reason()
                if stop_after is not None:
                    stats.stop_reason = stop_after
                    break

                spent = self._clock() - t_frame
                remaining = frame_budget_s - spent
                if remaining > 0:
                    self._sleep(remaining)
        except Exception as exc:
            stats.stop_reason = f"error:{type(exc).__name__}"
            log.warning("Loop reativo interrompido com erro: %s", exc)
            raise
        finally:
            stats.released_inputs = self.driver.release_all()
            stats.elapsed_s = max(1e-6, self._clock() - t_start)
            stats.effective_fps = stats.frames_processed / stats.elapsed_s

        return stats
