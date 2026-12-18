"""Pipeline de Voz Instantâneo (STT + TTS) e Trava de Segurança por Voz (Fase 6).

Capacidades:
* **STT (Speech-to-Text):** transcrição local privada via ``faster-whisper``
  (quando instalado) com fallback opcional para API cloud configurada
  (OpenAI Whisper / Gemini multimodal) e suporte nativo no cliente via
  Web Speech API.
* **TTS (Text-to-Speech):** síntese opcional de respostas curtas via
  ``edge-tts`` (MP3) ou sinalização para Web Speech Synthesis no navegador.
* **Trava de Segurança por Voz (``validar_risco_voz``):** classifica transcrições
  antes da execução para exigir confirmação visual ou frase explícita de
  confirmação quando envolver comandos destrutivos, exclusão de arquivos,
  compras/pagamentos ou ``git push``.
"""

from __future__ import annotations

import asyncio
import base64
import io
import os
import re
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import Config
from .logging_setup import get_logger

log = get_logger("voice")

try:  # pragma: no cover - opcional
    import faster_whisper  # type: ignore[import-not-found]

    FASTER_WHISPER_AVAILABLE = True
except Exception:  # noqa: BLE001
    faster_whisper = None  # type: ignore[assignment]
    FASTER_WHISPER_AVAILABLE = False

try:  # pragma: no cover - opcional
    import edge_tts  # type: ignore[import-not-found]

    EDGE_TTS_AVAILABLE = True
except Exception:  # noqa: BLE001
    edge_tts = None  # type: ignore[assignment]
    EDGE_TTS_AVAILABLE = False

MAX_AUDIO_BYTES = 15 * 1024 * 1024  # 15 MB por clipe de comando de voz

_EXT_POR_MIME = {
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mp4": ".m4a",
}

_RE_CONFIRMACAO_VOZ = re.compile(
    r"\b(confirmar\s+execu[çc][ãa]o|sim[,\s]+pode\s+executar|eu\s+autorizo|autorizar\s+agora|confirmado\s+climo)\b",
    re.IGNORECASE,
)

_REGRAS_RISCO: list[tuple[str, str, re.Pattern[str]]] = [
    (
        "critical",
        "Comando de sistema destrutivo detectado no comando de voz.",
        re.compile(
            r"\b(rm\s+-rf|remove-item\b[^\n]*-recurse|format\w*\s+(?:o\s+)?disco|format\s+[a-z]:|"
            r"diskpart|bcdedit|shutdown|deslig\w*\s+(?:o\s+)?(?:pc|computador|m[áa]quina)|"
            r"reinici\w*\s+(?:o\s+)?(?:pc|computador|m[áa]quina)|taskkill|reg\s+delete|"
            r"powershell\b[^\n]*(?:remove-item|del\s|rmdir|stop-process))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "high",
        "Exclusão ou remoção de arquivos/pastas/projetos detectada.",
        re.compile(
            r"\b(apag\w*|delet\w*|exclu\w*|remov\w*|limp\w*\s+tudo|zer\w*)\b"
            r".{0,45}\b(arquivo\w*|pasta\w*|diret[óo]rio\w*|reposit[óo]rio|projeto|documentos|downloads|desktop|sistema|tudo)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "high",
        "Operação de compra, pagamento ou transação financeira detectada.",
        re.compile(
            r"\b(compr\w*|pag\w*|finaliz\w*\s+(?:a\s+)?compra|(?:faz|fa[çc])\w*\s+(?:um\s+)?pix|"
            r"transfer\w*\s+(?:dinheiro|valor|pix)|cart[ãa]o\s+de\s+cr[ée]dito|checkout|\bpix\b)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "high",
        "Publicação ou push remoto no Git/GitHub detectado.",
        re.compile(
            r"\b(git\s+push|dar\s+push|subir\s+para\s+o\s+github|publicar\s+(?:no\s+)?github|"
            r"force\s+push|git\s+reset\s+--hard)\b",
            re.IGNORECASE,
        ),
    ),
]


class VoiceError(RuntimeError):
    """Erro ao transcrever áudio ou sintetizar fala."""


@dataclass(slots=True)
class VoiceSafetyResult:
    """Resultado da análise de risco de uma transcrição de voz."""

    text: str
    risk_level: str  # "safe" | "high" | "critical"
    requires_confirmation: bool
    confirmation_reason: str
    confirmed_by_phrase: bool
    safe_to_auto_execute: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "risk_level": self.risk_level,
            "requires_confirmation": self.requires_confirmation,
            "confirmation_reason": self.confirmation_reason,
            "confirmed_by_phrase": self.confirmed_by_phrase,
            "safe_to_auto_execute": self.safe_to_auto_execute,
        }


def validar_risco_voz(text: str, *, confirmed: bool = False) -> VoiceSafetyResult:
    """Classifica comando falado e bloqueia autoexecução em ações de alto risco."""
    limpo = (text or "").strip()
    if not limpo:
        return VoiceSafetyResult(
            text="",
            risk_level="safe",
            requires_confirmation=False,
            confirmation_reason="",
            confirmed_by_phrase=False,
            safe_to_auto_execute=False,
        )

    confirmed_phrase = bool(_RE_CONFIRMACAO_VOZ.search(limpo))
    is_confirmed = bool(confirmed or confirmed_phrase)

    for level, reason, pattern in _REGRAS_RISCO:
        if pattern.search(limpo):
            return VoiceSafetyResult(
                text=limpo,
                risk_level=level,
                requires_confirmation=not is_confirmed,
                confirmation_reason=reason,
                confirmed_by_phrase=confirmed_phrase,
                safe_to_auto_execute=is_confirmed,
            )

    return VoiceSafetyResult(
        text=limpo,
        risk_level="safe",
        requires_confirmation=False,
        confirmation_reason="",
        confirmed_by_phrase=confirmed_phrase,
        safe_to_auto_execute=True,
    )


class VoiceService:
    """Serviço unificado de STT, TTS e validação de risco de comandos de voz."""

    def __init__(
        self,
        config: Config,
        *,
        stt_fn: Callable[[bytes, str, str], str] | None = None,
        tts_fn: Callable[[str, str], bytes] | None = None,
    ) -> None:
        self.config = config
        self._stt_fn = stt_fn
        self._tts_fn = tts_fn
        self._whisper_model: Any | None = None

    def status(self) -> dict[str, Any]:
        backend = str(getattr(self.config, "voice_stt_backend", "auto") or "auto").lower()
        cloud_stt = bool(self.config.openai_api_key or self.config.gemini_api_key)
        return {
            "stt_backend": backend,
            "stt_model": str(getattr(self.config, "voice_stt_model", "base") or "base"),
            "language": str(getattr(self.config, "voice_language", "pt") or "pt"),
            "faster_whisper_available": FASTER_WHISPER_AVAILABLE,
            "cloud_stt_available": cloud_stt,
            "browser_web_speech_supported": True,
            "tts_voice": str(getattr(self.config, "voice_tts_voice", "pt-BR-AntonioNeural") or "pt-BR-AntonioNeural"),
            "edge_tts_available": EDGE_TTS_AVAILABLE,
            "safety_lock_enabled": True,
        }

    def _get_whisper_model(self):
        if self._whisper_model is not None:
            return self._whisper_model
        if not FASTER_WHISPER_AVAILABLE or faster_whisper is None:
            raise VoiceError("faster-whisper não instalado neste ambiente.")
        model_name = str(getattr(self.config, "voice_stt_model", "base") or "base")
        self._whisper_model = faster_whisper.WhisperModel(model_name, device="cpu", compute_type="int8")
        return self._whisper_model

    def _transcribe_local_whisper(self, audio_path: Path, language: str) -> str:
        model = self._get_whisper_model()
        segments, _info = model.transcribe(str(audio_path), language=language or "pt", vad_filter=True)
        partes = [str(getattr(seg, "text", "") or "").strip() for seg in segments]
        return " ".join(p for p in partes if p).strip()

    def _transcribe_openai(self, audio_path: Path, language: str) -> str:
        if not self.config.openai_api_key:
            raise VoiceError("OPENAI_API_KEY não configurada para STT cloud.")
        try:
            from openai import OpenAI
        except ImportError as exc:  # pragma: no cover
            raise VoiceError("Pacote openai não instalado.") from exc

        client = OpenAI(
            api_key=self.config.openai_api_key,
            base_url=self.config.openai_base_url or "https://api.openai.com/v1",
            timeout=float(min(60, self.config.llm_timeout_s)),
        )
        with audio_path.open("rb") as fh:
            resp = client.audio.transcriptions.create(
                model="whisper-1",
                file=fh,
                language=language or "pt",
            )
        return str(getattr(resp, "text", "") or "").strip()

    def _transcribe_gemini(self, audio_bytes: bytes, mime_type: str, language: str) -> str:
        if not self.config.gemini_api_key:
            raise VoiceError("GEMINI_API_KEY não configurada para STT.")
        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:  # pragma: no cover
            raise VoiceError("google-genai não instalado.") from exc

        client = genai.Client(api_key=self.config.gemini_api_key)
        model_name = self.config.model_gemini_fast or "gemini-2.5-flash"
        prompt = (
            f"Transcreva exatamente o áudio em idioma '{language or 'pt'}'. "
            "Retorne apenas o texto transcrito, sem comentários."
        )
        resp = client.models.generate_content(
            model=model_name,
            contents=[
                types.Part.from_text(text=prompt),
                types.Part.from_bytes(data=audio_bytes, mime_type=mime_type or "audio/webm"),
            ],
        )
        return str(getattr(resp, "text", "") or "").strip()

    def transcribe_bytes(
        self,
        audio_bytes: bytes,
        *,
        mime_type: str = "audio/webm",
        language: str = "",
        confirmed: bool = False,
    ) -> dict[str, Any]:
        """Transcreve bytes de áudio e aplica validação de segurança na frase."""
        if not audio_bytes:
            raise VoiceError("Áudio vazio enviado para transcrição.")
        if len(audio_bytes) > MAX_AUDIO_BYTES:
            raise VoiceError(f"Áudio excede o limite de {MAX_AUDIO_BYTES // (1024 * 1024)} MB.")

        lang = (language or getattr(self.config, "voice_language", "pt") or "pt").strip()
        clean_mime = (mime_type or "audio/webm").split(";")[0].strip().lower()
        ext = _EXT_POR_MIME.get(clean_mime, ".webm")

        if self._stt_fn is not None:
            texto = str(self._stt_fn(audio_bytes, clean_mime, lang) or "").strip()
            backend_usado = "custom"
        else:
            backend_pref = str(getattr(self.config, "voice_stt_backend", "auto") or "auto").lower()
            texto = ""
            backend_usado = ""
            erros: list[str] = []

            fd, tmp_str = tempfile.mkstemp(prefix="climo_voice_", suffix=ext)
            tmp_path = Path(tmp_str)
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(audio_bytes)

                candidatos: list[str]
                if backend_pref in {"faster-whisper", "local"}:
                    candidatos = ["faster-whisper"]
                elif backend_pref == "openai":
                    candidatos = ["openai"]
                elif backend_pref == "gemini":
                    candidatos = ["gemini"]
                else:
                    candidatos = ["faster-whisper", "gemini", "openai"]

                for cand in candidatos:
                    try:
                        if cand == "faster-whisper" and FASTER_WHISPER_AVAILABLE:
                            texto = self._transcribe_local_whisper(tmp_path, lang)
                            backend_usado = "faster-whisper"
                            break
                        if cand == "gemini" and self.config.gemini_api_key:
                            texto = self._transcribe_gemini(audio_bytes, clean_mime, lang)
                            backend_usado = "gemini"
                            break
                        if cand == "openai" and self.config.openai_api_key:
                            texto = self._transcribe_openai(tmp_path, lang)
                            backend_usado = "openai"
                            break
                    except Exception as exc:  # noqa: BLE001
                        erros.append(f"{cand}: {exc}")
            finally:
                tmp_path.unlink(missing_ok=True)

            if not backend_usado:
                detalhe = "; ".join(erros) if erros else (
                    "Nenhum motor STT backend ativo (instale faster-whisper ou configure GEMINI_API_KEY/OPENAI_API_KEY, "
                    "ou use a Web Speech API do navegador)."
                )
                raise VoiceError(detalhe)

        safety = validar_risco_voz(texto, confirmed=confirmed)
        return {
            "ok": True,
            "backend": backend_usado,
            "language": lang,
            "safety": safety.to_dict(),
            "text": safety.text,
        }

    def transcribe_base64(
        self,
        audio_b64: str,
        *,
        mime_type: str = "audio/webm",
        language: str = "",
        confirmed: bool = False,
    ) -> dict[str, Any]:
        raw_b64 = (audio_b64 or "").strip()
        if "," in raw_b64 and raw_b64.lower().startswith("data:"):
            header, raw_b64 = raw_b64.split(",", 1)
            if not mime_type and ";" in header:
                mime_type = header[5:].split(";", 1)[0]
        try:
            data = base64.b64decode(raw_b64, validate=True)
        except Exception as exc:
            raise VoiceError("Base64 de áudio inválido.") from exc
        return self.transcribe_bytes(data, mime_type=mime_type, language=language, confirmed=confirmed)

    def synthesize_speech(self, text: str, *, voice: str = "") -> dict[str, Any]:
        """Sintetiza resposta falada curta via ``edge-tts`` ou sinaliza fallback browser."""
        limpo = (text or "").strip()[:500]
        if not limpo:
            raise VoiceError("Informe um texto para síntese de voz.")

        chosen_voice = (voice or getattr(self.config, "voice_tts_voice", "pt-BR-AntonioNeural")).strip()

        if self._tts_fn is not None:
            audio = self._tts_fn(limpo, chosen_voice)
            return {
                "ok": True,
                "backend": "custom",
                "voice": chosen_voice,
                "mime_type": "audio/mpeg",
                "audio_base64": base64.b64encode(audio).decode("ascii"),
                "fallback_browser_tts": False,
                "text": limpo,
            }

        if not EDGE_TTS_AVAILABLE or edge_tts is None:
            return {
                "ok": True,
                "backend": "browser",
                "voice": chosen_voice,
                "mime_type": "",
                "audio_base64": "",
                "fallback_browser_tts": True,
                "text": limpo,
            }

        async def _run_tts() -> bytes:
            communicate = edge_tts.Communicate(limpo, chosen_voice)
            buf = io.BytesIO()
            async for chunk in communicate.stream():
                if chunk.get("type") == "audio":
                    buf.write(chunk["data"])
            return buf.getvalue()

        try:
            try:
                asyncio.get_running_loop()
                # Se já há event loop ativo no thread, roda em loop isolado em worker thread
                import concurrent.futures

                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                    audio_bytes = pool.submit(lambda: asyncio.run(_run_tts())).result(timeout=20)
            except RuntimeError:
                audio_bytes = asyncio.run(_run_tts())
        except Exception as exc:  # noqa: BLE001
            log.warning("edge-tts falhou (%s); delegando para Web Speech Synthesis.", exc)
            return {
                "ok": True,
                "backend": "browser",
                "voice": chosen_voice,
                "mime_type": "",
                "audio_base64": "",
                "fallback_browser_tts": True,
                "text": limpo,
            }

        return {
            "ok": True,
            "backend": "edge-tts",
            "voice": chosen_voice,
            "mime_type": "audio/mpeg",
            "audio_base64": base64.b64encode(audio_bytes).decode("ascii"),
            "fallback_browser_tts": False,
            "text": limpo,
        }
