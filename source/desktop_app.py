"""Casca Desktop Nativa + Bandeja do Sistema (System Tray) do Climo (Fase 7).

Elimina o uso de `.bat` e janelas CMD pretas em instalações Windows/MSIX:
1. Migra `.env` legado (se existir) para ``settings.json`` + Cofre do Windows;
2. Executa o fluxo obrigatório de **Onboarding & Consentimento Explícito** na
   primeira execução (requisito da Microsoft Store);
3. Inicia o ``ControlPlaneService`` localmente com token seguro efêmero/armazenado;
4. Exibe ícone oficial na Bandeja do Sistema (``pystray``) com menu rápido:
   * Abrir Central de Controle (WebView2 / navegador)
   * Pausar/Retomar Agente (Kill Switch)
   * Status dos Modelos
   * Sair
5. Registra atalho global de Failsafe (``Ctrl+Alt+Shift+Esc``) no Windows para
   interromper qualquer automação de mouse/teclado imediatamente.
"""

from __future__ import annotations

import argparse
import ctypes
import secrets
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

from autoagent import __version__
from autoagent.config import Config
from autoagent.logging_setup import get_logger, setup_logging
from autoagent.settings_store import (
    CONSENT_VERSION,
    accept_onboarding_consent,
    get_secret,
    has_onboarding_consent,
    migrate_env_to_settings_and_keyring,
    set_secret,
)
from control_server import CONTROL_UI_DIST, ControlPlaneService, create_fallback_server

log = get_logger("desktop_app")

ONBOARDING_TEXTO_PT = (
    "Bem-vindo ao Climo!\n\n"
    "Antes de iniciar a automação local, confirme que você autoriza o Climo a:\n"
    "1. Operar mouse, teclado, aplicativos e navegador sob suas ordens;\n"
    "2. Capturar tela localmente para visão computacional (SoM) e stream ao vivo na sua Central;\n"
    "3. Usar o microfone apenas quando você ativar o comando de voz;\n"
    "4. Enviar contexto de tela/texto exclusivamente para os provedores de IA que você configurar.\n\n"
    "Você pode interromper qualquer tarefa imediatamente pelo botão Failsafe ou por Ctrl+Alt+Shift+Esc."
)


def _find_free_port(preferred: int = 8787) -> int:
    import socket

    for port in (preferred, 0):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", port))
                return int(s.getsockname()[1])
        except OSError:
            continue
    return 8787


def ensure_control_token(cfg: Config) -> str:
    """Garante token forte salvo no Cofre de Credenciais para a Central local."""
    tok = (cfg.inbox_token or get_secret("INBOX_TOKEN")).strip()
    if tok:
        return tok
    tok = secrets.token_urlsafe(24)
    set_secret("INBOX_TOKEN", tok)
    cfg.inbox_token = tok
    return tok


def show_onboarding_if_needed(cfg: Config, *, force: bool = False) -> bool:
    """Exibe termo de consentimento explícito na primeira execução (exigência Store)."""
    if not force and has_onboarding_consent(cfg.data_dir):
        return True

    # Em Windows nativo usa MessageBox / Tkinter modal sem abrir CMD
    accepted = False
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        accepted = bool(
            messagebox.askyesno(
                f"Climo v{__version__} — Privacidade e Consentimento",
                ONBOARDING_TEXTO_PT + "\n\nDeseja aceitar e continuar?",
                parent=root,
            )
        )
        root.destroy()
    except Exception:
        if sys.stdin and sys.stdin.isatty():
            print("=" * 60)
            print(ONBOARDING_TEXTO_PT)
            print("=" * 60)
            resp = input("Digite 'sim' para aceitar e iniciar o Climo: ").strip().lower()
            accepted = resp in {"s", "sim", "y", "yes"}
        elif ctypes and hasattr(ctypes, "windll"):
            # MB_YESNO (0x04) | MB_ICONINFORMATION (0x40) | MB_TOPMOST (0x40000)
            res = ctypes.windll.user32.MessageBoxW(
                0,
                ONBOARDING_TEXTO_PT + "\n\nClique em Sim para aceitar.",
                f"Climo v{__version__} — Consentimento",
                0x04 | 0x40 | 0x40000,
            )
            accepted = res == 6  # IDYES
        else:
            accepted = False

    if accepted:
        accept_onboarding_consent(cfg.data_dir)
        log.info("Onboarding e consentimento aceitos (versão %s).", CONSENT_VERSION)
    return accepted


class GlobalFailsafeListener:
    """Escuta atalho global ``Ctrl+Alt+Shift+Esc`` no Windows para Kill Switch."""

    HOTKEY_ID = 0x434C  # 'CL'

    def __init__(self, svc: ControlPlaneService) -> None:
        self.svc = svc
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def trigger_kill_switch(self) -> int:
        ativos = [
            t["id"]
            for t in self.svc.list_tasks()
            if t.get("state") in {"queued", "running"}
        ]
        for tid in ativos:
            self.svc.bus.request_cancel(tid, reason="Failsafe global (Ctrl+Alt+Shift+Esc)")
        self.svc.streamer.configure(remote_control_enabled=False)
        log.warning("Failsafe global acionado (%d tarefa(s) cancelada(s)).", len(ativos))
        return len(ativos)

    def start(self) -> None:
        if sys.platform != "win32" or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._win_loop, name="climo-failsafe", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _win_loop(self) -> None:
        try:
            user32 = ctypes.windll.user32
            from ctypes import wintypes

            # MOD_ALT (0x0001) | MOD_CONTROL (0x0002) | MOD_SHIFT (0x0004), VK_ESCAPE (0x1B)
            mods = 0x0001 | 0x0002 | 0x0004
            if not user32.RegisterHotKey(None, self.HOTKEY_ID, mods, 0x1B):
                log.debug("Não foi possível registrar hotkey global Ctrl+Alt+Shift+Esc.")
                return
            msg = wintypes.MSG()
            while not self._stop.is_set():
                if user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                    if msg.message == 0x0312 and msg.wParam == self.HOTKEY_ID:  # WM_HOTKEY
                        self.trigger_kill_switch()
                time.sleep(0.08)
            user32.UnregisterHotKey(None, self.HOTKEY_ID)
        except Exception as exc:  # noqa: BLE001
            log.debug("Listener failsafe encerrado: %s", exc)


def _load_tray_image(install_dir: Path):
    from PIL import Image, ImageDraw

    candidatos = [
        install_dir / "installer" / "Climo-logo.png",
        install_dir.parent / "assets" / "icon-512.png",
        install_dir / "msix" / "Assets" / "Square44x44Logo.png",
    ]
    for cand in candidatos:
        if cand.is_file():
            try:
                return Image.open(cand).convert("RGBA")
            except Exception:  # noqa: BLE001
                pass

    img = Image.new("RGBA", (64, 64), (10, 92, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.arc([14, 14, 50, 50], start=35, end=325, fill=(255, 255, 255, 255), width=7)
    return img


def open_control_window(url: str) -> bool:
    """Abre a Central de Controle Web em WebView2 nativa ou fallback navegador."""
    try:
        import webview  # type: ignore[import-not-found]

        webview.create_window(
            f"Climo — Central de Controle v{__version__}",
            url,
            width=1280,
            height=840,
            min_size=(960, 640),
        )
        webview.start()
        return True
    except Exception:
        webbrowser.open(url)
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Climo Desktop App (WebView2 + Bandeja)")
    parser.add_argument("--headless", action="store_true", help="Não abre janela gráfica na inicialização")
    parser.add_argument("--port", type=int, default=0, help="Porta HTTP local (0 = automática/8787)")
    parser.add_argument("--skip-onboarding", action="store_true", help="Pula modal em automação headless")
    args = parser.parse_args(argv)

    cfg = Config.load()
    cfg.ensure_dirs()
    setup_logging(cfg.logs_dir)

    # Migração automática silenciosa de .env legado quando houver
    legacy_env = cfg.install_dir / ".env"
    if legacy_env.is_file() and not (cfg.data_dir / "settings.json").exists():
        migrate_env_to_settings_and_keyring(legacy_env, cfg.data_dir, scrub_env_secrets=False)
        cfg = Config.load()
        cfg.ensure_dirs()

    if not args.skip_onboarding and not show_onboarding_if_needed(cfg):
        log.info("Usuário não aceitou o termo de consentimento; encerrando.")
        return 1

    token = ensure_control_token(cfg)
    port = args.port if args.port > 0 else _find_free_port(cfg.inbox_port or 8787)
    svc = ControlPlaneService(cfg, auto_dispatch=True)
    svc.start_worker()

    srv, _ = create_fallback_server(
        cfg,
        service=svc,
        host="127.0.0.1",
        port=port,
        ui_dist_dir=CONTROL_UI_DIST,
    )
    server_thread = threading.Thread(target=srv.serve_forever, name="climo-http", daemon=True)
    server_thread.start()

    failsafe = GlobalFailsafeListener(svc)
    failsafe.start()

    control_url = f"http://127.0.0.1:{port}/?token={token}"
    paused_state = {"paused": False}

    def _shutdown():
        failsafe.stop()
        svc.stop_worker()
        srv.shutdown()
        srv.server_close()

    try:
        import pystray  # type: ignore[import-not-found]

        icon_img = _load_tray_image(cfg.install_dir)

        def _toggle_pause(icon, _item):
            paused_state["paused"] = not paused_state["paused"]
            if paused_state["paused"]:
                failsafe.trigger_kill_switch()
                svc.stop_worker()
            else:
                svc.start_worker()
            icon.update_menu()

        def _show_models(_icon, _item):
            webbrowser.open(f"http://127.0.0.1:{port}/?token={token}")

        def _quit(icon, _item):
            icon.stop()
            _shutdown()

        menu = pystray.Menu(
            pystray.MenuItem("Abrir Central de Controle", lambda _i, _m: webbrowser.open(control_url), default=True),
            pystray.MenuItem(
                lambda _item: "Retomar Agente" if paused_state["paused"] else "Pausar Agente (Kill Switch)",
                _toggle_pause,
            ),
            pystray.MenuItem(f"Modelo padrão: {cfg.default_model}", _show_models),
            pystray.MenuItem("Sair do Climo", _quit),
        )
        tray = pystray.Icon("climo", icon_img, f"Climo v{__version__}", menu)

        if not args.headless:
            threading.Thread(target=open_control_window, args=(control_url,), daemon=True).start()
        tray.run()
    except Exception:
        if not args.headless:
            open_control_window(control_url)
        else:
            try:
                while server_thread.is_alive():
                    time.sleep(0.5)
            except KeyboardInterrupt:
                pass
        _shutdown()

    return 0


if __name__ == "__main__":
    sys.exit(main())
