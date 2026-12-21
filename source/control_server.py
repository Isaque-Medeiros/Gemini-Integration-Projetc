"""Control Plane Web em Tempo Real do Climo (Fase 5).

Substitui o fluxo manual do Google Drive por uma API assíncrona em
**FastAPI + Uvicorn** com WebSocket ``WS /ws/events``, mantendo compatibilidade
retroativa com o contrato ``POST /ordem`` de ``inbox_server.py`` e servindo os
estáticos compilados de ``source/control-ui/dist/``.

Quando ``fastapi``/``uvicorn`` não estiverem instalados no ambiente (ex.:
execução mínima sem wheels), oferece automaticamente um servidor HTTP/WebSocket
equivalente na biblioteca padrão para testes e compatibilidade.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import mimetypes
import os
import queue as queue_lib
import re
import secrets
import socket
import struct
import sys
import threading
import time
import urllib.parse
from collections import defaultdict, deque
from collections.abc import Mapping
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from autoagent import __version__
from autoagent.auth_service import (
    OAUTH_NONCE_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    SESSION_TOKEN_PREFIX,
    SESSION_TTL_DAYS,
    AuthError,
    AuthService,
    build_oauth_popup_html,
)
from autoagent.config import Config, get_config
from autoagent.events import (
    EventBus,
    engine_label_for_tipo,
    get_event_bus,
)
from autoagent.background_pool import (
    BackgroundJobPool,
    JobContext,
    resource_lock_for_order,
)
from autoagent.fast_router import FastIntentRouter, FastRouteMatch
from autoagent.intent_router import (
    OPINION_SYSTEM_PROMPT,
    classify_intent,
    compose_opinion_fallback,
    is_opinion_question,
)
from autoagent.llm import LLMClient, LLMError
from autoagent.logging_setup import get_logger, setup_logging
from autoagent.queue import QueueProcessor
from autoagent.repo_linker import RepoLinkerService
from autoagent.scheduler import SchedulerError, SchedulerService
from autoagent.schemas import MODELOS, Order, OrderValidationError
from autoagent.screen_shield import (
    ScreenShieldError,
    ativar_screen_shield,
    desbloquear_screen_shield,
    ler_estado_shield,
)
from autoagent.security import is_within, safe_filename
from autoagent.settings_store import set_secret
from autoagent.settings_store import update_settings as persist_settings_store
from autoagent.skill_memory import SkillMemory
from autoagent.stream_server import ScreenStreamer, StreamError, negotiate_webrtc_offer
from autoagent.tasks.pc_assistant import telemetria_sistema
from autoagent.tunnel import TunnelManager
from autoagent.voice import VoiceError, VoiceService, validar_risco_voz

log = get_logger("control_server")

MAX_CORPO = 512 * 1024


def resolve_control_ui_dist() -> Path:
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        cand = Path(meipass) / "control-ui" / "dist"
        if cand.is_dir():
            return cand
    return Path(__file__).resolve().parent / "control-ui" / "dist"


CONTROL_UI_DIST = resolve_control_ui_dist()

MEDIA_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".webm", ".md"})
MIME_OVERRIDES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".md": "text/markdown; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".html": "text/html; charset=utf-8",
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".ico": "image/x-icon",
}

_RE_URL = re.compile(r"https?://[^\s\"'<>)\]]+", re.IGNORECASE)
_RE_DESTRUTIVO_CMD = re.compile(
    r"\b(rm\s+-rf|remove-item\b[^\n]*-recurse|del\s+/[sqf]|rmdir\s+/s|"
    r"format\s+[a-z]:|diskpart|bcdedit|cipher\s+/w|shutdown\b|"
    r"restart-computer\b|stop-process\b|taskkill\b[^\n]*/f|reg\s+delete|"
    r"git\s+push\b[^\n]*--force|git\s+reset\s+--hard)\b",
    re.IGNORECASE,
)
_RE_DESTRUTIVO_NL = re.compile(
    r"\b(apag\w*|delet\w*|exclu\w*|remov\w*|format\w*|desinstal\w*|git\s+push)\b"
    r".{0,40}\b(arquivo\w*|pasta\w*|reposit[óo]rio|projeto|sistema|tudo|disco|branch|programa)\b"
    r"|\bgit\s+push\b",
    re.IGNORECASE,
)

try:
    from fastapi import Depends, FastAPI, Header, Query, Request, WebSocket, WebSocketDisconnect
    from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse

    FASTAPI_AVAILABLE = True
except ImportError:  # pragma: no cover - fallback stdlib ativo
    FASTAPI_AVAILABLE = False


# --------------------------------------------------------------------------- #
# Helpers de cookies HttpOnly, origem e identificação de dispositivo (Dia 7)
# --------------------------------------------------------------------------- #


def _parse_cookies(cookie_header: str) -> dict[str, str]:
    out: dict[str, str] = {}
    if not cookie_header:
        return out
    for part in cookie_header.split(";"):
        piece = part.strip()
        if not piece or "=" not in piece:
            continue
        k, v = piece.split("=", 1)
        key = k.strip()
        if key:
            out[key] = v.strip().strip('"')
    return out


def _is_https_request(
    *,
    x_forwarded_proto: str = "",
    origin: str = "",
    url_scheme: str = "",
) -> bool:
    proto = (x_forwarded_proto or "").split(",")[0].strip().lower()
    if proto == "https":
        return True
    if (url_scheme or "").lower() == "https":
        return True
    if (origin or "").lower().startswith("https://"):
        return True
    for env_key in ("APP_URL", "CLIMO_OAUTH_REDIRECT_BASE"):
        val = (os.getenv(env_key) or "").strip().lower()
        if val.startswith("https://"):
            return True
    return False


def _build_cookie_header(
    name: str,
    value: str,
    *,
    max_age: int,
    is_https: bool,
    path: str = "/",
) -> str:
    safe_val = urllib.parse.quote(value, safe="-_.") if value else ""
    parts = [f"{name}={safe_val}", f"Path={path}", f"Max-Age={int(max_age)}", "HttpOnly"]
    if is_https:
        parts.append("SameSite=None")
        parts.append("Secure")
    else:
        parts.append("SameSite=Lax")
    return "; ".join(parts)


def _request_origin_from_headers(
    *,
    origin: str = "",
    x_forwarded_proto: str = "",
    x_forwarded_host: str = "",
    host: str = "",
) -> str:
    raw_origin = (origin or "").strip().rstrip("/")
    if raw_origin:
        parsed = urllib.parse.urlsplit(raw_origin)
        if parsed.scheme in {"http", "https"} and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
    fwd_host = (x_forwarded_host or "").split(",")[0].strip()
    eff_host = fwd_host or (host or "").strip()
    if eff_host:
        proto = "https" if _is_https_request(x_forwarded_proto=x_forwarded_proto) else "http"
        return f"{proto}://{eff_host}"
    return ""


def _device_label_from_ua(user_agent: str) -> str:
    ua = (user_agent or "").lower()
    os_name = "Dispositivo"
    if "android" in ua:
        os_name = "Android"
    elif "iphone" in ua or "ipad" in ua:
        os_name = "iOS"
    elif "windows" in ua:
        os_name = "Windows"
    elif "macintosh" in ua or "mac os" in ua:
        os_name = "macOS"
    elif "linux" in ua:
        os_name = "Linux"

    browser = "Navegador"
    if "edg/" in ua:
        browser = "Edge"
    elif "opr/" in ua or "opera" in ua:
        browser = "Opera"
    elif "firefox/" in ua:
        browser = "Firefox"
    elif "chrome/" in ua or "crios/" in ua:
        browser = "Chrome"
    elif "safari/" in ua:
        browser = "Safari"
    return f"{os_name} · {browser}"


def _oauth_callback_http_status(code: int) -> int:
    """Evita 502/503/504 em /auth/callback para não perder Set-Cookie no proxy."""
    if code in {502, 503, 504}:
        return 500
    return code if 200 <= code < 600 else 400


# --------------------------------------------------------------------------- #
# Segurança: Auth Bearer + Rate Limiting + Traversal Guard
# --------------------------------------------------------------------------- #

class AuthRateLimiter:
    """Limitador simples por IP contra brute-force de token."""

    def __init__(self, max_failures: int = 20, window_s: float = 60.0) -> None:
        self.max_failures = max(3, max_failures)
        self.window_s = max(5.0, window_s)
        self._failures: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def is_blocked(self, client_ip: str) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._failures.get(client_ip)
            if not q:
                return False
            while q and (now - q[0]) > self.window_s:
                q.popleft()
            return len(q) >= self.max_failures

    def record_failure(self, client_ip: str) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._failures[client_ip]
            while q and (now - q[0]) > self.window_s:
                q.popleft()
            q.append(now)

    def clear(self, client_ip: str) -> None:
        with self._lock:
            self._failures.pop(client_ip, None)


def parse_http_range(range_header: str, total_size: int) -> tuple[int, int] | None:
    """Interpreta cabeçalho HTTP ``Range: bytes=...`` devolvendo ``(start, end)`` inclusivo."""
    if total_size <= 0 or not range_header:
        return None
    header = range_header.strip()
    if not header.lower().startswith("bytes="):
        return None
    spec = header[6:].split(",", 1)[0].strip()
    if "-" not in spec:
        return None
    start_s, end_s = spec.split("-", 1)
    start_s = start_s.strip()
    end_s = end_s.strip()
    try:
        if not start_s:
            # bytes=-500 -> últimos 500 bytes
            suffix = int(end_s)
            if suffix <= 0:
                return None
            start = max(0, total_size - suffix)
            end = total_size - 1
            return start, end
        start = int(start_s)
        end = int(end_s) if end_s else (total_size - 1)
    except ValueError:
        return None

    if start < 0 or start >= total_size:
        return None
    end = min(end, total_size - 1)
    if end < start:
        return None
    return start, end


def validar_nome_midia(filename: str) -> str:
    """Valida estritamente nome de arquivo sem path traversal."""
    raw = urllib.parse.unquote(filename or "")
    if (
        not raw
        or "\x00" in raw
        or "/" in raw
        or "\\" in raw
        or ".." in raw
        or raw in {".", ".."}
    ):
        raise ValueError("Nome de arquivo inválido.")
    limpo = safe_filename(raw, fallback="")
    if not limpo or limpo != raw:
        raise ValueError("Nome de arquivo contém caracteres não permitidos.")
    return limpo


_RE_CONVERSATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_DEFAULT_TAB_TITLE = "Nova conversa"


def validar_conversation_id(raw_id: str) -> str:
    """Valida estritamente identificadores de aba/conversa."""
    cid = urllib.parse.unquote(str(raw_id or "")).strip()
    if not cid or not _RE_CONVERSATION_ID.match(cid):
        raise ValueError("ID de conversa inválido.")
    return cid


def _resumir_titulo_conversa(texto: str, fallback: str = _DEFAULT_TAB_TITLE) -> str:
    limpo = re.sub(r"\s+", " ", (texto or "").strip())
    if not limpo:
        return fallback
    return limpo[:42].rstrip() + ("..." if len(limpo) > 42 else "")



def detectar_acao_destrutiva(order_data: Mapping[str, Any], user_text: str = "") -> tuple[bool, str]:
    """Detecta operações potencialmente destrutivas para exigir confirmação explícita."""
    if bool(order_data.get("dry_run")):
        return False, ""

    if bool(order_data.get("publicar_git")) or str(order_data.get("modo_git") or "").lower() in {
        "commit_e_push",
        "pr",
    }:
        return True, "Esta ordem publica alterações no Git remoto (git push / PR)."

    tipo = str(order_data.get("tipo") or "").lower()
    if tipo == "system_guardian" and str(order_data.get("acao") or "").lower() in {"desinstalar", "fechar"}:
        return True, f"Ação do System Guardian ({order_data.get('acao')}) altera aplicativos/processos ativos."

    if tipo == "pc_assistant":
        acao_pc = str(order_data.get("acao") or "").lower()
        params_pc = order_data.get("parametros") if isinstance(order_data.get("parametros"), Mapping) else {}
        if acao_pc == "limpar_temporarios" and bool(params_pc.get("executar")):
            return True, "Limpeza real de arquivos temporários removerá arquivos do disco."
        if acao_pc == "controlar_janela" and str(params_pc.get("operacao") or "").lower() in {"close", "fechar"}:
            return True, "Fechar janela ativa pode descartar trabalho não salvo."

    comandos: list[str] = []
    if order_data.get("comando"):
        comandos.append(str(order_data["comando"]))
    if isinstance(order_data.get("comandos"), list):
        comandos.extend(str(c) for c in order_data["comandos"])
    texto_cmds = "\n".join(comandos)
    m_cmd = _RE_DESTRUTIVO_CMD.search(texto_cmds)
    if m_cmd:
        return True, f"Comando potencialmente destrutivo detectado: '{m_cmd.group(0)}'."

    texto_geral = " ".join(
        str(x or "")
        for x in (
            user_text,
            order_data.get("instrucao"),
            order_data.get("instrucao_codigo"),
        )
    )
    m_nl = _RE_DESTRUTIVO_NL.search(texto_geral)
    if m_nl:
        return True, f"Operação potencialmente destrutiva detectada: '{m_nl.group(0)}'."

    return False, ""


# --------------------------------------------------------------------------- #
# Conversão Linguagem Natural -> Order
# --------------------------------------------------------------------------- #

_PROMPT_NL_TO_ORDER = """Você é o Climo (assistente inteligente e agente autônomo local no Windows).
Primeiro, decida se a mensagem do usuário é uma CONVERSA ou uma AÇÃO no computador:

- Use "modo": "conversa" para saudações ("oi", "olá", "bom dia", "tudo bem?"), agradecimentos, despedidas, perguntas gerais de conhecimento, dúvidas sobre o Climo, pedidos de explicação ou qualquer mensagem que NÃO peça para executar algo no PC/navegador/arquivos/código.
  Nesses casos, responda naturalmente em português no campo "resposta" (curto, simpático e útil) e NÃO inclua "ordem"!

- Use "modo": "acao" SOMENTE quando o usuário pedir claramente para fazer algo no computador, navegador, código, arquivos, agendamentos, mídia ou aplicativos.

Tipos suportados (quando "modo": "acao"):
- "browser": navegar em sites, preencher formulários web, pesquisas web, YouTube, Gmail. Requer "instrucao".
- "desktop_jarvis": controlar apps nativos do Windows (Bloco de Notas, Paint, Calculadora, abrir/focar janelas, clicar/digitar na tela, Screen Shield). Requer "instrucao".
- "pc_assistant": ações rápidas locais sem gastar tokens extras! Use "acao" e opcionalmente "caminho", "destino", "alvo", "parametros":
  buscar_arquivos, organizar_pasta, renomear_em_lote, encontrar_duplicados, compactar_zip, extrair_zip, ler_documento, criar_documento, converter_documento, ler_clipboard, escrever_clipboard, copiar_arquivo_clipboard, controlar_janela, controlar_midia, alternar_tema, notificar_toast, telemetria_sistema, limpar_temporarios, processar_imagem, ocr_arquivo, buscar_url.
- "agendamento": lembretes e tarefas agendadas (once, interval, daily). Use "acao": "criar"|"listar"|"remover"|"pausar"|"retomar", "trigger_type", "delay_s", "interval_s", "daily_time", "schedule_id", "ordem_agendada".
- "codigo": criar/editar projetos de software, rodar testes ou publicar Git. Requer "instrucao" e opcionalmente "pasta_projeto", "publicar_git".
- "system_shell": rodar comandos PowerShell/CMD diretos. Requer "comando" (e opcional "shell": "powershell"|"cmd").
- "captura_midia": tirar print ou gravar vídeo da tela. Use "acao": "print"|"video"|"ambos", "duracao_s" (ex: 10), "janela".
- "system_guardian": listar apps, processos, conexões, abrir/fechar app, Windows Defender. Requer "acao".
- "gerenciar_contas_google": listar/abrir perfis Chrome, guardar/remover senha no keyring, 2FA. Requer "acao".
- "whatsapp_direto": enviar mensagem no WhatsApp. Requer "destinatario" e "mensagem".
- "docx_e_whatsapp": criar documento Word e enviar no WhatsApp. Requer "destinatario", "titulo_doc", "paragrafos".
- "script_local": executar script existente na pasta scripts. Requer "alvo".
- "hibrido": cria código e valida no browser. Requer "instrucao_codigo" e "instrucao_browser".

Modelos válidos: "auto", "deepseek-api", "deepseek-reasoner", "deepseek-local", "gemma4-local", "gemini-flash", "gemini-pro", "vision-local", "vision-cloud".

Responda APENAS JSON válido em UM dos formatos:
1) Conversa:
{
  "modo": "conversa",
  "resposta": "sua resposta amigável em português"
}
2) Ação:
{
  "modo": "acao",
  "explicacao": "breve explicação do plano para mostrar ao usuário",
  "ordem": {
    "tipo": "...",
    "modelo": "...",
    "...campos do tipo..."
  }
}"""

_RE_SAUDACAO_CURTA = re.compile(
    r"^\s*(?:oi+|ol[áa]+|opa+|eae+|e\s+a[íi]|fala+|salve+|hey+|hello+|hi+|"
    r"bom\s+dia|boa\s+tarde|boa\s+noite|tudo\s+(?:bem|bom|certo|joia|ótimo|otimo)|"
    r"td\s+(?:bem|bom|certo)|como\s+(?:vai|vc\s+est[áa]|voc[êe]\s+est[áa]|est[áa]))"
    r"(?:[\s,;.!?]+(?:climo|ia|assistente|amigo|mano|bro|cara|pessoal|tudo\s+bem|td\s+bem|como\s+vai))*"
    r"[\s!?.,;:]*$",
    re.IGNORECASE,
)
_RE_AGRADECIMENTO_CURTO = re.compile(
    r"^\s*(?:obrigad[oa]+|valeu+|vlw+|thanks+|thank\s+you|muito\s+obrigad[oa]+|"
    r"tmj|show|top|perfeito|ótimo|otimo|legal|massa|blz|beleza|ok+|okay|entendi|combinado)"
    r"(?:[\s,;.!?]+(?:demais|mesmo|climo|amigo|mano|pela\s+ajuda))*"
    r"[\s!?.,;:]*$",
    re.IGNORECASE,
)
_RE_DESPEDIDA_CURTA = re.compile(
    r"^\s*(?:tchau+|at[ée]\s+(?:mais|logo|amanh[ãa])|falou+|flw+|bye+|xau+|boa\s+semana)"
    r"(?:[\s,;.!?]+(?:climo|amigo|mano))*"
    r"[\s!?.,;:]*$",
    re.IGNORECASE,
)
_RE_PERGUNTA_IDENTIDADE = re.compile(
    r"^\s*(?:quem\s+[ée]\s+voc[êe]|qual\s+(?:[ée]\s+)?(?:o\s+)?seu\s+nome|"
    r"o\s+que\s+(?:voc[êe]|vc)\s+(?:faz|pode\s+fazer|sabe\s+fazer|consegue\s+fazer)|"
    r"como\s+(?:voc[êe]|vc)\s+funciona|me\s+ajuda|ajuda|help|menu)\s*[!?.,]*$",
    re.IGNORECASE,
)


def _classificar_conversa_deterministica(texto: str) -> str | None:
    """Identifica mensagens puramente conversacionais sem gastar tokens nem criar tarefas."""
    msg = (texto or "").strip()
    if not msg:
        return None
    if len(msg) > 120:
        return None
    if _RE_SAUDACAO_CURTA.match(msg):
        return (
            "Olá! Tudo ótimo por aqui. Pode conversar comigo normalmente ou pedir "
            "para eu fazer algo no seu computador (abrir sites, criar código, organizar "
            "arquivos, tirar print, ajustar volume, agendar lembretes e muito mais)."
        )
    if _RE_AGRADECIMENTO_CURTO.match(msg):
        return "De nada! Qualquer coisa que precisar — seja conversar ou automatizar algo no PC — é só chamar."
    if _RE_DESPEDIDA_CURTA.match(msg):
        return "Até mais! Quando precisar, estou por aqui."
    if _RE_PERGUNTA_IDENTIDADE.match(msg):
        return (
            "Eu sou o Climo, seu assistente e agente local no Windows! "
            "Posso bater papo, responder dúvidas e também executar tarefas no PC quando você pedir: "
            "navegar na web, controlar apps do Windows, criar/editar código, organizar arquivos, "
            "ler PDF/DOCX/XLSX, fazer OCR, tirar print/gravar tela, ajustar volume/tema e criar agendamentos."
        )
    return None


def _novo_id(prefixo: str = "chat") -> str:
    return f"{prefixo}_{datetime.now():%Y%m%d_%H%M%S}_{secrets.token_hex(3)}"


def _extrair_pasta_comum(baixo: str, original: str) -> str:
    m_abs = re.search(r'([A-Za-z]:\\[^\s"\']+|/(?:home|tmp|Users)/[^\s"\']+)', original)
    if m_abs:
        return m_abs.group(1).strip().rstrip(".,;")
    for alias in ("downloads", "download", "desktop", "área de trabalho", "area de trabalho", "documentos", "imagens", "videos", "vídeos", "musicas", "músicas"):
        if re.search(rf"\b{re.escape(alias)}\b", baixo):
            return "downloads" if alias.startswith("download") else ("desktop" if "trabalho" in alias else alias)
    return "downloads"


def _nlp_para_ordem_deterministica(
    texto: str,
    *,
    modelo: str = "auto",
) -> tuple[dict[str, Any], str]:
    """Fallback determinístico (0 tokens) para transformar linguagem natural em ``Order``."""
    msg = (texto or "").strip()
    baixo = msg.lower()
    oid = _novo_id("chat")
    mod = modelo if modelo in MODELOS else "auto"

    # 1) Captura de mídia (print / vídeo)
    if re.search(r"\b(print|screenshot|captur\w*\s+(?:a\s+)?tela|foto\s+da\s+tela)\b", baixo):
        quer_video = bool(re.search(r"\b(v[íi]deo|grav\w*)\b", baixo))
        acao = "ambos" if quer_video else "print"
        return (
            {
                "id": oid,
                "tipo": "captura_midia",
                "modelo": mod,
                "acao": acao,
                "duracao_s": 8 if quer_video else 0,
            },
            f"Capturar {'print e vídeo' if quer_video else 'print'} da tela atual.",
        )

    if re.search(r"\b(grav\w*\s+(?:um\s+)?v[íi]deo|gravar\s+a\s+tela)\b", baixo):
        m_seg = re.search(r"(\d{1,3})\s*(?:s|seg|segundos)\b", baixo)
        dur = min(120, max(3, int(m_seg.group(1)))) if m_seg else 10
        return (
            {
                "id": oid,
                "tipo": "captura_midia",
                "modelo": mod,
                "acao": "video",
                "duracao_s": dur,
            },
            f"Gravar vídeo da tela por {dur} segundos.",
        )

    # 2) Comando direto de shell
    m_ps = re.match(
        r"^(?:execute|rode|rodar|executar)\s+(?:no\s+)?(?:powershell|cmd|terminal|shell)\s*:?\s*(.+)$",
        msg,
        re.IGNORECASE | re.DOTALL,
    )
    if m_ps:
        cmd = m_ps.group(1).strip()
        shell = "cmd" if re.search(r"\bcmd\b", msg[:40], re.IGNORECASE) else "powershell"
        return (
            {
                "id": oid,
                "tipo": "system_shell",
                "modelo": mod,
                "comando": cmd,
                "shell": shell,
            },
            f"Executar comando no {shell}: {cmd[:80]}",
        )

    # 3) Agendamentos & Lembretes
    if re.search(r"\b(listar|ver|mostrar?)\s+(?:os\s+)?agendamentos?\b", baixo):
        return (
            {"id": oid, "tipo": "agendamento", "modelo": mod, "acao": "listar"},
            "Listar agendamentos ativos do Climo.",
        )

    m_rem = re.search(
        r"\b(?:me\s+)?(?:lembr[ae]r?|agend\w*|notifi\w*)\b.*?(?:daqui\s+a|em)\s+(\d{1,4})\s*(seg(?:undo)?s?|min(?:uto)?s?|horas?|h)\b",
        baixo,
    )
    if m_rem:
        qtd = int(m_rem.group(1))
        unid = m_rem.group(2)
        fator = 3600 if unid.startswith("h") else (60 if unid.startswith("m") else 1)
        delay_s = max(5, qtd * fator)
        return (
            {
                "id": oid,
                "tipo": "agendamento",
                "modelo": mod,
                "acao": "criar",
                "trigger_type": "once",
                "delay_s": delay_s,
                "instrucao": msg,
                "mensagem": msg,
            },
            f"Agendar lembrete automático para daqui a {qtd} {unid}.",
        )

    # 4) PC Assistant: hardware/telemetria, clipboard, mídia, janelas, tema, arquivos, docs, OCR
    if re.search(
        r"\b(telemetria|uso\s+de\s+(?:cpu|ram|mem[óo]ria|disco)|espa[çc]o\s+(?:em\s+disco|livre)|"
        r"quanto\s+tem\s+de\s+(?:disco|ram|mem[óo]ria|espa[çc]o)|bateria\s+do\s+pc|meu\s+ip\s+local|status\s+do\s+pc)\b",
        baixo,
    ):
        return (
            {"id": oid, "tipo": "pc_assistant", "modelo": mod, "acao": "telemetria_sistema"},
            "Consultar telemetria de CPU, RAM, disco, bateria e rede.",
        )

    if re.search(r"\b(?:ler|ver|mostr\w*|o\s+que\s+(?:est[áa]|tem)\s+no)\s+(?:a\s+)?(?:clipboard|[áa]rea\s+de\s+transfer[êe]ncia)\b", baixo):
        return (
            {"id": oid, "tipo": "pc_assistant", "modelo": mod, "acao": "ler_clipboard"},
            "Ler o texto atual da área de transferência.",
        )

    m_clip_w = re.search(
        r"^(?:copi[ae]r?|coloque|salvar)\s+(?:o\s+texto\s+)?[\"']?(.+?)[\"']?\s+(?:para|na|no)\s+(?:a\s+)?(?:clipboard|[áa]rea\s+de\s+transfer[êe]ncia)\b",
        msg,
        re.IGNORECASE,
    )
    if m_clip_w:
        return (
            {
                "id": oid,
                "tipo": "pc_assistant",
                "modelo": mod,
                "acao": "escrever_clipboard",
                "mensagem": m_clip_w.group(1).strip(),
            },
            "Copiar texto para a área de transferência do Windows.",
        )

    if re.search(
        r"\b(aument\w*\s+(?:o\s+)?volume|baix\w*\s+(?:o\s+)?volume|abaix\w*\s+(?:o\s+)?volume|"
        r"subir\s+(?:o\s+)?volume|mut\w*\s*(?:o\s+som|volume|[áa]udio)?|silenci\w*|desmut\w*|"
        r"paus\w*\s+(?:a\s+)?(?:m[úu]sica|v[íi]deo|m[íi]dia)|pr[óo]xima\s+(?:m[úu]sica|faixa)|m[úu]sica\s+anterior)\b",
        baixo,
    ):
        cmd_m = "play_pause"
        passos = 1
        if "aument" in baixo or "subir" in baixo:
            cmd_m, passos = "volume_up", 4
        elif "baix" in baixo or "abaix" in baixo:
            cmd_m, passos = "volume_down", 4
        elif "mut" in baixo or "silenc" in baixo:
            cmd_m = "mute"
        elif "próxim" in baixo or "proxim" in baixo:
            cmd_m = "next"
        elif "anterior" in baixo:
            cmd_m = "prev"
        return (
            {
                "id": oid,
                "tipo": "pc_assistant",
                "modelo": mod,
                "acao": "controlar_midia",
                "parametros": {"comando_midia": cmd_m, "passos": passos},
            },
            f"Controlar mídia/áudio do Windows ({cmd_m}).",
        )

    if re.search(r"\b(encaix\w*|divid\w*|maximiz\w*|minimiz\w*)\s+(?:a\s+)?janela\b", baixo):
        op_w = "maximize"
        if "esquerd" in baixo:
            op_w = "snap_left"
        elif "direit" in baixo:
            op_w = "snap_right"
        elif "minimiz" in baixo:
            op_w = "minimize"
        elif "divid" in baixo:
            op_w = "tile_pair"
        return (
            {
                "id": oid,
                "tipo": "pc_assistant",
                "modelo": mod,
                "acao": "controlar_janela",
                "parametros": {"operacao": op_w},
            },
            f"Ajustar janela no Windows ({op_w}).",
        )

    if re.search(r"\b(modo\s+(?:escuro|claro)|tema\s+(?:escuro|claro)|dark\s+mode|light\s+mode)\b", baixo):
        modo_t = "dark" if ("escuro" in baixo or "dark" in baixo) else ("light" if ("claro" in baixo or "light" in baixo) else "toggle")
        return (
            {
                "id": oid,
                "tipo": "pc_assistant",
                "modelo": mod,
                "acao": "alternar_tema",
                "parametros": {"modo": modo_t},
            },
            f"Alternar tema do Windows para {modo_t}.",
        )

    if re.search(r"\b(organiz\w*|arrum\w*)\s+(?:a\s+pasta\s+|os\s+arquivos\s+(?:de|da|do|em)\s+)?(?:downloads?|desktop|[áa]rea\s+de\s+trabalho|documentos?|imagens?)\b", baixo):
        pasta_org = _extrair_pasta_comum(baixo, msg)
        simular = bool(re.search(r"\b(simul\w*|dry[- ]?run|sem\s+mover|pr[ée]via)\b", baixo))
        return (
            {
                "id": oid,
                "tipo": "pc_assistant",
                "modelo": mod,
                "acao": "organizar_pasta",
                "caminho": pasta_org,
                "dry_run": simular,
            },
            f"Organizar arquivos por categoria na pasta {pasta_org}.",
        )

    if re.search(r"\b(duplicad[oa]s?|arquivos?\s+repetidos?)\b", baixo):
        pasta_dup = _extrair_pasta_comum(baixo, msg)
        return (
            {
                "id": oid,
                "tipo": "pc_assistant",
                "modelo": mod,
                "acao": "encontrar_duplicados",
                "caminho": pasta_dup,
            },
            f"Procurar arquivos duplicados em {pasta_dup}.",
        )

    if re.search(r"\b(limp\w*|verificar)\s+(?:os\s+)?(?:arquivos\s+)?tempor[áa]rios?\b", baixo):
        exec_real = bool(re.search(r"\b(apag\w*|exclu\w*|execut\w*)\b", baixo)) and "simular" not in baixo
        return (
            {
                "id": oid,
                "tipo": "pc_assistant",
                "modelo": mod,
                "acao": "limpar_temporarios",
                "parametros": {"executar": exec_real, "dias": 3},
            },
            "Auditar/limpar arquivos temporários do usuário.",
        )

    m_ocr = re.search(
        r"\b(?:ocr|extrair\s+texto|ler\s+texto)\s+(?:d[ao]\s+)?(?:imagem|print|arquivo)\s+[\"']?([^\s\"']+)[\"']?",
        msg,
        re.IGNORECASE,
    )
    if m_ocr:
        return (
            {
                "id": oid,
                "tipo": "pc_assistant",
                "modelo": mod,
                "acao": "ocr_arquivo",
                "caminho": m_ocr.group(1).strip(),
            },
            f"Executar OCR offline em {m_ocr.group(1).strip()}.",
        )

    m_doc = re.search(
        r"\b(?:ler|extrair)\s+(?:o\s+)?(?:arquivo|documento|pdf|docx|xlsx|csv|txt)\s+[\"']?([^\s\"']+)[\"']?",
        msg,
        re.IGNORECASE,
    )
    if m_doc:
        return (
            {
                "id": oid,
                "tipo": "pc_assistant",
                "modelo": mod,
                "acao": "ler_documento",
                "caminho": m_doc.group(1).strip(),
            },
            f"Extrair texto/conteúdo de {m_doc.group(1).strip()}.",
        )

    if re.search(r"\b(busc\w*|procur\w*|encontr\w*)\s+(?:todos?\s+os\s+)?arquivos?\b", baixo):
        pasta_b = _extrair_pasta_comum(baixo, msg)
        m_ext = re.search(r"\.([a-z0-9]{2,5})\b", baixo)
        ext = f".{m_ext.group(1)}" if m_ext else ""
        return (
            {
                "id": oid,
                "tipo": "pc_assistant",
                "modelo": mod,
                "acao": "buscar_arquivos",
                "caminho": pasta_b,
                "parametros": {"extensao": ext},
            },
            f"Buscar arquivos em {pasta_b}" + (f" ({ext})" if ext else "") + ".",
        )

    # 5) URL / Browser
    if _RE_URL.search(msg) or re.search(
        r"\b(site|navegador|chrome|browser|pesquis\w*\s+no\s+google|youtube|gmail|github\.com)\b",
        baixo,
    ):
        return (
            {
                "id": oid,
                "tipo": "browser",
                "modelo": mod,
                "instrucao": msg,
            },
            "Executar navegação autônoma no Chrome (Browser v2).",
        )

    # 6) Código / Desenvolvimento
    if re.search(
        r"\b(crie\s+(?:um\s+)?(?:projeto|app|site|script|api)|program\w*|c[óo]digo|"
        r"refator\w*|corrij\w*\s+(?:o\s+)?(?:bug|c[óo]digo)|rodar\s+testes|pytest|git\s+push)\b",
        baixo,
    ):
        pub_git = bool(re.search(r"\b(publicar|git\s+push|github|abrir\s+pr)\b", baixo))
        return (
            {
                "id": oid,
                "tipo": "codigo",
                "modelo": mod,
                "instrucao": msg,
                "publicar_git": pub_git,
            },
            "Acionar Coding Engine no workspace local.",
        )

    # 7) System Guardian
    if re.search(r"\b(processos|apps\s+abertos|defender|antiv[íi]rus|conex[õo]es\s+de\s+rede|desinstal\w*)\b", baixo):
        if "processo" in baixo:
            acao_g = "processos"
        elif "defender" in baixo or "antiv" in baixo:
            acao_g = "status_defender"
        elif "conex" in baixo:
            acao_g = "conexoes"
        else:
            acao_g = "listar_apps"
        return (
            {
                "id": oid,
                "tipo": "system_guardian",
                "modelo": mod,
                "acao": acao_g,
            },
            f"Consultar diagnóstico via System Guardian ({acao_g}).",
        )

    # 8) WhatsApp direto
    m_wpp = re.search(
        r"whatsapp\s+(?:para\s+)?([A-Za-z0-9À-ÿ _+-]{2,40})\s*[:,-]\s*(.+)$",
        msg,
        re.IGNORECASE,
    )
    if m_wpp:
        return (
            {
                "id": oid,
                "tipo": "whatsapp_direto",
                "modelo": mod,
                "destinatario": m_wpp.group(1).strip(),
                "mensagem": m_wpp.group(2).strip(),
            },
            f"Enviar WhatsApp para {m_wpp.group(1).strip()}.",
        )

    # 9) Padrão: Desktop Jarvis (controle nativo + Screen Shield + apps)
    payload: dict[str, Any] = {
        "id": oid,
        "tipo": "desktop_jarvis",
        "modelo": mod,
        "instrucao": msg,
    }
    if re.search(r"\b(bloque\w*|screen\s*shield|tranc\w*)\b", baixo):
        payload["modo_bloqueio"] = "logico"
    return payload, "Executar instrução no Desktop Jarvis."


# --------------------------------------------------------------------------- #
# Núcleo de Serviço do Control Plane
# --------------------------------------------------------------------------- #

class ControlPlaneService:
    """Orquestra estado, fila, EventBus, conversas, mídia e segurança."""

    def __init__(
        self,
        config: Config,
        *,
        event_bus: EventBus | None = None,
        llm_client: LLMClient | None = None,
        executor: Any | None = None,
        streamer: ScreenStreamer | None = None,
        voice: VoiceService | None = None,
        auto_dispatch: bool = True,
    ) -> None:
        self.config = config
        self.config.ensure_dirs()
        self.bus = event_bus or get_event_bus()
        self.llm = llm_client or LLMClient(config)
        self.fast_router = FastIntentRouter()
        self.job_pool = BackgroundJobPool(
            config.state_dir / "background_jobs.json",
            max_workers=max(1, int(getattr(config, "max_parallel", 3) or 3)),
            event_bus=self.bus,
        )
        self.queue_processor = QueueProcessor(config, executor=executor)
        self.reporter = self.queue_processor.reporter
        self.streamer = streamer or ScreenStreamer(config)
        self.voice = voice or VoiceService(config)
        self.auth_service = AuthService(config.state_dir)
        self.repo_linker = RepoLinkerService(config.state_dir, self.auth_service)
        self.rate_limiter = AuthRateLimiter()
        self.auto_dispatch = auto_dispatch

        self._conv_path = config.state_dir / "conversations.json"
        self._conv_tabs_path = config.state_dir / "conversation_tabs.json"
        self._conv_lock = threading.Lock()
        self._dispatch_queue: queue_lib.Queue[Path | None] = queue_lib.Queue()
        self._stop_event = threading.Event()
        self._worker_thread: threading.Thread | None = None
        self._scheduler_thread: threading.Thread | None = None
        self.scheduler = SchedulerService(
            config,
            enqueue_callback=lambda payload, src: self.enqueue_order_dict(payload, source=src),
        )
        self.tunnel = TunnelManager(config.data_dir, port=int(config.inbox_port or 8787))
        self.bus.subscribe(self._on_bus_event_for_stream)

    def _on_bus_event_for_stream(self, ev: dict[str, Any]) -> None:
        ev_type = str(ev.get("type") or "")
        data = ev.get("data") or {}
        if ev_type == "task.started":
            self.streamer.update_telemetry(
                active_task_id=str(data.get("id") or ""),
                active_step="0",
                active_action=str(data.get("engine") or data.get("tipo") or "Iniciando"),
            )
        elif ev_type == "task.step":
            self.streamer.update_telemetry(
                active_task_id=str(data.get("id") or ""),
                active_step=f"{data.get('step', '?')}/{data.get('total_steps', '?')}",
                active_action=f"{data.get('acao', '')} {data.get('alvo', '')}".strip()[:80],
            )
        elif ev_type in {"task.completed", "task.failed"}:
            self.streamer.update_telemetry(
                active_task_id="",
                active_step="",
                active_action="",
                som_boxes=[],
            )

    def start_prewarm(self) -> None:
        """Aquece índice de apps e probe Ollama em background sem bloquear startup."""
        def _warm() -> None:
            try:
                from autoagent.app_launcher import get_app_launcher

                get_app_launcher().build_index()
            except Exception:  # noqa: BLE001
                pass
            try:
                if hasattr(self.llm, "prewarm_async"):
                    self.llm.prewarm_async()
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=_warm, daemon=True, name="climo-prewarm").start()

    def start_worker(self) -> None:
        if self._worker_thread is not None and self._worker_thread.is_alive():
            return
        self._stop_event.clear()
        self.start_prewarm()

        def _loop() -> None:
            while not self._stop_event.is_set():
                try:
                    item = self._dispatch_queue.get(timeout=0.5)
                except queue_lib.Empty:
                    continue
                if item is None:
                    break
                try:
                    lock_key = "general"
                    titulo = item.stem
                    try:
                        raw_ord = json.loads(item.read_text(encoding="utf-8"))
                        if isinstance(raw_ord, dict):
                            lock_key = resource_lock_for_order(raw_ord)
                            titulo = str(raw_ord.get("instrucao") or raw_ord.get("tipo") or item.stem)[:80]
                    except (OSError, json.JSONDecodeError):
                        pass

                    def _exec_order(ctx: JobContext, target: Path = item) -> None:
                        ctx.check_state()
                        self.queue_processor.processar_arquivo(target)

                    self.job_pool.submit(
                        titulo,
                        _exec_order,
                        task_id=item.stem,
                        category="queue",
                        resource_lock=lock_key,
                    )
                except Exception:  # noqa: BLE001
                    log.exception("ControlPlane worker falhou ao despachar %s", item)
                finally:
                    self._dispatch_queue.task_done()

        def _scheduler_loop() -> None:
            while not self._stop_event.wait(2.0):
                try:
                    self.scheduler.due_tick()
                except Exception:  # noqa: BLE001
                    log.exception("Scheduler tick falhou")

        self._worker_thread = threading.Thread(
            target=_loop,
            name="climo-control-worker",
            daemon=True,
        )
        self._worker_thread.start()
        self._scheduler_thread = threading.Thread(
            target=_scheduler_loop,
            name="climo-scheduler",
            daemon=True,
        )
        self._scheduler_thread.start()

    def stop_worker(self) -> None:
        self._stop_event.set()
        self._dispatch_queue.put(None)
        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=3)
        if self._scheduler_thread is not None and self._scheduler_thread.is_alive():
            self._scheduler_thread.join(timeout=2)
        self.job_pool.shutdown(wait=False)
        self.bus.unsubscribe(self._on_bus_event_for_stream)
        self.tunnel.stop()
        self.streamer.close()

    # -- Autenticação (sessão de conta + INBOX_TOKEN legado) ---------------

    def extract_token(self, authorization: str = "", query_token: str = "") -> str:
        auth = (authorization or "").strip()
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        return (query_token or "").strip()

    def _origin_matches_csrf(
        self,
        *,
        origin: str = "",
        host: str = "",
        x_forwarded_host: str = "",
        x_requested_with: str = "",
    ) -> bool:
        if (x_requested_with or "").strip().lower() == "climo":
            return True
        if not origin:
            return False
        parsed = urllib.parse.urlsplit(origin.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return False
        origin_host = parsed.netloc.lower()
        allowed_hosts: set[str] = set()
        if host:
            allowed_hosts.add(host.strip().lower())
        if x_forwarded_host:
            allowed_hosts.add(x_forwarded_host.split(",")[0].strip().lower())
        for env_key in ("APP_URL", "CLIMO_OAUTH_REDIRECT_BASE"):
            val = (os.getenv(env_key) or "").strip()
            if val:
                ep = urllib.parse.urlsplit(val)
                if ep.netloc:
                    allowed_hosts.add(ep.netloc.lower())
        if origin_host in allowed_hosts:
            return True
        if (parsed.hostname or "").lower() in {"127.0.0.1", "localhost", "::1"}:
            return True
        return False

    def resolve_auth_context(
        self,
        *,
        authorization: str = "",
        query_token: str = "",
        body_token: str = "",
        cookie_header: str = "",
        client_ip: str = "local",
        method: str = "GET",
        origin: str = "",
        host: str = "",
        x_forwarded_host: str = "",
        x_requested_with: str = "",
    ) -> tuple[bool, int, str, dict[str, Any] | None]:
        if self.rate_limiter.is_blocked(client_ip):
            return False, 429, "Muitas tentativas de autenticação. Aguarde alguns segundos.", None

        explicit = (body_token or "").strip() or self.extract_token(authorization, query_token)
        cookies = _parse_cookies(cookie_header)
        cookie_tok = urllib.parse.unquote(cookies.get(SESSION_COOKIE_NAME, "")).strip()

        # 1) Token de sessão explícito (clm_sess_...)
        if explicit and explicit.startswith(SESSION_TOKEN_PREFIX):
            validated = self.auth_service.validate_session_token(explicit)
            if validated is not None:
                user, sess = validated
                self.rate_limiter.clear(client_ip)
                return True, 200, "", {
                    "auth_method": sess.get("auth_method") or "session",
                    "token": explicit,
                    "via_cookie": False,
                    "user": user,
                    "session": sess,
                }
            self.rate_limiter.record_failure(client_ip)
            return False, 401, "Sessão expirada ou revogada. Faça login novamente.", None

        # 2) Token legado INBOX_TOKEN (100% compatível com desktop/celular/CLI)
        esperado = (self.config.inbox_token or "").strip()
        if explicit:
            if esperado and hmac.compare_digest(explicit, esperado):
                self.rate_limiter.clear(client_ip)
                return True, 200, "", {
                    "auth_method": "legacy_token",
                    "token": explicit,
                    "via_cookie": False,
                    "user": None,
                    "session": None,
                }
            self.rate_limiter.record_failure(client_ip)
            return False, 401, "Token ausente ou inválido.", None

        # 3) Cookie HttpOnly climo_session (com checagem anti-CSRF em mutações)
        if cookie_tok and cookie_tok.startswith(SESSION_TOKEN_PREFIX):
            validated = self.auth_service.validate_session_token(cookie_tok)
            if validated is not None:
                if method.upper() in {"POST", "PATCH", "DELETE", "PUT"}:
                    if not self._origin_matches_csrf(
                        origin=origin,
                        host=host,
                        x_forwarded_host=x_forwarded_host,
                        x_requested_with=x_requested_with,
                    ):
                        return False, 403, "Origem não autorizada para esta ação.", None
                user, sess = validated
                self.rate_limiter.clear(client_ip)
                return True, 200, "", {
                    "auth_method": sess.get("auth_method") or "session",
                    "token": cookie_tok,
                    "via_cookie": True,
                    "user": user,
                    "session": sess,
                }
            return False, 401, "Sessão expirada ou revogada. Faça login novamente.", None

        if not esperado:
            return False, 401, "Faça login com sua conta ou configure INBOX_TOKEN no servidor.", None
        self.rate_limiter.record_failure(client_ip)
        return False, 401, "Autenticação necessária. Entre com sua conta ou token do PC.", None

    def verify_auth(
        self,
        *,
        authorization: str = "",
        query_token: str = "",
        body_token: str = "",
        cookie_header: str = "",
        client_ip: str = "local",
    ) -> tuple[bool, int, str]:
        ok, code, err, _ctx = self.resolve_auth_context(
            authorization=authorization,
            query_token=query_token,
            body_token=body_token,
            cookie_header=cookie_header,
            client_ip=client_ip,
        )
        return ok, code, err

    def try_resolve_user_id_soft(
        self,
        *,
        authorization: str = "",
        query_token: str = "",
        cookie_header: str = "",
    ) -> str:
        ok, _c, _e, ctx = self.resolve_auth_context(
            authorization=authorization,
            query_token=query_token,
            cookie_header=cookie_header,
            client_ip="soft",
            method="GET",
        )
        if ok and ctx and isinstance(ctx.get("user"), dict):
            return str(ctx["user"].get("id") or "")
        return ""

    def auth_me_payload(self, auth_ctx: dict[str, Any] | None) -> dict[str, Any]:
        if not auth_ctx:
            return {"authenticated": False, "auth_method": "", "user": None, "session": None}
        return {
            "authenticated": True,
            "auth_method": str(auth_ctx.get("auth_method") or "session"),
            "user": auth_ctx.get("user"),
            "session": auth_ctx.get("session"),
        }

    # -- Saúde & Diagnóstico ------------------------------------------------

    def health_payload(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "servico": "climo-control",
            "versao": __version__,
            "modo_seguranca": self.config.modo_seguranca,
            "seguranca_restrita": bool(self.config.seguranca_restrita),
            "default_model": self.config.default_model,
            "auth_required": True,
            "legacy_token_configured": bool(self.config.inbox_token),
            "auth_service": True,
        }

    # -- Conversas e Abas persistidas ---------------------------------------

    def _ler_conversas(self) -> list[dict[str, Any]]:
        if not self._conv_path.exists():
            return []
        try:
            dados = json.loads(self._conv_path.read_text(encoding="utf-8"))
            if isinstance(dados, list):
                return [d for d in dados if isinstance(d, dict)]
        except (json.JSONDecodeError, OSError):
            pass
        return []

    def _gravar_conversas(self, msgs: list[dict[str, Any]]) -> None:
        self._conv_path.parent.mkdir(parents=True, exist_ok=True)
        # Mantém até 120 mensagens por aba e teto global de 600
        por_aba: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for m in msgs:
            cid = str(m.get("conversation_id") or "default")
            por_aba[cid].append(m)
        ids_permitidos: set[int] = set()
        for itens_aba in por_aba.values():
            for item in itens_aba[-120:]:
                ids_permitidos.add(id(item))
        recortado = [m for m in msgs if id(m) in ids_permitidos][-600:]
        tmp = self._conv_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(recortado, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self._conv_path)

    def _ler_tabs(self) -> list[dict[str, Any]]:
        if not self._conv_tabs_path.exists():
            return []
        try:
            dados = json.loads(self._conv_tabs_path.read_text(encoding="utf-8"))
            if isinstance(dados, list):
                return [d for d in dados if isinstance(d, dict) and d.get("id")]
        except (json.JSONDecodeError, OSError):
            pass
        return []

    def _gravar_tabs(self, tabs: list[dict[str, Any]]) -> None:
        self._conv_tabs_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._conv_tabs_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(tabs[-60:], ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self._conv_tabs_path)

    def _touch_tab_locked(
        self,
        conversation_id: str,
        *,
        timestamp: str,
        candidate_title: str = "",
    ) -> dict[str, Any]:
        tabs = self._ler_tabs()
        for tab in tabs:
            if tab.get("id") == conversation_id:
                tab["updated_at"] = timestamp
                if (
                    candidate_title
                    and str(tab.get("title") or "").strip() in {"", _DEFAULT_TAB_TITLE}
                ):
                    tab["title"] = _resumir_titulo_conversa(candidate_title)
                self._gravar_tabs(tabs)
                return tab

        titulo_inicial = (
            _resumir_titulo_conversa(candidate_title)
            if candidate_title
            else ("Conversa principal" if conversation_id == "default" else _DEFAULT_TAB_TITLE)
        )
        nova = {
            "id": conversation_id,
            "title": titulo_inicial,
            "created_at": timestamp,
            "updated_at": timestamp,
        }
        tabs.append(nova)
        self._gravar_tabs(tabs)
        return nova

    def list_conversations(self) -> list[dict[str, Any]]:
        with self._conv_lock:
            tabs = self._ler_tabs()
            msgs = self._ler_conversas()

        por_aba: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for m in msgs:
            cid = str(m.get("conversation_id") or "default").strip() or "default"
            por_aba[cid].append(m)

        mapa: dict[str, dict[str, Any]] = {}
        for tab in tabs:
            cid = str(tab.get("id") or "").strip()
            if not cid:
                continue
            mapa[cid] = {
                "id": cid,
                "title": str(tab.get("title") or _DEFAULT_TAB_TITLE),
                "created_at": str(tab.get("created_at") or ""),
                "updated_at": str(tab.get("updated_at") or ""),
            }

        # Compatibilidade retroativa: expõe abas órfãs presentes só em conversations.json
        for cid, lista_m in por_aba.items():
            if cid not in mapa:
                primeira_ts = str(lista_m[0].get("timestamp") or "") if lista_m else ""
                ultima_ts = str(lista_m[-1].get("timestamp") or "") if lista_m else ""
                primeiro_user = next(
                    (str(m.get("text") or "") for m in lista_m if m.get("role") == "user"),
                    "",
                )
                mapa[cid] = {
                    "id": cid,
                    "title": (
                        "Conversa principal"
                        if cid == "default" and not primeiro_user
                        else _resumir_titulo_conversa(primeiro_user or "Conversa principal")
                    ),
                    "created_at": primeira_ts,
                    "updated_at": ultima_ts,
                }

        resultado: list[dict[str, Any]] = []
        for cid, info in mapa.items():
            lista_m = por_aba.get(cid, [])
            ultima = lista_m[-1] if lista_m else None
            preview = ""
            if ultima:
                preview = re.sub(r"\s+", " ", str(ultima.get("text") or "").strip())[:90]
                if not info["updated_at"]:
                    info["updated_at"] = str(ultima.get("timestamp") or "")
            resultado.append(
                {
                    **info,
                    "message_count": len(lista_m),
                    "preview": preview,
                }
            )

        resultado.sort(key=lambda t: str(t.get("updated_at") or t.get("created_at") or ""), reverse=True)
        return resultado

    def create_conversation(self, title: str = "") -> tuple[int, dict[str, Any]]:
        now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
        cid = _novo_id("conv")
        titulo = re.sub(r"\s+", " ", str(title or "").strip())[:60] or _DEFAULT_TAB_TITLE
        nova = {
            "id": cid,
            "title": titulo,
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        with self._conv_lock:
            tabs = self._ler_tabs()
            tabs.append(nova)
            self._gravar_tabs(tabs)
        return 201, {"ok": True, "conversation": {**nova, "message_count": 0, "preview": ""}}

    def rename_conversation(self, conversation_id: str, title: str) -> tuple[int, dict[str, Any]]:
        try:
            cid = validar_conversation_id(conversation_id)
        except ValueError as exc:
            return 400, {"erro": str(exc)}
        novo_titulo = re.sub(r"\s+", " ", str(title or "").strip())[:60]
        if not novo_titulo:
            return 400, {"erro": "Informe um título válido para a conversa."}
        now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
        with self._conv_lock:
            tabs = self._ler_tabs()
            alvo = next((t for t in tabs if t.get("id") == cid), None)
            if alvo is None:
                # Permite renomear aba legada existente apenas em conversations.json
                msgs = self._ler_conversas()
                existe_msg = any((m.get("conversation_id") or "default") == cid for m in msgs)
                if not existe_msg and cid != "default":
                    return 404, {"erro": "Conversa não encontrada."}
                alvo = {"id": cid, "title": novo_titulo, "created_at": now_iso, "updated_at": now_iso}
                tabs.append(alvo)
            else:
                alvo["title"] = novo_titulo
                alvo["updated_at"] = now_iso
            self._gravar_tabs(tabs)
            msgs = self._ler_conversas()
            count = sum(1 for m in msgs if (m.get("conversation_id") or "default") == cid)
        return 200, {"ok": True, "conversation": {**alvo, "message_count": count, "preview": ""}}

    def clear_conversation(self, conversation_id: str) -> tuple[int, dict[str, Any]]:
        try:
            cid = validar_conversation_id(conversation_id)
        except ValueError as exc:
            return 400, {"erro": str(exc)}
        now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
        with self._conv_lock:
            msgs = self._ler_conversas()
            restantes = [m for m in msgs if (m.get("conversation_id") or "default") != cid]
            removidas = len(msgs) - len(restantes)
            self._gravar_conversas(restantes)
            tabs = self._ler_tabs()
            for tab in tabs:
                if tab.get("id") == cid:
                    tab["updated_at"] = now_iso
                    self._gravar_tabs(tabs)
                    break
        return 200, {"ok": True, "id": cid, "removed_messages": removidas}

    def delete_conversation(self, conversation_id: str) -> tuple[int, dict[str, Any]]:
        try:
            cid = validar_conversation_id(conversation_id)
        except ValueError as exc:
            return 400, {"erro": str(exc)}
        with self._conv_lock:
            msgs = self._ler_conversas()
            restantes_msgs = [m for m in msgs if (m.get("conversation_id") or "default") != cid]
            removidas = len(msgs) - len(restantes_msgs)
            self._gravar_conversas(restantes_msgs)

            tabs = self._ler_tabs()
            restantes_tabs = [t for t in tabs if t.get("id") != cid]
            self._gravar_tabs(restantes_tabs)
            existed = removidas > 0 or len(restantes_tabs) != len(tabs)
        if not existed:
            return 404, {"erro": "Conversa não encontrada."}
        return 200, {"ok": True, "id": cid, "removed_messages": removidas}

    def delete_all_conversations(self) -> dict[str, Any]:
        with self._conv_lock:
            msgs = self._ler_conversas()
            tabs = self._ler_tabs()
            self._gravar_conversas([])
            self._gravar_tabs([])
        return {
            "ok": True,
            "removed_messages": len(msgs),
            "removed_conversations": len(tabs),
        }

    def get_conversations(self, conversation_id: str = "") -> list[dict[str, Any]]:
        with self._conv_lock:
            itens = self._ler_conversas()
        if conversation_id:
            itens = [m for m in itens if (m.get("conversation_id") or "default") == conversation_id]
        return itens

    def _append_message(self, entry: dict[str, Any]) -> dict[str, Any]:
        cid = str(entry.get("conversation_id") or "default").strip() or "default"
        ts = str(entry.get("timestamp") or datetime.now().astimezone().isoformat(timespec="seconds"))
        candidate_title = str(entry.get("text") or "") if entry.get("role") == "user" else ""
        with self._conv_lock:
            itens = self._ler_conversas()
            itens.append(entry)
            self._gravar_conversas(itens)
            self._touch_tab_locked(cid, timestamp=ts, candidate_title=candidate_title)
        return entry

    # -- Fila / Despacho ----------------------------------------------------

    def enqueue_order_dict(
        self,
        payload: dict[str, Any],
        *,
        dispatch: bool | None = None,
        source: str = "control_plane",
    ) -> tuple[Order, Path]:
        ordem = Order.parse(payload)
        self.config.ensure_dirs()
        destino = self.config.queue_dir / f"{safe_filename(ordem.id)}.json"
        conteudo = json.dumps(payload, ensure_ascii=False, indent=2)
        fd = os.open(destino, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(conteudo)
        except Exception:
            destino.unlink(missing_ok=True)
            raise

        self.bus.emit_queued(
            ordem.id,
            tipo=ordem.tipo,
            modelo=ordem.modelo,
            resumo=ordem.resumo,
            source=source,
        )
        should_dispatch = self.auto_dispatch if dispatch is None else dispatch
        if should_dispatch:
            self.start_worker()
            self._dispatch_queue.put(destino)
        return ordem, destino

    # -- Chat Natural -------------------------------------------------------

    def _interpretar_mensagem_chat(
        self,
        mensagem: str,
        *,
        modelo: str = "",
        history: list[dict[str, Any]] | None = None,
    ) -> tuple[str | None, dict[str, Any] | None, str]:
        """Decide se a mensagem é conversa direta ou ordem executável.

        Retorna ``(resposta_conversa, ordem_dict, explicacao)``.
        Quando ``resposta_conversa`` não é ``None``, nenhuma tarefa deve ser enfileirada.
        """
        resposta_rapida = _classificar_conversa_deterministica(mensagem)
        if resposta_rapida is not None:
            return resposta_rapida, None, ""

        mod = (modelo or self.config.default_model or "auto").strip().lower()
        if mod not in MODELOS:
            mod = self.config.default_model if self.config.default_model in MODELOS else "auto"

        # DIA 4: Fast-path ampliado + cache LRU+TTL em memória (< 10 ms / < 5 ms)
        fast_hit = self.fast_router.resolve(mensagem, modelo=mod)
        if fast_hit is not None:
            if fast_hit.kind == "conversation":
                return fast_hit.response_text, None, fast_hit.explanation
            if fast_hit.kind == "order" and isinstance(fast_hit.order_dict, dict):
                ordem_fast = dict(fast_hit.order_dict)
                ordem_fast["id"] = _novo_id("chat")
                if not ordem_fast.get("modelo") or ordem_fast.get("modelo") not in MODELOS:
                    ordem_fast["modelo"] = mod
                return None, ordem_fast, fast_hit.explanation

        # DIA 5: Detecta perguntas de opinião / pensamento livre para não enfileirar tarefas
        quer_opiniao = is_opinion_question(mensagem)

        tem_llm = False
        try:
            tem_llm = bool(self.llm.cloud_configured() or self.llm.ollama_available())
        except Exception:  # noqa: BLE001
            tem_llm = False

        if tem_llm:
            try:
                contexto = "\n".join(
                    f"{m.get('role')}: {str(m.get('text') or '')[:220]}"
                    for m in (history or [])[-4:]
                )
                prompt = (
                    (f"Histórico recente:\n{contexto}\n\n" if contexto else "")
                    + f"Mensagem atual do usuário:\n{mensagem}"
                )
                sistema_prompt = OPINION_SYSTEM_PROMPT if quer_opiniao else _PROMPT_NL_TO_ORDER
                bruto = self.llm.complete_json(
                    prompt,
                    sistema=sistema_prompt,
                    chave=mod,
                    max_tokens=900 if quer_opiniao else 700,
                )
                if isinstance(bruto, dict):
                    modo = str(bruto.get("modo") or "").strip().lower()
                    resposta_txt = str(bruto.get("resposta") or "").strip()
                    ordem_raw = bruto.get("ordem") if isinstance(bruto.get("ordem"), dict) else None

                    # Modo conversa / opinião explícito ou resposta textual sem ordem
                    if modo in {"conversa", "opiniao", "chat_opinion"} or (
                        resposta_txt and ordem_raw is None and not bruto.get("tipo")
                    ):
                        if resposta_txt:
                            return resposta_txt, None, "chat_opinion" if quer_opiniao else ""
                        explic = str(bruto.get("explicacao") or "").strip()
                        if explic:
                            return explic, None, "chat_opinion" if quer_opiniao else ""

                    ordem_cand = ordem_raw if ordem_raw is not None else bruto
                    ordem_cand = dict(ordem_cand)
                    # Sempre gera ID único no servidor para evitar colisões/datas fictícias da LLM
                    ordem_cand["id"] = _novo_id("chat")
                    if not ordem_cand.get("modelo") or ordem_cand.get("modelo") not in MODELOS:
                        ordem_cand["modelo"] = mod
                    # Garante validade pelo schema oficial
                    Order.parse(ordem_cand)
                    explicacao = str(bruto.get("explicacao") or f"Ordem '{ordem_cand['tipo']}' planejada via IA.")
                    return None, ordem_cand, explicacao
            except (LLMError, OrderValidationError, Exception) as exc:  # noqa: BLE001
                log.debug("Fallback determinístico no parser NL (%s)", exc)

        if quer_opiniao:
            return compose_opinion_fallback(mensagem), None, "chat_opinion"

        ordem_det, explicacao_det = _nlp_para_ordem_deterministica(mensagem, modelo=mod)
        return None, ordem_det, explicacao_det

    def _construir_ordem_nl(
        self,
        mensagem: str,
        *,
        modelo: str = "",
        history: list[dict[str, Any]] | None = None,
    ) -> tuple[dict[str, Any], str]:
        resposta, ordem_cand, explicacao = self._interpretar_mensagem_chat(
            mensagem,
            modelo=modelo,
            history=history,
        )
        if ordem_cand is not None:
            return ordem_cand, explicacao
        mod = (modelo or self.config.default_model or "auto").strip().lower()
        if mod not in MODELOS:
            mod = self.config.default_model if self.config.default_model in MODELOS else "auto"
        return _nlp_para_ordem_deterministica(mensagem, modelo=mod)[0], (resposta or "Conversa detectada.")

    def _finalize_chat_response(
        self,
        *,
        mensagem: str,
        conversation_id: str,
        modelo: str,
        confirmar: bool,
        pending_order: Any,
        dispatch_override: Any,
        history: list[dict[str, Any]],
        assistant_id: str | None = None,
        emit_stream: bool = False,
        ack_ms: float | None = None,
        t0: float | None = None,
    ) -> tuple[int, dict[str, Any]]:
        started_t = t0 if t0 is not None else time.perf_counter()
        first_token_ms: float | None = None
        msg_id = assistant_id or _novo_id("msg")

        def _emit_chunks(texto_completo: str) -> None:
            nonlocal first_token_ms
            if not emit_stream or not texto_completo:
                return
            step = 28
            for idx, pos in enumerate(range(0, len(texto_completo), step)):
                chunk = texto_completo[pos : pos + step]
                if first_token_ms is None:
                    first_token_ms = (time.perf_counter() - started_t) * 1000.0
                self.bus.emit_chat_delta(
                    conversation_id=conversation_id,
                    message_id=msg_id,
                    delta=chunk,
                    index=idx,
                    first_token_ms=first_token_ms,
                )

        if isinstance(pending_order, Mapping):
            ordem_dict = dict(pending_order)
            if not ordem_dict.get("id"):
                ordem_dict["id"] = _novo_id("chat")
            explicacao = f"Execução confirmada para ordem '{ordem_dict.get('tipo', '?')}'."
        else:
            resposta_conversa, ordem_cand, explicacao = self._interpretar_mensagem_chat(
                mensagem,
                modelo=modelo,
                history=history,
            )
            if resposta_conversa is not None or ordem_cand is None:
                texto_resp = resposta_conversa or "Como posso ajudar você hoje?"
                # Cacheia respostas rápidas de conversa que vieram do LLM para acelerar repetições
                if len(mensagem) <= 180 and _classificar_conversa_deterministica(mensagem) is None:
                    self.fast_router.remember(
                        mensagem,
                        modelo,
                        FastRouteMatch(
                            kind="conversation",
                            response_text=texto_resp,
                            explanation="Resposta reutilizada do cache em memória.",
                        ),
                    )
                _emit_chunks(texto_resp)
                intent_mode = (
                    "chat_opinion"
                    if explicacao == "chat_opinion" or is_opinion_question(mensagem)
                    else "chat_opinion"
                    if _classificar_conversa_deterministica(mensagem) is None
                    else "conversation"
                )
                assist_msg = {
                    "id": msg_id,
                    "conversation_id": conversation_id,
                    "role": "assistant",
                    "text": texto_resp,
                    "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "conversational": True,
                    "intent_mode": intent_mode,
                    "engine": "Opinião" if intent_mode == "chat_opinion" else "Conversa",
                    "modelo": modelo if modelo in MODELOS else self.config.default_model,
                }
                self._append_message(assist_msg)
                total_ms = (time.perf_counter() - started_t) * 1000.0
                if emit_stream:
                    self.bus.emit_chat_completed(
                        conversation_id=conversation_id,
                        message=assist_msg,
                        ack_ms=ack_ms,
                        first_token_ms=first_token_ms,
                        total_ms=total_ms,
                    )
                return 200, {
                    "ok": True,
                    "conversational": True,
                    "intent_mode": intent_mode,
                    "message": assist_msg,
                }
            ordem_dict = ordem_cand

        try:
            ordem_validada = Order.parse(ordem_dict)
        except OrderValidationError as exc:
            err_msg = {
                "id": msg_id,
                "conversation_id": conversation_id,
                "role": "assistant",
                "text": "Não consegui estruturar uma ordem válida: " + "; ".join(exc.erros),
                "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
                "error": True,
            }
            self._append_message(err_msg)
            if emit_stream:
                self.bus.emit_chat_completed(
                    conversation_id=conversation_id,
                    message=err_msg,
                    ack_ms=ack_ms,
                    total_ms=(time.perf_counter() - started_t) * 1000.0,
                )
            return 422, {"ok": False, "erro": "ordem inválida", "problemas": exc.erros, "message": err_msg}

        destrutiva, motivo_destrutivo = detectar_acao_destrutiva(ordem_dict, user_text=mensagem)
        if destrutiva and not confirmar:
            texto_conf = f"Confirmação necessária antes de executar: {motivo_destrutivo}"
            _emit_chunks(texto_conf)
            assist_msg = {
                "id": msg_id,
                "conversation_id": conversation_id,
                "role": "assistant",
                "text": texto_conf,
                "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
                "confirmation_required": True,
                "confirmation_reason": motivo_destrutivo,
                "order": ordem_dict,
                "plan": explicacao,
                "engine": engine_label_for_tipo(ordem_validada.tipo),
                "modelo": ordem_validada.modelo,
            }
            self._append_message(assist_msg)
            if emit_stream:
                self.bus.emit_chat_completed(
                    conversation_id=conversation_id,
                    message=assist_msg,
                    ack_ms=ack_ms,
                    first_token_ms=first_token_ms,
                    total_ms=(time.perf_counter() - started_t) * 1000.0,
                    requires_confirmation=True,
                )
            return 200, {
                "ok": True,
                "requires_confirmation": True,
                "confirmation_reason": motivo_destrutivo,
                "plan": explicacao,
                "order": ordem_dict,
                "message": assist_msg,
            }

        try:
            ordem, destino = self.enqueue_order_dict(
                ordem_dict,
                dispatch=bool(dispatch_override) if dispatch_override is not None else None,
                source="chat",
            )
        except FileExistsError:
            ordem_dict["id"] = _novo_id("chat")
            ordem, destino = self.enqueue_order_dict(
                ordem_dict,
                dispatch=bool(dispatch_override) if dispatch_override is not None else None,
                source="chat",
            )

        intent_dec = classify_intent(mensagem, order_dict=ordem_dict)
        _emit_chunks(explicacao)
        assist_msg = {
            "id": msg_id,
            "conversation_id": conversation_id,
            "role": "assistant",
            "text": explicacao,
            "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
            "task_id": ordem.id,
            "order": ordem_dict,
            "plan": explicacao,
            "intent_mode": intent_dec.mode,
            "resource_lock": intent_dec.resource_lock,
            "engine": engine_label_for_tipo(ordem.tipo),
            "modelo": ordem.modelo,
            "status": "NA_FILA",
        }
        self._append_message(assist_msg)
        if emit_stream:
            self.bus.emit_chat_completed(
                conversation_id=conversation_id,
                message=assist_msg,
                ack_ms=ack_ms,
                first_token_ms=first_token_ms,
                total_ms=(time.perf_counter() - started_t) * 1000.0,
                task_id=ordem.id,
            )
        return 200, {
            "ok": True,
            "requires_confirmation": False,
            "task_id": ordem.id,
            "intent_mode": intent_dec.mode,
            "resource_lock": intent_dec.resource_lock,
            "plan": explicacao,
            "engine": engine_label_for_tipo(ordem.tipo),
            "order": ordem_dict,
            "arquivo": destino.name,
            "message": assist_msg,
        }

    def handle_chat(
        self,
        payload: Mapping[str, Any],
        *,
        async_ack: bool | None = None,
    ) -> tuple[int, dict[str, Any]]:
        t0 = time.perf_counter()
        mensagem = str(
            payload.get("message")
            or payload.get("mensagem")
            or payload.get("prompt")
            or ""
        ).strip()
        raw_cid = str(payload.get("conversation_id") or "default").strip() or "default"
        try:
            conversation_id = validar_conversation_id(raw_cid)
        except ValueError as exc:
            return 400, {"erro": str(exc)}
        modelo = str(payload.get("modelo") or self.config.default_model or "auto").strip().lower()
        confirmar = bool(payload.get("confirmar", False))
        pending_order = payload.get("pending_order")
        dispatch_override = payload.get("executar_agora")
        use_async = bool(payload.get("async_ack", False)) if async_ack is None else bool(async_ack)

        if not mensagem and not isinstance(pending_order, Mapping):
            return 400, {"erro": "Informe uma mensagem em linguagem natural."}

        now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
        history = self.get_conversations(conversation_id)
        user_msg: dict[str, Any] | None = None

        if mensagem:
            user_msg = {
                "id": _novo_id("msg"),
                "conversation_id": conversation_id,
                "role": "user",
                "text": mensagem,
                "timestamp": now_iso,
            }
            self._append_message(user_msg)

        if use_async and not isinstance(pending_order, Mapping):
            pending_id = _novo_id("msg")
            ack_ms = round((time.perf_counter() - t0) * 1000.0, 2)

            def _bg_process() -> None:
                try:
                    self._finalize_chat_response(
                        mensagem=mensagem,
                        conversation_id=conversation_id,
                        modelo=modelo,
                        confirmar=confirmar,
                        pending_order=pending_order,
                        dispatch_override=dispatch_override,
                        history=history,
                        assistant_id=pending_id,
                        emit_stream=True,
                        ack_ms=ack_ms,
                        t0=t0,
                    )
                except Exception as exc:  # noqa: BLE001
                    log.exception("Processamento assíncrono de chat falhou")
                    err_msg = {
                        "id": pending_id,
                        "conversation_id": conversation_id,
                        "role": "assistant",
                        "text": f"Erro ao processar sua mensagem: {str(exc)[:180]}",
                        "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
                        "error": True,
                    }
                    self._append_message(err_msg)
                    self.bus.emit_chat_completed(
                        conversation_id=conversation_id,
                        message=err_msg,
                        ack_ms=ack_ms,
                        total_ms=(time.perf_counter() - t0) * 1000.0,
                    )

            threading.Thread(target=_bg_process, daemon=True, name="climo-chat-async").start()
            return 202, {
                "ok": True,
                "accepted": True,
                "async_ack": True,
                "conversation_id": conversation_id,
                "pending_assistant_id": pending_id,
                "user_message": user_msg,
                "ack_ms": ack_ms,
            }

        return self._finalize_chat_response(
            mensagem=mensagem,
            conversation_id=conversation_id,
            modelo=modelo,
            confirmar=confirmar,
            pending_order=pending_order,
            dispatch_override=dispatch_override,
            history=history,
            t0=t0,
        )

    # -- Tarefas & Telemetria -----------------------------------------------

    def _ler_status_disco(self) -> dict[str, Any]:
        status_file = self.config.state_dir / "status.json"
        if not status_file.exists():
            return {}
        try:
            dados = json.loads(status_file.read_text(encoding="utf-8"))
            return dados if isinstance(dados, dict) else {}
        except (json.JSONDecodeError, OSError):
            return {}

    def list_tasks(self) -> list[dict[str, Any]]:
        disco = self._ler_status_disco()
        vivos = {t["id"]: t for t in self.bus.list_tasks()}
        combinados: dict[str, dict[str, Any]] = {}

        for tid, item in disco.items():
            arts = [str(a) for a in (item.get("artefatos") or [])]
            combinados[tid] = {
                **item,
                "state": "completed" if item.get("status") == "SUCESSO" else "failed",
                "engine": (item.get("meta") or {}).get("engine") or engine_label_for_tipo(str(item.get("tipo") or "")),
                "steps": vivos.get(tid, {}).get("steps", []),
                "media": self._mapear_artefatos_seguros(arts),
                "atualizado_em": item.get("fim") or item.get("inicio") or "",
            }

        for tid, live in vivos.items():
            if tid not in combinados or live.get("state") in {"queued", "running"}:
                live_copy = dict(live)
                live_copy["media"] = self._mapear_artefatos_seguros(live.get("artefatos") or [])
                combinados[tid] = live_copy

        lista = list(combinados.values())
        lista.sort(key=lambda t: str(t.get("atualizado_em") or t.get("fim") or t.get("inicio") or ""), reverse=True)
        return lista

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        tid = (task_id or "").strip()
        for t in self.list_tasks():
            if t.get("id") == tid:
                relatorio_md = self.config.reports_dir / f"relatorio_{safe_filename(tid)}.md"
                if relatorio_md.is_file():
                    try:
                        t["report_markdown"] = relatorio_md.read_text(encoding="utf-8")[:16000]
                    except OSError:
                        pass
                return t
        return None

    def cancel_task(self, task_id: str) -> tuple[int, dict[str, Any]]:
        tid = (task_id or "").strip()
        if not tid:
            return 400, {"erro": "ID de tarefa inválido."}
        ok = self.bus.request_cancel(tid, reason="Cancelamento solicitado via Central de Controle")
        # Remove arquivo ainda pendente na fila local, se ainda não foi reivindicado
        pendente = self.config.queue_dir / f"{safe_filename(tid)}.json"
        if pendente.is_file():
            try:
                pendente.unlink(missing_ok=True)
                self.bus.emit_finished(
                    tid,
                    tipo="cancelada",
                    status="ERRO",
                    modelo="-",
                    duracao_s=0.0,
                    erro="CancelledTaskError: Cancelada antes de iniciar.",
                )
            except OSError:
                pass
        for job in self.job_pool.list_jobs(active_only=True):
            if job.get("task_id") == tid:
                self.job_pool.cancel_job(str(job["id"]))
        return 200, {"ok": ok, "id": tid, "cancel_requested": True}

    # -- Background Jobs (Dia 5) --------------------------------------------

    def list_jobs(self, *, active_only: bool = False) -> list[dict[str, Any]]:
        return self.job_pool.list_jobs(active_only=active_only)

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        return self.job_pool.get_job((job_id or "").strip())

    def pause_job(self, job_id: str) -> tuple[int, dict[str, Any]]:
        job = self.job_pool.pause_job((job_id or "").strip())
        if job is None:
            return 404, {"erro": "Job não encontrado."}
        return 200, {"ok": True, "job": job}

    def resume_job(self, job_id: str) -> tuple[int, dict[str, Any]]:
        job = self.job_pool.resume_job((job_id or "").strip())
        if job is None:
            return 404, {"erro": "Job não encontrado."}
        return 200, {"ok": True, "job": job}

    def cancel_job(self, job_id: str) -> tuple[int, dict[str, Any]]:
        job = self.job_pool.cancel_job((job_id or "").strip())
        if job is None:
            return 404, {"erro": "Job não encontrado."}
        tid = str(job.get("task_id") or "").strip()
        if tid:
            self.bus.request_cancel(tid, reason="Job cancelado pelo usuário")
        return 200, {"ok": True, "job": job}

    def _mapear_artefatos_seguros(self, artefatos: list[str]) -> list[dict[str, str]]:
        saida: list[dict[str, str]] = []
        reports_resolved = self.config.reports_dir.resolve()
        for raw in artefatos:
            p = Path(str(raw))
            nome = p.name
            if not nome:
                continue
            ext = p.suffix.lower()
            candidato = self.config.reports_dir / safe_filename(nome)
            na_pasta_reports = candidato.is_file() and is_within(candidato, [reports_resolved])
            url = f"/api/media/{candidato.name}" if (na_pasta_reports and ext in MEDIA_EXTS) else ""
            kind = "image" if ext in {".png", ".jpg", ".jpeg", ".webp", ".gif"} else (
                "video" if ext in {".mp4", ".webm"} else ("report" if ext == ".md" else "artifact")
            )
            saida.append({"name": nome, "kind": kind, "url": url})
        return saida

    # -- Mídia em REPORTS_DIR (com HTTP Range) ------------------------------

    def list_media(self) -> list[dict[str, Any]]:
        self.config.reports_dir.mkdir(parents=True, exist_ok=True)
        itens: list[dict[str, Any]] = []
        for arq in sorted(
            self.config.reports_dir.iterdir(),
            key=lambda p: p.stat().st_mtime if p.exists() else 0,
            reverse=True,
        ):
            if not arq.is_file():
                continue
            ext = arq.suffix.lower()
            if ext not in MEDIA_EXTS:
                continue
            if ext == ".md" and arq.name == "status_geral.md":
                continue
            kind = (
                "video"
                if ext in {".mp4", ".webm"}
                else ("image" if ext in {".png", ".jpg", ".jpeg", ".webp", ".gif"} else "report")
            )
            st = arq.stat()
            itens.append(
                {
                    "name": arq.name,
                    "kind": kind,
                    "size_bytes": st.st_size,
                    "modified_at": datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds"),
                    "url": f"/api/media/{arq.name}",
                }
            )
        return itens[:120]

    def resolve_media_path(self, raw_filename: str) -> tuple[int, Path | None, str]:
        try:
            nome = validar_nome_midia(raw_filename)
        except ValueError as exc:
            return 400, None, str(exc)

        base = self.config.reports_dir.resolve()
        alvo = (base / nome).resolve()
        if not is_within(alvo, [base]) or alvo.parent != base:
            return 403, None, "Acesso negado fora de REPORTS_DIR."
        if not alvo.is_file():
            return 404, None, "Mídia não encontrada."
        return 200, alvo, ""

    def media_mime(self, path: Path) -> str:
        ext = path.suffix.lower()
        if ext in MIME_OVERRIDES:
            return MIME_OVERRIDES[ext]
        guess, _ = mimetypes.guess_type(str(path))
        return guess or "application/octet-stream"

    # -- Skills, Modelos, Screen Shield, Settings ---------------------------

    def list_skills(self) -> list[dict[str, Any]]:
        return [s.to_dict() for s in SkillMemory(self.config).listar()]

    def models_status(self) -> dict[str, Any]:
        info = self.llm.describe()
        info["default_model"] = self.config.default_model
        info["available_choices"] = list(MODELOS)
        if "quotas" not in info and hasattr(self.llm, "quotas_status"):
            info["quotas"] = self.llm.quotas_status()
        return info

    @staticmethod
    def _mascarar_chave(valor: str) -> str:
        bruto = (valor or "").strip()
        if not bruto:
            return ""
        if len(bruto) <= 6:
            return "configurada"
        return "..." + bruto[-4:]

    @staticmethod
    def _detectar_ips_lan() -> list[str]:
        ips: list[str] = []
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("8.8.8.8", 80))
                ip_pref = s.getsockname()[0]
                if ip_pref and not ip_pref.startswith("127."):
                    ips.append(ip_pref)
        except OSError:
            pass
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                cand = info[4][0]
                if cand and not cand.startswith("127.") and cand not in ips:
                    ips.append(cand)
        except OSError:
            pass
        return ips[:4]

    def _sincronizar_env_local(self, updates: Mapping[str, str]) -> None:
        """Atualiza arquivo .env local se existir (sem falhar em pacotes MSIX)."""
        for cand_dir in (self.config.install_dir, self.config.base_dir):
            env_path = Path(cand_dir) / ".env"
            if not env_path.is_file():
                continue
            try:
                conteudo = env_path.read_text(encoding="utf-8")
                for k, v in updates.items():
                    pat = re.compile(rf"(?m)^{re.escape(k)}=.*$")
                    linha = f"{k}={v}"
                    if pat.search(conteudo):
                        conteudo = pat.sub(lambda _m, nova_linha=linha: nova_linha, conteudo)
                    else:
                        conteudo = conteudo.rstrip() + f"\n{linha}\n"
                env_path.write_text(conteudo, encoding="utf-8")
                return
            except OSError:
                continue

    def _build_pairing_urls(self, *, port: int, host: str, tok: str, tunnel_st: Mapping[str, Any]) -> list[dict[str, str]]:
        q_tok = f"/?token={urllib.parse.quote(tok)}" if tok else "/"
        lan_ips = self._detectar_ips_lan()
        pairing_urls: list[dict[str, str]] = []
        tunnel_url = str(tunnel_st.get("url") or "").strip().rstrip("/")
        if tunnel_st.get("active") and tunnel_url:
            pairing_urls.append(
                {
                    "label": "Fora de casa — Túnel HTTPS (qualquer Wi-Fi / 4G)",
                    "url": f"{tunnel_url}{q_tok}",
                    "scope": "internet",
                }
            )
        ts_url = str(tunnel_st.get("tailscale_url") or "").strip().rstrip("/")
        if ts_url:
            pairing_urls.append(
                {
                    "label": "Fora de casa — Tailscale privado",
                    "url": f"{ts_url}{q_tok}",
                    "scope": "tailscale",
                }
            )
        if host == "0.0.0.0":
            for ip in lan_ips:
                pairing_urls.append(
                    {
                        "label": f"Mesmo Wi-Fi local ({ip})",
                        "url": f"http://{ip}:{port}{q_tok}",
                        "scope": "lan",
                    }
                )
        pairing_urls.append(
            {
                "label": "Somente neste computador (não abre no celular)",
                "url": f"http://127.0.0.1:{port}{q_tok}",
                "scope": "local",
            }
        )
        return pairing_urls

    def get_tunnel_status(self) -> dict[str, Any]:
        port = int(self.config.inbox_port or 8787)
        host = (self.config.inbox_host or "127.0.0.1").strip() or "127.0.0.1"
        tok = (self.config.inbox_token or "").strip()
        st = self.tunnel.status(port=port)
        st["pairing_urls"] = self._build_pairing_urls(port=port, host=host, tok=tok, tunnel_st=st)
        return st

    def start_tunnel(self, payload: Mapping[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        body = payload or {}
        port = int(self.config.inbox_port or 8787)
        auto_install = bool(body.get("auto_install", True))
        st = self.tunnel.start(port=port, auto_install=auto_install)
        host = (self.config.inbox_host or "127.0.0.1").strip() or "127.0.0.1"
        tok = (self.config.inbox_token or "").strip()
        st["pairing_urls"] = self._build_pairing_urls(port=port, host=host, tok=tok, tunnel_st=st)
        st["ok"] = bool(st.get("active"))
        return (200 if st["ok"] else 502), st

    def stop_tunnel(self) -> tuple[int, dict[str, Any]]:
        port = int(self.config.inbox_port or 8787)
        host = (self.config.inbox_host or "127.0.0.1").strip() or "127.0.0.1"
        tok = (self.config.inbox_token or "").strip()
        st = self.tunnel.stop()
        st["pairing_urls"] = self._build_pairing_urls(port=port, host=host, tok=tok, tunnel_st=st)
        st["ok"] = True
        return 200, st

    def get_settings(self) -> dict[str, Any]:
        port = int(self.config.inbox_port or 8787)
        host = (self.config.inbox_host or "127.0.0.1").strip() or "127.0.0.1"
        tok = (self.config.inbox_token or "").strip()
        lan_ips = self._detectar_ips_lan()
        tunnel_st = self.tunnel.status(port=port)
        pairing_urls = self._build_pairing_urls(port=port, host=host, tok=tok, tunnel_st=tunnel_st)

        has_gem = bool((self.config.gemini_api_key or "").strip())
        has_ds = bool((self.config.deepseek_api_key or "").strip())
        has_oai = bool((self.config.openai_api_key or "").strip())
        ollama_ok = False
        try:
            ollama_ok = bool(self.llm.ollama_available())
        except Exception:  # noqa: BLE001
            ollama_ok = False

        return {
            "seguranca_restrita": bool(self.config.seguranca_restrita),
            "modo_seguranca": "Restrito" if self.config.seguranca_restrita else "Autônomo",
            "default_model": self.config.default_model,
            "token_economy_modo": bool(self.config.token_economy_modo),
            "host": host,
            "port": port,
            "has_gemini_key": has_gem,
            "has_deepseek_key": has_ds,
            "has_openai_key": has_oai,
            "gemini_key_hint": self._mascarar_chave(self.config.gemini_api_key),
            "deepseek_key_hint": self._mascarar_chave(self.config.deepseek_api_key),
            "openai_key_hint": self._mascarar_chave(self.config.openai_api_key),
            "vision_ready": has_gem or has_oai,
            "ai_configured": has_gem or has_ds or has_oai or ollama_ok,
            "lan_ips": lan_ips,
            "pairing_urls": pairing_urls,
            "tunnel": tunnel_st,
            "restart_required": bool(getattr(self, "_restart_required", False)),
            "animations_enabled": (os.getenv("ANIMATIONS_ENABLED") or "true").strip().lower() not in {"0", "false", "nao", "não", "no", "off"},
        }

    def update_settings(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        settings_patch: dict[str, Any] = {}
        env_updates: dict[str, str] = {}

        if "seguranca_restrita" in payload:
            restrito = bool(payload["seguranca_restrita"])
            self.config.seguranca_restrita = restrito
            val_str = "true" if restrito else "false"
            os.environ["SEGURANCA_RESTRITA"] = val_str
            settings_patch["seguranca_restrita"] = restrito
            env_updates["SEGURANCA_RESTRITA"] = val_str

        if "default_model" in payload:
            cand = str(payload["default_model"] or "").strip().lower()
            if cand in MODELOS:
                self.config.default_model = cand
                os.environ["DEFAULT_MODEL"] = cand
                settings_patch["default_model"] = cand
                env_updates["DEFAULT_MODEL"] = cand

        if "token_economy_modo" in payload:
            econ = bool(payload["token_economy_modo"])
            self.config.token_economy_modo = econ
            val_econ = "true" if econ else "false"
            os.environ["TOKEN_ECONOMY_MODE"] = val_econ
            settings_patch["token_economy_modo"] = econ
            env_updates["TOKEN_ECONOMY_MODE"] = val_econ

        if "animations_enabled" in payload:
            anim_on = bool(payload["animations_enabled"])
            val_anim = "true" if anim_on else "false"
            os.environ["ANIMATIONS_ENABLED"] = val_anim
            settings_patch["animations_enabled"] = anim_on
            env_updates["ANIMATIONS_ENABLED"] = val_anim

        if "inbox_host" in payload:
            cand_host = str(payload["inbox_host"] or "").strip()
            if cand_host in {"127.0.0.1", "0.0.0.0", "localhost"}:
                if cand_host != self.config.inbox_host:
                    self._restart_required = True
                self.config.inbox_host = cand_host
                os.environ["INBOX_HOST"] = cand_host
                settings_patch["inbox_host"] = cand_host
                env_updates["INBOX_HOST"] = cand_host

        key_map = (
            ("gemini_api_key", "GEMINI_API_KEY", "gemini_api_key"),
            ("deepseek_api_key", "DEEPSEEK_API_KEY", "deepseek_api_key"),
            ("openai_api_key", "OPENAI_API_KEY", "openai_api_key"),
        )
        for field_name, env_key, cfg_attr in key_map:
            if field_name in payload:
                raw_val = str(payload.get(field_name) or "").strip()
                if raw_val and not raw_val.startswith("..."):
                    setattr(self.config, cfg_attr, raw_val)
                    os.environ[env_key] = raw_val
                    try:
                        set_secret(env_key, raw_val)
                    except Exception:  # noqa: BLE001
                        pass
                    env_updates[env_key] = raw_val

        if settings_patch:
            try:
                persist_settings_store(self.config.data_dir, settings_patch)
            except Exception:  # noqa: BLE001
                pass
        if env_updates:
            self._sincronizar_env_local(env_updates)

        return self.get_settings()

    def screen_shield_state(self) -> dict[str, Any]:
        estado = ler_estado_shield(self.config)
        return {k: v for k, v in estado.items() if k not in {"pin_hash", "salt"}}

    def unlock_screen_shield(self, payload: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
        pin = str(payload.get("pin") or "")
        forcar = bool(payload.get("forcar", False))
        try:
            res = desbloquear_screen_shield(self.config, pin=pin, forcar=forcar)
            clean = {k: v for k, v in res.items() if k not in {"pin_hash", "salt"}}
            return 200, {"ok": True, "shield": clean}
        except ScreenShieldError as exc:
            return 403, {"ok": False, "erro": str(exc)}

    def lock_screen_shield(self, payload: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
        motivo = str(payload.get("motivo") or "Bloqueio acionado pela Central Web")
        pin = str(payload.get("pin") or "")
        res = ativar_screen_shield(self.config, motivo=motivo, pin=pin, lancar_overlay=False)
        return 200, {"ok": True, "shield": res}

    # -- Streaming ao Vivo & Controle Remoto (Fase 6) -----------------------

    def stream_status(self) -> dict[str, Any]:
        return self.streamer.status()

    def configure_stream(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        return self.streamer.configure(
            monitor_index=payload.get("monitor_index") if "monitor_index" in payload else None,
            fps=payload.get("fps") if "fps" in payload else None,
            scale=payload.get("scale") if "scale" in payload else None,
            quality=payload.get("quality") if "quality" in payload else None,
            image_format=str(payload["image_format"]) if "image_format" in payload else None,
            remote_control_enabled=(
                bool(payload["remote_control_enabled"])
                if "remote_control_enabled" in payload
                else None
            ),
        )

    def stream_snapshot(self, payload: Mapping[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        p = payload or {}
        mon = p.get("monitor_index")
        try:
            media_item = self.streamer.capture_instant_snapshot(
                monitor_index=int(mon) if mon is not None else None
            )
            return 200, {"ok": True, "media": media_item}
        except Exception as exc:  # noqa: BLE001
            return 500, {"ok": False, "erro": str(exc)}

    def stream_clip(self, payload: Mapping[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        p = payload or {}
        mon = p.get("monitor_index")
        dur = float(p.get("duration_s") or 5.0)
        try:
            media_item = self.streamer.record_clip(
                duration_s=dur,
                monitor_index=int(mon) if mon is not None else None,
            )
            return 200, {"ok": True, "media": media_item}
        except Exception as exc:  # noqa: BLE001
            return 500, {"ok": False, "erro": str(exc)}

    def handle_remote_input(self, payload: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
        try:
            res = self.streamer.handle_remote_input(payload)
            return 200, res
        except StreamError as exc:
            return 403, {"ok": False, "erro": str(exc)}
        except Exception as exc:  # noqa: BLE001
            return 400, {"ok": False, "erro": str(exc)}

    # -- Pipeline de Voz STT/TTS (Fase 6) -----------------------------------

    def voice_status(self) -> dict[str, Any]:
        return self.voice.status()

    def voice_transcribe(self, payload: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
        audio_b64 = str(payload.get("audio_base64") or "")
        mime_type = str(payload.get("mime_type") or "audio/webm")
        language = str(payload.get("language") or "")
        confirmar = bool(payload.get("confirmar", False))
        auto_execute = bool(payload.get("auto_execute", False))
        modelo = str(payload.get("modelo") or self.config.default_model or "auto")
        conversation_id = str(payload.get("conversation_id") or "default")

        try:
            res = self.voice.transcribe_base64(
                audio_b64,
                mime_type=mime_type,
                language=language,
                confirmed=confirmar,
            )
        except VoiceError as exc:
            return 400, {"ok": False, "erro": str(exc)}

        safety = res["safety"]
        if auto_execute and res["text"]:
            if safety["requires_confirmation"] and not confirmar:
                return 200, {
                    **res,
                    "requires_confirmation": True,
                    "confirmation_reason": safety["confirmation_reason"],
                    "dispatched": False,
                }
            code, chat_res = self.handle_chat(
                {
                    "message": res["text"],
                    "modelo": modelo,
                    "confirmar": True if safety["confirmed_by_phrase"] or confirmar else False,
                    "conversation_id": conversation_id,
                    "executar_agora": payload.get("executar_agora"),
                }
            )
            return code, {**res, "dispatched": not chat_res.get("requires_confirmation"), "chat": chat_res}

        return 200, {
            **res,
            "requires_confirmation": safety["requires_confirmation"],
            "confirmation_reason": safety["confirmation_reason"],
            "dispatched": False,
        }

    def voice_command(self, payload: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
        text = str(payload.get("text") or payload.get("mensagem") or "").strip()
        if not text:
            return 400, {"ok": False, "erro": "Texto de comando de voz vazio."}
        confirmar = bool(payload.get("confirmar", False))
        auto_execute = bool(payload.get("auto_execute", True))
        modelo = str(payload.get("modelo") or self.config.default_model or "auto")
        conversation_id = str(payload.get("conversation_id") or "default")

        safety = validar_risco_voz(text, confirmed=confirmar)
        if safety.requires_confirmation and not confirmar:
            return 200, {
                "ok": True,
                "text": safety.text,
                "safety": safety.to_dict(),
                "requires_confirmation": True,
                "confirmation_reason": safety.confirmation_reason,
                "dispatched": False,
            }

        if not auto_execute:
            return 200, {
                "ok": True,
                "text": safety.text,
                "safety": safety.to_dict(),
                "requires_confirmation": False,
                "dispatched": False,
            }

        code, chat_res = self.handle_chat(
            {
                "message": safety.text,
                "modelo": modelo,
                "confirmar": True if (confirmar or safety.confirmed_by_phrase) else False,
                "conversation_id": conversation_id,
                "executar_agora": payload.get("executar_agora"),
            }
        )
        return code, {
            "ok": code == 200,
            "text": safety.text,
            "safety": safety.to_dict(),
            "requires_confirmation": bool(chat_res.get("requires_confirmation", False)),
            "confirmation_reason": chat_res.get("confirmation_reason", ""),
            "dispatched": not chat_res.get("requires_confirmation", False),
            "chat": chat_res,
        }

    def voice_tts(self, payload: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
        text = str(payload.get("text") or "").strip()
        voice = str(payload.get("voice") or "")
        try:
            return 200, self.voice.synthesize_speech(text, voice=voice)
        except VoiceError as exc:
            return 400, {"ok": False, "erro": str(exc)}

    # -- Telemetria & Agendamentos -----------------------------------------

    def system_telemetry(self) -> dict[str, Any]:
        return telemetria_sistema()

    def list_schedules(self) -> list[dict[str, Any]]:
        return self.scheduler.list_schedules()

    def create_schedule(self, payload: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
        ordem_ag = payload.get("ordem_agendada") or payload.get("order") or {}
        try:
            criado = self.scheduler.create_schedule(
                nome=str(payload.get("nome") or ""),
                trigger_type=str(payload.get("trigger_type") or "once"),
                delay_s=int(payload.get("delay_s") or 0),
                interval_s=int(payload.get("interval_s") or 0),
                daily_time=str(payload.get("daily_time") or ""),
                run_at_iso=str(payload.get("run_at_iso") or ""),
                order_payload=ordem_ag if isinstance(ordem_ag, Mapping) else {},
                enabled=bool(payload.get("enabled", True)),
            )
            return 200, {"ok": True, "schedule": criado}
        except (SchedulerError, ValueError, TypeError) as exc:
            return 400, {"ok": False, "erro": str(exc)}

    def delete_schedule(self, schedule_id: str) -> tuple[int, dict[str, Any]]:
        ok = self.scheduler.delete_schedule(schedule_id)
        if not ok:
            return 404, {"ok": False, "erro": "Agendamento não encontrado."}
        return 200, {"ok": True, "id": schedule_id}

    def toggle_schedule(self, schedule_id: str, payload: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
        enabled_val = payload.get("enabled")
        enabled_opt = None if enabled_val is None else bool(enabled_val)
        try:
            atualizado = self.scheduler.toggle_schedule(schedule_id, enabled=enabled_opt)
        except SchedulerError as exc:
            return 400, {"ok": False, "erro": str(exc)}
        if atualizado is None:
            return 404, {"ok": False, "erro": "Agendamento não encontrado."}
        return 200, {"ok": True, "schedule": atualizado}


# --------------------------------------------------------------------------- #
# Aplicação FastAPI (runtime principal)
# --------------------------------------------------------------------------- #

def create_app(
    config: Config | None = None,
    *,
    service: ControlPlaneService | None = None,
    ui_dist_dir: Path | None = None,
) -> Any:
    """Cria a instância FastAPI completa (API REST + WS /ws/events + Control UI)."""
    if not FASTAPI_AVAILABLE:
        raise RuntimeError(
            "FastAPI não está instalado neste ambiente. Instale com: pip install fastapi uvicorn[standard]"
        )

    cfg = config or get_config()
    svc = service or ControlPlaneService(cfg)
    dist_dir = ui_dist_dir or CONTROL_UI_DIST

    app = FastAPI(title="Climo Control Plane", version=__version__)
    app.state.service = svc

    @app.on_event("startup")
    async def _on_startup() -> None:
        if svc.auto_dispatch:
            svc.start_worker()

    @app.on_event("shutdown")
    async def _on_shutdown() -> None:
        svc.stop_worker()

    @app.middleware("http")
    async def _security_headers(request: Request, call_next):
        origin = request.headers.get("origin") or ""
        req_pna = (request.headers.get("access-control-request-private-network") or "").lower() == "true"
        if request.method == "OPTIONS":
            resp = Response(status_code=204)
            if origin:
                resp.headers["Access-Control-Allow-Origin"] = origin
                resp.headers["Access-Control-Allow-Credentials"] = "true"
                resp.headers["Vary"] = "Origin"
                resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PATCH, DELETE, OPTIONS"
                resp.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type, X-Requested-With"
                if req_pna:
                    resp.headers["Access-Control-Allow-Private-Network"] = "true"
            resp.headers.setdefault("X-Content-Type-Options", "nosniff")
            resp.headers.setdefault("Referrer-Policy", "no-referrer")
            return resp
        resp = await call_next(request)
        if origin:
            resp.headers.setdefault("Access-Control-Allow-Origin", origin)
            resp.headers.setdefault("Access-Control-Allow-Credentials", "true")
            resp.headers.setdefault("Vary", "Origin")
            if req_pna:
                resp.headers.setdefault("Access-Control-Allow-Private-Network", "true")
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        if request.url.path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        return resp

    async def require_auth(
        request: Request,
        authorization: str = Header(default=""),
        token: str = Query(default=""),
    ) -> dict[str, Any]:
        client_ip = request.client.host if request.client else "local"
        ok, code, err, ctx = svc.resolve_auth_context(
            authorization=authorization,
            query_token=token,
            cookie_header=request.headers.get("cookie", ""),
            client_ip=client_ip,
            method=request.method,
            origin=request.headers.get("origin", ""),
            host=request.headers.get("host", ""),
            x_forwarded_host=request.headers.get("x-forwarded-host", ""),
            x_requested_with=request.headers.get("x-requested-with", ""),
        )
        if not ok or ctx is None:
            raise _FastAPIAuthError(code, err)
        request.state.auth_ctx = ctx
        return ctx

    class _FastAPIAuthError(Exception):
        def __init__(self, status_code: int, message: str) -> None:
            self.status_code = status_code
            self.message = message

    @app.exception_handler(_FastAPIAuthError)
    async def _auth_exc_handler(_request: Request, exc: _FastAPIAuthError):
        return JSONResponse(status_code=exc.status_code, content={"erro": exc.message})

    def _req_is_https(request: Request) -> bool:
        return _is_https_request(
            x_forwarded_proto=request.headers.get("x-forwarded-proto", ""),
            origin=request.headers.get("origin", ""),
            url_scheme=request.url.scheme,
        )

    def _req_origin(request: Request) -> str:
        return _request_origin_from_headers(
            origin=request.headers.get("origin", ""),
            x_forwarded_proto=request.headers.get("x-forwarded-proto", ""),
            x_forwarded_host=request.headers.get("x-forwarded-host", ""),
            host=request.headers.get("host", ""),
        )

    # -- Health -------------------------------------------------------------

    @app.get("/health")
    @app.get("/api/health")
    async def api_health():
        return svc.health_payload()

    # -- Autenticação (Dia 7) -----------------------------------------------

    @app.get("/api/auth/providers")
    async def api_auth_providers(request: Request):
        return svc.auth_service.providers_status(_req_origin(request))

    @app.post("/api/auth/register-email")
    async def api_auth_register_email(request: Request):
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"erro": "JSON inválido."})
        try:
            res = svc.auth_service.register_email(
                str(body.get("email") or ""),
                name=str(body.get("name") or ""),
                password=str(body.get("password") or ""),
            )
            return JSONResponse(status_code=200, content=res)
        except AuthError as exc:
            return JSONResponse(status_code=exc.status_code, content={"ok": False, "erro": exc.message, **exc.extra})

    @app.post("/api/auth/resend-code")
    async def api_auth_resend_code(request: Request):
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"erro": "JSON inválido."})
        try:
            res = svc.auth_service.resend_verification_code(str(body.get("email") or ""))
            return JSONResponse(status_code=200, content=res)
        except AuthError as exc:
            return JSONResponse(status_code=exc.status_code, content={"ok": False, "erro": exc.message, **exc.extra})

    @app.post("/api/auth/verify-email")
    async def api_auth_verify_email(request: Request):
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"erro": "JSON inválido."})
        try:
            res = svc.auth_service.verify_email(
                str(body.get("email") or ""),
                str(body.get("code") or ""),
                device_label=_device_label_from_ua(request.headers.get("user-agent", "")),
            )
        except AuthError as exc:
            return JSONResponse(status_code=exc.status_code, content={"ok": False, "erro": exc.message, **exc.extra})
        sess_tok = res.pop("session_token", "")
        resp = JSONResponse(status_code=200, content=res)
        if sess_tok:
            resp.headers.append(
                "Set-Cookie",
                _build_cookie_header(
                    SESSION_COOKIE_NAME,
                    sess_tok,
                    max_age=SESSION_TTL_DAYS * 86400,
                    is_https=_req_is_https(request),
                ),
            )
        return resp

    @app.post("/api/auth/login-password")
    async def api_auth_login_password(request: Request):
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"erro": "JSON inválido."})
        try:
            res = svc.auth_service.login_with_password(
                str(body.get("email") or ""),
                str(body.get("password") or ""),
                device_label=_device_label_from_ua(request.headers.get("user-agent", "")),
            )
        except AuthError as exc:
            return JSONResponse(status_code=exc.status_code, content={"ok": False, "erro": exc.message, **exc.extra})
        sess_tok = res.pop("session_token", "")
        resp = JSONResponse(status_code=200, content=res)
        if sess_tok:
            resp.headers.append(
                "Set-Cookie",
                _build_cookie_header(
                    SESSION_COOKIE_NAME,
                    sess_tok,
                    max_age=SESSION_TTL_DAYS * 86400,
                    is_https=_req_is_https(request),
                ),
            )
        return resp

    @app.get("/api/auth/oauth/{provider}/start")
    async def api_auth_oauth_start(provider: str, request: Request):
        link_uid = svc.try_resolve_user_id_soft(
            authorization=request.headers.get("authorization", ""),
            query_token=request.query_params.get("token", ""),
            cookie_header=request.headers.get("cookie", ""),
        )
        try:
            res = svc.auth_service.start_oauth(
                provider,
                request_origin=_req_origin(request),
                link_user_id=link_uid,
            )
        except AuthError as exc:
            return JSONResponse(status_code=exc.status_code, content={"ok": False, "erro": exc.message, **exc.extra})
        nonce = res.pop("nonce", "")
        res.pop("state", None)
        resp = JSONResponse(status_code=200, content=res)
        if nonce:
            resp.headers.append(
                "Set-Cookie",
                _build_cookie_header(
                    OAUTH_NONCE_COOKIE_NAME,
                    nonce,
                    max_age=600,
                    is_https=_req_is_https(request),
                ),
            )
        return resp

    async def _handle_oauth_callback_fastapi(request: Request, provider_hint: str = ""):
        is_https = _req_is_https(request)
        clear_nonce = _build_cookie_header(OAUTH_NONCE_COOKIE_NAME, "", max_age=0, is_https=is_https)
        err_param = request.query_params.get("error_description") or request.query_params.get("error") or ""
        if err_param:
            html_doc = build_oauth_popup_html(ok=False, provider=provider_hint, error=err_param)
            resp = HTMLResponse(content=html_doc, status_code=400)
            resp.headers.append("Set-Cookie", clear_nonce)
            return resp
        cookies = _parse_cookies(request.headers.get("cookie", ""))
        nonce_val = urllib.parse.unquote(cookies.get(OAUTH_NONCE_COOKIE_NAME, "")).strip()
        try:
            res = svc.auth_service.finish_oauth(
                state=request.query_params.get("state", ""),
                code=request.query_params.get("code", ""),
                nonce_cookie=nonce_val,
                provider_hint=provider_hint,
                device_label=_device_label_from_ua(request.headers.get("user-agent", "")),
            )
        except AuthError as exc:
            safe_code = _oauth_callback_http_status(exc.status_code)
            resp = HTMLResponse(
                content=build_oauth_popup_html(ok=False, provider=provider_hint, error=exc.message),
                status_code=safe_code,
            )
            resp.headers.append("Set-Cookie", clear_nonce)
            return resp
        sess_tok = res.get("session_token", "")
        resp = HTMLResponse(
            content=build_oauth_popup_html(ok=True, provider=str(res.get("provider") or provider_hint)),
            status_code=200,
        )
        resp.headers.append("Set-Cookie", clear_nonce)
        if sess_tok:
            resp.headers.append(
                "Set-Cookie",
                _build_cookie_header(
                    SESSION_COOKIE_NAME,
                    sess_tok,
                    max_age=SESSION_TTL_DAYS * 86400,
                    is_https=is_https,
                ),
            )
        return resp

    @app.get("/auth/callback")
    @app.get("/auth/callback/")
    async def api_auth_oauth_callback_generic(request: Request):
        return await _handle_oauth_callback_fastapi(request, "")

    @app.get("/api/auth/oauth/{provider}/callback")
    async def api_auth_oauth_callback_provider(provider: str, request: Request):
        return await _handle_oauth_callback_fastapi(request, provider)

    @app.get("/api/auth/me")
    async def api_auth_me(ctx: dict[str, Any] = Depends(require_auth)):
        return svc.auth_me_payload(ctx)

    @app.patch("/api/auth/me")
    async def api_auth_update_me(request: Request, ctx: dict[str, Any] = Depends(require_auth)):
        user = ctx.get("user")
        if not isinstance(user, dict):
            return JSONResponse(status_code=403, content={"erro": "Entre com uma conta para editar o perfil."})
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"erro": "JSON inválido."})
        try:
            updated = svc.auth_service.update_profile(str(user["id"]), name=str(body.get("name") or ""))
            return {"ok": True, "user": updated}
        except AuthError as exc:
            return JSONResponse(status_code=exc.status_code, content={"ok": False, "erro": exc.message})

    @app.get("/api/auth/sessions")
    async def api_auth_sessions(ctx: dict[str, Any] = Depends(require_auth)):
        user = ctx.get("user")
        if not isinstance(user, dict):
            return {"sessions": []}
        return {
            "sessions": svc.auth_service.list_sessions(
                str(user["id"]),
                current_token=str(ctx.get("token") or ""),
            )
        }

    @app.delete("/api/auth/sessions/{session_id}")
    async def api_auth_revoke_session(session_id: str, ctx: dict[str, Any] = Depends(require_auth)):
        user = ctx.get("user")
        if not isinstance(user, dict):
            return JSONResponse(status_code=403, content={"erro": "Entre com uma conta para gerenciar sessões."})
        removed = svc.auth_service.revoke_session_by_id(str(user["id"]), session_id)
        if not removed:
            return JSONResponse(status_code=404, content={"erro": "Sessão não encontrada."})
        return {"ok": True, "id": session_id}

    @app.post("/api/auth/logout")
    async def api_auth_logout(request: Request, ctx: dict[str, Any] = Depends(require_auth)):
        tok = str(ctx.get("token") or "")
        if tok.startswith(SESSION_TOKEN_PREFIX):
            svc.auth_service.revoke_session_by_token(tok)
        resp = JSONResponse(status_code=200, content={"ok": True})
        resp.headers.append(
            "Set-Cookie",
            _build_cookie_header(SESSION_COOKIE_NAME, "", max_age=0, is_https=_req_is_https(request)),
        )
        return resp

    @app.delete("/api/auth/providers/{provider}")
    async def api_auth_unlink_provider(provider: str, ctx: dict[str, Any] = Depends(require_auth)):
        user = ctx.get("user")
        if not isinstance(user, dict):
            return JSONResponse(status_code=403, content={"erro": "Entre com uma conta para desvincular provedores."})
        try:
            updated = svc.auth_service.unlink_provider(str(user["id"]), provider)
            return {"ok": True, "user": updated}
        except AuthError as exc:
            return JSONResponse(status_code=exc.status_code, content={"ok": False, "erro": exc.message})

    # -- Integração GitHub Repositórios (Dia 7) -----------------------------

    @app.get("/api/integrations/github/repos")
    async def api_github_repos(
        q: str = Query(default=""),
        page: int = Query(default=1),
        ctx: dict[str, Any] = Depends(require_auth),
    ):
        user = ctx.get("user")
        if not isinstance(user, dict):
            return JSONResponse(status_code=403, content={"erro": "Entre com uma conta e conecte o GitHub."})
        try:
            return svc.repo_linker.list_remote_repos(str(user["id"]), query=q, page=page)
        except AuthError as exc:
            return JSONResponse(status_code=exc.status_code, content={"erro": exc.message})

    @app.get("/api/integrations/github/linked")
    async def api_github_linked(ctx: dict[str, Any] = Depends(require_auth)):
        user = ctx.get("user")
        if not isinstance(user, dict):
            return {"repos": []}
        return {"repos": svc.repo_linker.list_linked_repos(str(user["id"]))}

    @app.post("/api/integrations/github/link")
    async def api_github_link(request: Request, ctx: dict[str, Any] = Depends(require_auth)):
        user = ctx.get("user")
        if not isinstance(user, dict):
            return JSONResponse(status_code=403, content={"erro": "Entre com uma conta para vincular repositórios."})
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"erro": "JSON inválido."})
        try:
            rec = svc.repo_linker.link_repo(str(user["id"]), body)
            return {"ok": True, "repo": rec}
        except AuthError as exc:
            return JSONResponse(status_code=exc.status_code, content={"ok": False, "erro": exc.message})

    @app.patch("/api/integrations/github/linked/{link_id}")
    async def api_github_update_linked(link_id: str, request: Request, ctx: dict[str, Any] = Depends(require_auth)):
        user = ctx.get("user")
        if not isinstance(user, dict):
            return JSONResponse(status_code=403, content={"erro": "Entre com uma conta para atualizar repositórios."})
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"erro": "JSON inválido."})
        try:
            rec = svc.repo_linker.update_linked_repo(str(user["id"]), link_id, body)
            return {"ok": True, "repo": rec}
        except AuthError as exc:
            return JSONResponse(status_code=exc.status_code, content={"ok": False, "erro": exc.message})

    @app.delete("/api/integrations/github/linked/{link_id}")
    async def api_github_unlink(link_id: str, ctx: dict[str, Any] = Depends(require_auth)):
        user = ctx.get("user")
        if not isinstance(user, dict):
            return JSONResponse(status_code=403, content={"erro": "Entre com uma conta para desvincular repositórios."})
        removed = svc.repo_linker.unlink_repo(str(user["id"]), link_id)
        if not removed:
            return JSONResponse(status_code=404, content={"erro": "Repositório vinculado não encontrado."})
        return {"ok": True, "id": link_id}

    # -- Compatibilidade /ordem --------------------------------------------

    @app.post("/ordem")
    async def api_ordem(request: Request, authorization: str = Header(default="")):
        raw_bytes = await request.body()
        if len(raw_bytes) > MAX_CORPO:
            return JSONResponse(status_code=413, content={"erro": f"corpo maior que {MAX_CORPO} bytes"})
        if not raw_bytes:
            return JSONResponse(status_code=400, content={"erro": "corpo vazio"})
        try:
            payload = json.loads(raw_bytes.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            return JSONResponse(status_code=400, content={"erro": f"JSON inválido: {exc}"})
        if not isinstance(payload, dict):
            return JSONResponse(status_code=400, content={"erro": "o corpo deve ser um objeto JSON"})

        body_token = str(payload.pop("token", "") or "")
        client_ip = request.client.host if request.client else "local"
        ok, code, err = svc.verify_auth(authorization=authorization, body_token=body_token, client_ip=client_ip)
        if not ok:
            return JSONResponse(status_code=code, content={"erro": err})

        try:
            ordem, destino = svc.enqueue_order_dict(payload, source="ordem")
        except OrderValidationError as exc:
            return JSONResponse(status_code=422, content={"erro": "ordem inválida", "problemas": exc.erros})
        except FileExistsError:
            return JSONResponse(status_code=409, content={"erro": "já existe uma ordem pendente com este id", "id": payload.get("id")})
        return {"ok": True, "id": ordem.id, "arquivo": str(destino)}

    # -- Conversas (Abas + Limpar + Excluir histórico) ----------------------

    @app.get("/api/conversations", dependencies=[Depends(require_auth)])
    async def api_list_conversations():
        return {"conversations": svc.list_conversations()}

    @app.post("/api/conversations", dependencies=[Depends(require_auth)])
    async def api_create_conversation(request: Request):
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        title = str(body.get("title") or "") if isinstance(body, dict) else ""
        code, data = svc.create_conversation(title)
        return JSONResponse(status_code=code, content=data)

    @app.patch("/api/conversations/{conversation_id}", dependencies=[Depends(require_auth)])
    async def api_rename_conversation(conversation_id: str, request: Request):
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"erro": "Payload JSON inválido."})
        code, data = svc.rename_conversation(conversation_id, str(body.get("title") or ""))
        return JSONResponse(status_code=code, content=data)

    @app.post("/api/conversations/{conversation_id}/clear", dependencies=[Depends(require_auth)])
    async def api_clear_conversation(conversation_id: str):
        code, data = svc.clear_conversation(conversation_id)
        return JSONResponse(status_code=code, content=data)

    @app.delete("/api/conversations/{conversation_id}", dependencies=[Depends(require_auth)])
    async def api_delete_conversation(conversation_id: str):
        code, data = svc.delete_conversation(conversation_id)
        return JSONResponse(status_code=code, content=data)

    @app.delete("/api/conversations", dependencies=[Depends(require_auth)])
    async def api_delete_all_conversations():
        return svc.delete_all_conversations()

    # -- Chat Natural -------------------------------------------------------

    @app.get("/api/chat", dependencies=[Depends(require_auth)])
    async def api_get_chat(conversation_id: str = Query(default="default")):
        try:
            cid = validar_conversation_id(conversation_id)
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"erro": str(exc)})
        return {"conversation_id": cid, "messages": svc.get_conversations(cid)}

    @app.post("/api/chat", dependencies=[Depends(require_auth)])
    async def api_post_chat(
        request: Request,
        sync: bool | None = Query(default=None),
        async_ack: bool | None = Query(default=None, alias="async"),
    ):
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"erro": "Payload JSON inválido."})
        modo_async: bool | None = None
        if sync is True:
            modo_async = False
        elif async_ack is True:
            modo_async = True
        code, data = svc.handle_chat(body, async_ack=modo_async)
        return JSONResponse(status_code=code, content=data)

    # -- Tarefas & Cancelamento ---------------------------------------------

    @app.get("/api/tasks", dependencies=[Depends(require_auth)])
    async def api_list_tasks():
        return {"tasks": svc.list_tasks()}

    @app.get("/api/tasks/{task_id}", dependencies=[Depends(require_auth)])
    async def api_get_task(task_id: str):
        task = svc.get_task(task_id)
        if task is None:
            return JSONResponse(status_code=404, content={"erro": "Tarefa não encontrada."})
        return {"task": task}

    @app.post("/api/tasks/{task_id}/cancel", dependencies=[Depends(require_auth)])
    async def api_cancel_task(task_id: str):
        code, data = svc.cancel_task(task_id)
        return JSONResponse(status_code=code, content=data)

    # -- Jobs em Segundo Plano (Dia 5) --------------------------------------

    @app.get("/api/jobs", dependencies=[Depends(require_auth)])
    async def api_list_jobs(active_only: bool = Query(default=False)):
        return {"jobs": svc.list_jobs(active_only=active_only)}

    @app.get("/api/jobs/{job_id}", dependencies=[Depends(require_auth)])
    async def api_get_job(job_id: str):
        job = svc.get_job(job_id)
        if job is None:
            return JSONResponse(status_code=404, content={"erro": "Job não encontrado."})
        return {"job": job}

    @app.post("/api/jobs/{job_id}/pause", dependencies=[Depends(require_auth)])
    async def api_pause_job(job_id: str):
        code, data = svc.pause_job(job_id)
        return JSONResponse(status_code=code, content=data)

    @app.post("/api/jobs/{job_id}/resume", dependencies=[Depends(require_auth)])
    async def api_resume_job(job_id: str):
        code, data = svc.resume_job(job_id)
        return JSONResponse(status_code=code, content=data)

    @app.post("/api/jobs/{job_id}/cancel", dependencies=[Depends(require_auth)])
    async def api_cancel_job(job_id: str):
        code, data = svc.cancel_job(job_id)
        return JSONResponse(status_code=code, content=data)

    # -- Mídia + HTTP Range -------------------------------------------------

    @app.get("/api/media", dependencies=[Depends(require_auth)])
    async def api_list_media():
        return {"media": svc.list_media()}

    @app.get("/api/media/{filename:path}", dependencies=[Depends(require_auth)])
    async def api_get_media(filename: str, request: Request):
        code, path, err = svc.resolve_media_path(filename)
        if code != 200 or path is None:
            return JSONResponse(status_code=code, content={"erro": err})

        total = path.stat().st_size
        mime = svc.media_mime(path)
        range_hdr = request.headers.get("range") or request.headers.get("Range") or ""
        if range_hdr:
            parsed = parse_http_range(range_hdr, total)
            if parsed is None:
                return Response(
                    status_code=416,
                    headers={"Content-Range": f"bytes */{total}", "Accept-Ranges": "bytes"},
                )
            start, end = parsed
            length = end - start + 1

            def _iter_slice():
                with path.open("rb") as fh:
                    fh.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk = fh.read(min(64 * 1024, remaining))
                        if not chunk:
                            break
                        remaining -= len(chunk)
                        yield chunk

            return StreamingResponse(
                _iter_slice(),
                status_code=206,
                media_type=mime,
                headers={
                    "Content-Range": f"bytes {start}-{end}/{total}",
                    "Accept-Ranges": "bytes",
                    "Content-Length": str(length),
                },
            )

        return FileResponse(
            path,
            media_type=mime,
            headers={"Accept-Ranges": "bytes", "Content-Length": str(total)},
        )

    # -- Skills, Modelos, Settings, Screen Shield ---------------------------

    @app.get("/api/skills", dependencies=[Depends(require_auth)])
    async def api_skills():
        return {"skills": svc.list_skills()}

    @app.get("/api/models", dependencies=[Depends(require_auth)])
    async def api_models():
        return svc.models_status()

    @app.get("/api/settings", dependencies=[Depends(require_auth)])
    async def api_get_settings():
        return svc.get_settings()

    @app.post("/api/settings", dependencies=[Depends(require_auth)])
    async def api_post_settings(request: Request):
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"erro": "JSON inválido."})
        return svc.update_settings(body)

    @app.get("/api/screen-shield", dependencies=[Depends(require_auth)])
    async def api_get_shield():
        return {"shield": svc.screen_shield_state()}

    @app.post("/api/screen-shield/unlock", dependencies=[Depends(require_auth)])
    async def api_unlock_shield(request: Request):
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        code, data = svc.unlock_screen_shield(body if isinstance(body, dict) else {})
        return JSONResponse(status_code=code, content=data)

    @app.post("/api/screen-shield/lock", dependencies=[Depends(require_auth)])
    async def api_lock_shield(request: Request):
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        code, data = svc.lock_screen_shield(body if isinstance(body, dict) else {})
        return JSONResponse(status_code=code, content=data)

    # -- Streaming ao Vivo & Voz (Fase 6) -----------------------------------

    @app.get("/api/stream/status", dependencies=[Depends(require_auth)])
    async def api_stream_status():
        return svc.stream_status()

    @app.post("/api/stream/config", dependencies=[Depends(require_auth)])
    async def api_stream_config(request: Request):
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"erro": "JSON inválido."})
        return svc.configure_stream(body)

    @app.post("/api/stream/snapshot", dependencies=[Depends(require_auth)])
    async def api_stream_snapshot(request: Request):
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        code, data = svc.stream_snapshot(body if isinstance(body, dict) else {})
        return JSONResponse(status_code=code, content=data)

    @app.post("/api/stream/clip", dependencies=[Depends(require_auth)])
    async def api_stream_clip(request: Request):
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        code, data = svc.stream_clip(body if isinstance(body, dict) else {})
        return JSONResponse(status_code=code, content=data)

    @app.post("/api/stream/input", dependencies=[Depends(require_auth)])
    async def api_stream_input(request: Request):
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"erro": "JSON inválido."})
        code, data = svc.handle_remote_input(body)
        return JSONResponse(status_code=code, content=data)

    @app.post("/api/stream/webrtc/offer", dependencies=[Depends(require_auth)])
    async def api_stream_webrtc_offer(request: Request):
        body = await request.json()
        if not isinstance(body, dict) or not body.get("sdp"):
            return JSONResponse(status_code=400, content={"erro": "SDP ausente."})
        res = await negotiate_webrtc_offer(
            svc.streamer,
            str(body["sdp"]),
            str(body.get("type") or "offer"),
        )
        return JSONResponse(status_code=200 if res.get("ok") else 501, content=res)

    @app.get("/api/voice/status", dependencies=[Depends(require_auth)])
    async def api_voice_status():
        return svc.voice_status()

    @app.post("/api/voice/transcribe", dependencies=[Depends(require_auth)])
    async def api_voice_transcribe(request: Request):
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"erro": "JSON inválido."})
        code, data = svc.voice_transcribe(body)
        return JSONResponse(status_code=code, content=data)

    @app.post("/api/voice/command", dependencies=[Depends(require_auth)])
    async def api_voice_command(request: Request):
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"erro": "JSON inválido."})
        code, data = svc.voice_command(body)
        return JSONResponse(status_code=code, content=data)

    @app.post("/api/voice/tts", dependencies=[Depends(require_auth)])
    async def api_voice_tts(request: Request):
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"erro": "JSON inválido."})
        code, data = svc.voice_tts(body)
        return JSONResponse(status_code=code, content=data)

    # -- Telemetria & Agendamentos -----------------------------------------

    @app.get("/api/telemetry", dependencies=[Depends(require_auth)])
    async def api_telemetry():
        return svc.system_telemetry()

    @app.get("/api/tunnel/status", dependencies=[Depends(require_auth)])
    async def api_tunnel_status():
        return svc.get_tunnel_status()

    @app.post("/api/tunnel/start", dependencies=[Depends(require_auth)])
    async def api_tunnel_start(request: Request):
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        code, data = svc.start_tunnel(body if isinstance(body, dict) else {})
        return JSONResponse(status_code=code, content=data)

    @app.post("/api/tunnel/stop", dependencies=[Depends(require_auth)])
    async def api_tunnel_stop():
        code, data = svc.stop_tunnel()
        return JSONResponse(status_code=code, content=data)

    @app.get("/api/schedules", dependencies=[Depends(require_auth)])
    async def api_list_schedules():
        return {"schedules": svc.list_schedules()}

    @app.post("/api/schedules", dependencies=[Depends(require_auth)])
    async def api_create_schedule(request: Request):
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"erro": "JSON inválido."})
        code, data = svc.create_schedule(body)
        return JSONResponse(status_code=code, content=data)

    @app.post("/api/schedules/{schedule_id}/toggle", dependencies=[Depends(require_auth)])
    async def api_toggle_schedule(schedule_id: str, request: Request):
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        code, data = svc.toggle_schedule(schedule_id, body if isinstance(body, dict) else {})
        return JSONResponse(status_code=code, content=data)

    @app.delete("/api/schedules/{schedule_id}", dependencies=[Depends(require_auth)])
    async def api_delete_schedule(schedule_id: str):
        code, data = svc.delete_schedule(schedule_id)
        return JSONResponse(status_code=code, content=data)

    @app.post("/api/schedules/{schedule_id}/delete", dependencies=[Depends(require_auth)])
    async def api_delete_schedule_post(schedule_id: str):
        code, data = svc.delete_schedule(schedule_id)
        return JSONResponse(status_code=code, content=data)

    # -- WebSocket /ws/events -----------------------------------------------

    @app.websocket("/ws/events")
    async def ws_events(websocket: WebSocket):
        auth_hdr = websocket.headers.get("authorization", "")
        query_tok = websocket.query_params.get("token", "")
        client_ip = websocket.client.host if websocket.client else "local"
        ok, _code, _err = svc.verify_auth(
            authorization=auth_hdr,
            query_token=query_tok,
            cookie_header=websocket.headers.get("cookie", ""),
            client_ip=client_ip,
        )
        if not ok:
            await websocket.close(code=4401)
            return

        await websocket.accept()
        loop = asyncio.get_running_loop()
        q = svc.bus.subscribe_async(loop)
        try:
            await websocket.send_json(
                {
                    "type": "hello",
                    "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "events": svc.bus.recent_events(40),
                    "shield": svc.screen_shield_state(),
                }
            )
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=25.0)
                    await websocket.send_json(ev)
                except TimeoutError:
                    await websocket.send_json({"type": "ping", "ts": time.time()})
        except WebSocketDisconnect:
            pass
        finally:
            svc.bus.unsubscribe_async(loop, q)

    # -- WebSocket /ws/stream -----------------------------------------------

    @app.websocket("/ws/stream")
    async def ws_stream(websocket: WebSocket):
        auth_hdr = websocket.headers.get("authorization", "")
        query_tok = websocket.query_params.get("token", "")
        client_ip = websocket.client.host if websocket.client else "local"
        ok, _code, _err = svc.verify_auth(
            authorization=auth_hdr,
            query_token=query_tok,
            cookie_header=websocket.headers.get("cookie", ""),
            client_ip=client_ip,
        )
        if not ok:
            await websocket.close(code=4401)
            return

        await websocket.accept()
        await websocket.send_json({"type": "stream_hello", "status": svc.stream_status()})

        stop_evt = asyncio.Event()

        async def _recv_commands():
            try:
                while not stop_evt.is_set():
                    msg_text = await websocket.receive_text()
                    try:
                        msg = json.loads(msg_text)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(msg, dict):
                        continue
                    kind = str(msg.get("type") or "").lower()
                    if kind == "config":
                        st = svc.configure_stream(msg)
                        await websocket.send_json({"type": "stream_status", "status": st})
                    elif kind == "input":
                        code, res = svc.handle_remote_input(msg)
                        await websocket.send_json({"type": "input_ack", "code": code, **res})
                    elif kind == "ping":
                        await websocket.send_json({"type": "pong", "ts": time.time()})
            except WebSocketDisconnect:
                stop_evt.set()
            except Exception:  # noqa: BLE001
                stop_evt.set()

        recv_task = asyncio.create_task(_recv_commands())
        first_frame = True
        try:
            while not stop_evt.is_set():
                interval = 1.0 / max(5, svc.streamer.fps)
                t0 = time.monotonic()
                frame_bytes, meta = await asyncio.to_thread(
                    svc.streamer.capture_frame_if_changed,
                    force=first_frame,
                )
                first_frame = False
                if frame_bytes is not None:
                    await websocket.send_json({"type": "frame_meta", **meta})
                    await websocket.send_bytes(frame_bytes)
                else:
                    await websocket.send_json({"type": "frame_skip", **meta})
                elapsed = time.monotonic() - t0
                await asyncio.sleep(max(0.02, interval - elapsed))
        except WebSocketDisconnect:
            pass
        finally:
            stop_evt.set()
            recv_task.cancel()

    # -- Control UI Estáticos (dist/) ---------------------------------------

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        if full_path.startswith("api/") or full_path in {"ws/events", "ws/stream"}:
            return JSONResponse(status_code=404, content={"erro": "Rota não encontrada."})
        if dist_dir.is_dir():
            rel = full_path.lstrip("/") or "index.html"
            candidato = (dist_dir / rel).resolve()
            if is_within(candidato, [dist_dir.resolve()]) and candidato.is_file():
                return FileResponse(candidato, media_type=svc.media_mime(candidato))
            index_html = dist_dir / "index.html"
            if index_html.is_file():
                return FileResponse(index_html, media_type="text/html; charset=utf-8")
        return JSONResponse(
            status_code=200,
            content={
                "status": "ok",
                "mensagem": "Control UI ainda não compilada. Rode 'npm run build' em source/control-ui.",
            },
        )

    return app


# --------------------------------------------------------------------------- #
# Fallback Stdlib HTTP + RFC 6455 WebSocket (quando FastAPI não instalado)
# --------------------------------------------------------------------------- #

_WS_MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _ws_encode_frame(opcode: int, payload: bytes) -> bytes:
    length = len(payload)
    first_byte = 0x80 | (opcode & 0x0F)
    if length < 126:
        header = struct.pack("!BB", first_byte, length)
    elif length < 65536:
        header = struct.pack("!BBH", first_byte, 126, length)
    else:
        header = struct.pack("!BBQ", first_byte, 127, length)
    return header + payload


def _ws_encode_text(text: str) -> bytes:
    return _ws_encode_frame(0x1, text.encode("utf-8"))


def _ws_encode_binary(data: bytes) -> bytes:
    return _ws_encode_frame(0x2, data)


def _ws_read_client_frame(conn: socket.socket) -> tuple[int, bytes] | None:
    """Lê um frame RFC 6455 enviado pelo cliente (com unmask)."""
    def _recv_exact(n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                raise EOFError("WS EOF")
            buf.extend(chunk)
        return bytes(buf)

    hdr = _recv_exact(2)
    opcode = hdr[0] & 0x0F
    masked = bool(hdr[1] & 0x80)
    length = hdr[1] & 0x7F
    if length == 126:
        length = struct.unpack("!H", _recv_exact(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", _recv_exact(8))[0]
    mask = _recv_exact(4) if masked else b""
    payload = _recv_exact(length) if length > 0 else b""
    if masked and mask:
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return opcode, payload


class FallbackControlHandler(BaseHTTPRequestHandler):
    """Handler HTTP/WS compatível quando FastAPI/Uvicorn não estão presentes."""

    server_version = "ClimoControl/2.0"
    timeout = 30
    protocol_version = "HTTP/1.1"
    service: ControlPlaneService = None  # type: ignore[assignment]
    ui_dist_dir: Path = CONTROL_UI_DIST

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        log.debug("[control] %s - " + fmt, self.address_string(), *args)

    def _client_ip(self) -> str:
        return self.client_address[0] if self.client_address else "local"

    def _send_cors_headers(self, *, is_preflight: bool = False) -> None:
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Credentials", "true")
        self.send_header("Vary", "Origin")
        if is_preflight:
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, X-Requested-With")
        if (self.headers.get("Access-Control-Request-Private-Network") or "").lower() == "true":
            self.send_header("Access-Control-Allow-Private-Network", "true")

    def _req_is_https(self) -> bool:
        return _is_https_request(
            x_forwarded_proto=self.headers.get("X-Forwarded-Proto") or "",
            origin=self.headers.get("Origin") or "",
        )

    def _req_origin(self) -> str:
        return _request_origin_from_headers(
            origin=self.headers.get("Origin") or "",
            x_forwarded_proto=self.headers.get("X-Forwarded-Proto") or "",
            x_forwarded_host=self.headers.get("X-Forwarded-Host") or "",
            host=self.headers.get("Host") or "",
        )

    def _send_bytes(
        self,
        code: int,
        data: bytes,
        mime: str,
        extra_headers: dict[str, str] | list[tuple[str, str]] | None = None,
    ) -> None:
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self._send_cors_headers(is_preflight=False)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        if isinstance(extra_headers, list):
            for k, v in extra_headers:
                self.send_header(k, v)
        elif isinstance(extra_headers, dict):
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        if data:
            self.wfile.write(data)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._send_cors_headers(is_preflight=True)
        self.send_header("Content-Length", "0")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()

    def _send_json(
        self,
        code: int,
        payload: Any,
        extra_headers: dict[str, str] | list[tuple[str, str]] | None = None,
    ) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(code, raw, "application/json; charset=utf-8", extra_headers=extra_headers)

    def _auth_or_401(self, query_token: str = "", body_token: str = "") -> dict[str, Any] | None:
        ok, code, err, ctx = self.service.resolve_auth_context(
            authorization=self.headers.get("Authorization") or "",
            query_token=query_token,
            body_token=body_token,
            cookie_header=self.headers.get("Cookie") or "",
            client_ip=self._client_ip(),
            method=self.command or "GET",
            origin=self.headers.get("Origin") or "",
            host=self.headers.get("Host") or "",
            x_forwarded_host=self.headers.get("X-Forwarded-Host") or "",
            x_requested_with=self.headers.get("X-Requested-With") or "",
        )
        if not ok or ctx is None:
            self._send_json(code, {"erro": err})
            return None
        return ctx

    def _drain_request_body(self, max_bytes: int = 64 * 1024) -> None:
        """Consome corpo HTTP residual em rotas POST sem payload para preservar keep-alive."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return
        if length <= max_bytes:
            self.rfile.read(length)
        else:
            self.close_connection = True

    def _read_json_body(self, max_bytes: int = MAX_CORPO) -> tuple[bool, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            self._send_json(400, {"erro": "corpo vazio"})
            return False, None
        if length > max_bytes:
            self._send_json(413, {"erro": f"corpo maior que {max_bytes} bytes"})
            return False, None
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        try:
            return True, json.loads(raw)
        except json.JSONDecodeError as exc:
            self._send_json(400, {"erro": f"JSON inválido: {exc}"})
            return False, None

    def _handle_websocket(self, query: dict[str, list[str]]) -> None:
        ws_key = self.headers.get("Sec-WebSocket-Key") or ""
        if not ws_key:
            self._send_json(400, {"erro": "Sec-WebSocket-Key ausente"})
            return
        q_tok = (query.get("token") or [""])[0]
        ok, code, err = self.service.verify_auth(
            authorization=self.headers.get("Authorization") or "",
            query_token=q_tok,
            cookie_header=self.headers.get("Cookie") or "",
            client_ip=self._client_ip(),
        )
        if not ok:
            self._send_json(code, {"erro": err})
            return

        accept = base64.b64encode(
            hashlib.sha1((ws_key.strip() + _WS_MAGIC).encode("ascii")).digest()
        ).decode("ascii")
        resp_hdr = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        ).encode("ascii")
        self.connection.sendall(resp_hdr)
        self.connection.settimeout(1.0)

        ev_queue: queue_lib.Queue[dict[str, Any]] = queue_lib.Queue(maxsize=200)

        def _on_ev(ev: dict[str, Any]) -> None:
            try:
                ev_queue.put_nowait(ev)
            except queue_lib.Full:
                pass

        self.service.bus.subscribe(_on_ev)
        try:
            hello = json.dumps(
                {
                    "type": "hello",
                    "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "events": self.service.bus.recent_events(40),
                    "shield": self.service.screen_shield_state(),
                },
                ensure_ascii=False,
            )
            self.connection.sendall(_ws_encode_text(hello))
            last_ping = time.monotonic()
            while True:
                try:
                    ev = ev_queue.get(timeout=0.5)
                    self.connection.sendall(_ws_encode_text(json.dumps(ev, ensure_ascii=False)))
                except queue_lib.Empty:
                    if time.monotonic() - last_ping > 20.0:
                        self.connection.sendall(_ws_encode_text(json.dumps({"type": "ping", "ts": time.time()})))
                        last_ping = time.monotonic()
                    # Detecta fechamento pelo cliente de forma portável (Windows/Linux)
                    try:
                        import select

                        rlist, _, _ = select.select([self.connection], [], [], 0)
                        if rlist:
                            peek = self.connection.recv(2, socket.MSG_PEEK)
                            if peek == b"":
                                break
                            if peek and (peek[0] & 0x0F) == 0x8:
                                break
                    except OSError:
                        break
        except (OSError, BrokenPipeError):
            pass
        finally:
            self.service.bus.unsubscribe(_on_ev)
            self.close_connection = True

    def _handle_stream_websocket(self, query: dict[str, list[str]]) -> None:
        ws_key = self.headers.get("Sec-WebSocket-Key") or ""
        if not ws_key:
            self._send_json(400, {"erro": "Sec-WebSocket-Key ausente"})
            return
        q_tok = (query.get("token") or [""])[0]
        ok, code, err = self.service.verify_auth(
            authorization=self.headers.get("Authorization") or "",
            query_token=q_tok,
            cookie_header=self.headers.get("Cookie") or "",
            client_ip=self._client_ip(),
        )
        if not ok:
            self._send_json(code, {"erro": err})
            return

        accept = base64.b64encode(
            hashlib.sha1((ws_key.strip() + _WS_MAGIC).encode("ascii")).digest()
        ).decode("ascii")
        resp_hdr = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        ).encode("ascii")
        self.connection.sendall(resp_hdr)
        self.connection.settimeout(1.0)

        try:
            import select

            self.connection.sendall(
                _ws_encode_text(json.dumps({"type": "stream_hello", "status": self.service.stream_status()}, ensure_ascii=False))
            )
            first_frame = True
            while True:
                interval = 1.0 / max(5, self.service.streamer.fps)
                t0 = time.monotonic()

                # Processa eventuais mensagens de controle/config do cliente
                try:
                    while True:
                        rlist, _, _ = select.select([self.connection], [], [], 0)
                        if not rlist:
                            break
                        frame_in = _ws_read_client_frame(self.connection)
                        if frame_in is None:
                            return
                        op, payload = frame_in
                        if op == 0x8:  # close
                            return
                        if op == 0x1:
                            try:
                                msg = json.loads(payload.decode("utf-8", errors="replace"))
                            except json.JSONDecodeError:
                                continue
                            if isinstance(msg, dict):
                                kind = str(msg.get("type") or "").lower()
                                if kind == "config":
                                    st = self.service.configure_stream(msg)
                                    self.connection.sendall(
                                        _ws_encode_text(json.dumps({"type": "stream_status", "status": st}, ensure_ascii=False))
                                    )
                                elif kind == "input":
                                    code_in, res_in = self.service.handle_remote_input(msg)
                                    self.connection.sendall(
                                        _ws_encode_text(json.dumps({"type": "input_ack", "code": code_in, **res_in}, ensure_ascii=False))
                                    )
                                elif kind == "ping":
                                    self.connection.sendall(_ws_encode_text(json.dumps({"type": "pong", "ts": time.time()})))
                except (EOFError, OSError):
                    break

                frame_bytes, meta = self.service.streamer.capture_frame_if_changed(force=first_frame)
                first_frame = False
                if frame_bytes is not None:
                    self.connection.sendall(
                        _ws_encode_text(json.dumps({"type": "frame_meta", **meta}, ensure_ascii=False))
                    )
                    self.connection.sendall(_ws_encode_binary(frame_bytes))
                else:
                    self.connection.sendall(
                        _ws_encode_text(json.dumps({"type": "frame_skip", **meta}, ensure_ascii=False))
                    )

                elapsed = time.monotonic() - t0
                rest = max(0.02, interval - elapsed)
                time.sleep(rest)
        except (OSError, BrokenPipeError, EOFError):
            pass
        finally:
            self.close_connection = True

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        q_tok = (query.get("token") or [""])[0]

        if path == "/ws/events" and (self.headers.get("Upgrade") or "").lower() == "websocket":
            self._handle_websocket(query)
            return

        if path == "/ws/stream" and (self.headers.get("Upgrade") or "").lower() == "websocket":
            self._handle_stream_websocket(query)
            return

        if path in {"/health", "/api/health"}:
            self._send_json(200, self.service.health_payload())
            return

        # Rotas públicas de autenticação (Dia 7)
        if path == "/api/auth/providers":
            self._send_json(200, self.service.auth_service.providers_status(self._req_origin()))
            return

        if path.startswith("/api/auth/oauth/") and path.endswith("/start"):
            provider = path[len("/api/auth/oauth/") : -len("/start")].strip("/")
            link_uid = self.service.try_resolve_user_id_soft(
                authorization=self.headers.get("Authorization") or "",
                query_token=q_tok,
                cookie_header=self.headers.get("Cookie") or "",
            )
            try:
                res = self.service.auth_service.start_oauth(
                    provider,
                    request_origin=self._req_origin(),
                    link_user_id=link_uid,
                )
            except AuthError as exc:
                self._send_json(exc.status_code, {"ok": False, "erro": exc.message, **exc.extra})
                return
            nonce = res.pop("nonce", "")
            res.pop("state", None)
            hdrs: list[tuple[str, str]] = []
            if nonce:
                hdrs.append(
                    (
                        "Set-Cookie",
                        _build_cookie_header(
                            OAUTH_NONCE_COOKIE_NAME,
                            nonce,
                            max_age=600,
                            is_https=self._req_is_https(),
                        ),
                    )
                )
            self._send_json(200, res, extra_headers=hdrs)
            return

        if (
            path in {"/auth/callback", "/auth/callback/"}
            or (path.startswith("/api/auth/oauth/") and path.endswith("/callback"))
        ):
            provider_hint = ""
            if path.startswith("/api/auth/oauth/"):
                provider_hint = path[len("/api/auth/oauth/") : -len("/callback")].strip("/")
            is_https = self._req_is_https()
            clear_nonce = _build_cookie_header(OAUTH_NONCE_COOKIE_NAME, "", max_age=0, is_https=is_https)
            err_param = (query.get("error_description") or query.get("error") or [""])[0]
            if err_param:
                doc = build_oauth_popup_html(ok=False, provider=provider_hint, error=err_param)
                self._send_bytes(
                    400,
                    doc.encode("utf-8"),
                    "text/html; charset=utf-8",
                    extra_headers=[("Set-Cookie", clear_nonce)],
                )
                return
            cookies = _parse_cookies(self.headers.get("Cookie") or "")
            nonce_val = urllib.parse.unquote(cookies.get(OAUTH_NONCE_COOKIE_NAME, "")).strip()
            try:
                res = self.service.auth_service.finish_oauth(
                    state=(query.get("state") or [""])[0],
                    code=(query.get("code") or [""])[0],
                    nonce_cookie=nonce_val,
                    provider_hint=provider_hint,
                    device_label=_device_label_from_ua(self.headers.get("User-Agent") or ""),
                )
            except AuthError as exc:
                safe_code = _oauth_callback_http_status(exc.status_code)
                doc = build_oauth_popup_html(ok=False, provider=provider_hint, error=exc.message)
                self._send_bytes(
                    safe_code,
                    doc.encode("utf-8"),
                    "text/html; charset=utf-8",
                    extra_headers=[("Set-Cookie", clear_nonce)],
                )
                return
            sess_tok = str(res.get("session_token") or "")
            hdrs = [("Set-Cookie", clear_nonce)]
            if sess_tok:
                hdrs.append(
                    (
                        "Set-Cookie",
                        _build_cookie_header(
                            SESSION_COOKIE_NAME,
                            sess_tok,
                            max_age=SESSION_TTL_DAYS * 86400,
                            is_https=is_https,
                        ),
                    )
                )
            doc = build_oauth_popup_html(ok=True, provider=str(res.get("provider") or provider_hint))
            self._send_bytes(200, doc.encode("utf-8"), "text/html; charset=utf-8", extra_headers=hdrs)
            return

        if path.startswith("/api/"):
            auth_ctx = self._auth_or_401(query_token=q_tok)
            if not auth_ctx:
                return

            if path == "/api/auth/me":
                self._send_json(200, self.service.auth_me_payload(auth_ctx))
                return
            if path == "/api/auth/sessions":
                user = auth_ctx.get("user")
                if not isinstance(user, dict):
                    self._send_json(200, {"sessions": []})
                    return
                self._send_json(
                    200,
                    {
                        "sessions": self.service.auth_service.list_sessions(
                            str(user["id"]),
                            current_token=str(auth_ctx.get("token") or ""),
                        )
                    },
                )
                return
            if path == "/api/integrations/github/repos":
                user = auth_ctx.get("user")
                if not isinstance(user, dict):
                    self._send_json(403, {"erro": "Entre com uma conta e conecte o GitHub."})
                    return
                try:
                    page_num = int((query.get("page") or ["1"])[0] or "1")
                except ValueError:
                    page_num = 1
                q_str = (query.get("q") or [""])[0]
                try:
                    res = self.service.repo_linker.list_remote_repos(
                        str(user["id"]),
                        query=q_str,
                        page=page_num,
                    )
                    self._send_json(200, res)
                except AuthError as exc:
                    self._send_json(exc.status_code, {"erro": exc.message})
                return
            if path == "/api/integrations/github/linked":
                user = auth_ctx.get("user")
                if not isinstance(user, dict):
                    self._send_json(200, {"repos": []})
                    return
                self._send_json(200, {"repos": self.service.repo_linker.list_linked_repos(str(user["id"]))})
                return

            if path == "/api/conversations":
                self._send_json(200, {"conversations": self.service.list_conversations()})
                return
            if path == "/api/chat":
                raw_cid = (query.get("conversation_id") or ["default"])[0]
                try:
                    cid = validar_conversation_id(raw_cid)
                except ValueError as exc:
                    self._send_json(400, {"erro": str(exc)})
                    return
                self._send_json(
                    200,
                    {"conversation_id": cid, "messages": self.service.get_conversations(cid)},
                )
                return
            if path == "/api/tasks":
                self._send_json(200, {"tasks": self.service.list_tasks()})
                return
            if path.startswith("/api/tasks/"):
                tid = urllib.parse.unquote(path[len("/api/tasks/"):]).strip("/")
                task = self.service.get_task(tid)
                if task is None:
                    self._send_json(404, {"erro": "Tarefa não encontrada."})
                else:
                    self._send_json(200, {"task": task})
                return
            if path == "/api/media":
                self._send_json(200, {"media": self.service.list_media()})
                return
            if path.startswith("/api/media/"):
                raw_name = path[len("/api/media/"):]
                code, media_path, err = self.service.resolve_media_path(raw_name)
                if code != 200 or media_path is None:
                    self._send_json(code, {"erro": err})
                    return
                total = media_path.stat().st_size
                mime = self.service.media_mime(media_path)
                range_hdr = self.headers.get("Range") or self.headers.get("range") or ""
                if range_hdr:
                    parsed_range = parse_http_range(range_hdr, total)
                    if parsed_range is None:
                        self._send_bytes(
                            416,
                            b"",
                            mime,
                            {"Content-Range": f"bytes */{total}", "Accept-Ranges": "bytes"},
                        )
                        return
                    start, end = parsed_range
                    with media_path.open("rb") as fh:
                        fh.seek(start)
                        slice_bytes = fh.read(end - start + 1)
                    self._send_bytes(
                        206,
                        slice_bytes,
                        mime,
                        {
                            "Content-Range": f"bytes {start}-{end}/{total}",
                            "Accept-Ranges": "bytes",
                        },
                    )
                    return
                self._send_bytes(200, media_path.read_bytes(), mime, {"Accept-Ranges": "bytes"})
                return
            if path == "/api/skills":
                self._send_json(200, {"skills": self.service.list_skills()})
                return
            if path == "/api/models":
                self._send_json(200, self.service.models_status())
                return
            if path == "/api/settings":
                self._send_json(200, self.service.get_settings())
                return
            if path == "/api/screen-shield":
                self._send_json(200, {"shield": self.service.screen_shield_state()})
                return
            if path == "/api/stream/status":
                self._send_json(200, self.service.stream_status())
                return
            if path == "/api/voice/status":
                self._send_json(200, self.service.voice_status())
                return
            if path == "/api/telemetry":
                self._send_json(200, self.service.system_telemetry())
                return
            if path == "/api/tunnel/status":
                self._send_json(200, self.service.get_tunnel_status())
                return
            if path == "/api/schedules":
                self._send_json(200, {"schedules": self.service.list_schedules()})
                return
            if path == "/api/jobs":
                qs = urllib.parse.parse_qs(parsed.query)
                active_only = (qs.get("active_only") or [""])[0].lower() in {"1", "true", "yes"}
                self._send_json(200, {"jobs": self.service.list_jobs(active_only=active_only)})
                return
            if path.startswith("/api/jobs/"):
                jid = urllib.parse.unquote(path[len("/api/jobs/") :]).strip("/")
                job = self.service.get_job(jid)
                if job is None:
                    self._send_json(404, {"erro": "Job não encontrado."})
                else:
                    self._send_json(200, {"job": job})
                return
            self._send_json(404, {"erro": "Rota não encontrada."})
            return

        # SPA estática em dist/
        if self.ui_dist_dir.is_dir():
            rel = path.lstrip("/") or "index.html"
            candidato = (self.ui_dist_dir / rel).resolve()
            if is_within(candidato, [self.ui_dist_dir.resolve()]) and candidato.is_file():
                self._send_bytes(200, candidato.read_bytes(), self.service.media_mime(candidato))
                return
            idx = self.ui_dist_dir / "index.html"
            if idx.is_file():
                self._send_bytes(200, idx.read_bytes(), "text/html; charset=utf-8")
                return

        self._send_json(
            200,
            {"status": "ok", "mensagem": "Control UI não compilada em dist/."},
        )

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path

        if path == "/ordem":
            ok_body, payload = self._read_json_body()
            if not ok_body:
                return
            if not isinstance(payload, dict):
                self._send_json(400, {"erro": "o corpo deve ser um objeto JSON"})
                return
            body_tok = str(payload.pop("token", "") or "")
            if not self._auth_or_401(body_token=body_tok):
                return
            try:
                ordem, destino = self.service.enqueue_order_dict(payload, source="ordem")
            except OrderValidationError as exc:
                self._send_json(422, {"erro": "ordem inválida", "problemas": exc.erros})
                return
            except FileExistsError:
                self._send_json(409, {"erro": "já existe uma ordem pendente com este id", "id": payload.get("id")})
                return
            self._send_json(200, {"ok": True, "id": ordem.id, "arquivo": str(destino)})
            return

        # Rotas públicas de autenticação por e-mail/senha (Dia 7)
        if path == "/api/auth/register-email":
            ok_body, payload = self._read_json_body()
            if not ok_body or not isinstance(payload, dict):
                return
            try:
                res = self.service.auth_service.register_email(
                    str(payload.get("email") or ""),
                    name=str(payload.get("name") or ""),
                    password=str(payload.get("password") or ""),
                )
                self._send_json(200, res)
            except AuthError as exc:
                self._send_json(exc.status_code, {"ok": False, "erro": exc.message, **exc.extra})
            return

        if path == "/api/auth/resend-code":
            ok_body, payload = self._read_json_body()
            if not ok_body or not isinstance(payload, dict):
                return
            try:
                res = self.service.auth_service.resend_verification_code(str(payload.get("email") or ""))
                self._send_json(200, res)
            except AuthError as exc:
                self._send_json(exc.status_code, {"ok": False, "erro": exc.message, **exc.extra})
            return

        if path == "/api/auth/verify-email":
            ok_body, payload = self._read_json_body()
            if not ok_body or not isinstance(payload, dict):
                return
            try:
                res = self.service.auth_service.verify_email(
                    str(payload.get("email") or ""),
                    str(payload.get("code") or ""),
                    device_label=_device_label_from_ua(self.headers.get("User-Agent") or ""),
                )
            except AuthError as exc:
                self._send_json(exc.status_code, {"ok": False, "erro": exc.message, **exc.extra})
                return
            sess_tok = str(res.pop("session_token", "") or "")
            hdrs = (
                [
                    (
                        "Set-Cookie",
                        _build_cookie_header(
                            SESSION_COOKIE_NAME,
                            sess_tok,
                            max_age=SESSION_TTL_DAYS * 86400,
                            is_https=self._req_is_https(),
                        ),
                    )
                ]
                if sess_tok
                else None
            )
            self._send_json(200, res, extra_headers=hdrs)
            return

        if path == "/api/auth/login-password":
            ok_body, payload = self._read_json_body()
            if not ok_body or not isinstance(payload, dict):
                return
            try:
                res = self.service.auth_service.login_with_password(
                    str(payload.get("email") or ""),
                    str(payload.get("password") or ""),
                    device_label=_device_label_from_ua(self.headers.get("User-Agent") or ""),
                )
            except AuthError as exc:
                self._send_json(exc.status_code, {"ok": False, "erro": exc.message, **exc.extra})
                return
            sess_tok = str(res.pop("session_token", "") or "")
            hdrs = (
                [
                    (
                        "Set-Cookie",
                        _build_cookie_header(
                            SESSION_COOKIE_NAME,
                            sess_tok,
                            max_age=SESSION_TTL_DAYS * 86400,
                            is_https=self._req_is_https(),
                        ),
                    )
                ]
                if sess_tok
                else None
            )
            self._send_json(200, res, extra_headers=hdrs)
            return

        auth_ctx = self._auth_or_401()
        if not auth_ctx:
            return

        if path == "/api/auth/logout":
            self._drain_request_body()
            tok = str(auth_ctx.get("token") or "")
            if tok.startswith(SESSION_TOKEN_PREFIX):
                self.service.auth_service.revoke_session_by_token(tok)
            clear_cookie = _build_cookie_header(
                SESSION_COOKIE_NAME,
                "",
                max_age=0,
                is_https=self._req_is_https(),
            )
            self._send_json(200, {"ok": True}, extra_headers=[("Set-Cookie", clear_cookie)])
            return

        if path == "/api/integrations/github/link":
            user = auth_ctx.get("user")
            if not isinstance(user, dict):
                self._send_json(403, {"erro": "Entre com uma conta para vincular repositórios."})
                return
            ok_body, payload = self._read_json_body()
            if not ok_body or not isinstance(payload, dict):
                return
            try:
                rec = self.service.repo_linker.link_repo(str(user["id"]), payload)
                self._send_json(200, {"ok": True, "repo": rec})
            except AuthError as exc:
                self._send_json(exc.status_code, {"ok": False, "erro": exc.message})
            return

        if path == "/api/conversations":
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            payload: dict[str, Any] = {}
            if length > 0:
                ok_body, parsed_json = self._read_json_body()
                if not ok_body:
                    return
                if isinstance(parsed_json, dict):
                    payload = parsed_json
            code, data = self.service.create_conversation(str(payload.get("title") or ""))
            self._send_json(code, data)
            return

        if path.startswith("/api/conversations/") and path.endswith("/clear"):
            cid = path[len("/api/conversations/") : -len("/clear")].strip("/")
            code, data = self.service.clear_conversation(cid)
            self._send_json(code, data)
            return

        if path == "/api/chat":
            ok_body, payload = self._read_json_body()
            if not ok_body:
                return
            if not isinstance(payload, dict):
                self._send_json(400, {"erro": "Payload JSON inválido."})
                return
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            modo_async: bool | None = None
            if (qs.get("sync") or [""])[0].lower() in {"1", "true", "yes"}:
                modo_async = False
            elif (qs.get("async") or [""])[0].lower() in {"1", "true", "yes"}:
                modo_async = True
            code, data = self.service.handle_chat(payload, async_ack=modo_async)
            self._send_json(code, data)
            return

        if path.startswith("/api/tasks/") and path.endswith("/cancel"):
            self._drain_request_body()
            tid = urllib.parse.unquote(path[len("/api/tasks/") : -len("/cancel")]).strip("/")
            code, data = self.service.cancel_task(tid)
            self._send_json(code, data)
            return

        if path == "/api/settings":
            ok_body, payload = self._read_json_body()
            if not ok_body or not isinstance(payload, dict):
                return
            self._send_json(200, self.service.update_settings(payload))
            return

        if path == "/api/screen-shield/unlock":
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            payload = {}
            if length > 0:
                ok_body, parsed_json = self._read_json_body()
                if not ok_body:
                    return
                if isinstance(parsed_json, dict):
                    payload = parsed_json
            code, data = self.service.unlock_screen_shield(payload)
            self._send_json(code, data)
            return

        if path == "/api/screen-shield/lock":
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            payload = {}
            if length > 0:
                ok_body, parsed_json = self._read_json_body()
                if not ok_body:
                    return
                if isinstance(parsed_json, dict):
                    payload = parsed_json
            code, data = self.service.lock_screen_shield(payload)
            self._send_json(code, data)
            return

        if path == "/api/stream/config":
            ok_body, payload = self._read_json_body()
            if not ok_body or not isinstance(payload, dict):
                return
            self._send_json(200, self.service.configure_stream(payload))
            return

        if path == "/api/stream/snapshot":
            payload = {}
            if int(self.headers.get("Content-Length") or 0) > 0:
                ok_body, parsed_json = self._read_json_body()
                if not ok_body:
                    return
                if isinstance(parsed_json, dict):
                    payload = parsed_json
            code, data = self.service.stream_snapshot(payload)
            self._send_json(code, data)
            return

        if path == "/api/stream/clip":
            payload = {}
            if int(self.headers.get("Content-Length") or 0) > 0:
                ok_body, parsed_json = self._read_json_body()
                if not ok_body:
                    return
                if isinstance(parsed_json, dict):
                    payload = parsed_json
            code, data = self.service.stream_clip(payload)
            self._send_json(code, data)
            return

        if path == "/api/stream/input":
            ok_body, payload = self._read_json_body()
            if not ok_body or not isinstance(payload, dict):
                return
            code, data = self.service.handle_remote_input(payload)
            self._send_json(code, data)
            return

        if path == "/api/stream/webrtc/offer":
            ok_body, payload = self._read_json_body()
            if not ok_body or not isinstance(payload, dict) or not payload.get("sdp"):
                if ok_body:
                    self._send_json(400, {"erro": "SDP ausente."})
                return
            self._send_json(
                501,
                {
                    "ok": False,
                    "webrtc": False,
                    "fallback": "/ws/stream",
                    "reason": "WebRTC requer servidor ASGI (FastAPI+Uvicorn+aiortc); usando /ws/stream.",
                },
            )
            return

        if path == "/api/voice/transcribe":
            ok_body, payload = self._read_json_body(max_bytes=20 * 1024 * 1024)
            if not ok_body or not isinstance(payload, dict):
                return
            code, data = self.service.voice_transcribe(payload)
            self._send_json(code, data)
            return

        if path == "/api/voice/command":
            ok_body, payload = self._read_json_body()
            if not ok_body or not isinstance(payload, dict):
                return
            code, data = self.service.voice_command(payload)
            self._send_json(code, data)
            return

        if path == "/api/voice/tts":
            ok_body, payload = self._read_json_body()
            if not ok_body or not isinstance(payload, dict):
                return
            code, data = self.service.voice_tts(payload)
            self._send_json(code, data)
            return

        if path == "/api/tunnel/start":
            payload = {}
            if int(self.headers.get("Content-Length") or 0) > 0:
                ok_body, parsed_json = self._read_json_body()
                if not ok_body:
                    return
                if isinstance(parsed_json, dict):
                    payload = parsed_json
            code, data = self.service.start_tunnel(payload)
            self._send_json(code, data)
            return

        if path == "/api/tunnel/stop":
            self._drain_request_body()
            code, data = self.service.stop_tunnel()
            self._send_json(code, data)
            return

        if path == "/api/schedules":
            ok_body, payload = self._read_json_body()
            if not ok_body or not isinstance(payload, dict):
                return
            code, data = self.service.create_schedule(payload)
            self._send_json(code, data)
            return

        if path.startswith("/api/schedules/") and path.endswith("/toggle"):
            sid = urllib.parse.unquote(path[len("/api/schedules/") : -len("/toggle")]).strip("/")
            payload = {}
            if int(self.headers.get("Content-Length") or 0) > 0:
                ok_body, parsed_json = self._read_json_body()
                if not ok_body:
                    return
                if isinstance(parsed_json, dict):
                    payload = parsed_json
            code, data = self.service.toggle_schedule(sid, payload)
            self._send_json(code, data)
            return

        if path.startswith("/api/schedules/") and path.endswith("/delete"):
            self._drain_request_body()
            sid = urllib.parse.unquote(path[len("/api/schedules/") : -len("/delete")]).strip("/")
            code, data = self.service.delete_schedule(sid)
            self._send_json(code, data)
            return

        if path.startswith("/api/jobs/") and path.endswith("/pause"):
            self._drain_request_body()
            jid = urllib.parse.unquote(path[len("/api/jobs/") : -len("/pause")]).strip("/")
            code, data = self.service.pause_job(jid)
            self._send_json(code, data)
            return

        if path.startswith("/api/jobs/") and path.endswith("/resume"):
            self._drain_request_body()
            jid = urllib.parse.unquote(path[len("/api/jobs/") : -len("/resume")]).strip("/")
            code, data = self.service.resume_job(jid)
            self._send_json(code, data)
            return

        if path.startswith("/api/jobs/") and path.endswith("/cancel"):
            self._drain_request_body()
            jid = urllib.parse.unquote(path[len("/api/jobs/") : -len("/cancel")]).strip("/")
            code, data = self.service.cancel_job(jid)
            self._send_json(code, data)
            return

        self._send_json(404, {"erro": "Rota não encontrada."})

    def do_PATCH(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        auth_ctx = self._auth_or_401()
        if not auth_ctx:
            return
        if path == "/api/auth/me":
            user = auth_ctx.get("user")
            if not isinstance(user, dict):
                self._send_json(403, {"erro": "Entre com uma conta para editar o perfil."})
                return
            ok_body, payload = self._read_json_body()
            if not ok_body or not isinstance(payload, dict):
                return
            try:
                updated = self.service.auth_service.update_profile(
                    str(user["id"]),
                    name=str(payload.get("name") or ""),
                )
                self._send_json(200, {"ok": True, "user": updated})
            except AuthError as exc:
                self._send_json(exc.status_code, {"ok": False, "erro": exc.message})
            return
        if path.startswith("/api/integrations/github/linked/"):
            user = auth_ctx.get("user")
            if not isinstance(user, dict):
                self._send_json(403, {"erro": "Entre com uma conta para atualizar repositórios."})
                return
            link_id = urllib.parse.unquote(path[len("/api/integrations/github/linked/") :]).strip("/")
            ok_body, payload = self._read_json_body()
            if not ok_body or not isinstance(payload, dict):
                return
            try:
                rec = self.service.repo_linker.update_linked_repo(str(user["id"]), link_id, payload)
                self._send_json(200, {"ok": True, "repo": rec})
            except AuthError as exc:
                self._send_json(exc.status_code, {"ok": False, "erro": exc.message})
            return
        if path.startswith("/api/conversations/"):
            cid = path[len("/api/conversations/") :].strip("/")
            ok_body, payload = self._read_json_body()
            if not ok_body:
                return
            if not isinstance(payload, dict):
                self._send_json(400, {"erro": "Payload JSON inválido."})
                return
            code, data = self.service.rename_conversation(cid, str(payload.get("title") or ""))
            self._send_json(code, data)
            return
        self._send_json(404, {"erro": "Rota não encontrada."})

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        auth_ctx = self._auth_or_401()
        if not auth_ctx:
            return
        if path.startswith("/api/schedules/"):
            sid = urllib.parse.unquote(path[len("/api/schedules/") :]).strip("/")
            code, data = self.service.delete_schedule(sid)
            self._send_json(code, data)
            return
        if path == "/api/conversations":
            self._send_json(200, self.service.delete_all_conversations())
            return
        if path.startswith("/api/conversations/"):
            cid = path[len("/api/conversations/") :].strip("/")
            code, data = self.service.delete_conversation(cid)
            self._send_json(code, data)
            return
        if path.startswith("/api/auth/sessions/"):
            user = auth_ctx.get("user")
            if not isinstance(user, dict):
                self._send_json(403, {"erro": "Entre com uma conta para gerenciar sessões."})
                return
            session_id = urllib.parse.unquote(path[len("/api/auth/sessions/") :]).strip("/")
            removed = self.service.auth_service.revoke_session_by_id(str(user["id"]), session_id)
            if not removed:
                self._send_json(404, {"erro": "Sessão não encontrada."})
                return
            self._send_json(200, {"ok": True, "id": session_id})
            return
        if path.startswith("/api/auth/providers/"):
            user = auth_ctx.get("user")
            if not isinstance(user, dict):
                self._send_json(403, {"erro": "Entre com uma conta para desvincular provedores."})
                return
            provider = urllib.parse.unquote(path[len("/api/auth/providers/") :]).strip("/")
            try:
                updated = self.service.auth_service.unlink_provider(str(user["id"]), provider)
                self._send_json(200, {"ok": True, "user": updated})
            except AuthError as exc:
                self._send_json(exc.status_code, {"ok": False, "erro": exc.message})
            return
        if path.startswith("/api/integrations/github/linked/"):
            user = auth_ctx.get("user")
            if not isinstance(user, dict):
                self._send_json(403, {"erro": "Entre com uma conta para desvincular repositórios."})
                return
            link_id = urllib.parse.unquote(path[len("/api/integrations/github/linked/") :]).strip("/")
            removed = self.service.repo_linker.unlink_repo(str(user["id"]), link_id)
            if not removed:
                self._send_json(404, {"erro": "Repositório vinculado não encontrado."})
                return
            self._send_json(200, {"ok": True, "id": link_id})
            return
        self._send_json(404, {"erro": "Rota não encontrada."})


class FallbackControlServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def create_fallback_server(
    config: Config | None = None,
    *,
    service: ControlPlaneService | None = None,
    host: str = "",
    port: int = -1,
    ui_dist_dir: Path | None = None,
) -> tuple[FallbackControlServer, ControlPlaneService]:
    cfg = config or get_config()
    svc = service or ControlPlaneService(cfg)

    class _BoundHandler(FallbackControlHandler):
        pass

    _BoundHandler.service = svc
    _BoundHandler.ui_dist_dir = ui_dist_dir or CONTROL_UI_DIST

    bind_host = host or cfg.inbox_host
    bind_port = cfg.inbox_port if port < 0 else port
    srv = FallbackControlServer((bind_host, bind_port), _BoundHandler)
    return srv, svc


# --------------------------------------------------------------------------- #
# Entrypoint CLI
# --------------------------------------------------------------------------- #

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Climo Control Plane Web (API + WebSocket + UI)")
    parser.add_argument("--host", default="", help="Host de bind (padrão: INBOX_HOST)")
    parser.add_argument("--port", type=int, default=-1, help="Porta de bind (padrão: INBOX_PORT / 8787)")
    parser.add_argument("--no-dispatch", action="store_true", help="Apenas enfileirar em QUEUE_DIR sem worker embutido")
    args = parser.parse_args(argv)

    config = get_config()
    setup_logging(config.logs_dir)

    if not config.inbox_token:
        print(
            "[ERRO] Defina INBOX_TOKEN no .env (string longa e aleatória) antes de iniciar "
            "o Control Plane.\n"
            "       Gere uma com: python -c \"import secrets;print(secrets.token_urlsafe(32))\""
        )
        return 2

    host = args.host or config.inbox_host
    port = args.port if args.port >= 0 else config.inbox_port
    svc = ControlPlaneService(config, auto_dispatch=not args.no_dispatch)
    if svc.auto_dispatch:
        svc.start_worker()

    print("=" * 64)
    print(f" CLIMO CONTROL PLANE v{__version__}")
    print(f" Central Web: http://{host}:{port}")
    print(f" Fila local:  {config.queue_dir}")
    print("=" * 64)

    if FASTAPI_AVAILABLE:
        try:
            import uvicorn

            app = create_app(config, service=svc)
            uvicorn.run(app, host=host, port=port, log_level="info")
            return 0
        except ImportError:
            pass

    srv, _ = create_fallback_server(config, service=svc, host=host, port=port)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[control] encerrando...")
    finally:
        svc.stop_worker()
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
