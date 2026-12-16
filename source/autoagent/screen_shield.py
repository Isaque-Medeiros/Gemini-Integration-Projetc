"""Screen Shield — bloqueio lógico seguro e reversível remotamente (Fase 3).

Alternativa programática ao bloqueio físico do Windows (``LockWorkStation`` /
``Win+L``). Por que existe:

* ``modo_bloqueio="windows"`` (padrão) chama ``LockWorkStation()``, levando à
  barreira ``Winlogon / Secure Desktop`` (UIPI). Por segurança do kernel do
  Windows, nenhum agente consegue desbloquear programaticamente depois.
* ``modo_bloqueio="logico"`` ativa o **Screen Shield** do Climo: registra o
  estado bloqueado em ``state/screen_shield.json``, protege as ações locais e
  (em sessão interativa com Tkinter) exibe uma cortina de bloqueio discreta,
  permitindo desbloqueio seguro via PIN/autenticação pela futura Central Web
  ou CLI sem violar a barreira ``Winlogon``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any

from .events import get_event_bus
from .logging_setup import get_logger

log = get_logger("screen_shield")


class ScreenShieldError(RuntimeError):
    """Falha ou bloqueio ativo no Screen Shield lógico."""


def _arquivo_estado(state_dir_ou_cfg: Any) -> Path:
    state_dir = getattr(state_dir_ou_cfg, "state_dir", state_dir_ou_cfg)
    return Path(state_dir) / "screen_shield.json"


def _hash_pin(pin: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{pin}".encode("utf-8")).hexdigest()


def ler_estado_shield(state_dir_ou_cfg: Any) -> dict[str, Any]:
    caminho = _arquivo_estado(state_dir_ou_cfg)
    if not caminho.exists():
        return {"ativo": False, "modo": "logico"}
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        return dict(dados) if isinstance(dados, dict) else {"ativo": False, "modo": "logico"}
    except Exception:  # noqa: BLE001
        return {"ativo": False, "modo": "logico"}


def screen_shield_ativo(state_dir_ou_cfg: Any) -> bool:
    return bool(ler_estado_shield(state_dir_ou_cfg).get("ativo"))


def ativar_screen_shield(
    state_dir_ou_cfg: Any,
    *,
    motivo: str = "bloqueio lógico solicitado",
    pin: str = "",
    lancar_overlay: bool = False,
) -> dict[str, Any]:
    """Ativa o bloqueio lógico do Climo (reversível remotamente)."""
    caminho = _arquivo_estado(state_dir_ou_cfg)
    caminho.parent.mkdir(parents=True, exist_ok=True)

    salt = secrets.token_hex(8)
    pin_limpo = str(pin or "").strip()
    estado: dict[str, Any] = {
        "ativo": True,
        "modo": "logico",
        "motivo": str(motivo or "")[:200],
        "ativado_em": datetime.now().astimezone().isoformat(timespec="seconds"),
        "desbloqueado_em": "",
        "salt": salt if pin_limpo else "",
        "pin_hash": _hash_pin(pin_limpo, salt) if pin_limpo else "",
        "pid_overlay": 0,
    }

    if lancar_overlay and os.name == "nt":
        pid = _tentar_lancar_overlay_tk()
        estado["pid_overlay"] = pid

    tmp = caminho.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(estado, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(caminho)
    log.info("Screen Shield lógico ativado (%s)", estado["motivo"])
    sanitized = {k: v for k, v in estado.items() if k not in {"pin_hash", "salt"}}
    get_event_bus().emit_shield_changed(sanitized)
    return sanitized


def desbloquear_screen_shield(
    state_dir_ou_cfg: Any,
    *,
    pin: str = "",
    forcar: bool = False,
) -> dict[str, Any]:
    """Desativa o Screen Shield lógico validando PIN quando configurado."""
    caminho = _arquivo_estado(state_dir_ou_cfg)
    atual = ler_estado_shield(state_dir_ou_cfg)
    if not atual.get("ativo"):
        return {"ativo": False, "ja_desbloqueado": True, "modo": "logico"}

    pin_hash_salvo = str(atual.get("pin_hash") or "")
    salt = str(atual.get("salt") or "")
    if pin_hash_salvo and not forcar:
        pin_informado = str(pin or "").strip()
        if not pin_informado:
            raise ScreenShieldError("PIN obrigatório para desbloquear o Screen Shield.")
        calculado = _hash_pin(pin_informado, salt)
        if not hmac.compare_digest(calculado, pin_hash_salvo):
            raise ScreenShieldError("PIN inválido para desbloqueio do Screen Shield.")

    pid_overlay = int(atual.get("pid_overlay") or 0)
    if pid_overlay > 0 and os.name == "nt":
        _encerrar_overlay(pid_overlay)

    novo = {
        "ativo": False,
        "modo": "logico",
        "motivo": atual.get("motivo") or "",
        "ativado_em": atual.get("ativado_em") or "",
        "desbloqueado_em": datetime.now().astimezone().isoformat(timespec="seconds"),
        "salt": "",
        "pin_hash": "",
        "pid_overlay": 0,
    }
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(novo, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(caminho)
    log.info("Screen Shield lógico desbloqueado.")
    sanitized = {k: v for k, v in novo.items() if k not in {"pin_hash", "salt"}}
    get_event_bus().emit_shield_changed(sanitized)
    return novo


def _tentar_lancar_overlay_tk() -> int:  # pragma: no cover - GUI interativa Windows
    """Opcionalmente abre janela fullscreen discreta do Climo (sem prender o processo)."""
    try:
        import subprocess
        import sys

        codigo = (
            "import tkinter as tk; "
            "r=tk.Tk(); r.attributes('-fullscreen', True); r.attributes('-topmost', True); "
            "r.configure(bg='#0A1628'); "
            "tk.Label(r, text='Climo Screen Shield Ativo\\nDesbloqueie pela Central Web', "
            "fg='#FFFFFF', bg='#0A1628', font=('Segoe UI', 24)).pack(expand=True); "
            "r.mainloop()"
        )
        proc = subprocess.Popen([sys.executable, "-c", codigo])
        return int(proc.pid)
    except Exception:
        return 0


def _encerrar_overlay(pid: int) -> None:  # pragma: no cover
    try:
        import subprocess

        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, check=False)
    except Exception:
        pass
