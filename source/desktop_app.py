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
import os
import secrets
import sys
import threading
import time
import traceback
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
    "O Climo controla o seu computador apenas quando você pede pelo chat, voz ou celular.\n\n"
    "Ao clicar em Aceitar e iniciar, você autoriza o aplicativo a:\n"
    "1. Abrir programas, digitar e mexer no mouse/teclado conforme as suas ordens;\n"
    "2. Ler a tela localmente quando precisar achar um botão ou mostrar o Ao Vivo no seu celular;\n"
    "3. Usar o microfone somente quando você apertar o botão de voz;\n"
    "4. Enviar o texto do pedido para a IA que você escolheu (Gemini, DeepSeek, OpenAI ou Ollama local).\n\n"
    "Segurança total: você pode parar qualquer ação na hora pelo botão Parar ou apertando Ctrl+Alt+Shift+Esc."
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


def _detectar_ip_lan_local() -> str:
    import socket

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return str(ip)
    except OSError:
        pass
    return "127.0.0.1"


def _copiar_texto_clipboard(texto: str) -> bool:
    try:
        import tkinter as tk

        r = tk.Tk()
        r.withdraw()
        r.clipboard_clear()
        r.clipboard_append(texto)
        r.update()
        r.destroy()
        return True
    except Exception:
        return False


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

    # Em Windows nativo usa modal Tkinter com identidade visual Climo (ou fallback Win32/CLI)
    accepted = False
    try:
        import tkinter as tk

        result = {"ok": False}
        root = tk.Tk()
        root.title(f"Climo v{__version__} — Consentimento e Privacidade")
        root.geometry("560x440")
        root.resizable(False, False)
        root.configure(bg="#F4F7FC")
        root.attributes("-topmost", True)

        header = tk.Frame(root, bg="#0A5CFF", height=74)
        header.pack(fill="x")
        header.pack_propagate(False)
        tk.Label(
            header,
            text=f"Climo v{__version__}",
            font=("Segoe UI", 16, "bold"),
            fg="#FFFFFF",
            bg="#0A5CFF",
        ).pack(anchor="w", padx=22, pady=(12, 0))
        tk.Label(
            header,
            text="Privacidade e autorização inicial de execução",
            font=("Segoe UI", 9),
            fg="#DCE8FF",
            bg="#0A5CFF",
        ).pack(anchor="w", padx=22)

        card = tk.Frame(root, bg="#FFFFFF", highlightbackground="#E4EAF3", highlightthickness=1)
        card.pack(fill="both", expand=True, padx=20, pady=16)

        tk.Label(
            card,
            text=ONBOARDING_TEXTO_PT,
            font=("Segoe UI", 9),
            fg="#0B1B33",
            bg="#FFFFFF",
            justify="left",
            wraplength=490,
        ).pack(anchor="w", padx=18, pady=16)

        btns = tk.Frame(root, bg="#F4F7FC")
        btns.pack(fill="x", padx=20, pady=(0, 16))

        def _accept() -> None:
            result["ok"] = True
            root.destroy()

        def _decline() -> None:
            result["ok"] = False
            root.destroy()

        tk.Button(
            btns,
            text="Aceitar e iniciar",
            command=_accept,
            bg="#0A5CFF",
            fg="#FFFFFF",
            activebackground="#0047E0",
            activeforeground="#FFFFFF",
            relief="flat",
            font=("Segoe UI", 10, "bold"),
            padx=18,
            pady=8,
            cursor="hand2",
        ).pack(side="right", padx=(8, 0))

        tk.Button(
            btns,
            text="Recusar",
            command=_decline,
            bg="#FFFFFF",
            fg="#5A6B85",
            relief="solid",
            bd=1,
            font=("Segoe UI", 9),
            padx=14,
            pady=8,
            cursor="hand2",
        ).pack(side="right")

        root.protocol("WM_DELETE_WINDOW", _decline)
        root.after(50, lambda: (root.lift(), root.focus_force()))
        root.mainloop()
        accepted = bool(result["ok"])
    except Exception:
        if sys.stdin and sys.stdin.isatty():
            print("=" * 60)
            print(ONBOARDING_TEXTO_PT)
            print("=" * 60)
            resp = input("Digite 'sim' para aceitar e iniciar o Climo: ").strip().lower()
            accepted = resp in {"s", "sim", "y", "yes"}
        elif ctypes and hasattr(ctypes, "windll"):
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
                if self._stop.wait(0.08):
                    break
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


def _is_server_alive(port: int) -> bool:
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1.2) as resp:
            return resp.status == 200
    except Exception:
        return False


def _open_url_in_browser(url: str) -> bool:
    """Abre a URL no navegador padrão com fallback ``os.startfile`` no Windows."""
    try:
        if webbrowser.open(url):
            return True
    except Exception:  # noqa: BLE001
        pass
    if sys.platform == "win32" and hasattr(os, "startfile"):
        try:
            os.startfile(url)  # type: ignore[attr-defined]
            return True
        except Exception:  # noqa: BLE001
            pass
    return False


def _wait_local_health(url: str, timeout_s: float = 3.0) -> None:
    import urllib.parse

    try:
        parsed = urllib.parse.urlsplit(url)
        port = parsed.port or 8787
        if parsed.hostname not in {"127.0.0.1", "localhost"}:
            return
    except Exception:  # noqa: BLE001
        return
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if _is_server_alive(port):
            return
        time.sleep(0.15)


def open_control_window(url: str) -> bool:
    """Abre a Central de Controle Web em WebView2 nativa (thread principal) ou navegador."""
    _wait_local_health(url)
    if threading.current_thread() is threading.main_thread():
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
        except Exception:  # noqa: BLE001
            pass
    _open_url_in_browser(url)
    return False


def show_desktop_hub_window(
    *,
    control_url: str,
    phone_url: str,
    bind_host: str,
    port: int,
    on_shutdown: Any,
) -> None:
    """Painel nativo leve quando WebView2/Bandeja não ficam bloqueando a thread principal.

    Mantém o servidor HTTP + worker ativos e exibe os links prontos para PC e Celular.
    """
    try:
        import tkinter as tk
    except Exception:
        try:
            while True:
                time.sleep(1.0)
        except KeyboardInterrupt:
            on_shutdown()
        return

    root = tk.Tk()
    root.title(f"Climo v{__version__} — Conectado")
    root.geometry("540x360")
    root.resizable(False, False)
    root.configure(bg="#F4F7FC")

    header = tk.Frame(root, bg="#0A5CFF", height=68)
    header.pack(fill="x")
    header.pack_propagate(False)
    tk.Label(
        header,
        text="Climo em execução",
        font=("Segoe UI", 14, "bold"),
        fg="#FFFFFF",
        bg="#0A5CFF",
    ).pack(anchor="w", padx=20, pady=(12, 0))
    tk.Label(
        header,
        text=f"Central Web ativa na porta {port} ({'Wi-Fi + PC' if bind_host == '0.0.0.0' else 'Apenas PC (ative o Túnel HTTPS para celular)'})",
        font=("Segoe UI", 9),
        fg="#DCE8FF",
        bg="#0A5CFF",
    ).pack(anchor="w", padx=20)

    body = tk.Frame(root, bg="#FFFFFF", highlightbackground="#DCE8FF", highlightthickness=1)
    body.pack(fill="both", expand=True, padx=18, pady=16)

    tk.Label(
        body,
        text="Link para usar no Celular (ative o Túnel HTTPS na aba Segurança para fora de casa):",
        font=("Segoe UI", 9, "bold"),
        fg="#0B1B33",
        bg="#FFFFFF",
    ).pack(anchor="w", padx=16, pady=(14, 4))

    phone_entry = tk.Entry(
        body,
        font=("Consolas", 9),
        fg="#0B1B33",
        bg="#F8FAFF",
        relief="solid",
        bd=1,
    )
    phone_entry.insert(0, phone_url)
    phone_entry.configure(state="readonly")
    phone_entry.pack(fill="x", padx=16, ipady=6)

    status_var = tk.StringVar(
        value="Dica: você também pode configurar suas chaves Gemini/DeepSeek direto na Central Web."
    )

    def _copy_phone() -> None:
        root.clipboard_clear()
        root.clipboard_append(phone_url)
        root.update()
        status_var.set("Link do celular copiado! Agora cole no navegador do celular ou em /mobile/.")

    def _open_web() -> None:
        webbrowser.open(control_url)

    actions = tk.Frame(body, bg="#FFFFFF")
    actions.pack(fill="x", padx=16, pady=(14, 8))

    tk.Button(
        actions,
        text="Abrir Painel no Navegador",
        command=_open_web,
        bg="#0A5CFF",
        fg="#FFFFFF",
        activebackground="#0047E0",
        activeforeground="#FFFFFF",
        relief="flat",
        font=("Segoe UI", 9, "bold"),
        padx=14,
        pady=8,
        cursor="hand2",
    ).pack(side="left")

    tk.Button(
        actions,
        text="Copiar Link do Celular",
        command=_copy_phone,
        bg="#EEF4FF",
        fg="#0A5CFF",
        activebackground="#DCE8FF",
        relief="flat",
        font=("Segoe UI", 9, "bold"),
        padx=14,
        pady=8,
        cursor="hand2",
    ).pack(side="left", padx=(8, 0))

    tk.Label(
        body,
        textvariable=status_var,
        font=("Segoe UI", 8),
        fg="#5A6B85",
        bg="#FFFFFF",
        justify="left",
        wraplength=468,
    ).pack(anchor="w", padx=16, pady=(6, 12))

    def _close_all() -> None:
        on_shutdown()
        root.destroy()

    footer = tk.Frame(root, bg="#F4F7FC")
    footer.pack(fill="x", padx=18, pady=(0, 14))
    tk.Button(
        footer,
        text="Encerrar Servidor Climo",
        command=_close_all,
        bg="#FFFFFF",
        fg="#DC2626",
        relief="solid",
        bd=1,
        font=("Segoe UI", 8),
        padx=10,
        pady=5,
        cursor="hand2",
    ).pack(side="right")

    root.protocol("WM_DELETE_WINDOW", _close_all)
    root.mainloop()


def _ensure_std_streams() -> None:
    """Evita ``NoneType`` em ``sys.stdout``/``sys.stderr`` sob ``pythonw.exe`` ou GUI freeze."""
    for attr in ("stdout", "stderr"):
        if getattr(sys, attr, None) is None:
            try:
                setattr(sys, attr, open(os.devnull, "w", encoding="utf-8", errors="replace"))  # noqa: SIM115
            except OSError:
                pass


def main(argv: list[str] | None = None) -> int:
    _ensure_std_streams()
    parser = argparse.ArgumentParser(description="Climo Desktop App (WebView2 + Bandeja)")
    parser.add_argument("--headless", action="store_true", help="Não abre janela gráfica na inicialização")
    parser.add_argument("--port", type=int, default=0, help="Porta HTTP local (0 = automática/8787)")
    parser.add_argument("--skip-onboarding", action="store_true", help="Pula modal em automação headless")
    args = parser.parse_args(argv)

    cfg = Config.load()
    cfg.ensure_dirs()
    setup_logging(cfg.logs_dir)

    # Migração/sincronização automática silenciosa de .env atualizado pelo instalador
    legacy_env = cfg.install_dir / ".env"
    settings_file = cfg.data_dir / "settings.json"
    if legacy_env.is_file() and (
        not settings_file.exists() or legacy_env.stat().st_mtime > settings_file.stat().st_mtime
    ):
        from autoagent.settings_store import SECRET_ENV_KEYS, SETTING_ENV_MAP

        migrate_env_to_settings_and_keyring(
            legacy_env,
            cfg.data_dir,
            scrub_env_secrets=False,
            overwrite_existing=True,
        )
        for env_key in (*SETTING_ENV_MAP.keys(), *SECRET_ENV_KEYS):
            os.environ.pop(env_key, None)
        cfg = Config.load()
        cfg.ensure_dirs()

    if not args.skip_onboarding and not show_onboarding_if_needed(cfg):
        log.info("Usuário não aceitou o termo de consentimento; encerrando.")
        return 1

    token = ensure_control_token(cfg)
    preferred_port = args.port if args.port > 0 else (cfg.inbox_port or 8787)

    # Se a Central Web já estiver rodando nesta porta, abre a interface gráfica e sai limpo.
    if not args.headless and _is_server_alive(preferred_port):
        existing_url = f"http://127.0.0.1:{preferred_port}/?token={token}"
        open_control_window(existing_url)
        return 0

    port = args.port if args.port > 0 else _find_free_port(preferred_port)
    svc = ControlPlaneService(cfg, auto_dispatch=True)
    svc.start_worker()

    bind_host = (cfg.inbox_host or "127.0.0.1").strip() or "127.0.0.1"
    srv, _ = create_fallback_server(
        cfg,
        service=svc,
        host=bind_host,
        port=port,
        ui_dist_dir=CONTROL_UI_DIST,
    )
    server_thread = threading.Thread(target=srv.serve_forever, name="climo-http", daemon=True)
    server_thread.start()

    failsafe = GlobalFailsafeListener(svc)
    failsafe.start()

    control_url = f"http://127.0.0.1:{port}/?token={token}"
    lan_host = _detectar_ip_lan_local() if bind_host == "0.0.0.0" else "127.0.0.1"
    phone_url = f"http://{lan_host}:{port}/?token={token}"
    paused_state = {"paused": False}
    stopped = {"flag": False}

    def _shutdown():
        if stopped["flag"]:
            return
        stopped["flag"] = True
        failsafe.stop()
        svc.stop_worker()
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:
            pass

    tray_completed = False
    tray_ref: Any = None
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

        def _copy_phone_link(_icon, _item):
            st = svc.get_tunnel_status()
            urls = st.get("pairing_urls") or []
            escolhido = next((u["url"] for u in urls if u.get("scope") == "internet"), "")
            if not escolhido:
                escolhido = next((u["url"] for u in urls if u.get("scope") == "tailscale"), "")
            if not escolhido:
                escolhido = next((u["url"] for u in urls if u.get("scope") == "lan"), phone_url)
            _copiar_texto_clipboard(escolhido)

        def _start_and_copy_tunnel(_icon, _item):
            def _bg():
                _code, st = svc.start_tunnel({"auto_install": True})
                urls = st.get("pairing_urls") or []
                ext_url = next((u["url"] for u in urls if u.get("scope") == "internet"), "")
                if ext_url:
                    _copiar_texto_clipboard(ext_url)
                else:
                    log.warning("Falha ao ativar túnel pela bandeja: %s", st.get("error") or "erro desconhecido")

            threading.Thread(target=_bg, name="climo-tray-tunnel", daemon=True).start()

        def _show_models(_icon, _item):
            _open_url_in_browser(control_url)

        def _quit(icon, _item):
            try:
                import webview  # type: ignore[import-not-found]

                for win in list(getattr(webview, "windows", []) or []):
                    try:
                        win.destroy()
                    except Exception:  # noqa: BLE001
                        pass
            except Exception:  # noqa: BLE001
                pass
            icon.stop()
            _shutdown()

        menu = pystray.Menu(
            pystray.MenuItem("Abrir Central de Controle", lambda _i, _m: _open_url_in_browser(control_url), default=True),
            pystray.MenuItem("Copiar link para celular", _copy_phone_link),
            pystray.MenuItem("Ativar Túnel HTTPS e copiar link", _start_and_copy_tunnel),
            pystray.MenuItem(
                lambda _item: "Retomar Agente" if paused_state["paused"] else "Pausar Agente (Parar Tudo)",
                _toggle_pause,
            ),
            pystray.MenuItem(f"IA padrão: {cfg.default_model}", _show_models),
            pystray.MenuItem("Sair do Climo", _quit),
        )
        tray = pystray.Icon("climo", icon_img, f"Climo v{__version__}", menu)
        tray_ref = tray

        if not args.headless and hasattr(tray, "run_detached"):
            tray.run_detached()
        else:
            if not args.headless:
                threading.Thread(target=open_control_window, args=(control_url,), daemon=True).start()
            tray.run()
            tray_completed = True
    except Exception as exc:  # noqa: BLE001
        log.warning("Bandeja do sistema indisponível (%s); usando janela de fallback.", exc)

    try:
        if not tray_completed and not stopped["flag"]:
            if not args.headless:
                used_webview = open_control_window(control_url)
                if not used_webview:
                    show_desktop_hub_window(
                        control_url=control_url,
                        phone_url=phone_url,
                        bind_host=bind_host,
                        port=port,
                        on_shutdown=_shutdown,
                    )
            else:
                try:
                    while server_thread.is_alive():
                        time.sleep(0.5)
                except KeyboardInterrupt:
                    pass
    finally:
        if tray_ref is not None:
            try:
                tray_ref.stop()
            except Exception:  # noqa: BLE001
                pass
        _shutdown()

    return 0


def _report_fatal_error(exc: BaseException, *, headless: bool = False) -> None:
    """Registra traceback em logs/boot.log e exibe alerta no Windows para evitar falha silenciosa."""
    detalhe = traceback.format_exc()
    candidatos_log: list[Path] = []
    explicit_data = (os.getenv("CLIMO_DATA_DIR") or os.getenv("CLIMO_HOME") or "").strip()
    if explicit_data:
        candidatos_log.append(Path(explicit_data).expanduser() / "logs" / "boot.log")
    local_app = (os.getenv("LOCALAPPDATA") or "").strip()
    if local_app:
        candidatos_log.append(Path(local_app) / "Climo" / "logs" / "boot.log")
    candidatos_log.append(Path(__file__).resolve().parent / "logs" / "boot.log")
    log_path_usado: Path | None = None
    for cand in candidatos_log:
        try:
            cand.parent.mkdir(parents=True, exist_ok=True)
            with cand.open("a", encoding="utf-8", errors="replace") as fh:
                fh.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] ERRO FATAL desktop_app:\n{detalhe}\n")
            log_path_usado = cand
            break
        except OSError:
            continue

    try:
        sys.stderr.write(detalhe + "\n")
    except Exception:
        pass

    if not headless and sys.platform == "win32" and hasattr(ctypes, "windll"):
        try:
            onde = f"\n\nLog salvo em:\n{log_path_usado}" if log_path_usado else ""
            ctypes.windll.user32.MessageBoxW(
                0,
                f"Não foi possível iniciar o Climo:\n\n{exc}{onde}",
                f"Climo v{__version__} — Erro ao iniciar",
                0x10 | 0x40000,
            )
        except Exception:
            pass


if __name__ == "__main__":
    _headless_flag = "--headless" in sys.argv[1:]
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        _report_fatal_error(exc, headless=_headless_flag)
        sys.exit(1)
