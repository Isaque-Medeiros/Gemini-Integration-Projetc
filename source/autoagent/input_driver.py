"""Driver de input de baixa latência baseado em Win32 ``SendInput``.

Oferece movimento absoluto/relativo (``move_rel(dx, dy)``), envio de scancode
(compatível com jogos DirectX/RawInput), ``hold_key`` seguro e garantia de
soltar todas as teclas e botões mantidos pressionados em ``finally`` ou via
context manager. Possui fallback para ``pyautogui`` ou backend injetável em
testes.
"""

from __future__ import annotations

import ctypes
import os
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator, Protocol

from . import winapi
from .logging_setup import get_logger

log = get_logger("input_driver")

SOLO_WINDOWS = os.name == "nt"

# Constantes Win32 SendInput
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

# Scancodes PS/2 Set 1 (mais compatíveis com jogos e aplicativos fullscreen)
SCANCODES: dict[str, int] = {
    "esc": 0x01,
    "escape": 0x01,
    "1": 0x02, "2": 0x03, "3": 0x04, "4": 0x05, "5": 0x06,
    "6": 0x07, "7": 0x08, "8": 0x09, "9": 0x0A, "0": 0x0B,
    "tab": 0x0F,
    "q": 0x10, "w": 0x11, "e": 0x12, "r": 0x13, "t": 0x14,
    "y": 0x15, "u": 0x16, "i": 0x17, "o": 0x18, "p": 0x19,
    "enter": 0x1C, "return": 0x1C,
    "ctrl": 0x1D, "lctrl": 0x1D,
    "a": 0x1E, "s": 0x1F, "d": 0x20, "f": 0x21, "g": 0x22,
    "h": 0x23, "j": 0x24, "k": 0x25, "l": 0x26,
    "shift": 0x2A, "lshift": 0x2A,
    "z": 0x2C, "x": 0x2D, "c": 0x2E, "v": 0x2F, "b": 0x30,
    "n": 0x31, "m": 0x32,
    "rshift": 0x36,
    "alt": 0x38, "lalt": 0x38,
    "space": 0x39, "espaco": 0x39,
    "f1": 0x3B, "f2": 0x3C, "f3": 0x3D, "f4": 0x3E,
    "f5": 0x3F, "f6": 0x40, "f7": 0x41, "f8": 0x42,
    "f9": 0x43, "f10": 0x44, "f11": 0x57, "f12": 0x58,
    "up": 0x48, "cima": 0x48,
    "left": 0x4B, "esquerda": 0x4B,
    "right": 0x4D, "direita": 0x4D,
    "down": 0x50, "baixo": 0x50,
}

EXTENDED_SCANCODES: frozenset[int] = frozenset({0x48, 0x4B, 0x4D, 0x50})

_SCANCODE_TO_KEY: dict[int, str] = {}
for _k, _v in SCANCODES.items():
    _SCANCODE_TO_KEY.setdefault(_v, _k)


class InputDriverError(RuntimeError):
    """Erro do driver de entrada de baixo nível."""


class InputBackend(Protocol):
    def move_abs(self, x: int, y: int) -> None: ...
    def move_rel(self, dx: int, dy: int) -> None: ...
    def mouse_button(self, button: str, pressed: bool) -> None: ...
    def key_scancode(self, code: int, pressed: bool) -> None: ...
    def cursor_pos(self) -> tuple[int, int] | None: ...


# Estruturas ctypes para Win32 SendInput
if SOLO_WINDOWS:
    from ctypes import wintypes

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
        ]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
else:  # pragma: no cover
    _user32 = None


class _Win32SendInputBackend:
    """Backend nativo Windows via ``SendInput``."""

    def __init__(self) -> None:
        if not SOLO_WINDOWS or _user32 is None:
            raise InputDriverError("Backend Win32 SendInput disponível apenas no Windows.")

    def _send(self, inp: Any) -> None:
        sent = _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))
        if sent != 1:
            raise InputDriverError(f"SendInput falhou (GetLastError={ctypes.get_last_error()}).")

    def move_abs(self, x: int, y: int) -> None:
        vx = int(_user32.GetSystemMetrics(76))  # SM_XVIRTUALSCREEN
        vy = int(_user32.GetSystemMetrics(77))  # SM_YVIRTUALSCREEN
        vw = max(1, int(_user32.GetSystemMetrics(78)) - 1)  # SM_CXVIRTUALSCREEN
        vh = max(1, int(_user32.GetSystemMetrics(79)) - 1)  # SM_CYVIRTUALSCREEN
        nx = int(round((x - vx) * 65535.0 / vw))
        ny = int(round((y - vy) * 65535.0 / vh))
        nx = max(0, min(65535, nx))
        ny = max(0, min(65535, ny))
        mi = _MOUSEINPUT(nx, ny, 0, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, 0, None)
        self._send(_INPUT(INPUT_MOUSE, _INPUT_UNION(mi=mi)))

    def move_rel(self, dx: int, dy: int) -> None:
        mi = _MOUSEINPUT(int(dx), int(dy), 0, MOUSEEVENTF_MOVE, 0, None)
        self._send(_INPUT(INPUT_MOUSE, _INPUT_UNION(mi=mi)))

    def mouse_button(self, button: str, pressed: bool) -> None:
        btn = (button or "left").strip().lower()
        flags_map = {
            ("left", True): MOUSEEVENTF_LEFTDOWN,
            ("left", False): MOUSEEVENTF_LEFTUP,
            ("right", True): MOUSEEVENTF_RIGHTDOWN,
            ("right", False): MOUSEEVENTF_RIGHTUP,
            ("middle", True): MOUSEEVENTF_MIDDLEDOWN,
            ("middle", False): MOUSEEVENTF_MIDDLEUP,
        }
        flag = flags_map.get((btn, bool(pressed)))
        if flag is None:
            raise InputDriverError(f"Botão de mouse não suportado: {button!r}")
        mi = _MOUSEINPUT(0, 0, 0, flag, 0, None)
        self._send(_INPUT(INPUT_MOUSE, _INPUT_UNION(mi=mi)))

    def key_scancode(self, code: int, pressed: bool) -> None:
        flags = KEYEVENTF_SCANCODE
        if code in EXTENDED_SCANCODES:
            flags |= KEYEVENTF_EXTENDEDKEY
        if not pressed:
            flags |= KEYEVENTF_KEYUP
        ki = _KEYBDINPUT(0, int(code), flags, 0, None)
        self._send(_INPUT(INPUT_KEYBOARD, _INPUT_UNION(ki=ki)))

    def cursor_pos(self) -> tuple[int, int] | None:
        return winapi.cursor_pos()


class _PyAutoGuiBackend:
    """Fallback cross-platform usando ``pyautogui`` quando disponível."""

    def __init__(self) -> None:
        try:
            import pyautogui  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001
            raise InputDriverError(
                "Nenhum backend de input disponível (nem Win32 SendInput nem pyautogui)."
            ) from exc
        self._pag = pyautogui

    def move_abs(self, x: int, y: int) -> None:
        self._pag.moveTo(int(x), int(y), duration=0)

    def move_rel(self, dx: int, dy: int) -> None:
        self._pag.moveRel(int(dx), int(dy), duration=0)

    def mouse_button(self, button: str, pressed: bool) -> None:
        btn = (button or "left").strip().lower()
        if pressed:
            self._pag.mouseDown(button=btn)
        else:
            self._pag.mouseUp(button=btn)

    def key_scancode(self, code: int, pressed: bool) -> None:
        key = _SCANCODE_TO_KEY.get(int(code))
        if not key:
            raise InputDriverError(f"Scancode sem mapeamento para fallback pyautogui: {hex(code)}")
        if pressed:
            self._pag.keyDown(key)
        else:
            self._pag.keyUp(key)

    def cursor_pos(self) -> tuple[int, int] | None:
        try:
            pos = self._pag.position()
            return (int(pos.x), int(pos.y))
        except Exception:  # noqa: BLE001
            return None


@dataclass
class DriverSnapshot:
    held_scancodes: frozenset[int]
    held_buttons: frozenset[str]
    last_expected_pos: tuple[int, int] | None


class LowLevelInputDriver:
    """Wrapper seguro com rate limit, rastreamento de estado e release garantido."""

    def __init__(
        self,
        *,
        backend: InputBackend | None = None,
        min_interval_s: float = 0.004,
        max_step_px: int = 400,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        if backend is not None:
            self._backend: InputBackend = backend
        elif SOLO_WINDOWS:
            self._backend = _Win32SendInputBackend()
        else:
            self._backend = _PyAutoGuiBackend()

        self.min_interval_s = max(0.0, float(min_interval_s))
        self.max_step_px = max(1, int(max_step_px))
        self._sleep = sleep_fn
        self._clock = clock_fn

        self._lock = threading.RLock()
        self._last_event_at = 0.0
        self._held_scancodes: set[int] = set()
        self._held_buttons: set[str] = set()
        self._last_expected_pos: tuple[int, int] | None = None

    def _rate_limit(self) -> None:
        if self.min_interval_s <= 0:
            return
        now = self._clock()
        delta = self.min_interval_s - (now - self._last_event_at)
        if delta > 0:
            self._sleep(delta)
        self._last_event_at = self._clock()

    def _clamp_delta(self, value: int) -> int:
        return max(-self.max_step_px, min(self.max_step_px, int(value)))

    def snapshot(self) -> DriverSnapshot:
        with self._lock:
            return DriverSnapshot(
                held_scancodes=frozenset(self._held_scancodes),
                held_buttons=frozenset(self._held_buttons),
                last_expected_pos=self._last_expected_pos,
            )

    def cursor_pos(self) -> tuple[int, int] | None:
        return self._backend.cursor_pos()

    def resolve_scancode(self, key_or_code: str | int) -> int:
        if isinstance(key_or_code, int):
            if key_or_code < 0 or key_or_code > 0xFF:
                raise InputDriverError(f"Scancode fora do intervalo: {key_or_code!r}")
            return key_or_code
        nome = (key_or_code or "").strip().lower()
        code = SCANCODES.get(nome)
        if code is None:
            raise InputDriverError(f"Tecla sem scancode conhecido: {key_or_code!r}")
        return code

    def move_abs(self, x: int, y: int) -> None:
        with self._lock:
            self._rate_limit()
            tx, ty = int(x), int(y)
            self._backend.move_abs(tx, ty)
            self._last_expected_pos = (tx, ty)

    def move_rel(self, dx: int, dy: int) -> tuple[int, int]:
        with self._lock:
            self._rate_limit()
            cx = self._clamp_delta(dx)
            cy = self._clamp_delta(dy)
            base = self._last_expected_pos
            if base is None:
                base = self._backend.cursor_pos()
            self._backend.move_rel(cx, cy)
            if base is not None:
                self._last_expected_pos = (base[0] + cx, base[1] + cy)
            return (cx, cy)

    def mouse_down(self, button: str = "left") -> None:
        btn = (button or "left").strip().lower()
        with self._lock:
            self._rate_limit()
            self._backend.mouse_button(btn, True)
            self._held_buttons.add(btn)

    def mouse_up(self, button: str = "left") -> None:
        btn = (button or "left").strip().lower()
        with self._lock:
            try:
                self._backend.mouse_button(btn, False)
            finally:
                self._held_buttons.discard(btn)

    def click(self, button: str = "left", *, hold_s: float = 0.01) -> None:
        self.mouse_down(button)
        try:
            if hold_s > 0:
                self._sleep(min(hold_s, 1.0))
        finally:
            self.mouse_up(button)

    def key_scancode(self, code: int, pressed: bool) -> None:
        sc = self.resolve_scancode(code)
        with self._lock:
            if pressed:
                self._rate_limit()
                self._backend.key_scancode(sc, True)
                self._held_scancodes.add(sc)
            else:
                try:
                    self._backend.key_scancode(sc, False)
                finally:
                    self._held_scancodes.discard(sc)

    def key_down(self, key: str | int) -> int:
        sc = self.resolve_scancode(key)
        self.key_scancode(sc, True)
        return sc

    def key_up(self, key: str | int) -> int:
        sc = self.resolve_scancode(key)
        self.key_scancode(sc, False)
        return sc

    def hold_key(self, key: str | int, duration_s: float, *, max_duration_s: float = 10.0) -> None:
        """Segura ``key`` por ``duration_s`` e garante release no ``finally``."""
        dur = max(0.0, min(float(duration_s), float(max_duration_s)))
        sc = self.resolve_scancode(key)
        self.key_scancode(sc, True)
        try:
            if dur > 0:
                self._sleep(dur)
        finally:
            self.key_scancode(sc, False)

    @contextmanager
    def pressed_key(self, key: str | int) -> Iterator[int]:
        sc = self.resolve_scancode(key)
        self.key_scancode(sc, True)
        try:
            yield sc
        finally:
            self.key_scancode(sc, False)

    def release_all(self) -> int:
        """Solta todas as teclas e botões registrados como pressionados."""
        released = 0
        with self._lock:
            codes = list(self._held_scancodes)
            buttons = list(self._held_buttons)
            self._held_scancodes.clear()
            self._held_buttons.clear()

        for sc in codes:
            try:
                self._backend.key_scancode(sc, False)
                released += 1
            except Exception as exc:  # noqa: BLE001
                log.warning("Falha ao soltar scancode %s: %s", hex(sc), exc)

        for btn in buttons:
            try:
                self._backend.mouse_button(btn, False)
                released += 1
            except Exception as exc:  # noqa: BLE001
                log.warning("Falha ao soltar botão %s: %s", btn, exc)

        return released

    def __enter__(self) -> "LowLevelInputDriver":
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.release_all()
