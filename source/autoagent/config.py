"""Configuração central do Climo (identificador interno: autoagent).

Separa estritamente:
* ``install_dir`` — diretório de binários e estáticos (somente leitura em MSIX);
* ``data_dir`` — diretório gravável do usuário (``%LOCALAPPDATA%\\Climo`` ou
  container MSIX ``LocalCache\\Local\\Climo``), onde vivem ``settings.json``,
  ``logs/``, ``state/``, ``queue/``, ``projects/`` e ``ChromeProfile/``.

Chaves de API e tokens sensíveis são buscados em variáveis de ambiente e no
Cofre de Credenciais do sistema (``keyring``, serviço ``"Climo"``).
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

try:  # python-dotenv é opcional em runtime empacotado, mas usado quando instalado
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    def load_dotenv(*_args, **_kwargs) -> bool:  # type: ignore[misc]
        return False

from .settings_store import KeyringBackend, apply_settings_to_env, get_secret

# --------------------------------------------------------------------------- #
# Utilidades
# --------------------------------------------------------------------------- #

_PROBLEMAS: list[str] = []


def _registrar_problema(mensagem: str) -> None:
    if mensagem not in _PROBLEMAS:
        _PROBLEMAS.append(mensagem)


def _env(name: str, default: str = "") -> str:
    """Lê uma variável de ambiente já carregada, sem espaços nas pontas."""
    return (os.getenv(name) or default).strip()


def _env_bool(name: str, default: bool = False) -> bool:
    raw = _env(name)
    if not raw:
        return default
    valor = raw.strip().lower()
    if valor in {"1", "true", "sim", "yes", "on"}:
        return True
    if valor in {"0", "false", "nao", "não", "no", "off"}:
        return False
    _registrar_problema(
        f"{name}={raw!r} não é um booleano válido; usando o padrão {default!r}. "
        "Valores aceitos: true/false, sim/nao, 1/0, on/off."
    )
    return default


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        _registrar_problema(
            f"{name}={raw!r} não é um inteiro válido; usando o padrão {default!r}."
        )
        return default


def _env_port(name: str, default: int) -> int:
    porta = _env_int(name, default)
    if not 1 <= porta <= 65535:
        _registrar_problema(
            f"{name}={porta} está fora do intervalo 1..65535; usando o padrão {default}."
        )
        return default
    return porta


def _env_list(name: str) -> list[str]:
    raw = _env(name)
    if not raw:
        return []
    for sep in (";", ","):
        raw = raw.replace(sep, "|")
    return [item.strip() for item in raw.split("|") if item.strip()]


def _resolve(path_str: str, base: Path) -> Path:
    """Resolve um caminho relativo contra ``data_dir`` (gravável)."""
    path = Path(path_str).expanduser()
    if not path.is_absolute():
        path = base / path
    return path


def _default_local_appdata() -> Path:
    if os.name == "nt":
        raw = os.getenv("LOCALAPPDATA")
        return Path(raw) if raw else (Path.home() / "AppData" / "Local")
    raw = os.getenv("LOCALAPPDATA") or os.getenv("XDG_DATA_HOME")
    return Path(raw) if raw else (Path.home() / ".local" / "share")


def detect_msix_pfn(install_dir: Path | None = None) -> str:
    """Detecta o Package Family Name (PFN) quando executado dentro de um pacote MSIX."""
    pfn = (os.getenv("PACKAGE_FAMILY_NAME") or os.getenv("CLIMO_MSIX_PFN") or "").strip()
    if pfn:
        return pfn
    target = str(install_dir or Path(__file__).resolve())
    marker = "WindowsApps\\"
    idx = target.lower().find(marker.lower())
    if idx >= 0:
        rest = target[idx + len(marker) :].split("\\", 1)[0]
        if "_" in rest:
            return rest
    return ""


def _dir_is_writable(path: Path) -> bool:
    """Testa se ``path`` aceita criação de arquivos sem deixar lixo permanente."""
    try:
        if not path.exists() or not os.access(path, os.W_OK):
            return False
        probe = path / f".climo_write_probe_{os.getpid()}"
        fd = os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def resolve_install_and_data_dirs(
    *,
    data_dir_override: Path | None = None,
) -> tuple[Path, Path, bool]:
    """Separa ``install_dir`` (somente leitura) de ``data_dir`` (gravável)."""
    override_install = _env("CLIMO_INSTALL_DIR")
    if override_install:
        install_dir = Path(override_install).expanduser().resolve()
    elif getattr(sys, "frozen", False):
        install_dir = Path(sys.executable).resolve().parent
    else:
        install_dir = Path(__file__).resolve().parent.parent

    pfn = detect_msix_pfn(install_dir)
    msix_packaged = bool(pfn or _env_bool("CLIMO_MSIX", False))

    if data_dir_override is not None:
        return install_dir, Path(data_dir_override).expanduser(), msix_packaged

    explicit_data = _env("CLIMO_DATA_DIR") or _env("CLIMO_HOME") or _env("AUTOAGENT_HOME")
    if explicit_data:
        return install_dir, Path(explicit_data).expanduser(), msix_packaged

    localappdata = _default_local_appdata()
    if msix_packaged:
        if pfn:
            data_dir = localappdata / "Packages" / pfn / "LocalCache" / "Local" / "Climo"
        else:
            data_dir = localappdata / "Climo"
        return install_dir, data_dir, True

    if getattr(sys, "frozen", False) or not _dir_is_writable(install_dir):
        return install_dir, localappdata / "Climo", False

    return install_dir, install_dir, False


# --------------------------------------------------------------------------- #
# Configuração
# --------------------------------------------------------------------------- #

@dataclass(slots=True)
class Config:
    """Configuração imutável em tempo de execução (carregada uma vez)."""

    base_dir: Path
    queue_dir: Path
    done_dir: Path
    failed_dir: Path
    processing_dir: Path
    reports_dir: Path
    logs_dir: Path
    state_dir: Path
    chrome_profile: Path
    projects_dir: Path
    install_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parent.parent)
    data_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parent.parent)
    msix_packaged: bool = False

    # --- LLMs ---
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    gemini_api_key: str = ""
    model_gemini_fast: str = "gemini-2.5-flash"
    model_gemini_reasoning: str = "gemini-2.5-pro"
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    model_vision_cloud: str = "gpt-4o-mini"
    ollama_base_url: str = "http://localhost:11434/v1"
    model_deepseek_api: str = "deepseek-chat"
    model_deepseek_reasoner: str = "deepseek-reasoner"
    model_deepseek_local: str = "deepseek-r1:8b"
    model_gemma_local: str = "gemma4:e4b-it-qat"
    model_vision_local: str = "qwen2.5vl:7b"
    default_model: str = "deepseek-api"
    llm_timeout_s: int = 180
    llm_max_retries: int = 3
    prefer_local_when_offline: bool = True
    llm_fallback_local: bool = True

    # --- Visão / Set-of-Marks (SoM) ---
    vision_enabled: bool = True
    som_overlay_enabled: bool = True

    # --- Execução ---
    max_browser_steps: int = 20
    browser_headless: bool = False
    browser_channel: str = "auto"
    task_timeout_s: int = 900
    max_retries: int = 2
    retry_backoff_s: int = 30
    max_parallel: int = 3
    fila_espera_s: int = 300

    # --- Economia de tokens ---
    token_economy_modo: bool = False

    # --- Higiene / retenção (sistema roda 24/7) ---
    retencao_dias: int = 7
    ledger_max: int = 1000

    # --- 2FA / multi-contas ---
    alerta_2fa_telefone: str = ""

    # --- Segurança ---
    seguranca_restrita: bool = False
    strict_signature: bool = False
    queue_secret: str = ""
    allowed_recipients: list[str] = field(default_factory=list)
    allowed_domains: list[str] = field(default_factory=list)
    allow_git_push: bool = True
    permitir_senha_em_ordem: bool = False

    # --- Integrações locais ---
    dsh_cmd: str = ""
    prefer_dsh: bool = False
    dsh_permission_mode: str = "danger-full-access"
    dsh_timeout_s: int = 1800
    max_code_steps: int = 20
    rea_path: str = ""
    bot_links_path: str = ""
    chrome_path: str = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    chrome_user_data: str = ""
    encerrar_chrome_automatico: bool = True
    whatsapp_headless: bool = False

    # --- GUI (system_shell) ---
    gui_failsafe: bool = True

    # --- Serviços ---
    inbox_enabled: bool = False
    inbox_host: str = "127.0.0.1"
    inbox_port: int = 8787
    inbox_token: str = ""

    # --- Navegador ---
    browser_allow_file_urls: bool = False

    # --- Streaming ao Vivo & Voz (Fase 6) ---
    stream_fps: int = 12
    stream_scale: float = 0.75
    stream_quality: int = 70
    stream_remote_control: bool = False
    voice_stt_backend: str = "auto"
    voice_stt_model: str = "base"
    voice_tts_voice: str = "pt-BR-AntonioNeural"
    voice_language: str = "pt"

    @classmethod
    def load(
        cls,
        env_file: Path | None = None,
        *,
        data_dir: Path | None = None,
        keyring_backend: KeyringBackend | None = None,
    ) -> Config:
        """Carrega ``settings.json``, ``keyring`` e ``.env`` sem gravar em ``install_dir``."""
        _PROBLEMAS.clear()
        install_dir, resolved_data_dir, msix_packaged = resolve_install_and_data_dirs(
            data_dir_override=data_dir
        )

        # 1. Carrega settings.json gravável como fallback (antes ou junto ao .env)
        apply_settings_to_env(resolved_data_dir)

        # 2. Carrega .env explícito ou em data_dir/install_dir (nunca sobrescreve env do processo)
        candidatos_env: list[Path] = []
        if env_file is not None:
            candidatos_env.append(env_file)
        else:
            candidatos_env.append(resolved_data_dir / ".env")
            if install_dir != resolved_data_dir:
                candidatos_env.append(install_dir / ".env")

        for cand in candidatos_env:
            if cand.exists():
                load_dotenv(cand, override=False)

        queue = _resolve(_env("QUEUE_DIR", "queue"), resolved_data_dir)

        localappdata = _default_local_appdata()
        user_data_padrao = str(localappdata / "Google" / "Chrome" / "User Data")

        # 3. Segredos priorizam env -> keyring (Cofre do Windows)
        deepseek_key = get_secret("DEEPSEEK_API_KEY", keyring_backend=keyring_backend)
        gemini_key = get_secret("GEMINI_API_KEY", keyring_backend=keyring_backend)
        openai_key = get_secret("OPENAI_API_KEY", keyring_backend=keyring_backend)
        inbox_tok = get_secret("INBOX_TOKEN", keyring_backend=keyring_backend)
        queue_sec = get_secret("QUEUE_SECRET", keyring_backend=keyring_backend)

        return cls(
            base_dir=resolved_data_dir,
            install_dir=install_dir,
            data_dir=resolved_data_dir,
            msix_packaged=msix_packaged,
            queue_dir=queue,
            done_dir=queue / "Concluidos",
            failed_dir=queue / "Falhas",
            processing_dir=queue / "Processando",
            reports_dir=_resolve(_env("REPORTS_DIR", ""), resolved_data_dir)
            if _env("REPORTS_DIR")
            else queue / "Relatorios",
            logs_dir=_resolve(_env("LOGS_DIR", "logs"), resolved_data_dir),
            state_dir=_resolve(_env("STATE_DIR", "state"), resolved_data_dir),
            chrome_profile=_resolve(_env("CHROME_PROFILE", "ChromeProfile"), resolved_data_dir),
            projects_dir=_resolve(_env("PROJECTS_DIR", "projects"), resolved_data_dir),
            deepseek_api_key=deepseek_key,
            deepseek_base_url=_env("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
            gemini_api_key=gemini_key,
            model_gemini_fast=_env("MODEL_GEMINI_FAST", "gemini-2.5-flash"),
            model_gemini_reasoning=_env("MODEL_GEMINI_REASONING", "gemini-2.5-pro"),
            openai_api_key=openai_key,
            openai_base_url=_env("OPENAI_BASE_URL", "https://api.openai.com/v1"),
            model_vision_cloud=_env("MODEL_VISION_CLOUD", "gpt-4o-mini"),
            ollama_base_url=_env("OLLAMA_BASE_URL", "http://localhost:11434/v1"),
            model_deepseek_api=_env("MODEL_DEEPSEEK_API", "deepseek-chat"),
            model_deepseek_reasoner=_env("MODEL_DEEPSEEK_REASONER", "deepseek-reasoner"),
            model_deepseek_local=_env("MODEL_DEEPSEEK_LOCAL", "deepseek-r1:8b"),
            model_gemma_local=_env("MODEL_GEMMA_LOCAL", "gemma4:e4b-it-qat"),
            model_vision_local=_env("MODEL_VISION_LOCAL", "qwen2.5vl:7b"),
            default_model=_env("DEFAULT_MODEL", "deepseek-api"),
            llm_timeout_s=max(1, _env_int("LLM_TIMEOUT_S", 180)),
            llm_max_retries=max(0, _env_int("LLM_MAX_RETRIES", 3)),
            prefer_local_when_offline=_env_bool("PREFER_LOCAL_WHEN_OFFLINE", True),
            llm_fallback_local=_env_bool("LLM_FALLBACK_LOCAL", True),
            vision_enabled=_env_bool("VISION_ENABLED", True),
            som_overlay_enabled=_env_bool("SOM_OVERLAY_ENABLED", True),
            max_browser_steps=max(1, _env_int("MAX_BROWSER_STEPS", 20)),
            browser_headless=_env_bool("BROWSER_HEADLESS", False),
            browser_channel=_env("BROWSER_CHANNEL", "msedge" if msix_packaged else "auto"),
            task_timeout_s=max(1, _env_int("TASK_TIMEOUT_S", 900)),
            max_retries=max(0, _env_int("MAX_RETRIES", 2)),
            retry_backoff_s=max(0, _env_int("RETRY_BACKOFF_S", 30)),
            max_parallel=max(1, _env_int("MAX_PARALLEL", 3)),
            fila_espera_s=max(0, _env_int("QUEUE_WAIT_S", 300)),
            token_economy_modo=_env_bool("TOKEN_ECONOMY_MODE", False),
            retencao_dias=max(0, _env_int("RETENCAO_DIAS", 7)),
            ledger_max=max(100, _env_int("LEDGER_MAX", 1000)),
            alerta_2fa_telefone=_env("ALERTA_2FA_TELEFONE"),
            strict_signature=_env_bool("STRICT_SIGNATURE", False),
            seguranca_restrita=_env_bool("SEGURANCA_RESTRITA", False),
            queue_secret=queue_sec,
            allowed_recipients=_env_list("ALLOWED_RECIPIENTS"),
            allowed_domains=_env_list("ALLOWED_DOMAINS"),
            allow_git_push=_env_bool("ALLOW_GIT_PUSH", True),
            permitir_senha_em_ordem=_env_bool("ALLOW_ORDER_PASSWORDS", False),
            dsh_cmd=_env("DSH_CMD"),
            prefer_dsh=_env_bool("PREFER_DSH", False),
            dsh_permission_mode=_env("DSH_PERMISSION_MODE", "danger-full-access"),
            dsh_timeout_s=max(1, _env_int("DSH_TIMEOUT_S", 1800)),
            max_code_steps=max(2, _env_int("MAX_CODE_STEPS", 20)),
            rea_path=_env("CAMINHO_REA"),
            bot_links_path=_env("CAMINHO_BOT_LINKS"),
            chrome_path=_env("CHROME_PATH", r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            chrome_user_data=_env("CHROME_USER_DATA", user_data_padrao),
            encerrar_chrome_automatico=_env_bool("ENCERRAR_CHROME", True),
            whatsapp_headless=_env_bool("WHATSAPP_HEADLESS", False),
            gui_failsafe=_env_bool("GUI_FAILSAFE", True),
            inbox_enabled=_env_bool("INBOX_ENABLED", False),
            inbox_host=_env("INBOX_HOST", "127.0.0.1"),
            inbox_port=_env_port("INBOX_PORT", 8787),
            inbox_token=inbox_tok,
            browser_allow_file_urls=_env_bool("BROWSER_ALLOW_FILE_URLS", False),
            stream_fps=max(5, min(30, _env_int("STREAM_FPS", 12))),
            stream_scale=max(0.5, min(1.0, float(_env("STREAM_SCALE", "0.75") or 0.75))),
            stream_quality=max(30, min(95, _env_int("STREAM_QUALITY", 70))),
            stream_remote_control=_env_bool("STREAM_REMOTE_CONTROL", False),
            voice_stt_backend=_env("VOICE_STT_BACKEND", "auto"),
            voice_stt_model=_env("VOICE_STT_MODEL", "base"),
            voice_tts_voice=_env("VOICE_TTS_VOICE", "pt-BR-AntonioNeural"),
            voice_language=_env("VOICE_LANGUAGE", "pt"),
        )

    # -- pastas -------------------------------------------------------------

    def directories(self) -> Iterable[Path]:
        return (
            self.data_dir,
            self.queue_dir,
            self.done_dir,
            self.failed_dir,
            self.processing_dir,
            self.reports_dir,
            self.logs_dir,
            self.state_dir,
            self.projects_dir,
            self.chrome_profile,
        )

    def ensure_dirs(self) -> None:
        for directory in self.directories():
            directory.mkdir(parents=True, exist_ok=True)

    # -- introspecção -------------------------------------------------------

    @property
    def dsh_available(self) -> bool:
        if not self.dsh_cmd:
            return False
        return Path(self.dsh_cmd).exists()

    def warnings(self) -> list[str]:
        """Problemas de configuração que não impedem o boot, mas devem ser vistos."""
        problems: list[str] = list(_PROBLEMAS)
        if not self.deepseek_api_key and not self.gemini_api_key and not self.openai_api_key:
            problems.append(
                "Nenhuma API de nuvem configurada (DEEPSEEK_API_KEY, GEMINI_API_KEY ou "
                "OPENAI_API_KEY): apenas modelos locais do Ollama ficarão disponíveis."
            )
        elif not self.deepseek_api_key and self.default_model.startswith("deepseek"):
            problems.append(
                "DEEPSEEK_API_KEY ausente: tarefas com modelos 'deepseek-api' ou "
                "'deepseek-reasoner' vão falhar."
            )
        if not self.queue_secret and self.strict_signature:
            problems.append(
                "STRICT_SIGNATURE=true sem QUEUE_SECRET: nenhuma ordem será aceita."
            )
        if not self.dsh_available and not (self.deepseek_api_key or self.gemini_api_key or self.openai_api_key):
            problems.append(
                "DSH_CMD e chaves de nuvem ausentes: tarefas 'codigo' dependerão apenas do Ollama local."
            )
        if not self.seguranca_restrita:
            problems.append(
                "MODO IRRESTRITO ATIVO: ordens desta fila podem ler/escrever qualquer "
                "caminho, executar PowerShell arbitrário e controlar o mouse/teclado. "
                "Proteja o acesso à fila e ao inbox (token)."
            )
        if not self.strict_signature:
            problems.append(
                "STRICT_SIGNATURE=false: qualquer arquivo .json gravado na fila pode "
                "executar tarefas sem HMAC. Ative QUEUE_SECRET+STRICT_SIGNATURE se a "
                "pasta for sincronizada (Drive) ou acessível por terceiros."
            )
        if self.seguranca_restrita and not self.allowed_recipients:
            problems.append(
                "SEGURANCA_RESTRITA=true com ALLOWED_RECIPIENTS vazio: nenhum envio "
                "de WhatsApp será permitido."
            )
        if self.seguranca_restrita and not self.allowed_domains:
            problems.append(
                "SEGURANCA_RESTRITA=true com ALLOWED_DOMAINS vazio: o navegador não "
                "aceitará nenhum domínio."
            )
        if self.seguranca_restrita and self.dsh_permission_mode == "danger-full-access":
            problems.append(
                "SEGURANCA_RESTRITA=true com DSH_PERMISSION_MODE=danger-full-access: "
                "o Climo vai forçar 'workspace-write' no motor de código."
            )
        if self.permitir_senha_em_ordem:
            problems.append(
                "ALLOW_ORDER_PASSWORDS=true: ordens JSON podem conter 'senha' em texto "
                "claro. Prefira 'python cli.py credencial' e mantenha esta opção desligada."
            )
        if self.inbox_enabled and self.inbox_host not in {"127.0.0.1", "localhost", "::1"}:
            problems.append(
                f"INBOX_HOST={self.inbox_host}: o inbox fica exposto na rede e trafega "
                "HTTP sem TLS. Use apenas atrás de um túnel autenticado (Tailscale/"
                "Cloudflare Tunnel) e com token forte."
            )
        if not self.queue_dir.exists():
            problems.append(
                f"Pasta da fila não existe ainda: {self.queue_dir} "
                "(será criada no boot; confirme se o Drive está sincronizado)."
            )
        if self.dsh_permission_mode != "danger-full-access":
            problems.append(
                f"DSH_PERMISSION_MODE={self.dsh_permission_mode}: o motor de código "
                "seguirá confinado ao workspace do projeto."
            )
        return problems

    @property
    def modo_seguranca(self) -> str:
        return "RESTRITO" if self.seguranca_restrita else "IRRESTRITO"

    @property
    def perfil_chrome_principal(self) -> Path:
        """Caminho do perfil real do usuário (Chrome normal)."""
        return Path(self.chrome_user_data).expanduser()


# --------------------------------------------------------------------------- #
# Serialização de console (Windows)
# --------------------------------------------------------------------------- #

def configure_console_encoding() -> None:
    """Evita UnicodeEncodeError no console do Windows (cp850/cp1252)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):  # pragma: no cover
            pass


_cached: Config | None = None


def get_config(refresh: bool = False) -> Config:
    """Devolve a configuração (memoizada)."""
    global _cached
    if _cached is None or refresh:
        _cached = Config.load()
    return _cached
