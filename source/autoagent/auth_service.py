"""Serviço completo de autenticação do Climo (Dia 7).

Recursos implementados:
* **Gmail / E-mail com verificação por código de 6 dígitos** (PBKDF2-HMAC-SHA256,
  TTL de 10 minutos, limite de 5 tentativas, cooldown de reenvio de 60 s e envio
  real via SMTP quando configurado).
* **Login por e-mail + senha opcional** (hash ``scrypt`` com salt aleatório).
* **OAuth 2.0 + PKCE (S256)** para **Google/Gmail**, **Microsoft** e **GitHub**:
  - ``state`` aleatório de uso único + ``nonce`` vinculado por cookie
    ``HttpOnly; SameSite=None; Secure`` (proteção Login CSRF / RFC 6749 §10.12).
  - Troca de ``code`` exclusivamente no backend (``CLIENT_SECRET`` nunca vai ao
    navegador).
  - Google exige ``email_verified == True``; GitHub exige e-mail verificado.
  - Tokens OAuth armazenados somente no cofre server-side (``keyring`` via
    ``settings_store``), jamais retornados em JSON ou salvos no navegador.
* **Sessões revogáveis** (apenas SHA-256 do token salvo em disco), suporte a
  múltiplos dispositivos, listagem e revogação individual ou global.
* **Auditoria leve** (``auth_audit.jsonl``) sem senhas, códigos ou tokens.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import smtplib
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from autoagent.settings_store import KeyringBackend, get_secret, set_secret

SESSION_TOKEN_PREFIX = "clm_sess_"
SESSION_COOKIE_NAME = "climo_session"
OAUTH_NONCE_COOKIE_NAME = "oauth_state_nonce"

VERIFY_CODE_TTL_S = 600  # 10 minutos
VERIFY_MAX_ATTEMPTS = 5
VERIFY_RESEND_COOLDOWN_S = 60
VERIFY_PBKDF2_ITERS = 120_000

OAUTH_STATE_TTL_S = 600  # 10 minutos
OAUTH_MAX_PENDING_STATES = 200
SESSION_TTL_DAYS = 7

EMAIL_RE = re.compile(r"^[a-zA-Z0-9._%+\-]{1,64}@[a-zA-Z0-9.\-]{1,253}\.[a-zA-Z]{2,24}$")
SUPPORTED_PROVIDERS = ("google", "microsoft", "github")

PROVIDER_SECRET_PREFIX = "OAUTH_TOKEN"

_OAUTH_CONFIGS: dict[str, dict[str, str]] = {
    "google": {
        "label": "Google / Gmail",
        "client_id_env": "GOOGLE_CLIENT_ID",
        "client_secret_env": "GOOGLE_CLIENT_SECRET",
        "auth_url": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_url": "https://oauth2.googleapis.com/token",
        "userinfo_url": "https://openidconnect.googleapis.com/v1/userinfo",
        "scope": "openid email profile",
    },
    "microsoft": {
        "label": "Microsoft",
        "client_id_env": "MICROSOFT_CLIENT_ID",
        "client_secret_env": "MICROSOFT_CLIENT_SECRET",
        "auth_url": "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
        "token_url": "https://login.microsoftonline.com/common/oauth2/v2.0/token",
        "userinfo_url": "https://graph.microsoft.com/v1.0/me",
        "scope": "openid email profile User.Read",
    },
    "github": {
        "label": "GitHub",
        "client_id_env": "GITHUB_CLIENT_ID",
        "client_secret_env": "GITHUB_CLIENT_SECRET",
        "auth_url": "https://github.com/login/oauth/authorize",
        "token_url": "https://github.com/login/oauth/access_token",
        "userinfo_url": "https://api.github.com/user",
        "emails_url": "https://api.github.com/user/emails",
        "scope": "read:user user:email repo",
    },
}


class AuthError(Exception):
    """Erro estruturado de autenticação com código HTTP sugerido."""

    def __init__(self, status_code: int, message: str, *, extra: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.extra = extra or {}


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _iso_utc(dt: datetime | None = None) -> str:
    return (dt or _now_utc()).isoformat(timespec="seconds")


def _parse_iso(raw: str) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _pkce_challenge(code_verifier: str) -> str:
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _hash_code(code: str, salt_hex: str) -> str:
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        code.encode("utf-8"),
        bytes.fromhex(salt_hex),
        VERIFY_PBKDF2_ITERS,
    )
    return dk.hex()


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${salt.hex()}${dk.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    if not stored or not stored.startswith("scrypt$"):
        return False
    parts = stored.split("$")
    if len(parts) != 6:
        return False
    try:
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt = bytes.fromhex(parts[4])
        expected = bytes.fromhex(parts[5])
        dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=len(expected))
        return hmac.compare_digest(dk, expected)
    except (ValueError, TypeError):
        return False


def normalize_email(raw: str) -> str:
    clean = (raw or "").strip().lower()
    if not clean or len(clean) > 254 or not EMAIL_RE.match(clean):
        raise AuthError(400, "Informe um endereço de e-mail válido.")
    return clean


def _safe_avatar_url(raw: str) -> str:
    val = (raw or "").strip()
    if not val:
        return ""
    parsed = urllib.parse.urlsplit(val)
    if parsed.scheme in {"https", "http"} and parsed.netloc:
        return val[:500]
    return ""


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def oauth_token_secret_key(provider: str, user_id: str) -> str:
    safe_uid = re.sub(r"[^a-zA-Z0-9_\-]", "", user_id)[:64]
    return f"{PROVIDER_SECRET_PREFIX}_{provider.upper()}_{safe_uid}"


def build_oauth_popup_html(
    *,
    ok: bool,
    provider: str = "",
    error: str = "",
) -> str:
    """HTML mínimo executado no popup OAuth para avisar a janela mãe via postMessage."""
    payload = {
        "type": "OAUTH_AUTH_SUCCESS" if ok else "OAUTH_AUTH_ERROR",
        "provider": provider,
    }
    if not ok:
        payload["error"] = (error or "Falha na autenticação OAuth.")[:240]
    payload_json = json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c")
    title = "Login concluído" if ok else "Erro no login"
    msg = (
        "Autenticação concluída com sucesso! Esta janela fechará automaticamente."
        if ok
        else html.escape(error or "Não foi possível concluir o login.")
    )
    accent = "#0A5CFF" if ok else "#DC2626"
    return f"""<!doctype html>
<html lang="pt-BR">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>Climo — {title}</title>
    <style>
      body {{
        margin: 0;
        min-height: 100vh;
        display: flex;
        align-items: center;
        justify-content: center;
        background: #F4F7FC;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
        color: #0B1B33;
        padding: 20px;
      }}
      .card {{
        max-width: 380px;
        width: 100%;
        background: #FFFFFF;
        border: 1px solid #E4EAF3;
        border-radius: 20px;
        padding: 24px;
        text-align: center;
      }}
      h1 {{
        margin: 0 0 8px;
        font-size: 18px;
        color: {accent};
      }}
      p {{
        margin: 0;
        font-size: 13px;
        line-height: 1.5;
        color: #5A6B85;
      }}
    </style>
  </head>
  <body>
    <div class="card">
      <h1>{title}</h1>
      <p>{msg}</p>
    </div>
    <script>
      (function () {{
        var payload = {payload_json};
        try {{
          if (window.opener && !window.opener.closed) {{
            window.opener.postMessage(payload, window.location.origin);
            setTimeout(function () {{ window.close(); }}, 250);
          }} else if (payload.type === 'OAUTH_AUTH_SUCCESS') {{
            window.location.href = '/';
          }}
        }} catch (e) {{}}
      }})();
    </script>
  </body>
</html>
"""


@dataclass
class PendingEmailVerification:
    email: str
    name: str
    salt_hex: str
    code_hash: str
    password_hash: str
    created_at: float
    expires_at: float
    last_sent_at: float
    attempts: int = 0


@dataclass
class PendingOAuthState:
    provider: str
    code_verifier: str
    nonce_hash: str
    redirect_uri: str
    link_user_id: str
    expires_at: float


class AuthService:
    """Gerencia contas verificadas, login por senha, OAuth 2.0 PKCE e sessões."""

    def __init__(
        self,
        state_dir: Path,
        *,
        keyring_backend: KeyringBackend | None = None,
        email_sender: Callable[[str, str, str], None] | None = None,
        oauth_http_post: Callable[[str, dict[str, str], dict[str, str]], dict[str, Any]] | None = None,
        oauth_http_get: Callable[[str, dict[str, str]], Any] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self._users_path = self.state_dir / "users.json"
        self._sessions_path = self.state_dir / "sessions.json"
        self._audit_path = self.state_dir / "auth_audit.jsonl"
        self._lock = threading.RLock()
        self._keyring = keyring_backend
        self._email_sender = email_sender
        self._oauth_http_post = oauth_http_post
        self._oauth_http_get = oauth_http_get
        self._clock = clock or time.time

        # Armazenamento em memória seguro caso o OS não tenha keyring (nunca em JSON de disco)
        self._ephemeral_secrets: dict[str, str] = {}

        self._pending_verifications: dict[str, PendingEmailVerification] = {}
        self._pending_oauth: dict[str, PendingOAuthState] = {}
        self._failed_pw_attempts: dict[str, deque[float]] = {}

    # -- Segredos OAuth (somente servidor) ----------------------------------

    def store_provider_token(self, provider: str, user_id: str, token: str) -> None:
        clean = (token or "").strip()
        if not clean:
            return
        key = oauth_token_secret_key(provider, user_id)
        try:
            saved = set_secret(key, clean, keyring_backend=self._keyring)
        except Exception:  # noqa: BLE001
            saved = False
        if saved:
            self._ephemeral_secrets.pop(key, None)
        else:
            # Fallback apenas em RAM do processo — nunca grava token OAuth em texto no disco
            self._ephemeral_secrets[key] = clean

    def get_provider_token(self, provider: str, user_id: str) -> str:
        key = oauth_token_secret_key(provider, user_id)
        val = get_secret(key, keyring_backend=self._keyring)
        if val:
            return val
        return self._ephemeral_secrets.get(key, "")

    def delete_provider_token(self, provider: str, user_id: str) -> None:
        key = oauth_token_secret_key(provider, user_id)
        self._ephemeral_secrets.pop(key, None)
        try:
            set_secret(key, "", keyring_backend=self._keyring)
        except Exception:  # noqa: BLE001
            pass

    # -- Persistência de Usuários & Sessões ---------------------------------

    def _load_users(self) -> list[dict[str, Any]]:
        if not self._users_path.is_file():
            return []
        try:
            data = json.loads(self._users_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [u for u in data if isinstance(u, dict) and u.get("id")]
        except (OSError, json.JSONDecodeError):
            pass
        return []

    def _save_users(self, users: list[dict[str, Any]]) -> None:
        _atomic_write_json(self._users_path, users)

    def _load_sessions(self) -> list[dict[str, Any]]:
        if not self._sessions_path.is_file():
            return []
        try:
            data = json.loads(self._sessions_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [s for s in data if isinstance(s, dict) and s.get("token_hash")]
        except (OSError, json.JSONDecodeError):
            pass
        return []

    def _save_sessions(self, sessions: list[dict[str, Any]]) -> None:
        # Limpa sessões expiradas/revogadas antigas antes de gravar
        now = _now_utc()
        kept: list[dict[str, Any]] = []
        for s in sessions:
            if s.get("revoked"):
                continue
            exp = _parse_iso(str(s.get("expires_at") or ""))
            if exp and exp <= now:
                continue
            kept.append(s)
        _atomic_write_json(self._sessions_path, kept[-200:])

    def _audit(self, event: str, *, email: str = "", user_id: str = "", provider: str = "", ok: bool = True, detail: str = "") -> None:
        entry = {
            "ts": _iso_utc(),
            "event": event,
            "ok": bool(ok),
            "email": email[:120] if email else "",
            "user_id": user_id[:64] if user_id else "",
            "provider": provider[:32] if provider else "",
            "detail": detail[:160] if detail else "",
        }
        try:
            with self._audit_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            try:
                os.chmod(self._audit_path, 0o600)
            except OSError:
                pass
        except OSError:
            pass

    @staticmethod
    def _public_user(user: dict[str, Any]) -> dict[str, Any]:
        providers_raw = user.get("providers") or {}
        providers_out: dict[str, dict[str, Any]] = {}
        for pname in SUPPORTED_PROVIDERS:
            pinfo = providers_raw.get(pname)
            if isinstance(pinfo, dict) and pinfo.get("subject"):
                providers_out[pname] = {
                    "connected": True,
                    "email": str(pinfo.get("email") or ""),
                    "username": str(pinfo.get("username") or ""),
                    "connected_at": str(pinfo.get("connected_at") or ""),
                }
            else:
                providers_out[pname] = {"connected": False}
        return {
            "id": str(user["id"]),
            "email": str(user["email"]),
            "name": str(user.get("name") or user["email"].split("@")[0]),
            "avatar_url": _safe_avatar_url(str(user.get("avatar_url") or "")),
            "email_verified": bool(user.get("email_verified")),
            "has_password": bool(user.get("password_hash")),
            "role": str(user.get("role") or "user"),
            "providers": providers_out,
            "created_at": str(user.get("created_at") or ""),
            "last_login_at": str(user.get("last_login_at") or ""),
        }

    @staticmethod
    def _public_session(sess: dict[str, Any], *, current_hash: str = "") -> dict[str, Any]:
        return {
            "id": str(sess.get("session_id") or ""),
            "auth_method": str(sess.get("auth_method") or "session"),
            "device_label": str(sess.get("device_label") or "Navegador"),
            "created_at": str(sess.get("created_at") or ""),
            "expires_at": str(sess.get("expires_at") or ""),
            "last_seen_at": str(sess.get("last_seen_at") or ""),
            "current": bool(current_hash and sess.get("token_hash") == current_hash),
        }

    # -- Configuração / Status ----------------------------------------------

    def smtp_configured(self) -> bool:
        return bool((os.getenv("SMTP_HOST") or "").strip())

    def _provider_creds(self, provider: str) -> tuple[str, str]:
        cfg = _OAUTH_CONFIGS.get(provider)
        if not cfg:
            return "", ""
        cid = (os.getenv(cfg["client_id_env"]) or "").strip()
        csec = (os.getenv(cfg["client_secret_env"]) or "").strip()
        return cid, csec

    def resolve_redirect_base(self, request_origin: str = "") -> str:
        env_base = (
            os.getenv("CLIMO_OAUTH_REDIRECT_BASE")
            or os.getenv("APP_URL")
            or ""
        ).strip().rstrip("/")
        if env_base:
            parsed = urllib.parse.urlsplit(env_base)
            if parsed.scheme in {"http", "https"} and parsed.netloc:
                return f"{parsed.scheme}://{parsed.netloc}"
        cand = (request_origin or "").strip().rstrip("/")
        if cand:
            parsed = urllib.parse.urlsplit(cand)
            host = (parsed.hostname or "").lower()
            if parsed.scheme in {"http", "https"} and host in {"127.0.0.1", "localhost", "::1"}:
                return f"{parsed.scheme}://{parsed.netloc}"
        return "http://127.0.0.1:8787"

    def oauth_callback_url(self, request_origin: str = "") -> str:
        return f"{self.resolve_redirect_base(request_origin)}/auth/callback"

    def providers_status(self, request_origin: str = "") -> dict[str, Any]:
        providers: dict[str, dict[str, Any]] = {}
        for pname in SUPPORTED_PROVIDERS:
            cfg = _OAUTH_CONFIGS[pname]
            cid, csec = self._provider_creds(pname)
            providers[pname] = {
                "provider": pname,
                "label": cfg["label"],
                "configured": bool(cid and csec),
                "client_id_env": cfg["client_id_env"],
                "client_secret_env": cfg["client_secret_env"],
            }
        return {
            "email_verification_enabled": True,
            "smtp_configured": self.smtp_configured() or self._email_sender is not None,
            "redirect_uri": self.oauth_callback_url(request_origin),
            "providers": providers,
        }

    # -- E-mail / Gmail com verificação por código --------------------------

    def _send_verification_email(self, email: str, name: str, code: str) -> str:
        if self._email_sender is not None:
            self._email_sender(email, name, code)
            return "sent"

        host = (os.getenv("SMTP_HOST") or "").strip()
        if not host:
            return "unconfigured"

        port = int((os.getenv("SMTP_PORT") or "587").strip() or "587")
        user = (os.getenv("SMTP_USER") or "").strip()
        password = (os.getenv("SMTP_PASS") or "").strip()
        sender = (os.getenv("SMTP_FROM") or user or "noreply@climo.local").strip()
        use_tls = (os.getenv("SMTP_USE_TLS") or "true").strip().lower() not in {"0", "false", "no", "off"}

        msg = EmailMessage()
        msg["Subject"] = f"Seu código de verificação Climo: {code}"
        msg["From"] = sender
        msg["To"] = email
        display = name or email.split("@")[0]
        msg.set_content(
            f"Olá, {display}!\n\n"
            f"Use o código abaixo para confirmar sua conta no Climo:\n\n"
            f"    {code}\n\n"
            f"Esse código expira em {VERIFY_CODE_TTL_S // 60} minutos.\n"
            f"Se você não solicitou esse acesso, ignore este e-mail."
        )
        try:
            if port == 465:
                ctx = ssl.create_default_context()
                with smtplib.SMTP_SSL(host, port, timeout=15, context=ctx) as smtp:
                    if user and password:
                        smtp.login(user, password)
                    smtp.send_message(msg)
            else:
                with smtplib.SMTP(host, port, timeout=15) as smtp:
                    if use_tls:
                        smtp.starttls(context=ssl.create_default_context())
                    if user and password:
                        smtp.login(user, password)
                    smtp.send_message(msg)
            return "sent"
        except Exception as exc:  # noqa: BLE001
            self._audit("email_send_failed", email=email, ok=False, detail=str(exc))
            raise AuthError(
                502,
                "Não foi possível enviar o e-mail de verificação via SMTP. Confira SMTP_HOST/USER/PASS.",
            ) from exc

    def register_email(
        self,
        email: str,
        *,
        name: str = "",
        password: str = "",
    ) -> dict[str, Any]:
        norm_email = normalize_email(email)
        clean_name = (name or "").strip()[:80]
        clean_pw = (password or "")
        if clean_pw and len(clean_pw) < 8:
            raise AuthError(400, "A senha opcional deve ter pelo menos 8 caracteres.")

        now = self._clock()
        with self._lock:
            existing = self._pending_verifications.get(norm_email)
            if existing and (now - existing.last_sent_at) < VERIFY_RESEND_COOLDOWN_S:
                wait_s = int(VERIFY_RESEND_COOLDOWN_S - (now - existing.last_sent_at)) + 1
                raise AuthError(
                    429,
                    f"Aguarde {wait_s}s antes de pedir um novo código.",
                    extra={"retry_after_s": wait_s},
                )

            code = f"{secrets.randbelow(1_000_000):06d}"
            salt_hex = secrets.token_hex(16)
            pw_hash = _hash_password(clean_pw) if clean_pw else (existing.password_hash if existing else "")

            delivery = self._send_verification_email(norm_email, clean_name, code)
            if delivery == "unconfigured":
                self._audit("email_register_no_smtp", email=norm_email, ok=False, detail="SMTP não configurado")
                raise AuthError(
                    503,
                    "Envio de e-mail não configurado no servidor. Defina SMTP_HOST/USER/PASS ou entre com Google/Microsoft/GitHub ou Token do PC.",
                    extra={"smtp_configured": False},
                )

            self._pending_verifications[norm_email] = PendingEmailVerification(
                email=norm_email,
                name=clean_name or (existing.name if existing else norm_email.split("@")[0]),
                salt_hex=salt_hex,
                code_hash=_hash_code(code, salt_hex),
                password_hash=pw_hash,
                created_at=now,
                expires_at=now + VERIFY_CODE_TTL_S,
                last_sent_at=now,
                attempts=0,
            )
            self._audit("email_code_sent", email=norm_email, ok=True)

        return {
            "ok": True,
            "email": norm_email,
            "expires_in_s": VERIFY_CODE_TTL_S,
            "resend_cooldown_s": VERIFY_RESEND_COOLDOWN_S,
            "delivery": delivery,
            "message": "Enviamos um código de 6 dígitos para o seu e-mail.",
        }

    def resend_verification_code(self, email: str) -> dict[str, Any]:
        norm_email = normalize_email(email)
        with self._lock:
            pending = self._pending_verifications.get(norm_email)
            name = pending.name if pending else ""
        return self.register_email(norm_email, name=name)

    def verify_email(
        self,
        email: str,
        code: str,
        *,
        device_label: str = "Navegador",
    ) -> dict[str, Any]:
        norm_email = normalize_email(email)
        clean_code = re.sub(r"\s+", "", str(code or ""))
        if not re.fullmatch(r"\d{6}", clean_code):
            raise AuthError(400, "Digite os 6 dígitos numéricos do código.")

        now = self._clock()
        with self._lock:
            pending = self._pending_verifications.get(norm_email)
            if pending is None:
                raise AuthError(400, "Nenhum código pendente para este e-mail. Solicite um novo código.")
            if now > pending.expires_at:
                self._pending_verifications.pop(norm_email, None)
                self._audit("email_verify_expired", email=norm_email, ok=False)
                raise AuthError(400, "Código expirado. Solicite um novo código de verificação.")
            if pending.attempts >= VERIFY_MAX_ATTEMPTS:
                self._pending_verifications.pop(norm_email, None)
                self._audit("email_verify_locked", email=norm_email, ok=False)
                raise AuthError(429, "Limite de 5 tentativas atingido. Solicite um novo código.")

            candidate = _hash_code(clean_code, pending.salt_hex)
            if not hmac.compare_digest(candidate, pending.code_hash):
                pending.attempts += 1
                remaining = max(0, VERIFY_MAX_ATTEMPTS - pending.attempts)
                self._audit("email_verify_wrong_code", email=norm_email, ok=False, detail=f"restam {remaining}")
                if remaining == 0:
                    self._pending_verifications.pop(norm_email, None)
                    raise AuthError(429, "Código inválido. Limite de 5 tentativas atingido; solicite um novo código.")
                raise AuthError(
                    400,
                    f"Código incorreto. Você ainda tem {remaining} tentativa(s).",
                    extra={"attempts_remaining": remaining},
                )

            # Uso único: remove desafio imediatamente
            self._pending_verifications.pop(norm_email, None)
            user = self._upsert_user_locked(
                email=norm_email,
                name=pending.name,
                email_verified=True,
                password_hash=pending.password_hash or None,
            )
            token, sess = self._create_session_locked(
                user["id"],
                auth_method="email_code",
                device_label=device_label,
            )
            self._audit("email_verified_login", email=norm_email, user_id=user["id"], ok=True)
            return {
                "ok": True,
                "session_token": token,
                "user": self._public_user(user),
                "session": self._public_session(sess, current_hash=_sha256_hex(token)),
            }

    def login_with_password(
        self,
        email: str,
        password: str,
        *,
        device_label: str = "Navegador",
    ) -> dict[str, Any]:
        norm_email = normalize_email(email)
        raw_pw = str(password or "")
        if not raw_pw:
            raise AuthError(400, "Informe sua senha.")

        now = self._clock()
        with self._lock:
            hist = self._failed_pw_attempts.setdefault(norm_email, deque())
            while hist and (now - hist[0]) > 300:
                hist.popleft()
            if len(hist) >= 6:
                raise AuthError(429, "Muitas tentativas de senha. Aguarde alguns minutos.")

            users = self._load_users()
            user = next((u for u in users if u.get("email") == norm_email), None)
            if not user or not user.get("email_verified") or not _verify_password(raw_pw, str(user.get("password_hash") or "")):
                hist.append(now)
                self._audit("password_login_failed", email=norm_email, ok=False)
                raise AuthError(401, "E-mail ou senha inválidos.")

            hist.clear()
            user["last_login_at"] = _iso_utc()
            self._save_users(users)
            token, sess = self._create_session_locked(
                user["id"],
                auth_method="password",
                device_label=device_label,
            )
            self._audit("password_login_ok", email=norm_email, user_id=user["id"], ok=True)
            return {
                "ok": True,
                "session_token": token,
                "user": self._public_user(user),
                "session": self._public_session(sess, current_hash=_sha256_hex(token)),
            }

    # -- OAuth 2.0 + PKCE (Google / Microsoft / GitHub) ---------------------

    def _cleanup_oauth_states_locked(self, now: float) -> None:
        expired = [k for k, v in self._pending_oauth.items() if now > v.expires_at]
        for k in expired:
            self._pending_oauth.pop(k, None)
        while len(self._pending_oauth) >= OAUTH_MAX_PENDING_STATES:
            oldest_key = next(iter(self._pending_oauth))
            self._pending_oauth.pop(oldest_key, None)

    def start_oauth(
        self,
        provider: str,
        *,
        request_origin: str = "",
        link_user_id: str = "",
    ) -> dict[str, Any]:
        pname = (provider or "").strip().lower()
        if pname not in _OAUTH_CONFIGS:
            raise AuthError(400, f"Provedor OAuth não suportado: {pname}")
        cfg = _OAUTH_CONFIGS[pname]
        cid, csec = self._provider_creds(pname)
        if not cid or not csec:
            raise AuthError(
                503,
                f"Configure {cfg['client_id_env']} e {cfg['client_secret_env']} no servidor para entrar com {cfg['label']}.",
                extra={"provider": pname, "configured": False},
            )

        redirect_uri = self.oauth_callback_url(request_origin)
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        code_verifier = secrets.token_urlsafe(64)
        code_challenge = _pkce_challenge(code_verifier)
        now = self._clock()

        with self._lock:
            self._cleanup_oauth_states_locked(now)
            self._pending_oauth[state] = PendingOAuthState(
                provider=pname,
                code_verifier=code_verifier,
                nonce_hash=_sha256_hex(nonce),
                redirect_uri=redirect_uri,
                link_user_id=link_user_id,
                expires_at=now + OAUTH_STATE_TTL_S,
            )

        params: dict[str, str] = {
            "client_id": cid,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": cfg["scope"],
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        if pname == "google":
            params["access_type"] = "offline"
            params["prompt"] = "select_account"
        elif pname == "microsoft":
            params["response_mode"] = "query"
            params["prompt"] = "select_account"

        url = f"{cfg['auth_url']}?{urllib.parse.urlencode(params)}"
        return {
            "ok": True,
            "provider": pname,
            "url": url,
            "state": state,
            "nonce": nonce,
            "redirect_uri": redirect_uri,
            "expires_in_s": OAUTH_STATE_TTL_S,
        }

    def _http_post_form(self, url: str, data: dict[str, str], headers: dict[str, str]) -> dict[str, Any]:
        if self._oauth_http_post is not None:
            return self._oauth_http_post(url, data, headers)
        encoded = urllib.parse.urlencode(data).encode("utf-8")
        req_headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
        req_headers.update(headers)
        req = urllib.request.Request(url, data=encoded, headers=req_headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:240]
            raise AuthError(400, f"Falha ao trocar código OAuth ({exc.code}): {body}") from exc
        except Exception as exc:  # noqa: BLE001
            raise AuthError(500, f"Erro de rede ao autenticar no provedor: {exc}") from exc

    def _http_get_json(self, url: str, headers: dict[str, str]) -> Any:
        if self._oauth_http_get is not None:
            return self._oauth_http_get(url, headers)
        req_headers = {"Accept": "application/json", "User-Agent": "Climo-Control/3.3"}
        req_headers.update(headers)
        req = urllib.request.Request(url, headers=req_headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:240]
            raise AuthError(400, f"Falha ao consultar perfil OAuth ({exc.code}): {body}") from exc
        except Exception as exc:  # noqa: BLE001
            raise AuthError(500, f"Erro ao consultar perfil do provedor: {exc}") from exc

    def _fetch_provider_profile(self, provider: str, access_token: str) -> dict[str, Any]:
        cfg = _OAUTH_CONFIGS[provider]
        auth_headers = {"Authorization": f"Bearer {access_token}"}
        profile = self._http_get_json(cfg["userinfo_url"], auth_headers)
        if not isinstance(profile, dict):
            raise AuthError(400, "Resposta de perfil inválida do provedor OAuth.")

        if provider == "google":
            if not profile.get("email_verified"):
                raise AuthError(403, "Sua conta Google precisa estar com o e-mail verificado.")
            email = normalize_email(str(profile.get("email") or ""))
            return {
                "subject": str(profile.get("sub") or ""),
                "email": email,
                "name": str(profile.get("name") or email.split("@")[0]),
                "avatar_url": _safe_avatar_url(str(profile.get("picture") or "")),
                "username": email,
                "email_verified": True,
            }

        if provider == "microsoft":
            raw_email = str(profile.get("mail") or profile.get("userPrincipalName") or "")
            email = normalize_email(raw_email)
            return {
                "subject": str(profile.get("id") or ""),
                "email": email,
                "name": str(profile.get("displayName") or email.split("@")[0]),
                "avatar_url": "",
                "username": str(profile.get("userPrincipalName") or email),
                "email_verified": True,
            }

        # GitHub: consulta /user/emails para garantir e-mail verificado primário
        emails_url = cfg["emails_url"]
        email = ""
        verified = False
        try:
            emails = self._http_get_json(emails_url, auth_headers)
            if isinstance(emails, list):
                primary = next((e for e in emails if isinstance(e, dict) and e.get("primary") and e.get("verified")), None)
                any_verified = next((e for e in emails if isinstance(e, dict) and e.get("verified")), None)
                chosen = primary or any_verified
                if chosen and chosen.get("email"):
                    email = normalize_email(str(chosen["email"]))
                    verified = True
        except AuthError:
            pass
        if not email:
            raw_email = str(profile.get("email") or "")
            if raw_email:
                email = normalize_email(raw_email)
                verified = True
        if not email or not verified:
            raise AuthError(403, "Sua conta GitHub precisa ter um e-mail verificado público ou autorizado.")
        return {
            "subject": str(profile.get("id") or ""),
            "email": email,
            "name": str(profile.get("name") or profile.get("login") or email.split("@")[0]),
            "avatar_url": _safe_avatar_url(str(profile.get("avatar_url") or "")),
            "username": str(profile.get("login") or ""),
            "email_verified": True,
        }

    def finish_oauth(
        self,
        *,
        state: str,
        code: str,
        nonce_cookie: str,
        provider_hint: str = "",
        device_label: str = "Navegador",
    ) -> dict[str, Any]:
        clean_state = (state or "").strip()
        clean_code = (code or "").strip()
        if not clean_state or not clean_code:
            raise AuthError(400, "Parâmetros OAuth ausentes (state/code).")

        now = self._clock()
        with self._lock:
            pending = self._pending_oauth.pop(clean_state, None)
        if pending is None:
            raise AuthError(400, "Estado OAuth inválido ou já utilizado. Tente novamente.")
        if now > pending.expires_at:
            raise AuthError(400, "Sessão OAuth expirada. Tente novamente.")
        if provider_hint and provider_hint.strip().lower() != pending.provider:
            raise AuthError(400, "Provedor OAuth divergente do estado iniciado.")

        # Valida cookie anti-CSRF em tempo constante
        if not nonce_cookie:
            raise AuthError(403, "Cookie de segurança OAuth ausente. Permita cookies e tente novamente.")
        cand_hash = _sha256_hex(nonce_cookie)
        if not hmac.compare_digest(cand_hash, pending.nonce_hash):
            raise AuthError(403, "Falha na validação anti-CSRF do login OAuth.")

        cfg = _OAUTH_CONFIGS[pending.provider]
        cid, csec = self._provider_creds(pending.provider)
        if not cid or not csec:
            raise AuthError(503, f"Credenciais OAuth não configuradas para {cfg['label']}.")

        token_resp = self._http_post_form(
            cfg["token_url"],
            {
                "client_id": cid,
                "client_secret": csec,
                "code": clean_code,
                "redirect_uri": pending.redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": pending.code_verifier,
            },
            {"Accept": "application/json"},
        )
        access_token = str(token_resp.get("access_token") or "").strip()
        if not access_token:
            err_desc = str(token_resp.get("error_description") or token_resp.get("error") or "sem access_token")
            raise AuthError(400, f"Provedor não retornou autorização válida: {err_desc[:120]}")

        profile = self._fetch_provider_profile(pending.provider, access_token)
        if not profile.get("subject"):
            raise AuthError(400, "Identificador de conta ausente no provedor OAuth.")

        with self._lock:
            user = self._upsert_user_locked(
                email=profile["email"],
                name=profile["name"],
                avatar_url=profile["avatar_url"],
                email_verified=True,
                link_user_id=pending.link_user_id,
                provider_name=pending.provider,
                provider_info={
                    "subject": profile["subject"],
                    "email": profile["email"],
                    "username": profile["username"],
                    "connected_at": _iso_utc(),
                },
            )
            # Token OAuth guardado exclusivamente no cofre server-side
            self.store_provider_token(pending.provider, user["id"], access_token)
            token, sess = self._create_session_locked(
                user["id"],
                auth_method=pending.provider,
                device_label=device_label,
            )
            self._audit("oauth_login_ok", email=user["email"], user_id=user["id"], provider=pending.provider, ok=True)

        return {
            "ok": True,
            "provider": pending.provider,
            "session_token": token,
            "user": self._public_user(user),
            "session": self._public_session(sess, current_hash=_sha256_hex(token)),
        }

    # -- Gestão interna de usuários e sessões -------------------------------

    def _upsert_user_locked(
        self,
        *,
        email: str,
        name: str = "",
        avatar_url: str = "",
        email_verified: bool = False,
        password_hash: str | None = None,
        link_user_id: str = "",
        provider_name: str = "",
        provider_info: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        users = self._load_users()
        user: dict[str, Any] | None = None

        if link_user_id:
            user = next((u for u in users if u.get("id") == link_user_id), None)
        if user is None and provider_name and provider_info and provider_info.get("subject"):
            subj = str(provider_info["subject"])
            for u in users:
                p = (u.get("providers") or {}).get(provider_name)
                if isinstance(p, dict) and str(p.get("subject") or "") == subj:
                    user = u
                    break
        if user is None:
            user = next((u for u in users if u.get("email") == email), None)

        now_iso = _iso_utc()
        if user is None:
            user = {
                "id": f"usr_{secrets.token_hex(8)}",
                "email": email,
                "name": name or email.split("@")[0],
                "avatar_url": _safe_avatar_url(avatar_url),
                "email_verified": bool(email_verified),
                "password_hash": password_hash or "",
                "role": "owner" if not users else "user",
                "providers": {},
                "created_at": now_iso,
                "last_login_at": now_iso,
            }
            users.append(user)
        else:
            if name and (not user.get("name") or user.get("name") == user.get("email", "").split("@")[0]):
                user["name"] = name
            if avatar_url and not user.get("avatar_url"):
                user["avatar_url"] = _safe_avatar_url(avatar_url)
            if email_verified:
                user["email_verified"] = True
            if password_hash:
                user["password_hash"] = password_hash
            user["last_login_at"] = now_iso

        if provider_name and provider_info:
            provs = user.setdefault("providers", {})
            provs[provider_name] = provider_info

        self._save_users(users)
        return user

    def _create_session_locked(
        self,
        user_id: str,
        *,
        auth_method: str,
        device_label: str = "Navegador",
    ) -> tuple[str, dict[str, Any]]:
        token = f"{SESSION_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
        token_hash = _sha256_hex(token)
        now = _now_utc()
        sess = {
            "session_id": f"ses_{secrets.token_hex(6)}",
            "token_hash": token_hash,
            "user_id": user_id,
            "auth_method": auth_method,
            "device_label": (device_label or "Navegador").strip()[:80],
            "created_at": _iso_utc(now),
            "last_seen_at": _iso_utc(now),
            "expires_at": _iso_utc(now + timedelta(days=SESSION_TTL_DAYS)),
            "revoked": False,
        }
        sessions = self._load_sessions()
        sessions.append(sess)
        self._save_sessions(sessions)
        return token, sess

    def validate_session_token(self, token: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
        raw = (token or "").strip()
        if not raw or not raw.startswith(SESSION_TOKEN_PREFIX):
            return None
        target_hash = _sha256_hex(raw)
        now = _now_utc()
        with self._lock:
            sessions = self._load_sessions()
            matched: dict[str, Any] | None = None
            for s in sessions:
                if s.get("revoked"):
                    continue
                if hmac.compare_digest(str(s.get("token_hash") or ""), target_hash):
                    exp = _parse_iso(str(s.get("expires_at") or ""))
                    if exp and exp > now:
                        matched = s
                        break
            if matched is None:
                return None
            users = self._load_users()
            user = next((u for u in users if u.get("id") == matched.get("user_id")), None)
            if user is None:
                return None
            # Atualiza last_seen sem excesso de escrita (a cada > 60s)
            last_seen = _parse_iso(str(matched.get("last_seen_at") or ""))
            if not last_seen or (now - last_seen).total_seconds() > 60:
                matched["last_seen_at"] = _iso_utc(now)
                self._save_sessions(sessions)
            return self._public_user(user), self._public_session(matched, current_hash=target_hash)

    def revoke_session_by_token(self, token: str) -> bool:
        raw = (token or "").strip()
        if not raw or not raw.startswith(SESSION_TOKEN_PREFIX):
            return False
        target_hash = _sha256_hex(raw)
        with self._lock:
            sessions = self._load_sessions()
            changed = False
            for s in sessions:
                if hmac.compare_digest(str(s.get("token_hash") or ""), target_hash):
                    s["revoked"] = True
                    changed = True
                    self._audit("session_logout", user_id=str(s.get("user_id") or ""), ok=True)
            if changed:
                self._save_sessions(sessions)
            return changed

    def list_sessions(self, user_id: str, *, current_token: str = "") -> list[dict[str, Any]]:
        cur_hash = _sha256_hex(current_token) if current_token.startswith(SESSION_TOKEN_PREFIX) else ""
        with self._lock:
            sessions = self._load_sessions()
            out = [
                self._public_session(s, current_hash=cur_hash)
                for s in sessions
                if s.get("user_id") == user_id and not s.get("revoked")
            ]
        out.sort(key=lambda x: x.get("last_seen_at") or "", reverse=True)
        return out

    def revoke_session_by_id(self, user_id: str, session_id: str) -> bool:
        clean_id = (session_id or "").strip()
        if not clean_id:
            return False
        with self._lock:
            sessions = self._load_sessions()
            changed = False
            for s in sessions:
                if s.get("user_id") == user_id and s.get("session_id") == clean_id:
                    s["revoked"] = True
                    changed = True
                    self._audit("session_revoked", user_id=user_id, ok=True, detail=clean_id)
            if changed:
                self._save_sessions(sessions)
            return changed

    def update_profile(self, user_id: str, *, name: str) -> dict[str, Any]:
        clean_name = (name or "").strip()[:80]
        if not clean_name:
            raise AuthError(400, "O nome não pode ficar vazio.")
        with self._lock:
            users = self._load_users()
            user = next((u for u in users if u.get("id") == user_id), None)
            if user is None:
                raise AuthError(404, "Usuário não encontrado.")
            user["name"] = clean_name
            self._save_users(users)
            return self._public_user(user)

    def unlink_provider(self, user_id: str, provider: str) -> dict[str, Any]:
        pname = (provider or "").strip().lower()
        if pname not in SUPPORTED_PROVIDERS:
            raise AuthError(400, "Provedor inválido.")
        with self._lock:
            users = self._load_users()
            user = next((u for u in users if u.get("id") == user_id), None)
            if user is None:
                raise AuthError(404, "Usuário não encontrado.")
            provs = user.get("providers") or {}
            if pname not in provs:
                return self._public_user(user)
            remaining = [k for k, v in provs.items() if k != pname and isinstance(v, dict) and v.get("subject")]
            if not remaining and not user.get("password_hash") and not user.get("email_verified"):
                raise AuthError(400, "Conecte outra forma de login antes de desvincular este provedor.")
            provs.pop(pname, None)
            user["providers"] = provs
            self._save_users(users)
            self.delete_provider_token(pname, user_id)
            self._audit("provider_unlinked", email=user["email"], user_id=user_id, provider=pname, ok=True)
            return self._public_user(user)
