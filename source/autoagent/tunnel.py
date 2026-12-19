"""Gerenciador de Túnel HTTPS (Cloudflare Quick Tunnel) e detecção de Tailscale.

Permite acessar o Climo de **qualquer Wi-Fi ou 4G/5G fora de casa** sem abrir
portas no roteador e sem confundir ``127.0.0.1`` com um link público:

* **Cloudflare Quick Tunnel** (``cloudflared``): gera um endereço público
  ``https://*.trycloudflare.com`` apontando para ``http://127.0.0.1:<porta>``,
  sem exigir conta, cartão ou configuração manual. Se o binário não existir,
  pode baixá-lo automaticamente em ``<data_dir>/bin/cloudflared.exe`` sem
  precisar de permissão de Administrador.
* **Tailscale**: se instalado e autenticado no PC, detecta automaticamente o
  IP ``100.x.y.z`` e/ou DNS ``*.ts.net``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

from .logging_setup import get_logger

log = get_logger("tunnel")

_RE_TRYCLOUDFLARE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com", re.IGNORECASE)
_CLOUDFLARED_WIN_AMD64_URL = (
    "https://github.com/cloudflare/cloudflared/releases/latest/download/"
    "cloudflared-windows-amd64.exe"
)
_CLOUDFLARED_WIN_ARM64_URL = (
    "https://github.com/cloudflare/cloudflared/releases/latest/download/"
    "cloudflared-windows-arm64.exe"
)


def _subprocess_flags() -> int:
    if sys.platform == "win32":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    return 0


def _cloudflared_candidates(data_dir: Path | None = None) -> list[Path]:
    cands: list[Path] = []
    if data_dir is not None:
        cands.append(Path(data_dir) / "bin" / "cloudflared.exe")
        cands.append(Path(data_dir) / "bin" / "cloudflared")
    local_app = (os.getenv("LOCALAPPDATA") or "").strip()
    if local_app:
        cands.append(Path(local_app) / "Climo" / "bin" / "cloudflared.exe")
        cands.append(Path(local_app) / "Programs" / "cloudflared" / "cloudflared.exe")
    pf86 = (os.getenv("ProgramFiles(x86)") or "").strip()
    if pf86:
        cands.append(Path(pf86) / "cloudflared" / "cloudflared.exe")
    pf = (os.getenv("ProgramFiles") or "").strip()
    if pf:
        cands.append(Path(pf) / "cloudflared" / "cloudflared.exe")
    return cands


def find_cloudflared(data_dir: Path | None = None) -> Path | None:
    """Localiza o binário ``cloudflared`` no sistema ou na pasta local do Climo."""
    found = shutil.which("cloudflared")
    if found:
        return Path(found)
    for cand in _cloudflared_candidates(data_dir):
        if cand.is_file():
            return cand
    return None


def install_cloudflared(data_dir: Path, *, timeout_s: float = 120.0) -> Path:
    """Baixa o ``cloudflared`` oficial para ``<data_dir>/bin/`` (sem exigir admin)."""
    existing = find_cloudflared(data_dir)
    if existing is not None:
        return existing

    if sys.platform != "win32":
        raise RuntimeError(
            "Instalação automática disponível apenas no Windows. Instale 'cloudflared' pelo gerenciador de pacotes."
        )

    arch = (os.getenv("PROCESSOR_ARCHITECTURE") or "").upper()
    url = _CLOUDFLARED_WIN_ARM64_URL if "ARM" in arch else _CLOUDFLARED_WIN_AMD64_URL
    dest = Path(data_dir) / "bin" / "cloudflared.exe"
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".exe.tmp")

    log.info("Baixando cloudflared oficial de %s ...", url)
    req = urllib.request.Request(url, headers={"User-Agent": "Climo-Tunnel-Installer/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp, tmp.open("wb") as fh:
            shutil.copyfileobj(resp, fh, length=256 * 1024)
        size = tmp.stat().st_size
        if size < 5 * 1024 * 1024:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"Download de cloudflared incompleto ({size} bytes).")
        os.replace(tmp, dest)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise

    log.info("cloudflared instalado em %s (%.1f MB)", dest, dest.stat().st_size / (1024 * 1024))
    return dest


def detect_tailscale() -> dict[str, str]:
    """Detecta IP ``100.x.y.z`` e DNS ``*.ts.net`` do Tailscale se estiver ativo."""
    exe = shutil.which("tailscale")
    if not exe and sys.platform == "win32":
        cand = Path(os.getenv("ProgramFiles") or r"C:\Program Files") / "Tailscale" / "tailscale.exe"
        if cand.is_file():
            exe = str(cand)
    if not exe:
        return {"installed": "", "ip": "", "dns": ""}

    ip = ""
    dns = ""
    try:
        proc = subprocess.run(
            [exe, "ip", "-4"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            creationflags=_subprocess_flags(),
        )
        if proc.returncode == 0:
            for line in (proc.stdout or "").splitlines():
                cand_ip = line.strip()
                if cand_ip and cand_ip.startswith("100."):
                    ip = cand_ip
                    break
    except Exception:  # noqa: BLE001
        pass

    try:
        proc2 = subprocess.run(
            [exe, "status", "--json"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            creationflags=_subprocess_flags(),
        )
        if proc2.returncode == 0 and proc2.stdout:
            data = json.loads(proc2.stdout)
            self_node = data.get("Self") or {}
            dns_raw = str(self_node.get("DNSName") or "").strip().rstrip(".")
            if dns_raw:
                dns = dns_raw
            if not ip:
                for tip in self_node.get("TailscaleIPs") or []:
                    if str(tip).startswith("100."):
                        ip = str(tip)
                        break
    except Exception:  # noqa: BLE001
        pass

    return {"installed": "true", "ip": ip, "dns": dns}


class TunnelManager:
    """Controla o ciclo de vida do túnel Cloudflare Quick Tunnel."""

    def __init__(self, data_dir: Path, *, port: int = 8787) -> None:
        self.data_dir = Path(data_dir)
        self.port = int(port or 8787)
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._url: str = ""
        self._error: str = ""
        self._started_at: str = ""
        self._provider: str = "cloudflare"
        self._reader_thread: threading.Thread | None = None
        self._ts_cache_at: float = 0.0
        self._ts_cache: dict[str, str] = {"installed": "", "ip": "", "dns": ""}

    def _get_tailscale_cached(self) -> dict[str, str]:
        now = time.monotonic()
        if now - self._ts_cache_at > 20.0:
            self._ts_cache = detect_tailscale()
            self._ts_cache_at = now
        return self._ts_cache

    def _is_alive_locked(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def status(self, *, port: int | None = None) -> dict[str, Any]:
        target_port = int(port or self.port or 8787)
        cf_bin = find_cloudflared(self.data_dir)
        ts = self._get_tailscale_cached()
        with self._lock:
            alive = self._is_alive_locked()
            if not alive and self._url:
                self._url = ""
            url = self._url if alive else ""
            err = self._error
            started_at = self._started_at if alive else ""

        ts_url = ""
        if ts.get("dns"):
            ts_url = f"http://{ts['dns']}:{target_port}"
        elif ts.get("ip"):
            ts_url = f"http://{ts['ip']}:{target_port}"

        return {
            "active": bool(alive and url),
            "running": bool(alive),
            "provider": self._provider if alive else "",
            "url": url,
            "error": err,
            "started_at": started_at,
            "cloudflared_installed": cf_bin is not None,
            "cloudflared_path": str(cf_bin) if cf_bin else "",
            "tailscale_installed": bool(ts.get("installed")),
            "tailscale_ip": ts.get("ip", ""),
            "tailscale_dns": ts.get("dns", ""),
            "tailscale_url": ts_url,
        }

    def start(
        self,
        *,
        port: int | None = None,
        auto_install: bool = True,
        wait_url_s: float = 20.0,
    ) -> dict[str, Any]:
        target_port = int(port or self.port or 8787)
        self.port = target_port

        with self._lock:
            if self._is_alive_locked() and self._url:
                return self.status(port=target_port)

        cf_bin = find_cloudflared(self.data_dir)
        if cf_bin is None:
            if not auto_install:
                msg = "cloudflared não está instalado."
                with self._lock:
                    self._error = msg
                return self.status(port=target_port)
            try:
                cf_bin = install_cloudflared(self.data_dir)
            except Exception as exc:  # noqa: BLE001
                msg = f"Falha ao instalar cloudflared: {exc}"
                log.warning(msg)
                with self._lock:
                    self._error = msg
                return self.status(port=target_port)

        self.stop()

        url_ready = threading.Event()
        cmd = [
            str(cf_bin),
            "tunnel",
            "--no-autoupdate",
            "--url",
            f"http://127.0.0.1:{target_port}",
        ]
        log.info("Iniciando túnel HTTPS Cloudflare para http://127.0.0.1:%d ...", target_port)
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=_subprocess_flags(),
            )
        except Exception as exc:  # noqa: BLE001
            msg = f"Não foi possível iniciar o cloudflared: {exc}"
            log.warning(msg)
            with self._lock:
                self._error = msg
            return self.status(port=target_port)

        with self._lock:
            self._proc = proc
            self._url = ""
            self._error = ""
            self._provider = "cloudflare"
            self._started_at = time.strftime("%Y-%m-%dT%H:%M:%S")

        recent_lines: list[str] = []

        def _reader() -> None:
            assert proc.stdout is not None
            try:
                for line in proc.stdout:
                    clean = line.strip()
                    if not clean:
                        continue
                    recent_lines.append(clean)
                    if len(recent_lines) > 25:
                        recent_lines.pop(0)
                    match = _RE_TRYCLOUDFLARE.search(clean)
                    if match:
                        found_url = match.group(0).rstrip("/")
                        with self._lock:
                            if self._proc is proc:
                                self._url = found_url
                                self._error = ""
                        log.info("Túnel HTTPS público ativo: %s", found_url)
                        url_ready.set()
            except Exception:  # noqa: BLE001
                pass
            finally:
                rc = proc.poll()
                if rc is not None and not url_ready.is_set():
                    detalhe = " | ".join(recent_lines[-3:]) if recent_lines else f"exit code {rc}"
                    with self._lock:
                        if self._proc is proc and not self._url:
                            self._error = f"Túnel encerrado antes de gerar URL: {detalhe[:220]}"
                    url_ready.set()

        reader = threading.Thread(target=_reader, name="climo-tunnel-log", daemon=True)
        self._reader_thread = reader
        reader.start()

        url_ready.wait(timeout=wait_url_s)
        with self._lock:
            if not self._url and not self._error:
                self._error = "O túnel ainda está iniciando. Aguarde alguns segundos e clique em Atualizar."
        return self.status(port=target_port)

    def stop(self) -> dict[str, Any]:
        with self._lock:
            proc = self._proc
            self._proc = None
            self._url = ""
            self._started_at = ""
            self._error = ""

        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=4)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
            log.info("Túnel HTTPS encerrado.")
        return self.status()
