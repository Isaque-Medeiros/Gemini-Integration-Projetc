"""Armazenamento estruturado (``settings.json``), Cofre de Credenciais (``keyring``)
e migração segura de ``.env`` legado (Fase 7 — Empacotamento / Microsoft Store).

Garante que:
* Nenhuma configuração ou segredo seja gravado em ``install_dir`` (somente leitura).
* Configurações não-secretas vivam em ``<data_dir>/settings.json``.
* Chaves de API e tokens sensíveis (``DEEPSEEK_API_KEY``, ``GEMINI_API_KEY``,
  ``OPENAI_API_KEY``, ``INBOX_TOKEN``, ``QUEUE_SECRET``) sejam armazenados no
  Cofre de Credenciais do Sistema (``keyring``, serviço ``"Climo"``) em vez de
  texto claro em disco.
* Consentimento explícito de privacidade/onboarding exigido pela Microsoft Store
  fique auditável em ``settings.json``.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

KEYRING_SERVICE = "Climo"
CONSENT_VERSION = "1.0"

SECRET_ENV_KEYS: tuple[str, ...] = (
    "DEEPSEEK_API_KEY",
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "INBOX_TOKEN",
    "QUEUE_SECRET",
)

# Chaves não-secretas suportadas em settings.json (env_var -> chave json)
SETTING_ENV_MAP: dict[str, str] = {
    "DEEPSEEK_BASE_URL": "deepseek_base_url",
    "OPENAI_BASE_URL": "openai_base_url",
    "OLLAMA_BASE_URL": "ollama_base_url",
    "MODEL_GEMINI_FAST": "model_gemini_fast",
    "MODEL_GEMINI_REASONING": "model_gemini_reasoning",
    "MODEL_VISION_CLOUD": "model_vision_cloud",
    "MODEL_DEEPSEEK_API": "model_deepseek_api",
    "MODEL_DEEPSEEK_REASONER": "model_deepseek_reasoner",
    "MODEL_DEEPSEEK_LOCAL": "model_deepseek_local",
    "MODEL_GEMMA_LOCAL": "model_gemma_local",
    "MODEL_VISION_LOCAL": "model_vision_local",
    "DEFAULT_MODEL": "default_model",
    "LLM_TIMEOUT_S": "llm_timeout_s",
    "LLM_MAX_RETRIES": "llm_max_retries",
    "PREFER_LOCAL_WHEN_OFFLINE": "prefer_local_when_offline",
    "LLM_FALLBACK_LOCAL": "llm_fallback_local",
    "VISION_ENABLED": "vision_enabled",
    "SOM_OVERLAY_ENABLED": "som_overlay_enabled",
    "MAX_BROWSER_STEPS": "max_browser_steps",
    "BROWSER_HEADLESS": "browser_headless",
    "BROWSER_CHANNEL": "browser_channel",
    "BROWSER_ALLOW_FILE_URLS": "browser_allow_file_urls",
    "TASK_TIMEOUT_S": "task_timeout_s",
    "MAX_RETRIES": "max_retries",
    "RETRY_BACKOFF_S": "retry_backoff_s",
    "MAX_PARALLEL": "max_parallel",
    "QUEUE_WAIT_S": "fila_espera_s",
    "TOKEN_ECONOMY_MODE": "token_economy_modo",
    "RETENCAO_DIAS": "retencao_dias",
    "LEDGER_MAX": "ledger_max",
    "ALERTA_2FA_TELEFONE": "alerta_2fa_telefone",
    "STRICT_SIGNATURE": "strict_signature",
    "SEGURANCA_RESTRITA": "seguranca_restrita",
    "ALLOWED_RECIPIENTS": "allowed_recipients",
    "ALLOWED_DOMAINS": "allowed_domains",
    "ALLOW_GIT_PUSH": "allow_git_push",
    "ALLOW_ORDER_PASSWORDS": "permitir_senha_em_ordem",
    "DSH_CMD": "dsh_cmd",
    "PREFER_DSH": "prefer_dsh",
    "DSH_PERMISSION_MODE": "dsh_permission_mode",
    "DSH_TIMEOUT_S": "dsh_timeout_s",
    "MAX_CODE_STEPS": "max_code_steps",
    "CAMINHO_REA": "rea_path",
    "CAMINHO_BOT_LINKS": "bot_links_path",
    "CHROME_PATH": "chrome_path",
    "CHROME_USER_DATA": "chrome_user_data",
    "ENCERRAR_CHROME": "encerrar_chrome_automatico",
    "WHATSAPP_HEADLESS": "whatsapp_headless",
    "GUI_FAILSAFE": "gui_failsafe",
    "INBOX_ENABLED": "inbox_enabled",
    "INBOX_HOST": "inbox_host",
    "INBOX_PORT": "inbox_port",
    "STREAM_FPS": "stream_fps",
    "STREAM_SCALE": "stream_scale",
    "STREAM_QUALITY": "stream_quality",
    "STREAM_REMOTE_CONTROL": "stream_remote_control",
    "VOICE_STT_BACKEND": "voice_stt_backend",
    "VOICE_STT_MODEL": "voice_stt_model",
    "VOICE_TTS_VOICE": "voice_tts_voice",
    "VOICE_LANGUAGE": "voice_language",
    "ANIMATIONS_ENABLED": "animations_enabled",
}

ENV_BY_SETTING: dict[str, str] = {v: k for k, v in SETTING_ENV_MAP.items()}


class KeyringBackend(Protocol):
    def get_password(self, service_name: str, username: str) -> str | None: ...
    def set_password(self, service_name: str, username: str, password: str) -> None: ...
    def delete_password(self, service_name: str, username: str) -> None: ...


def _default_keyring() -> KeyringBackend | None:
    try:
        import keyring  # type: ignore[import-not-found]

        return keyring
    except Exception:  # noqa: BLE001
        return None


def settings_path(data_dir: Path) -> Path:
    return Path(data_dir) / "settings.json"


def load_settings(data_dir: Path) -> dict[str, Any]:
    """Lê ``<data_dir>/settings.json`` (devolve dict vazio se inexistente/corrompido)."""
    arq = settings_path(data_dir)
    if not arq.is_file():
        return {}
    try:
        dados = json.loads(arq.read_text(encoding="utf-8"))
        return dados if isinstance(dados, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_settings(data_dir: Path, payload: Mapping[str, Any]) -> Path:
    """Persiste ``<data_dir>/settings.json`` de forma atômica, sem segredos em texto."""
    data_root = Path(data_dir)
    data_root.mkdir(parents=True, exist_ok=True)
    arq = settings_path(data_root)

    limpo = dict(payload)
    for sec in SECRET_ENV_KEYS:
        limpo.pop(sec, None)
        limpo.pop(sec.lower(), None)

    tmp = data_root / "settings.json.tmp"
    tmp.write_text(json.dumps(limpo, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, arq)
    return arq


def update_settings(data_dir: Path, patch: Mapping[str, Any]) -> dict[str, Any]:
    atual = load_settings(data_dir)
    atual.update(dict(patch))
    save_settings(data_dir, atual)
    return atual


def get_secret(
    key: str,
    *,
    keyring_backend: KeyringBackend | None = None,
) -> str:
    """Busca segredo em ``os.getenv`` primeiro e depois no ``keyring`` (serviço Climo)."""
    env_val = (os.getenv(key) or "").strip()
    if env_val:
        return env_val
    kr = keyring_backend or _default_keyring()
    if kr is None:
        return ""
    try:
        val = kr.get_password(KEYRING_SERVICE, key)
        return (val or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def set_secret(
    key: str,
    value: str,
    *,
    keyring_backend: KeyringBackend | None = None,
) -> bool:
    """Salva um segredo no Cofre de Credenciais do sistema."""
    kr = keyring_backend or _default_keyring()
    if kr is None:
        return False
    clean = (value or "").strip()
    if not clean:
        try:
            kr.delete_password(KEYRING_SERVICE, key)
        except Exception:  # noqa: BLE001
            pass
        return True
    kr.set_password(KEYRING_SERVICE, key, clean)
    return True


def _parse_env_file(env_file: Path) -> dict[str, str]:
    """Lê pares ``CHAVE=VALOR`` de um arquivo ``.env`` sem dependências externas."""
    if not env_file.is_file():
        return {}
    out: dict[str, str] = {}
    for raw_line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.lower().startswith("export "):
            line = line[7:].strip()
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
            val = val[1:-1]
        if key:
            out[key] = val
    return out


def migrate_env_to_settings_and_keyring(
    env_file: Path,
    data_dir: Path,
    *,
    keyring_backend: KeyringBackend | None = None,
    scrub_env_secrets: bool = True,
    overwrite_existing: bool = False,
) -> dict[str, Any]:
    """Migra ``.env`` legado para ``settings.json`` + ``keyring`` removendo segredos em texto.

    Retorna um resumo com quantidades migradas e caminhos gravados.
    """
    pares = _parse_env_file(env_file)
    if not pares:
        return {
            "migrated": False,
            "reason": "arquivo .env ausente ou vazio",
            "settings_migrated": 0,
            "secrets_migrated": 0,
        }

    kr = keyring_backend or _default_keyring()
    atuais = load_settings(data_dir)
    settings_migrados = 0
    secrets_migrados = 0
    secrets_pendentes: list[str] = []

    for env_key, raw_val in pares.items():
        if not raw_val:
            continue
        if env_key in SECRET_ENV_KEYS:
            if kr is not None:
                kr.set_password(KEYRING_SERVICE, env_key, raw_val)
                secrets_migrados += 1
            else:
                secrets_pendentes.append(env_key)
        elif env_key in SETTING_ENV_MAP:
            json_key = SETTING_ENV_MAP[env_key]
            if overwrite_existing or json_key not in atuais:
                atuais[json_key] = raw_val
                settings_migrados += 1

    atuais["migrated_from_env"] = True
    atuais["migrated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    saved_path = save_settings(data_dir, atuais)

    # Remove segredos em texto plano do .env legado somente se o cofre conseguiu guardar
    scrubbed = False
    if scrub_env_secrets and secrets_migrados > 0 and not secrets_pendentes and env_file.is_file():
        linhas_novas: list[str] = []
        pattern = re.compile(r"^\s*(?:export\s+)?(" + "|".join(SECRET_ENV_KEYS) + r")\s*=")
        for linha in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
            m = pattern.match(linha)
            if m:
                linhas_novas.append(f"{m.group(1)}=  # migrado para o Cofre de Credenciais (keyring)")
            else:
                linhas_novas.append(linha)
        try:
            env_file.write_text("\n".join(linhas_novas) + "\n", encoding="utf-8")
            scrubbed = True
        except OSError:
            scrubbed = False

    return {
        "migrated": True,
        "settings_path": str(saved_path),
        "settings_migrated": settings_migrados,
        "secrets_migrated": secrets_migrados,
        "secrets_pending_keyring": secrets_pendentes,
        "env_scrubbed": scrubbed,
    }


def apply_settings_to_env(data_dir: Path) -> None:
    """Carrega ``settings.json`` como fallback de ambiente sem sobrescrever ``os.environ``."""
    dados = load_settings(data_dir)
    if not dados:
        return
    for json_key, env_key in ENV_BY_SETTING.items():
        if env_key in os.environ:
            continue
        if json_key in dados:
            val = dados[json_key]
        elif env_key in dados:
            val = dados[env_key]
        else:
            continue
        if isinstance(val, bool):
            os.environ[env_key] = "true" if val else "false"
        elif isinstance(val, list):
            os.environ[env_key] = ",".join(str(x) for x in val)
        elif val is not None and str(val).strip() != "":
            os.environ[env_key] = str(val)


def has_onboarding_consent(data_dir: Path) -> bool:
    dados = load_settings(data_dir)
    return bool(dados.get("onboarding_accepted")) and dados.get("consent_version") == CONSENT_VERSION


def accept_onboarding_consent(data_dir: Path) -> dict[str, Any]:
    return update_settings(
        data_dir,
        {
            "onboarding_accepted": True,
            "consent_version": CONSENT_VERSION,
            "onboarding_accepted_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        },
    )
