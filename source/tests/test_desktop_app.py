from __future__ import annotations

import os
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

from autoagent.settings_store import accept_onboarding_consent, load_settings
import desktop_app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_desktop_app_migrates_env_without_name_error_and_serves_health(monkeypatch, tmp_path: Path):
    install_dir = tmp_path / "install"
    data_dir = tmp_path / "data"
    install_dir.mkdir(parents=True)
    data_dir.mkdir(parents=True)

    (install_dir / ".env").write_text(
        "DEFAULT_MODEL=gemini-flash\nINBOX_ENABLED=true\nINBOX_HOST=127.0.0.1\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("CLIMO_INSTALL_DIR", str(install_dir))
    monkeypatch.setenv("CLIMO_DATA_DIR", str(data_dir))
    monkeypatch.delenv("DEFAULT_MODEL", raising=False)
    monkeypatch.delenv("INBOX_TOKEN", raising=False)
    monkeypatch.setitem(sys.modules, "pystray", None)

    accept_onboarding_consent(data_dir)
    port = _free_port()

    orig_is_alive = desktop_app._is_server_alive
    errors: list[BaseException] = []

    def _run_headless():
        try:
            desktop_app.main(["--headless", "--skip-onboarding", "--port", str(port)])
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    # Rodar com fallback sem pystray não deve falhar por NameError ('os')
    # e deve responder /health antes de encerrarmos a thread de teste.
    old_sleep = time.sleep
    ticks = {"count": 0}

    def _limited_sleep(sec: float):
        ticks["count"] += 1
        if ticks["count"] > 6:
            raise KeyboardInterrupt()
        old_sleep(min(sec, 0.1))

    monkeypatch.setattr(time, "sleep", _limited_sleep)

    t = threading.Thread(target=_run_headless, daemon=True)
    t.start()

    alive = False
    for _ in range(30):
        if orig_is_alive(port):
            alive = True
            break
        old_sleep(0.1)

    t.join(timeout=3.0)

    assert not errors, f"desktop_app.main falhou: {errors!r}"
    assert alive is True
    saved = load_settings(data_dir)
    assert saved.get("default_model") == "gemini-flash"


def test_report_fatal_error_writes_boot_log(monkeypatch, tmp_path: Path):
    data_dir = tmp_path / "climo_data"
    monkeypatch.setenv("CLIMO_DATA_DIR", str(data_dir))

    try:
        raise RuntimeError("falha simulada de boot")
    except RuntimeError as exc:
        desktop_app._report_fatal_error(exc, headless=True)

    boot_log = data_dir / "logs" / "boot.log"
    assert boot_log.is_file()
    content = boot_log.read_text(encoding="utf-8")
    assert "falha simulada de boot" in content


def test_open_control_window_non_main_thread_uses_browser_fallback(monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(desktop_app, "_wait_local_health", lambda _u, timeout_s=3.0: None)
    monkeypatch.setattr(desktop_app, "_open_url_in_browser", lambda u: opened.append(u) or True)

    res: list[bool] = []
    t = threading.Thread(target=lambda: res.append(desktop_app.open_control_window("http://127.0.0.1:8787/?token=abc")))
    t.start()
    t.join(timeout=2.0)

    assert opened == ["http://127.0.0.1:8787/?token=abc"]
    assert res == [False]
