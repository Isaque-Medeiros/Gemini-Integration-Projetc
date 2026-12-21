"""Roteador rápido em memória (fast-path determinístico + cache LRU/TTL).

Elimina chamadas de LLM (400–2000 ms) em comandos triviais ou repetidos:
- **Fast-path determinístico (< 10 ms):** saudações, data/hora, status,
  print/screenshot, volume, cancelar, abrir app e lembretes simples.
- **Cache LRU+TTL (< 5 ms):** armazena ``(mensagem_normalizada, modelo)`` →
  resultado imutável (deep copy) para comandos recorrentes.
"""

from __future__ import annotations

import copy
import re
import threading
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .logging_setup import get_logger

log = get_logger("fast_router")


def normalize_intent_text(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", (text or "").strip().lower())
    sem_acentos = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    sem_pont = re.sub(r"[!?.,;:]+", " ", sem_acentos)
    return re.sub(r"\s+", " ", sem_pont).strip()


@dataclass
class FastRouteMatch:
    kind: str  # "conversation" | "order"
    response_text: str | None = None
    order_dict: dict[str, Any] | None = None
    explanation: str = ""
    source: str = "fast_path"  # "fast_path" | "cache"


class IntentCache:
    """Cache LRU + TTL thread-safe em memória para intenções repetidas."""

    def __init__(
        self,
        *,
        max_size: int = 256,
        ttl_s: float = 300.0,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_size = max(1, int(max_size))
        self.ttl_s = max(1.0, float(ttl_s))
        self._clock = clock_fn
        self._lock = threading.RLock()
        self._items: OrderedDict[str, tuple[float, FastRouteMatch]] = OrderedDict()
        self.hits: int = 0
        self.misses: int = 0

    def _make_key(self, text: str, model: str) -> str:
        return f"{(model or 'auto').strip().lower()}|{normalize_intent_text(text)}"

    def get(self, text: str, model: str = "auto") -> FastRouteMatch | None:
        key = self._make_key(text, model)
        now = self._clock()
        with self._lock:
            entry = self._items.get(key)
            if entry is None:
                self.misses += 1
                return None
            expires_at, match = entry
            if now >= expires_at:
                self._items.pop(key, None)
                self.misses += 1
                return None
            self._items.move_to_end(key)
            self.hits += 1
            return FastRouteMatch(
                kind=match.kind,
                response_text=match.response_text,
                order_dict=copy.deepcopy(match.order_dict) if match.order_dict is not None else None,
                explanation=match.explanation,
                source="cache",
            )

    def put(self, text: str, model: str, match: FastRouteMatch) -> None:
        key = self._make_key(text, model)
        expires_at = self._clock() + self.ttl_s
        stored = FastRouteMatch(
            kind=match.kind,
            response_text=match.response_text,
            order_dict=copy.deepcopy(match.order_dict) if match.order_dict is not None else None,
            explanation=match.explanation,
            source=match.source,
        )
        with self._lock:
            self._items[key] = (expires_at, stored)
            self._items.move_to_end(key)
            while len(self._items) > self.max_size:
                self._items.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "size": len(self._items),
                "hits": self.hits,
                "misses": self.misses,
                "max_size": self.max_size,
            }


_SAUDACOES_RE = re.compile(
    r"^(oi+|ola+|hey+|e ai|fala|salve|bom dia|boa tarde|boa noite|tudo bem|td bem|como vai)(\s+climo)?$"
)
_AGRADECIMENTO_RE = re.compile(r"^(obrigad[oa]|valeu|vlw|show|perfeito|otimo|muito obrigad[oa]|thanks)(\s+climo)?$")
_DESPEDIDA_RE = re.compile(r"^(tchau|ate mais|ate logo|flw|falou|boa noite climo)$")
_HORA_DATA_RE = re.compile(
    r"^(que horas sao|que horas e|qual a hora|hora atual|que dia e hoje|qual a data|data de hoje|data e hora)$"
)
_STATUS_RE = re.compile(r"^(status|status do pc|voce esta online|esta online|ta online|como voce esta|ping)$")
_CANCELAR_RE = re.compile(r"^(cancelar|cancela|parar|para tudo|abortar|aborta|stop)$")
_PRINT_RE = re.compile(r"^(tira|tirar|tire|faz|fazer)?\s*(um\s+)?(print|screenshot|captura)(\s+da\s+tela|\s+de\s+tela)?$")
_VOLUME_UP_RE = re.compile(r"^(aumenta|aumentar|sobe|subir)\s+(o\s+)?volume$")
_VOLUME_DOWN_RE = re.compile(r"^(diminui|diminuir|abaixa|abaixar|baixa|baixar)\s+(o\s+)?volume$")
_VOLUME_MUTE_RE = re.compile(r"^(silenciar|silencia|mutar|muta|sem som|tira o som|mute)$")
_ABRIR_APP_RE = re.compile(r"^(?:abre|abrir|abra|inicia|iniciar)\s+(?:o\s+|a\s+)?(.{2,40})$")
_LEMBRETE_RE = re.compile(r"^(?:me\s+)?(?:lembra|lembrar|lembre)\s+(?:de\s+)?(.{3,120})$")

_APPS_FAST = frozenset(
    {
        "bloco de notas", "notepad", "calculadora", "calc", "paint", "chrome",
        "google chrome", "edge", "firefox", "brave", "explorer", "explorador",
        "explorador de arquivos", "terminal", "powershell", "cmd", "vscode",
        "vs code", "spotify", "discord", "steam", "configuracoes", "gerenciador de tarefas",
    }
)


class FastIntentRouter:
    """Resolve intenções rápidas em < 10 ms e reaproveita decisões em cache LRU/TTL."""

    def __init__(
        self,
        *,
        max_cache_size: int = 256,
        ttl_s: float = 300.0,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cache = IntentCache(max_size=max_cache_size, ttl_s=ttl_s, clock_fn=clock_fn)
        self.fast_path_hits: int = 0
        self._lock = threading.RLock()

    def try_fast_path(self, text: str, *, modelo: str = "auto") -> FastRouteMatch | None:
        norm = normalize_intent_text(text)
        if not norm or len(norm) > 160:
            return None

        match: FastRouteMatch | None = None

        if _SAUDACOES_RE.match(norm):
            match = FastRouteMatch(
                kind="conversation",
                response_text="Oi! Estou pronto e online. O que você quer fazer agora?",
                explanation="Saudação respondida no fast-path.",
            )
        elif _AGRADECIMENTO_RE.match(norm):
            match = FastRouteMatch(
                kind="conversation",
                response_text="Por nada! Se precisar de mais alguma coisa, é só chamar.",
                explanation="Agradecimento respondido no fast-path.",
            )
        elif _DESPEDIDA_RE.match(norm):
            match = FastRouteMatch(
                kind="conversation",
                response_text="Até mais! Quando quiser, é só enviar uma mensagem.",
                explanation="Despedida respondida no fast-path.",
            )
        elif _HORA_DATA_RE.match(norm):
            agora = datetime.now().astimezone()
            match = FastRouteMatch(
                kind="conversation",
                response_text=f"Agora são {agora.strftime('%H:%M')} de {agora.strftime('%d/%m/%Y')}.",
                explanation="Data/hora respondida localmente sem LLM.",
            )
        elif _STATUS_RE.match(norm):
            match = FastRouteMatch(
                kind="conversation",
                response_text="Online e pronto para receber comandos ou conversar.",
                explanation="Status respondido no fast-path.",
            )
        elif _CANCELAR_RE.match(norm):
            match = FastRouteMatch(
                kind="conversation",
                response_text="Se houver alguma tarefa ativa, use o botão Cancelar no painel para interrompê-la imediatamente.",
                explanation="Orientação de cancelamento no fast-path.",
            )
        elif _PRINT_RE.match(norm):
            match = FastRouteMatch(
                kind="order",
                order_dict={
                    "tipo": "desktop_jarvis",
                    "instrucao": "Tirar print da tela",
                    "modelo": modelo,
                },
                explanation="Capturando print da tela (fast-path).",
            )
        elif _VOLUME_UP_RE.match(norm):
            match = FastRouteMatch(
                kind="order",
                order_dict={
                    "tipo": "desktop_jarvis",
                    "instrucao": "Aumentar o volume do sistema",
                    "modelo": modelo,
                },
                explanation="Aumentando o volume (fast-path).",
            )
        elif _VOLUME_DOWN_RE.match(norm):
            match = FastRouteMatch(
                kind="order",
                order_dict={
                    "tipo": "desktop_jarvis",
                    "instrucao": "Diminuir o volume do sistema",
                    "modelo": modelo,
                },
                explanation="Diminuindo o volume (fast-path).",
            )
        elif _VOLUME_MUTE_RE.match(norm):
            match = FastRouteMatch(
                kind="order",
                order_dict={
                    "tipo": "desktop_jarvis",
                    "instrucao": "Silenciar o volume do sistema",
                    "modelo": modelo,
                },
                explanation="Alternando mudo do sistema (fast-path).",
            )
        else:
            m_app = _ABRIR_APP_RE.match(norm)
            if m_app:
                app_name = m_app.group(1).strip()
                if app_name in _APPS_FAST:
                    match = FastRouteMatch(
                        kind="order",
                        order_dict={
                            "tipo": "desktop_jarvis",
                            "instrucao": f"Abrir {app_name}",
                            "modelo": modelo,
                        },
                        explanation=f"Abrindo '{app_name}' (fast-path).",
                    )
            else:
                m_rem = _LEMBRETE_RE.match(norm)
                if m_rem:
                    assunto = m_rem.group(1).strip()
                    match = FastRouteMatch(
                        kind="conversation",
                        response_text=f"Anotado: vou considerar o lembrete '{assunto}'. Para agendar em horário exato, diga ex.: \"me lembra em 10 minutos de {assunto}\".",
                        explanation="Lembrete simples reconhecido no fast-path.",
                    )

        if match is not None:
            with self._lock:
                self.fast_path_hits += 1
        return match

    def resolve(
        self,
        text: str,
        *,
        modelo: str = "auto",
        allow_cache: bool = True,
    ) -> FastRouteMatch | None:
        """Tenta fast-path determinístico primeiro; depois cache LRU+TTL."""
        hit = self.try_fast_path(text, modelo=modelo)
        if hit is not None:
            return hit
        if allow_cache:
            return self.cache.get(text, modelo)
        return None

    def remember(self, text: str, modelo: str, match: FastRouteMatch) -> None:
        """Guarda decisão de intenção no cache LRU+TTL."""
        if not text or len(text) > 240:
            return
        self.cache.put(text, modelo, match)

    def stats(self) -> dict[str, int]:
        st = self.cache.stats()
        with self._lock:
            st["fast_path_hits"] = self.fast_path_hits
        return st
