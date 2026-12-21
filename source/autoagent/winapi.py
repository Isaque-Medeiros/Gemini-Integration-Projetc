"""Acesso rápido à API Win32 para janelas.

Por que existe: enumerar janelas com ``pywinauto.Desktop().windows()`` custa
~0,5–1 s (monta um wrapper UIA por janela). O mesmo dado, via ``EnumWindows``,
sai em ~5 ms — duas ordens de grandeza de diferença num caminho que roda a cada
passo do agente.

Aqui ficam apenas primitivas baratas e sem estado. Quem precisa da árvore de
controles (UIA) continua usando ``pywinauto`` sobre o ``handle`` devolvido.
"""

from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes
from typing import Any

SOLO_WINDOWS = os.name == "nt"

# Constantes Win32
SW_RESTORE = 9
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
VK_MENU = 0x12
KEYEVENTF_KEYUP = 0x0002

_user32 = ctypes.WinDLL("user32", use_last_error=True) if SOLO_WINDOWS else None


class _Cache:
    """Cache com TTL para enumerações repetidas dentro do mesmo passo."""

    def __init__(self, ttl: float = 0.4) -> None:
        self.ttl = ttl
        self._dados: list[dict[str, Any]] = []
        self._quando = 0.0

    def obter(self) -> list[dict[str, Any]]:
        agora = time.monotonic()
        if agora - self._quando > self.ttl:
            self._dados = listar_janelas()
            self._quando = agora
        return [dict(j) for j in self._dados]

    def invalidar(self) -> None:
        self._quando = 0.0


_cache = _Cache()


def listar_janelas(*, incluir_invisiveis: bool = False) -> list[dict[str, Any]]:
    """Janelas de nível superior, do jeito rápido.

    Devolve dicts no mesmo formato usado pelo ``desktop_jarvis``:
    ``titulo``, ``classe``, ``pid``, ``handle``, ``rect``, ``visivel``,
    ``minimizada``.
    """
    if not SOLO_WINDOWS:  # pragma: no cover
        return []

    resultados: list[dict[str, Any]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)  # type: ignore[attr-defined]
    def _callback(hwnd: int, _lparam: int) -> bool:
        try:
            visivel = bool(_user32.IsWindowVisible(hwnd))
            if not visivel and not incluir_invisiveis:
                return True

            exstyle = _user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if exstyle & (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE):
                return True  # barras flutuantes, tooltips, etc.

            tamanho = _user32.GetWindowTextLengthW(hwnd)
            if tamanho <= 0 and not incluir_invisiveis:
                return True
            buffer = ctypes.create_unicode_buffer(tamanho + 1)
            _user32.GetWindowTextW(hwnd, buffer, tamanho + 1)
            titulo = buffer.value.strip()

            retangulo = wintypes.RECT()
            _user32.GetWindowRect(hwnd, ctypes.byref(retangulo))
            largura = retangulo.right - retangulo.left
            altura = retangulo.bottom - retangulo.top
            if largura <= 0 or altura <= 0:
                return True

            pid = wintypes.DWORD()
            _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

            classe = ctypes.create_unicode_buffer(256)
            _user32.GetClassNameW(hwnd, classe, 256)

            resultados.append(
                {
                    "titulo": titulo or "(sem título)",
                    "classe": classe.value,
                    "pid": int(pid.value),
                    "handle": int(hwnd),
                    "rect": (retangulo.left, retangulo.top, largura, altura),
                    "visivel": visivel,
                    "minimizada": bool(_user32.IsIconic(hwnd)),
                }
            )
        except Exception:  # noqa: BLE001 - janela pode morrer no meio da enumeração
            pass
        return True

    _user32.EnumWindows(_callback, 0)
    resultados.sort(key=lambda j: (j["titulo"] == "(sem título)", -(j["rect"][2] * j["rect"][3])))
    return resultados


def listar_janelas_cache(ttl: float | None = None) -> list[dict[str, Any]]:
    """Versão cacheada (padrão 0.4 s) — evita reenumerar dentro do mesmo passo."""
    if ttl is not None and ttl != _cache.ttl:
        _cache.ttl = ttl
    return _cache.obter()


def invalidar_cache() -> None:
    _cache.invalidar()


def janela_em_foco() -> dict[str, Any] | None:
    """Janela ativa, com o mesmo formato de ``listar_janelas``."""
    if not SOLO_WINDOWS:
        return None
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return None
    for janela in listar_janelas_cache():
        if janela["handle"] == hwnd:
            return janela
    # Fallback: janela em foco pode não estar na lista (sem título, por exemplo)
    tamanho = _user32.GetWindowTextLengthW(hwnd)
    buffer = ctypes.create_unicode_buffer(tamanho + 1)
    _user32.GetWindowTextW(hwnd, buffer, tamanho + 1)
    retangulo = wintypes.RECT()
    _user32.GetWindowRect(hwnd, ctypes.byref(retangulo))
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return {
        "titulo": buffer.value.strip() or "(sem título)",
        "classe": "",
        "pid": int(pid.value),
        "handle": int(hwnd),
        "rect": (
            retangulo.left,
            retangulo.top,
            retangulo.right - retangulo.left,
            retangulo.bottom - retangulo.top,
        ),
        "visivel": True,
        "minimizada": bool(_user32.IsIconic(hwnd)),
    }


def focar(hwnd: int) -> bool:
    """Traz a janela para frente. Devolve ``True`` se conseguiu.

    ``SetForegroundWindow`` é recusado quando quem chama não está em primeiro
    plano; o truque do Alt (pressionar e soltar) contorna a restrição sem
    precisar de privilégio elevado.
    """
    if not SOLO_WINDOWS:
        return False
    try:
        if _user32.IsIconic(hwnd):
            _user32.ShowWindow(hwnd, SW_RESTORE)
        _user32.BringWindowToTop(hwnd)
        if _user32.SetForegroundWindow(hwnd):
            _cache.invalidar()
            return True

        _user32.keybd_event(VK_MENU, 0, 0, 0)
        ok = bool(_user32.SetForegroundWindow(hwnd))
        _user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
        _cache.invalidar()
        return ok
    except Exception:  # noqa: BLE001
        return False


def encontrar_janela(titulo: str, *, exato: bool = False) -> dict[str, Any] | None:
    """Primeira janela cujo título casa (contém, por padrão)."""
    alvo = (titulo or "").strip().lower()
    if not alvo:
        return None
    for janela in listar_janelas_cache():
        atual = janela["titulo"].lower()
        if (atual == alvo) if exato else (alvo in atual):
            return janela
    return None


# Constantes adicionais para posicionamento e controle de janela
SW_MAXIMIZE = 3
SW_MINIMIZE = 6
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
WM_CLOSE = 0x0010
MONITOR_DEFAULTTONEAREST = 2
SM_CXSCREEN = 0
SM_CYSCREEN = 1


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def monitor_trabalho_rect(hwnd: int | None = None) -> tuple[int, int, int, int]:
    """Retorna ``(x, y, largura, altura)`` da área útil do monitor (sem barra de tarefas)."""
    if not SOLO_WINDOWS:
        return (0, 0, 1920, 1040)
    try:
        target = int(hwnd or _user32.GetForegroundWindow() or 0)
        hmon = _user32.MonitorFromWindow(target, MONITOR_DEFAULTTONEAREST)
        if hmon:
            info = _MONITORINFO()
            info.cbSize = ctypes.sizeof(_MONITORINFO)
            if _user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
                rc = info.rcWork
                w = max(200, int(rc.right - rc.left))
                h = max(200, int(rc.bottom - rc.top))
                return (int(rc.left), int(rc.top), w, h)
    except Exception:  # noqa: BLE001
        pass
    try:
        sw = int(_user32.GetSystemMetrics(SM_CXSCREEN) or 1920)
        sh = int(_user32.GetSystemMetrics(SM_CYSCREEN) or 1080)
        return (0, 0, sw, max(200, sh - 40))
    except Exception:  # noqa: BLE001
        return (0, 0, 1920, 1040)


def mover_redimensionar(hwnd: int, x: int, y: int, largura: int, altura: int) -> bool:
    """Move e redimensiona a janela para o retângulo informado."""
    if not SOLO_WINDOWS or not hwnd:
        return False
    try:
        if _user32.IsIconic(hwnd) or _user32.IsZoomed(hwnd):
            _user32.ShowWindow(hwnd, SW_RESTORE)
        ok = bool(
            _user32.SetWindowPos(
                int(hwnd),
                0,
                int(x),
                int(y),
                max(120, int(largura)),
                max(120, int(altura)),
                SWP_NOZORDER | SWP_NOACTIVATE,
            )
        )
        _cache.invalidar()
        return ok
    except Exception:  # noqa: BLE001
        return False


def encaixar_janela(hwnd: int, lado: str = "left") -> bool:
    """Encaixa a janela na metade ``left``, ``right``, ``top`` ou ``bottom`` do monitor."""
    if not SOLO_WINDOWS or not hwnd:
        return False
    mx, my, mw, mh = monitor_trabalho_rect(hwnd)
    op = (lado or "left").strip().lower()
    if op == "left":
        return mover_redimensionar(hwnd, mx, my, mw // 2, mh) and focar(hwnd)
    if op == "right":
        half = mw // 2
        return mover_redimensionar(hwnd, mx + half, my, mw - half, mh) and focar(hwnd)
    if op == "top":
        return mover_redimensionar(hwnd, mx, my, mw, mh // 2) and focar(hwnd)
    if op == "bottom":
        half_h = mh // 2
        return mover_redimensionar(hwnd, mx, my + half_h, mw, mh - half_h) and focar(hwnd)
    return False


def maximizar_janela(hwnd: int) -> bool:
    if not SOLO_WINDOWS or not hwnd:
        return False
    try:
        focar(hwnd)
        ok = bool(_user32.ShowWindow(int(hwnd), SW_MAXIMIZE))
        _cache.invalidar()
        return ok
    except Exception:  # noqa: BLE001
        return False


def minimizar_janela(hwnd: int) -> bool:
    if not SOLO_WINDOWS or not hwnd:
        return False
    try:
        ok = bool(_user32.ShowWindow(int(hwnd), SW_MINIMIZE))
        _cache.invalidar()
        return ok
    except Exception:  # noqa: BLE001
        return False


def fechar_janela(hwnd: int) -> bool:
    """Solicita fechamento gracioso da janela via ``WM_CLOSE``."""
    if not SOLO_WINDOWS or not hwnd:
        return False
    try:
        ok = bool(_user32.PostMessageW(int(hwnd), WM_CLOSE, 0, 0))
        _cache.invalidar()
        return ok
    except Exception:  # noqa: BLE001
        return False


def cursor_pos() -> tuple[int, int] | None:
    """Posição física atual do cursor ``(x, y)`` via Win32 ``GetCursorPos``."""
    if not SOLO_WINDOWS or _user32 is None:
        return None
    try:
        ponto = wintypes.POINT()
        if _user32.GetCursorPos(ctypes.byref(ponto)):
            return (int(ponto.x), int(ponto.y))
        return None
    except Exception:  # noqa: BLE001
        return None

