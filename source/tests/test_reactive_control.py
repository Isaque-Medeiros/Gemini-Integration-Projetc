"""Testes unitários da Fase 1 (controle rápido de PC/mouse, app launcher e loop reativo)."""

from __future__ import annotations

import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from autoagent.app_launcher import AppLauncherError, AppLauncherIndex, validar_alvo_app
from autoagent.coordinates import MonitorInfo, ScreenGeometry
from autoagent.input_driver import SCANCODES, LowLevelInputDriver
from autoagent.reactive_loop import ROI, ReactiveControlEngine, ROITracker, SafetyGuard
from autoagent.stream_server import ScreenStreamer


class _FakeInputBackend:
    """Backend em memória para testar SendInput/rate limit/release sem OS real."""

    def __init__(self, initial_pos: tuple[int, int] = (500, 500)) -> None:
        self.pos = list(initial_pos)
        self.events: list[tuple] = []
        self.held_keys: set[int] = set()
        self.held_buttons: set[str] = set()
        self.override_pos: tuple[int, int] | None = None

    def move_abs(self, x: int, y: int) -> None:
        self.pos = [int(x), int(y)]
        self.events.append(("move_abs", int(x), int(y)))

    def move_rel(self, dx: int, dy: int) -> None:
        self.pos[0] += int(dx)
        self.pos[1] += int(dy)
        self.events.append(("move_rel", int(dx), int(dy)))

    def mouse_button(self, button: str, pressed: bool) -> None:
        self.events.append(("mouse_button", button, pressed))
        if pressed:
            self.held_buttons.add(button)
        else:
            self.held_buttons.discard(button)

    def key_scancode(self, code: int, pressed: bool) -> None:
        self.events.append(("key", int(code), bool(pressed)))
        if pressed:
            self.held_keys.add(int(code))
        else:
            self.held_keys.discard(int(code))

    def cursor_pos(self) -> tuple[int, int]:
        if self.override_pos is not None:
            return self.override_pos
        return (self.pos[0], self.pos[1])


def _fake_geom(width: int = 1920, height: int = 1080) -> ScreenGeometry:
    return ScreenGeometry(
        monitors=[MonitorInfo(index=1, left=0, top=0, width=width, height=height, scale=1.0, is_primary=True)]
    )


def _make_rgb_bytes(width: int, height: int, target_x: int, target_y: int, radius: int = 2) -> bytes:
    buf = bytearray(width * height * 3)
    for y in range(max(0, target_y - radius), min(height, target_y + radius + 1)):
        for x in range(max(0, target_x - radius), min(width, target_x + radius + 1)):
            idx = (y * width + x) * 3
            buf[idx] = 255  # R
            buf[idx + 1] = 0  # G
            buf[idx + 2] = 0  # B
    return bytes(buf)


def test_app_launcher_pt_br_alias_and_speed() -> None:
    launched: list[list[str]] = []
    with tempfile.TemporaryDirectory() as tmp:
        shortcut_dir = Path(tmp)
        (shortcut_dir / "Spotify.lnk").write_text("", encoding="utf-8")

        launcher = AppLauncherIndex(
            shortcut_dirs=[shortcut_dir],
            registry_provider=lambda: {"chrome.exe": r"C:\Apps\chrome.exe"},
            which_fn=lambda name: f"/usr/bin/{name}" if name in {"notepad.exe", "code.exe"} else None,
            popen_fn=lambda cmd, **_kw: launched.append(list(cmd)),
            startfile_fn=lambda path: launched.append([path]),
        )
        t0 = time.perf_counter()
        res_alias = launcher.abrir("navegador")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert res_alias["ok"] is True
        assert res_alias["target"] == r"C:\Apps\chrome.exe"
        assert elapsed_ms < 150.0, f"Abertura muito lenta: {elapsed_ms:.1f} ms"

        res_lnk = launcher.abrir("spotify")
        assert res_lnk["source"] == "shortcut"
        assert launched[-1] == [str(shortcut_dir / "Spotify.lnk")]

        res_code = launcher.abrir("vs code")
        assert res_code["ok"] is True
        assert "code.exe" in res_code["target"]

        res_cfg = launcher.abrir("configurações", dry_run=True)
        assert res_cfg["source"] == "uri"
        assert res_cfg["target"] == "ms-settings:"


def test_app_launcher_anti_injection() -> None:
    launcher = AppLauncherIndex(
        shortcut_dirs=[],
        registry_provider=lambda: {},
        which_fn=lambda _name: None,
        popen_fn=lambda *_a, **_kw: None,
    )
    for malicioso in ("notepad.exe && whoami", "calc; rm -rf /", "a|b", "$(id)", "../../etc/passwd", "   "):
        try:
            validar_alvo_app(malicioso)
            raise AssertionError(f"Deveria ter rejeitado: {malicioso!r}")
        except AppLauncherError:
            pass
        try:
            launcher.abrir(malicioso)
            raise AssertionError(f"abrir() deveria ter rejeitado: {malicioso!r}")
        except AppLauncherError:
            pass


def test_input_driver_move_rel_rate_limit_and_release_on_exception() -> None:
    backend = _FakeInputBackend()
    sleeps: list[float] = []
    now = [100.0]

    def fake_clock() -> float:
        return now[0]

    def fake_sleep(dt: float) -> None:
        sleeps.append(dt)
        now[0] += dt

    driver = LowLevelInputDriver(
        backend=backend,
        min_interval_s=0.01,
        max_step_px=120,
        sleep_fn=fake_sleep,
        clock_fn=fake_clock,
    )
    # Clamp de delta acima de max_step_px
    assert driver.move_rel(500, -250) == (120, -120)
    assert backend.pos == [620, 380]

    # Rate limit acionado na chamada imediata seguinte
    driver.move_rel(10, 5)
    assert any(s > 0 for s in sleeps)

    # Garantia de release_all em exceção
    try:
        with driver:
            driver.key_down("w")
            driver.key_down("shift")
            driver.mouse_down("left")
            assert SCANCODES["w"] in backend.held_keys
            assert SCANCODES["shift"] in backend.held_keys
            assert "left" in backend.held_buttons
            raise RuntimeError("falha simulada no meio do jogo")
    except RuntimeError:
        pass

    assert backend.held_keys == set()
    assert backend.held_buttons == set()
    snap = driver.snapshot()
    assert snap.held_scancodes == frozenset()
    assert snap.held_buttons == frozenset()


def test_input_driver_hold_key_releases_on_error() -> None:
    backend = _FakeInputBackend()

    def boom_sleep(_dt: float) -> None:
        raise KeyboardInterrupt("cancelado")

    driver = LowLevelInputDriver(backend=backend, min_interval_s=0.0, sleep_fn=boom_sleep)
    try:
        driver.hold_key("space", 0.5)
        raise AssertionError("Deveria propagar KeyboardInterrupt")
    except KeyboardInterrupt:
        pass
    assert backend.held_keys == set()
    assert backend.events[-1] == ("key", SCANCODES["space"], False)


def test_stream_server_grab_raw_frame_roi_clip_and_dxcam_fallback() -> None:
    captured_rects: list[dict[str, int]] = []

    def fake_capture(rect: dict[str, int]):
        captured_rects.append(dict(rect))
        return _make_rgb_bytes(rect["width"], rect["height"], 2, 2, radius=1), rect["width"], rect["height"]

    cfg = SimpleNamespace(stream_fps=12, stream_scale=0.75, stream_quality=70, stream_remote_control=False)
    streamer = ScreenStreamer(cfg, capture_fn=fake_capture, geometry_provider=_fake_geom)
    raw, w, h, rect = streamer.grab_raw_frame((1850, 1000, 200, 200))
    assert rect == {"left": 1850, "top": 1000, "width": 70, "height": 80}
    assert (w, h) == (70, 80)
    assert len(raw) == 70 * 80 * 3
    assert captured_rects == [rect]

    # Testa fallback automático dxcam -> mss
    import autoagent.stream_server as ss

    class _BrokenDxcam:
        name = "dxcam"

        def __init__(self) -> None:
            self.closed = False

        def grab_rgb(self, _rect):
            raise RuntimeError("dxcam perdeu surface")

        def close(self) -> None:
            self.closed = True

    class _HealthyMss:
        name = "mss"

        def grab_rgb(self, rect):
            return b"\x00" * (rect["width"] * rect["height"] * 3), rect["width"], rect["height"]

        def close(self) -> None:
            pass

    orig_mss = ss._MssCaptureBackend
    try:
        ss._MssCaptureBackend = _HealthyMss  # type: ignore[assignment]
        streamer2 = ScreenStreamer(cfg, geometry_provider=_fake_geom)
        broken = _BrokenDxcam()
        streamer2._backend = broken
        streamer2._backend_name = "dxcam"
        _raw2, w2, h2, _rect2 = streamer2.grab_raw_frame((10, 10, 20, 15))
        assert broken.closed is True
        assert streamer2._backend_name == "mss"
        assert (w2, h2) == (20, 15)
    finally:
        ss._MssCaptureBackend = orig_mss  # type: ignore[assignment]


def test_reactive_loop_tracks_moving_target_at_20fps_plus_zero_llm() -> None:
    width, height = 64, 48
    frame_idx = [0]

    def fake_capture(rect: dict[str, int]):
        i = frame_idx[0]
        frame_idx[0] += 1
        # Alvo se deslocando horizontalmente através do ROI
        tx = 8 + (i * 2) % (width - 16)
        ty = height // 2
        return _make_rgb_bytes(rect["width"], rect["height"], tx, ty, radius=2), rect["width"], rect["height"]

    cfg = SimpleNamespace(stream_fps=30, stream_scale=1.0, stream_quality=70, stream_remote_control=False)
    streamer = ScreenStreamer(cfg, capture_fn=fake_capture, geometry_provider=_fake_geom)
    backend = _FakeInputBackend()
    driver = LowLevelInputDriver(backend=backend, min_interval_s=0.0)
    tracker = ROITracker(target_rgb=(255, 0, 0), tolerance=30, min_area=4)

    engine = ReactiveControlEngine(
        streamer,
        driver,
        tracker=tracker,
        safety_guard=SafetyGuard(cursor_provider=driver.cursor_pos, override_threshold_px=200),
        target_fps=30.0,
        gain=0.6,
        deadzone_px=1.0,
    )
    stats = engine.run(ROI(0, 0, width, height), duration_s=0.5, max_frames=12, hold_key="w")
    assert stats.frames_processed == 12
    assert stats.targets_detected >= 10
    assert stats.moves_issued >= 8
    assert stats.llm_calls_in_fast_loop == 0
    assert stats.effective_fps >= 20.0, f"FPS efetivo abaixo do mínimo: {stats.effective_fps:.1f}"
    assert backend.held_keys == set()
    assert stats.released_inputs >= 1


def test_reactive_loop_user_override_and_cancel_stop_fast() -> None:
    width, height = 40, 30
    frame_n = [0]
    cfg = SimpleNamespace(stream_fps=30, stream_scale=1.0, stream_quality=70, stream_remote_control=False)

    def fake_capture(rect: dict[str, int]):
        frame_n[0] += 1
        return _make_rgb_bytes(rect["width"], rect["height"], 30, 15, radius=2), rect["width"], rect["height"]

    # 1) User-override físico do mouse
    backend = _FakeInputBackend(initial_pos=(100, 100))

    def fake_capture_override(rect: dict[str, int]):
        frame_n[0] += 1
        if frame_n[0] >= 3:
            # Simula usuário puxando o mouse físico 200px para longe
            backend.override_pos = (450, 450)
        return _make_rgb_bytes(rect["width"], rect["height"], 30, 15, radius=2), rect["width"], rect["height"]

    streamer = ScreenStreamer(cfg, capture_fn=fake_capture_override, geometry_provider=_fake_geom)
    driver = LowLevelInputDriver(backend=backend, min_interval_s=0.0)
    engine = ReactiveControlEngine(
        streamer,
        driver,
        tracker=ROITracker(target_rgb=(255, 0, 0), tolerance=30),
        safety_guard=SafetyGuard(cursor_provider=driver.cursor_pos, override_threshold_px=35),
        target_fps=40.0,
    )
    t0 = time.perf_counter()
    stats = engine.run(ROI(0, 0, width, height), duration_s=5.0, hold_key="shift")
    stop_ms = (time.perf_counter() - t0) * 1000.0
    assert stats.stop_reason == "user_override"
    assert stop_ms < 250.0
    assert backend.held_keys == set()

    # 2) Cancel token interrompe em < 100 ms e libera teclas
    cancel_evt = threading.Event()
    backend2 = _FakeInputBackend()
    streamer2 = ScreenStreamer(cfg, capture_fn=fake_capture, geometry_provider=_fake_geom)
    driver2 = LowLevelInputDriver(backend=backend2, min_interval_s=0.0)
    engine2 = ReactiveControlEngine(
        streamer2,
        driver2,
        tracker=ROITracker(target_rgb=(255, 0, 0), tolerance=30),
        safety_guard=SafetyGuard(cancel_token=cancel_evt, cursor_provider=driver2.cursor_pos),
        target_fps=40.0,
    )
    timer = threading.Timer(0.03, cancel_evt.set)
    timer.start()
    try:
        t1 = time.perf_counter()
        stats2 = engine2.run(ROI(0, 0, width, height), duration_s=5.0, hold_key="w")
        cancel_elapsed_ms = (time.perf_counter() - t1) * 1000.0
    finally:
        timer.cancel()
    assert stats2.stop_reason == "cancelled"
    assert cancel_elapsed_ms < 100.0, f"Cancelamento demorou {cancel_elapsed_ms:.1f} ms"
    assert backend2.held_keys == set()


def test_safety_guard_respects_screen_shield() -> None:
    import autoagent.reactive_loop as rl

    orig = rl.screen_shield_ativo
    try:
        rl.screen_shield_ativo = lambda _cfg: True  # type: ignore[assignment]
        guard = SafetyGuard(config=object())
        assert guard.check_stop_reason() == "screen_shield_active"
    finally:
        rl.screen_shield_ativo = orig  # type: ignore[assignment]
