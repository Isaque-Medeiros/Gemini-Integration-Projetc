"""Roteador multi-LLM e cliente de chat/visão unificado.

Escolhe o provedor adequado por chave explícita ou capacidade (``planner``,
``vision``, ``coder``, ``fast_text``) entre DeepSeek, Google Gemini,
OpenAI/OpenRouter e modelos locais via Ollama (texto e VLM).

Decisões de projeto:
  * ``chat()`` aceita tanto mensagens legadas ``[{"role": ..., "content": "..."}]``
    quanto conteúdo multimodal (``ContentPart`` / lista com texto e imagens).
  * ``chat_vision()`` simplifica chamadas visuais com seleção automática de VLM.
  * Para rotas somente texto (``deepseek-api`` / ``deepseek-reasoner`` /
    ``deepseek-local``), imagens são removidas com segurança e substituídas por
    descrição textual + OCR fallback, nunca enviando ``image_url`` inválido.
  * Para Gemini, usa o SDK oficial ``google-genai`` (``Part.from_bytes``) quando
    disponível, com fallback seguro para endpoint HTTP/OpenAI-compatible caso o
    pacote não esteja instalado.
"""

from __future__ import annotations

import base64
import json
import re
import time
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from .config import Config
from .events import get_event_bus
from .logging_setup import get_logger
from .model_orchestrator import (
    AllModelsExhaustedError,
    MultiModelOrchestrator,
    QuotaLedger,
    classify_llm_error,
    sanitize_error_message,
)

log = get_logger("llm")

Provider = Literal["deepseek-cloud", "gemini", "openai-cloud", "ollama"]
Capability = Literal["planner", "vision", "coder", "fast_text"]

_GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
_VLM_HINTS = ("vl", "vision", "llava", "minicpm", "moondream", "gemma3", "gemma4", "bakllava", "pixtral", "qwen2.5vl", "qwen2-vl")


class LLMError(RuntimeError):
    """Falha definitiva ao falar com um modelo."""


class LLMTimeout(LLMError):
    """A chamada ao modelo excedeu o prazo da tarefa."""

    status = "TIMEOUT"


class LLMAllModelsExhaustedError(LLMError, AllModelsExhaustedError):
    """Todos os modelos configurados (nuvem + local) falharam ou estão sem cota."""


@dataclass(slots=True)
class ContentPart:
    """Bloco de conteúdo textual ou imagem para mensagens multimodais."""

    type: Literal["text", "image"]
    text: str = ""
    data: bytes | bytearray | str | Path | None = None
    mime_type: str = "image/jpeg"

    @classmethod
    def from_text(cls, text: str) -> ContentPart:
        return cls(type="text", text=text)

    @classmethod
    def from_image(
        cls,
        data: bytes | bytearray | str | Path,
        mime_type: str = "",
    ) -> ContentPart:
        return cls(type="image", data=data, mime_type=mime_type)


@dataclass(slots=True)
class Route:
    """Destino concreto de uma chamada de modelo."""

    chave: str
    provider: Provider
    base_url: str
    api_key: str
    model: str
    temperature: float
    supports_vision: bool = False


# --------------------------------------------------------------------------- #
# Normalização e adaptação multimodal por provedor
# --------------------------------------------------------------------------- #

def _modelo_ollama_tem_visao(nome_modelo: str) -> bool:
    baixo = (nome_modelo or "").strip().lower()
    return any(tag in baixo for tag in _VLM_HINTS)


def _inferir_mime(raw_bytes: bytes, hint: str = "") -> str:
    if hint and "/" in hint:
        return hint.strip().lower()
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def _normalizar_imagem(
    data: bytes | bytearray | str | Path,
    mime_type: str = "",
) -> tuple[bytes, str]:
    """Converte bytes/Path/base64/data-URI para ``(bytes_crus, mime_type)``."""
    if isinstance(data, (bytes, bytearray)):
        raw = bytes(data)
        return raw, _inferir_mime(raw, mime_type)

    if isinstance(data, Path):
        if not data.exists():
            raise LLMError(f"Arquivo de imagem não encontrado: {data}")
        raw = data.read_bytes()
        sufixo = data.suffix.lower()
        hint = mime_type or {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
        }.get(sufixo, "")
        return raw, _inferir_mime(raw, hint)

    if isinstance(data, str):
        texto = data.strip()
        if texto.startswith("data:") and ";base64," in texto:
            header, b64_payload = texto.split(";base64,", 1)
            header_mime = header[5:].strip()
            raw = base64.b64decode(b64_payload)
            return raw, _inferir_mime(raw, mime_type or header_mime)

        # Caminho de arquivo em string?
        if len(texto) < 512 and "\n" not in texto:
            caminho = Path(texto)
            if caminho.exists() and caminho.is_file():
                return _normalizar_imagem(caminho, mime_type=mime_type)

        raw = base64.b64decode(texto)
        return raw, _inferir_mime(raw, mime_type)

    raise LLMError(f"Tipo de imagem não suportado: {type(data).__name__}")


def _extrair_partes(content: Any) -> list[dict[str, Any]]:
    """Normaliza ``message['content']`` em blocos internos ``text``/``image``."""
    if content is None:
        return []
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if isinstance(content, ContentPart):
        if content.type == "text":
            return [{"type": "text", "text": content.text}]
        return [{"type": "image", "data": content.data, "mime_type": content.mime_type}]
    if not isinstance(content, (list, tuple)):
        return [{"type": "text", "text": str(content)}]

    partes: list[dict[str, Any]] = []
    for item in content:
        if isinstance(item, str):
            partes.append({"type": "text", "text": item})
        elif isinstance(item, ContentPart):
            if item.type == "text":
                partes.append({"type": "text", "text": item.text})
            else:
                partes.append({"type": "image", "data": item.data, "mime_type": item.mime_type})
        elif isinstance(item, Mapping):
            tipo = str(item.get("type") or "").strip().lower()
            if tipo == "text":
                partes.append({"type": "text", "text": str(item.get("text") or "")})
            elif tipo == "image":
                partes.append(
                    {
                        "type": "image",
                        "data": item.get("data"),
                        "mime_type": str(item.get("mime_type") or ""),
                    }
                )
            elif tipo == "image_url":
                img_obj = item.get("image_url")
                url = img_obj.get("url", "") if isinstance(img_obj, Mapping) else str(img_obj or "")
                partes.append(
                    {
                        "type": "image",
                        "data": url,
                        "mime_type": str(item.get("mime_type") or ""),
                    }
                )
            elif "text" in item:
                partes.append({"type": "text", "text": str(item["text"])})
    return partes


def mensagens_tem_imagem(messages: Sequence[Mapping[str, Any]]) -> bool:
    """Retorna ``True`` se alguma mensagem contém conteúdo de imagem."""
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str) or content is None:
            continue
        for parte in _extrair_partes(content):
            if parte.get("type") == "image" and parte.get("data") is not None:
                return True
    return False


def converter_para_openai(messages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Converte mensagens (texto ou multimodal) para o formato OpenAI/OpenRouter/Ollama."""
    convertidas: list[dict[str, Any]] = []
    for msg in messages:
        role = str(msg.get("role") or "user")
        content = msg.get("content")
        if isinstance(content, str):
            convertidas.append({"role": role, "content": content})
            continue

        partes = _extrair_partes(content)
        tem_img = any(p.get("type") == "image" and p.get("data") is not None for p in partes)
        if not tem_img:
            texto = "\n".join(p.get("text", "") for p in partes if p.get("text"))
            convertidas.append({"role": role, "content": texto})
            continue

        blocos: list[dict[str, Any]] = []
        for parte in partes:
            if parte["type"] == "text":
                if parte.get("text"):
                    blocos.append({"type": "text", "text": parte["text"]})
            elif parte["type"] == "image" and parte.get("data") is not None:
                raw, mime = _normalizar_imagem(parte["data"], parte.get("mime_type", ""))
                b64 = base64.b64encode(raw).decode("ascii")
                blocos.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{b64}"},
                    }
                )
        convertidas.append({"role": role, "content": blocos})
    return convertidas


def converter_para_gemini(
    messages: Sequence[Mapping[str, Any]],
    *,
    genai_types: Any = None,
) -> tuple[str, list[Any]]:
    """Converte mensagens para ``(system_instruction, contents)`` do Gemini.

    Quando ``google.genai.types`` estiver disponível (ou passado em ``genai_types``),
    usa ``types.Part.from_bytes(data=..., mime_type=...)``. Caso contrário, gera
    estruturas compatíveis com dicionários/REST.
    """
    if genai_types is None:
        try:
            from google.genai import types as genai_types  # type: ignore[no-redef]
        except ImportError:
            genai_types = None

    sistemas: list[str] = []
    partes_usuario: list[Any] = []

    for msg in messages:
        role = str(msg.get("role") or "user").strip().lower()
        partes = _extrair_partes(msg.get("content"))

        if role == "system":
            texto_sys = "\n".join(p.get("text", "") for p in partes if p.get("text"))
            if texto_sys:
                sistemas.append(texto_sys)
            continue

        prefixo = "[Assistente anterior]\n" if role == "assistant" else ""
        for idx, parte in enumerate(partes):
            if parte["type"] == "text":
                texto = (prefixo if idx == 0 else "") + str(parte.get("text") or "")
                if texto:
                    if genai_types is not None and hasattr(genai_types, "Part"):
                        partes_usuario.append(genai_types.Part.from_text(text=texto))
                    else:
                        partes_usuario.append({"text": texto})
            elif parte["type"] == "image" and parte.get("data") is not None:
                raw, mime = _normalizar_imagem(parte["data"], parte.get("mime_type", ""))
                if genai_types is not None and hasattr(genai_types, "Part"):
                    partes_usuario.append(genai_types.Part.from_bytes(data=raw, mime_type=mime))
                else:
                    partes_usuario.append(
                        {
                            "inline_data": {
                                "mime_type": mime,
                                "data": base64.b64encode(raw).decode("ascii"),
                            }
                        }
                    )

    return "\n\n".join(sistemas), partes_usuario


def degradar_mensagens_para_texto(
    messages: Sequence[Mapping[str, Any]],
    ocr_fallback: str = "",
) -> tuple[list[dict[str, str]], bool]:
    """Remove blocos de imagem para rotas somente texto (ex.: DeepSeek).

    Preserva todo texto existente e injeta aviso + OCR fallback se informado.
    Retorna ``(mensagens_texto, tinha_imagem)``.
    """
    limpas: list[dict[str, str]] = []
    tinha_imagem = False
    aviso_ocr = f"\n[Contexto OCR da tela]\n{ocr_fallback.strip()}" if ocr_fallback.strip() else ""

    for msg in messages:
        role = str(msg.get("role") or "user")
        content = msg.get("content")
        if isinstance(content, str):
            limpas.append({"role": role, "content": content})
            continue

        partes = _extrair_partes(content)
        textos: list[str] = []
        imgs_nesta_msg = 0
        for parte in partes:
            if parte["type"] == "text" and parte.get("text"):
                textos.append(str(parte["text"]))
            elif parte["type"] == "image" and parte.get("data") is not None:
                imgs_nesta_msg += 1
                tinha_imagem = True

        if imgs_nesta_msg:
            nota = (
                f"[{imgs_nesta_msg} imagem(ns) omitida(s): rota somente texto]"
                + (aviso_ocr if aviso_ocr else "")
            )
            aviso_ocr = ""  # injeta apenas uma vez
            textos.append(nota)

        limpas.append({"role": role, "content": "\n".join(t for t in textos if t)})

    return limpas, tinha_imagem


# --------------------------------------------------------------------------- #
# Cliente
# --------------------------------------------------------------------------- #

class LLMClient:
    """Fachada unificada e multimodal para os modelos configurados no ``.env``."""

    def __init__(self, config: Config, *, quota_ledger: QuotaLedger | None = None) -> None:
        self.config = config
        self._clients: dict[str, Any] = {}
        self._gemini_client: Any = None
        self._ollama_ok: bool | None = None
        self._ollama_checked_at = 0.0
        self._ollama_models: list[str] | None = None
        state_dir = getattr(config, "state_dir", None)
        ledger_path = (Path(state_dir) / "model_quotas.json") if state_dir is not None else None
        self.quota_ledger = quota_ledger if quota_ledger is not None else QuotaLedger(ledger_path)
        self.orchestrator = MultiModelOrchestrator(
            self.quota_ledger,
            provider_lookup=self._provider_for_key,
            event_emitter=lambda frm, to, kind, retry_s, reason: get_event_bus().emit_model_failover(
                from_model=frm,
                to_model=to,
                error_kind=kind,
                retry_after_s=retry_s,
                reason=reason,
            ),
        )

    def _provider_for_key(self, chave: str) -> str:
        try:
            return self.route(chave).provider
        except Exception:  # noqa: BLE001
            return "unknown"

    def candidate_chain(self, capability: Capability, preferred_model: str = "") -> list[str]:
        """Retorna cadeia ordenada de modelos configurados (nuvem + local) para failover."""
        cfg = self.config
        ordem: list[str] = []
        pref = (preferred_model or "").strip().lower()
        if pref and pref != "auto":
            ordem.append(pref)

        if capability == "vision":
            if self.gemini_configured():
                ordem.append("gemini-flash")
            if self.openai_configured():
                ordem.append("vision-cloud")
            if cfg.llm_fallback_local and self._ollama_tem_modelo(cfg.model_vision_local):
                ordem.append("vision-local")
        elif capability == "coder":
            if self.deepseek_configured():
                ordem.extend(["deepseek-reasoner", "deepseek-api"])
            if self.gemini_configured():
                ordem.extend(["gemini-pro", "gemini-flash"])
            if self.openai_configured():
                ordem.append("vision-cloud")
            if cfg.llm_fallback_local and self.ollama_available():
                ordem.append("deepseek-local")
        elif capability == "fast_text":
            if cfg.llm_fallback_local and self.ollama_available():
                ordem.append("gemma4-local")
            if self.gemini_configured():
                ordem.append("gemini-flash")
            if self.deepseek_configured():
                ordem.append("deepseek-api")
            if self.openai_configured():
                ordem.append("vision-cloud")
        else:
            if self.deepseek_configured():
                ordem.append("deepseek-api")
            if self.gemini_configured():
                ordem.append("gemini-flash")
            if self.openai_configured():
                ordem.append("vision-cloud")
            if cfg.llm_fallback_local and self.ollama_available():
                ordem.append("deepseek-local")

        # Deduplica preservando ordem de prioridade
        uniq: list[str] = []
        for k in ordem:
            if k not in uniq:
                uniq.append(k)
        return uniq

    def quotas_status(self) -> dict[str, dict[str, Any]]:
        return self.quota_ledger.snapshot()

    # -- saúde / capacidades ------------------------------------------------

    def ollama_available(self, ttl_s: float = 30.0) -> bool:
        """Verifica ``/api/tags`` do Ollama, com cache curto."""
        agora = time.monotonic()
        if self._ollama_ok is not None and (agora - self._ollama_checked_at) < ttl_s:
            return self._ollama_ok

        base = self.config.ollama_base_url.rstrip("/")
        if base.endswith("/v1"):
            base = base[:-3]
        try:
            with urllib.request.urlopen(f"{base}/api/tags", timeout=3) as resp:
                self._ollama_ok = resp.status == 200
                if self._ollama_ok:
                    try:
                        payload = json.loads(resp.read().decode("utf-8"))
                        self._ollama_models = [
                            str(m.get("name") or "") for m in payload.get("models", []) if m.get("name")
                        ]
                    except Exception:  # noqa: BLE001
                        self._ollama_models = []
        except (urllib.error.URLError, urllib.error.HTTPError, OSError, TimeoutError):
            self._ollama_ok = False
            self._ollama_models = None
        self._ollama_checked_at = agora
        return self._ollama_ok

    def _ollama_tem_modelo(self, nome_modelo: str) -> bool:
        if not self.ollama_available():
            return False
        # Se ollama_available() foi mockado em teste sem popular _ollama_models, assume disponível.
        if self._ollama_models is None:
            return True
        alvo = (nome_modelo or "").strip().lower()
        if not alvo:
            return False
        base_alvo = alvo.split(":")[0]
        return any(m.lower() == alvo or m.lower().startswith(f"{base_alvo}:") or m.lower() == base_alvo for m in self._ollama_models)

    def deepseek_configured(self) -> bool:
        return bool(self.config.deepseek_api_key)

    def gemini_configured(self) -> bool:
        return bool(self.config.gemini_api_key)

    def openai_configured(self) -> bool:
        return bool(self.config.openai_api_key)

    def cloud_configured(self) -> bool:
        return bool(
            self.config.deepseek_api_key
            or self.config.gemini_api_key
            or self.config.openai_api_key
        )

    # -- rotas --------------------------------------------------------------

    def select_route(self, capability: Capability, preferred_model: str = "") -> str:
        """Escolhe o melhor modelo disponível para a capacidade pedida."""
        cfg = self.config
        pref = (preferred_model or "").strip().lower()

        if pref and pref != "auto":
            rota_pref = self.route(pref)
            if capability != "vision" or rota_pref.supports_vision:
                return pref
            if not cfg.vision_enabled:
                return pref

        if capability == "vision":
            if not cfg.vision_enabled:
                return self.select_route("planner", preferred_model="")
            if cfg.prefer_local_when_offline and self._ollama_tem_modelo(cfg.model_vision_local):
                return "vision-local"
            if self.gemini_configured():
                return "gemini-flash"
            if self.openai_configured():
                return "vision-cloud"
            if self._ollama_tem_modelo(cfg.model_vision_local):
                return "vision-local"
            if pref and pref != "auto":
                return pref
            return self.select_route("planner")

        if capability == "coder":
            if self.deepseek_configured():
                return "deepseek-reasoner"
            if self.gemini_configured():
                return "gemini-pro"
            if self.openai_configured():
                return "vision-cloud"
            if self.ollama_available():
                return "deepseek-local"
            return cfg.default_model if cfg.default_model != "auto" else "deepseek-api"

        if capability == "fast_text":
            if self.ollama_available():
                return "gemma4-local"
            if self.gemini_configured():
                return "gemini-flash"
            if self.deepseek_configured():
                return "deepseek-api"
            if self.openai_configured():
                return "vision-cloud"
            return cfg.default_model if cfg.default_model != "auto" else "deepseek-api"

        # capability == "planner"
        if self.deepseek_configured():
            return "deepseek-api"
        if self.gemini_configured():
            return "gemini-flash"
        if self.openai_configured():
            return "vision-cloud"
        if self.ollama_available():
            return "deepseek-local"
        return cfg.default_model if cfg.default_model != "auto" else "deepseek-api"

    def route(self, chave: str) -> Route:
        chave = (chave or self.config.default_model).strip().lower()
        cfg = self.config

        if chave == "auto":
            chave = self.select_route("planner")

        if chave == "deepseek-api":
            return Route(chave, "deepseek-cloud", cfg.deepseek_base_url, cfg.deepseek_api_key, cfg.model_deepseek_api, 0.1, False)
        if chave == "deepseek-reasoner":
            return Route(chave, "deepseek-cloud", cfg.deepseek_base_url, cfg.deepseek_api_key, cfg.model_deepseek_reasoner, 0.1, False)
        if chave == "deepseek-local":
            return Route(chave, "ollama", cfg.ollama_base_url, "ollama", cfg.model_deepseek_local, 0.1, _modelo_ollama_tem_visao(cfg.model_deepseek_local))
        if chave == "gemma4-local":
            return Route(chave, "ollama", cfg.ollama_base_url, "ollama", cfg.model_gemma_local, 0.2, _modelo_ollama_tem_visao(cfg.model_gemma_local))
        if chave == "gemini-flash":
            return Route(chave, "gemini", _GEMINI_OPENAI_BASE_URL, cfg.gemini_api_key, cfg.model_gemini_fast, 0.1, True)
        if chave == "gemini-pro":
            return Route(chave, "gemini", _GEMINI_OPENAI_BASE_URL, cfg.gemini_api_key, cfg.model_gemini_reasoning, 0.1, True)
        if chave == "vision-local":
            return Route(chave, "ollama", cfg.ollama_base_url, "ollama", cfg.model_vision_local, 0.1, True)
        if chave == "vision-cloud":
            if cfg.openai_api_key or not cfg.gemini_api_key:
                return Route(chave, "openai-cloud", cfg.openai_base_url, cfg.openai_api_key, cfg.model_vision_cloud, 0.1, True)
            return Route(chave, "gemini", _GEMINI_OPENAI_BASE_URL, cfg.gemini_api_key, cfg.model_gemini_fast, 0.1, True)

        raise LLMError(
            f"Modelo desconhecido: {chave!r}. Use auto, deepseek-api, deepseek-reasoner, "
            "deepseek-local, gemma4-local, gemini-flash, gemini-pro, vision-local ou vision-cloud."
        )

    def describe(self) -> dict[str, Any]:
        return {
            "deepseek_api": "configurada" if self.deepseek_configured() else "SEM CHAVE",
            "gemini_api": "configurada" if self.gemini_configured() else "SEM CHAVE",
            "openai_api": "configurada" if self.openai_configured() else "SEM CHAVE",
            "ollama": "online" if self.ollama_available(ttl_s=0) else "offline",
            "vision_enabled": self.config.vision_enabled,
            "som_overlay_enabled": self.config.som_overlay_enabled,
            "modelos_locais": {
                "deepseek-local": self.config.model_deepseek_local,
                "gemma4-local": self.config.model_gemma_local,
                "vision-local": self.config.model_vision_local,
            },
            "modelos_nuvem": {
                "gemini-flash": self.config.model_gemini_fast,
                "gemini-pro": self.config.model_gemini_reasoning,
                "vision-cloud": self.config.model_vision_cloud,
            },
            "quotas": self.quotas_status(),
        }

    # -- execução -----------------------------------------------------------

    def _client_for(self, route: Route) -> Any:
        """Cria (e memoiza) o cliente ``openai`` de uma rota."""
        cache_key = f"{route.provider}|{route.base_url}"
        if cache_key in self._clients:
            return self._clients[cache_key]

        try:
            from openai import OpenAI
        except ImportError as exc:  # pragma: no cover
            raise LLMError(
                "Dependência ausente: openai. Rode: pip install -r requirements.txt"
            ) from exc

        if not route.api_key:
            variavel = {
                "deepseek-cloud": "DEEPSEEK_API_KEY",
                "openai-cloud": "OPENAI_API_KEY",
                "gemini": "GEMINI_API_KEY",
            }.get(route.provider, "API_KEY")
            raise LLMError(
                f"{variavel} não configurada no .env — necessária para o modelo "
                f"'{route.chave}'."
            )

        client = OpenAI(
            api_key=route.api_key,
            base_url=route.base_url,
            timeout=self.config.llm_timeout_s,
            max_retries=0,
        )
        self._clients[cache_key] = client
        return client

    def _gemini_sdk_client(self, route: Route) -> Any | None:
        """Retorna ``google.genai.Client`` se o SDK estiver instalado."""
        if not route.api_key:
            raise LLMError(
                f"GEMINI_API_KEY não configurada no .env — necessária para o modelo '{route.chave}'."
            )
        if self._gemini_client is not None:
            return self._gemini_client
        try:
            from google import genai
        except ImportError:
            return None

        self._gemini_client = genai.Client(api_key=route.api_key)
        return self._gemini_client

    def _chamar_gemini(
        self,
        route: Route,
        messages: Sequence[Mapping[str, Any]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_json: bool = False,
    ) -> tuple[str, Any]:
        """Executa chamada via ``google-genai`` ou fallback OpenAI-compatible."""
        sdk_client = self._gemini_sdk_client(route)
        if sdk_client is None:
            # Fallback seguro quando google-genai não estiver instalado
            openai_client = self._client_for(route)
            payload_msgs = converter_para_openai(messages)
            kwargs: dict[str, Any] = {
                "model": route.model,
                "messages": payload_msgs,
                "temperature": route.temperature if temperature is None else temperature,
            }
            if max_tokens:
                kwargs["max_tokens"] = max_tokens
            if response_json:
                kwargs["response_format"] = {"type": "json_object"}
            resp = openai_client.chat.completions.create(**kwargs)
            return (resp.choices[0].message.content or "").strip(), getattr(resp, "usage", None)

        from google.genai import types as genai_types

        system_instruction, contents = converter_para_gemini(messages, genai_types=genai_types)
        cfg_kwargs: dict[str, Any] = {
            "temperature": route.temperature if temperature is None else temperature,
        }
        if max_tokens:
            cfg_kwargs["max_output_tokens"] = max_tokens
        if system_instruction:
            cfg_kwargs["system_instruction"] = system_instruction
        if response_json:
            cfg_kwargs["response_mime_type"] = "application/json"

        gen_config = (
            genai_types.GenerateContentConfig(**cfg_kwargs)
            if hasattr(genai_types, "GenerateContentConfig")
            else cfg_kwargs
        )
        resp = sdk_client.models.generate_content(
            model=route.model,
            contents=contents,
            config=gen_config,
        )
        texto = (getattr(resp, "text", None) or "").strip()
        usage_meta = getattr(resp, "usage_metadata", None)
        uso = None
        if usage_meta is not None:
            uso = {
                "prompt_tokens": getattr(usage_meta, "prompt_token_count", None),
                "completion_tokens": getattr(usage_meta, "candidates_token_count", None),
                "prompt_cache_hit_tokens": getattr(usage_meta, "cached_content_token_count", 0) or 0,
            }
        return texto, uso

    def _registrar_telemetria(
        self,
        messages: Sequence[Mapping[str, Any]],
        resposta: str,
        route: Route,
        uso: Any,
        *,
        motivo_extra: str = "",
    ) -> None:
        try:
            from .token_optimizer import obter_telemetria, registrar_chamada

            registrar_chamada(
                list(messages),
                resposta,
                route.chave,
                route.provider == "ollama",
                uso=uso,
            )
            if motivo_extra:
                motivos = obter_telemetria().motivos
                if motivo_extra not in motivos:
                    motivos.append(motivo_extra)
        except Exception:  # noqa: BLE001
            pass

    def _resolver_fallback_ollama_offline(self, route: Route, tem_imagem: bool) -> Route:
        if not self.config.prefer_local_when_offline:
            raise LLMError(
                "Ollama não está respondendo em "
                f"{self.config.ollama_base_url}. Inicie o Ollama ou use um modelo da nuvem."
            )

        if tem_imagem:
            if self.gemini_configured():
                log.warning("Ollama offline; degradando '%s' para 'gemini-flash'.", route.chave)
                return self.route("gemini-flash")
            if self.openai_configured():
                log.warning("Ollama offline; degradando '%s' para 'vision-cloud'.", route.chave)
                return self.route("vision-cloud")

        if self.deepseek_configured():
            log.warning("Ollama offline; degradando '%s' para 'deepseek-api'.", route.chave)
            return self.route("deepseek-api")
        if self.gemini_configured():
            log.warning("Ollama offline; degradando '%s' para 'gemini-flash'.", route.chave)
            return self.route("gemini-flash")
        if self.openai_configured():
            log.warning("Ollama offline; degradando '%s' para 'vision-cloud'.", route.chave)
            return self.route("vision-cloud")

        raise LLMError(
            "Ollama não está respondendo em "
            f"{self.config.ollama_base_url}. Inicie o Ollama ou configure uma chave de nuvem."
        )

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        chave: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_json: bool = False,
        deadline: float | None = None,
        ocr_fallback: str = "",
    ) -> str:
        """Envia conversa (texto ou multimodal) e devolve o texto da resposta.

        ``response_json=True`` pede saída em JSON estruturado quando suportado;
        se o provedor recusar, tenta novamente sem o parâmetro.
        """
        tem_imagem = mensagens_tem_imagem(messages)
        capability: Capability = "vision" if tem_imagem else "planner"
        chave_pedida = (chave or self.config.default_model).strip().lower()
        if chave_pedida == "auto":
            chave_pedida = self.select_route(capability)

        # Monta cadeia completa de failover respeitando rota explícita primeiro.
        candidates = self.candidate_chain(capability, preferred_model=chave_pedida)
        if not candidates:
            candidates = [chave_pedida]

        tentativas_por_rota = max(1, self.config.llm_max_retries)
        ultimo_erro_geral: Exception | None = None
        route_inicial = self.route(chave_pedida)

        def _invoke_single(model_key: str) -> str:
            nonlocal ultimo_erro_geral
            route = self.route(model_key)
            if route.provider == "ollama" and not self.ollama_available():
                route = self._resolver_fallback_ollama_offline(route, tem_imagem)

            mensagens_envio: Sequence[Mapping[str, Any]] = messages
            motivo_degradacao = ""
            if tem_imagem and not route.supports_vision:
                mensagens_envio, _ = degradar_mensagens_para_texto(messages, ocr_fallback=ocr_fallback)
                motivo_degradacao = f"visao degradada para texto em '{route.chave}'"
                log.warning(
                    "Modelo '%s' não aceita imagem; degradando chamada visual para texto + OCR.",
                    route.chave,
                )

            openai_msgs = (
                converter_para_openai(mensagens_envio)
                if route.provider != "gemini"
                else []
            )
            kwargs: dict[str, Any] = {}
            client: Any = None
            if route.provider != "gemini":
                client = self._client_for(route)
                kwargs = {
                    "model": route.model,
                    "messages": openai_msgs,
                    "temperature": route.temperature if temperature is None else temperature,
                }
                if max_tokens:
                    kwargs["max_tokens"] = max_tokens
                if response_json:
                    kwargs["response_format"] = {"type": "json_object"}

            ultimo_erro: Exception | None = None
            for tentativa in range(1, tentativas_por_rota + 1):
                if deadline is not None and time.monotonic() >= deadline:
                    raise LLMTimeout("Prazo da tarefa esgotado antes da chamada ao modelo.")
                try:
                    if route.provider == "gemini":
                        conteudo, uso = self._chamar_gemini(
                            route,
                            mensagens_envio,
                            temperature=temperature,
                            max_tokens=max_tokens,
                            response_json=response_json,
                        )
                    else:
                        cliente = client
                        if deadline is not None:
                            restante = max(
                                1.0,
                                min(float(self.config.llm_timeout_s), deadline - time.monotonic()),
                            )
                            try:
                                cliente = client.with_options(timeout=restante)
                            except AttributeError:
                                cliente = client
                        resposta = cliente.chat.completions.create(**kwargs)
                        conteudo = (resposta.choices[0].message.content or "").strip()
                        uso = getattr(resposta, "usage", None)

                    if not conteudo:
                        raise LLMError("Resposta vazia do modelo.")
                    log.debug(
                        "LLM ok | modelo=%s | tentativa=%d | chars=%d",
                        route.chave,
                        tentativa,
                        len(conteudo),
                    )
                    self._registrar_telemetria(
                        mensagens_envio,
                        conteudo,
                        route,
                        uso,
                        motivo_extra=motivo_degradacao,
                    )
                    return conteudo
                except Exception as exc:  # noqa: BLE001
                    ultimo_erro = exc
                    ultimo_erro_geral = exc
                    texto = str(exc)
                    if response_json and "response_format" in texto and "response_format" in kwargs:
                        kwargs.pop("response_format", None)
                        log.warning("Provedor recusou response_format; repetindo como texto.")
                        continue
                    err_kind = classify_llm_error(exc)
                    # Em 429/cota/auth/model_not_found, falha rápido nesta rota para saltar imediatamente no failover!
                    if err_kind in {"rate_limit", "quota_exhausted", "auth", "model_not_found"}:
                        break
                    if deadline is not None and time.monotonic() >= deadline:
                        raise LLMTimeout("Prazo da tarefa esgotado durante a chamada ao modelo.") from exc
                    if tentativa < tentativas_por_rota:
                        espera = min(2 ** tentativa, 10)
                        if deadline is not None:
                            espera = min(espera, max(0.0, deadline - time.monotonic()))
                        log.warning(
                            "Falha no LLM (%s/%s) modelo=%s: %s — retry em %ss",
                            tentativa,
                            tentativas_por_rota,
                            route.chave,
                            sanitize_error_message(texto, max_len=200),
                            espera,
                        )
                        time.sleep(espera)

            assert ultimo_erro is not None
            raise ultimo_erro

        try:
            resposta, used_key, failovers = self.orchestrator.execute_with_failover(
                capability,
                chave_pedida,
                _invoke_single,
                candidates=candidates,
                token_estimator=lambda txt: max(1, len(str(txt)) // 4),
                non_failover_exceptions=(LLMTimeout,),
            )
            if failovers:
                try:
                    from .token_optimizer import obter_telemetria

                    motivos = obter_telemetria().motivos
                    tag = f"failover {chave_pedida} -> {used_key}"
                    if tag not in motivos:
                        motivos.append(tag)
                except Exception:  # noqa: BLE001
                    pass
            return str(resposta)
        except AllModelsExhaustedError as exc:
            if len(candidates) == 1 and ultimo_erro_geral is not None:
                raise LLMError(
                    f"Falha ao chamar '{route_inicial.chave}' ({route_inicial.model}): "
                    f"{sanitize_error_message(ultimo_erro_geral)}"
                ) from exc
            raise LLMAllModelsExhaustedError(
                str(exc),
                attempts=exc.attempts,
                next_reset_in_s=exc.next_reset_in_s,
            ) from exc

    # -- conveniências ------------------------------------------------------

    def chat_vision(
        self,
        instrucao_ou_mensagens: str | list[dict[str, Any]],
        imagens: Sequence[bytes | bytearray | str | Path] | None = None,
        *,
        sistema: str = "",
        chave: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_json: bool = False,
        deadline: float | None = None,
        ocr_fallback: str = "",
    ) -> str:
        """Envia prompt + imagem(ns) para a melhor rota de visão disponível."""
        if isinstance(instrucao_ou_mensagens, str):
            mensagens: list[dict[str, Any]] = []
            if sistema:
                mensagens.append({"role": "system", "content": sistema})
            partes: list[dict[str, Any]] = [{"type": "text", "text": instrucao_ou_mensagens}]
            for img in imagens or ():
                partes.append({"type": "image", "data": img})
            mensagens.append({"role": "user", "content": partes})
        else:
            mensagens = list(instrucao_ou_mensagens)

        chave_escolhida = chave or self.select_route("vision")
        return self.chat(
            mensagens,
            chave=chave_escolhida,
            temperature=temperature,
            max_tokens=max_tokens,
            response_json=response_json,
            deadline=deadline,
            ocr_fallback=ocr_fallback,
        )

    def complete(
        self,
        instrucao: str,
        *,
        sistema: str = "",
        chave: str | None = None,
        max_tokens: int | None = None,
        deadline: float | None = None,
    ) -> str:
        mensagens: list[dict[str, Any]] = []
        if sistema:
            mensagens.append({"role": "system", "content": sistema})
        mensagens.append({"role": "user", "content": instrucao})
        return self.chat(mensagens, chave=chave, max_tokens=max_tokens, deadline=deadline)

    def complete_json(
        self,
        instrucao: str,
        *,
        sistema: str = "",
        chave: str | None = None,
        max_tokens: int | None = None,
        deadline: float | None = None,
    ) -> Any:
        """Pede JSON e faz o parse tolerante (código cercado, texto ao redor)."""
        texto = self.complete(
            instrucao, sistema=sistema, chave=chave, max_tokens=max_tokens, deadline=deadline
        )
        return extract_json(texto)

    def stream_text(
        self,
        messages: list[dict[str, Any]],
        *,
        chave: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        deadline: float | None = None,
        chunk_chars: int = 24,
    ):
        """Gera deltas progressivos de texto (``stream=True`` quando suportado).

        Se o provedor ou mock não suportar streaming nativo, faz fallback para
        ``self.chat(...)`` e emite em pedaços de ``chunk_chars``.
        """
        chave_pedida = (chave or self.config.default_model).strip().lower()
        if chave_pedida == "auto":
            chave_pedida = self.select_route("planner")
        route = self.route(chave_pedida)

        if route.provider != "gemini":
            try:
                client = self._client_for(route)
                kwargs: dict[str, Any] = {
                    "model": route.model,
                    "messages": converter_para_openai(messages),
                    "temperature": route.temperature if temperature is None else temperature,
                    "stream": True,
                }
                if max_tokens:
                    kwargs["max_tokens"] = max_tokens
                stream = client.chat.completions.create(**kwargs)
                yielded = False
                for part in stream:
                    choices = getattr(part, "choices", None) or []
                    if not choices:
                        continue
                    delta_obj = getattr(choices[0], "delta", None)
                    piece = getattr(delta_obj, "content", None) if delta_obj is not None else None
                    if piece:
                        yielded = True
                        yield str(piece)
                if yielded:
                    return
            except Exception as exc:  # noqa: BLE001
                log.debug("Streaming nativo indisponível em '%s' (%s); usando fallback chunked.", route.chave, exc)

        completo = self.chat(
            messages,
            chave=chave_pedida,
            temperature=temperature,
            max_tokens=max_tokens,
            deadline=deadline,
        )
        step = max(8, int(chunk_chars))
        for i in range(0, len(completo), step):
            yield completo[i : i + step]

    def prewarm_async(self) -> None:
        """Aquece probe do Ollama em thread daemon sem bloquear o startup."""
        import threading

        def _warm() -> None:
            try:
                self.ollama_available(ttl_s=30.0)
            except Exception:  # noqa: BLE001
                pass

        t = threading.Thread(target=_warm, daemon=True, name="climo-llm-prewarm")
        t.start()


# --------------------------------------------------------------------------- #
# Parsing tolerante de JSON
# --------------------------------------------------------------------------- #

_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.DOTALL)


def extract_json(texto: str) -> Any:
    """Extrai o primeiro objeto/array JSON de um texto de modelo.

    Aceita resposta pura, cercada por ```json ... ``` ou com preâmbulo
    conversacional. Levanta ``LLMError`` se nada for encontrado.
    """
    texto = (texto or "").strip()
    if not texto:
        raise LLMError("Resposta vazia ao tentar extrair JSON.")

    candidatos: list[str] = [texto]
    for match in _FENCE_RE.finditer(texto):
        candidatos.append(match.group(1).strip())

    for candidato in candidatos:
        try:
            return json.loads(candidato)
        except json.JSONDecodeError:
            pass
        for abre, fecha in (("{", "}"), ("[", "]")):
            inicio = candidato.find(abre)
            fim = candidato.rfind(fecha)
            if inicio != -1 and fim > inicio:
                trecho = candidato[inicio : fim + 1]
                try:
                    return json.loads(trecho)
                except json.JSONDecodeError:
                    continue

    raise LLMError(f"Não foi possível interpretar JSON na resposta: {texto[:300]!r}")


_cached_client: LLMClient | None = None


def get_client(config: Config | None = None, refresh: bool = False) -> LLMClient:
    """Cliente LLM memoizado por processo."""
    global _cached_client
    if _cached_client is None or refresh:
        if config is None:
            from .config import get_config

            config = get_config()
        _cached_client = LLMClient(config)
    return _cached_client
