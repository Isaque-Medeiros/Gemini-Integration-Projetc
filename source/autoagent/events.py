"""Barramento de eventos em tempo real e cancelamento cooperativo do Climo (Fase 5).

Conecta os motores síncronos (``Executor``, ``DesktopJarvis``, ``Browser``,
``ScreenShield`` e ``Watcher``) ao servidor WebSocket assíncrono do Control Plane
sem exigir acoplamento direto com FastAPI ou loops ``asyncio``.

Eventos emitidos:
  * ``task.queued``
  * ``task.started``
  * ``task.step``
  * ``task.completed``
  * ``task.failed``
  * ``screen.shield_changed``
"""

from __future__ import annotations

import asyncio
import copy
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

EVENT_TYPES = frozenset(
    {
        "task.queued",
        "task.started",
        "task.step",
        "task.completed",
        "task.failed",
        "screen.shield_changed",
    }
)


class CancelledTaskError(RuntimeError):
    """Levantada quando uma tarefa em execução recebe pedido de cancelamento."""

    status = "ERRO"


def engine_label_for_tipo(tipo: str, extra: str = "") -> str:
    """Mapeia o ``tipo`` da ordem para o rótulo de motor exibido na UI."""
    t = (tipo or "").strip().lower()
    if extra == "fast_path":
        return "Fast-Path"
    mapping = {
        "browser": "Browser v2",
        "desktop_jarvis": "Desktop Jarvis",
        "codigo": "Coding Engine",
        "hibrido": "Hybrid Engine",
        "system_shell": "System Shell",
        "captura_midia": "Media Capture",
        "system_guardian": "System Guardian",
        "gerenciar_contas_google": "Google Accounts",
        "pc_assistant": "PC Assistant",
        "agendamento": "Scheduler",
        "script_local": "Fast-Path",
        "whatsapp_direto": "Fast-Path",
        "docx_e_whatsapp": "Fast-Path",
    }
    return mapping.get(t, tipo or "Climo")


def _agora_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _sanitize_artifact_ref(item: str) -> dict[str, str]:
    nome = Path(str(item)).name if item else ""
    ext = Path(nome).suffix.lower()
    if ext in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
        kind = "image"
    elif ext in {".mp4", ".webm", ".mov"}:
        kind = "video"
    elif ext in {".md", ".txt", ".log", ".json"}:
        kind = "report"
    else:
        kind = "artifact"
    return {
        "name": nome or str(item),
        "kind": kind,
        "url": f"/api/media/{nome}" if nome and ext in {".png", ".jpg", ".jpeg", ".webp", ".mp4", ".webm", ".md"} else "",
    }


class EventBus:
    """Barramento em memória thread-safe com ponte para assinantes ``asyncio``."""

    def __init__(self, history_limit: int = 400) -> None:
        self._lock = threading.RLock()
        self._history: deque[dict[str, Any]] = deque(maxlen=max(50, history_limit))
        self._sync_subs: set[Callable[[dict[str, Any]], None]] = set()
        self._async_subs: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]] = set()
        self._tasks: dict[str, dict[str, Any]] = {}
        self._cancelled: dict[str, str] = {}
        self._seq = 0

    # -- cancelamento cooperativo -------------------------------------------

    def request_cancel(self, task_id: str, reason: str = "Cancelado pelo usuário") -> bool:
        tid = (task_id or "").strip()
        if not tid:
            return False
        with self._lock:
            self._cancelled[tid] = reason.strip() or "Cancelado pelo usuário"
            task = self._tasks.get(tid)
            if task is not None and task.get("state") in {"queued", "running"}:
                task["cancel_requested"] = True
                task["cancel_reason"] = self._cancelled[tid]
        return True

    def is_cancelled(self, task_id: str | None) -> bool:
        tid = (task_id or "").strip()
        if not tid:
            return False
        with self._lock:
            return tid in self._cancelled

    def cancel_reason(self, task_id: str | None) -> str:
        tid = (task_id or "").strip()
        if not tid:
            return ""
        with self._lock:
            return self._cancelled.get(tid, "")

    def clear_cancel(self, task_id: str | None) -> None:
        tid = (task_id or "").strip()
        if not tid:
            return
        with self._lock:
            self._cancelled.pop(tid, None)

    def check_cancelled(self, task_id: str | None) -> None:
        tid = (task_id or "").strip()
        if not tid:
            return
        motivo = self.cancel_reason(tid)
        if motivo or self.is_cancelled(tid):
            raise CancelledTaskError(f"Tarefa '{tid}' cancelada: {motivo or 'interrupção solicitada'}.")

    # -- assinaturas --------------------------------------------------------

    def subscribe(self, callback: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            self._sync_subs.add(callback)

    def unsubscribe(self, callback: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            self._sync_subs.discard(callback)

    def subscribe_async(
        self,
        loop: asyncio.AbstractEventLoop,
        maxsize: int = 200,
    ) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=maxsize)
        with self._lock:
            self._async_subs.add((loop, q))
        return q

    def unsubscribe_async(
        self,
        loop: asyncio.AbstractEventLoop,
        q: asyncio.Queue[dict[str, Any]],
    ) -> None:
        with self._lock:
            self._async_subs.discard((loop, q))

    # -- publicação e estado ------------------------------------------------

    def publish(self, event_type: str, data: Mapping[str, Any] | None = None) -> dict[str, Any]:
        payload = dict(data or {})
        with self._lock:
            self._seq += 1
            event: dict[str, Any] = {
                "seq": self._seq,
                "type": event_type,
                "timestamp": _agora_iso(),
                "ts": time.time(),
                "data": payload,
            }
            self._history.append(event)
            self._update_task_state_locked(event_type, payload, event["timestamp"])
            sync_subs = list(self._sync_subs)
            async_subs = list(self._async_subs)

        for cb in sync_subs:
            try:
                cb(copy.deepcopy(event))
            except Exception:  # noqa: BLE001
                pass

        for loop, q in async_subs:
            try:
                if loop.is_closed():
                    self.unsubscribe_async(loop, q)
                    continue

                def _push(target_q: asyncio.Queue[dict[str, Any]] = q, item: dict[str, Any] = event) -> None:
                    if target_q.full():
                        try:
                            target_q.get_nowait()
                        except asyncio.QueueEmpty:
                            pass
                    try:
                        target_q.put_nowait(item)
                    except asyncio.QueueFull:
                        pass

                loop.call_soon_threadsafe(_push)
            except Exception:  # noqa: BLE001
                pass

        return event

    def _update_task_state_locked(self, event_type: str, data: dict[str, Any], ts_iso: str) -> None:
        tid = str(data.get("id") or "").strip()
        if not tid or not event_type.startswith("task."):
            return

        atual = self._tasks.get(tid)
        if atual is None:
            atual = {
                "id": tid,
                "tipo": str(data.get("tipo") or ""),
                "modelo": str(data.get("modelo") or ""),
                "engine": str(data.get("engine") or engine_label_for_tipo(str(data.get("tipo") or ""))),
                "state": "queued",
                "status": "NA_FILA",
                "resumo": str(data.get("resumo") or ""),
                "sumario": "",
                "erro": "",
                "detalhes": "",
                "duracao_s": 0.0,
                "criado_em": ts_iso,
                "atualizado_em": ts_iso,
                "steps": [],
                "artefatos": [],
                "media": [],
                "tokens": {},
                "cancel_requested": tid in self._cancelled,
            }
            self._tasks[tid] = atual

        atual["atualizado_em"] = ts_iso
        if data.get("tipo"):
            atual["tipo"] = str(data["tipo"])
        if data.get("modelo"):
            atual["modelo"] = str(data["modelo"])
        if data.get("engine"):
            atual["engine"] = str(data["engine"])

        if event_type == "task.queued":
            atual["state"] = "queued"
            atual["status"] = "NA_FILA"
            if data.get("resumo"):
                atual["resumo"] = str(data["resumo"])
        elif event_type == "task.started":
            atual["state"] = "running"
            atual["status"] = "EXECUTANDO"
            atual["inicio"] = ts_iso
        elif event_type == "task.step":
            atual["state"] = "running"
            atual["status"] = "EXECUTANDO"
            step_item = {
                "step": int(data.get("step") or len(atual["steps"]) + 1),
                "total_steps": int(data.get("total_steps") or 0),
                "acao": str(data.get("acao") or ""),
                "alvo": str(data.get("alvo") or ""),
                "modelo": str(data.get("modelo") or atual.get("modelo") or ""),
                "engine": str(data.get("engine") or atual.get("engine") or ""),
                "resultado": str(data.get("resultado") or ""),
                "motivo": str(data.get("motivo") or ""),
                "thumbnail": str(data.get("thumbnail") or ""),
                "timestamp": ts_iso,
            }
            steps = atual["steps"]
            steps.append(step_item)
            if len(steps) > 120:
                del steps[:-120]
        elif event_type in {"task.completed", "task.failed"}:
            status = str(data.get("status") or ("SUCESSO" if event_type == "task.completed" else "ERRO"))
            atual["state"] = "completed" if event_type == "task.completed" else "failed"
            atual["status"] = status
            atual["fim"] = ts_iso
            atual["duracao_s"] = float(data.get("duracao_s") or 0.0)
            atual["sumario"] = str(data.get("sumario") or "")
            atual["erro"] = str(data.get("erro") or "")
            atual["detalhes"] = str(data.get("detalhes") or "")
            if isinstance(data.get("tokens"), Mapping):
                atual["tokens"] = dict(data["tokens"])
            if isinstance(data.get("artefatos"), list):
                arts = [str(a) for a in data["artefatos"]]
                atual["artefatos"] = arts
                atual["media"] = [_sanitize_artifact_ref(a) for a in arts]

        # Limite de tarefas em memória para longa execução 24/7
        if len(self._tasks) > 300:
            mais_antigos = sorted(
                self._tasks.items(),
                key=lambda kv: str(kv[1].get("atualizado_em") or ""),
            )[:50]
            for old_id, _ in mais_antigos:
                self._tasks.pop(old_id, None)

    # -- helpers semânticos -------------------------------------------------

    def emit_queued(
        self,
        task_id: str,
        *,
        tipo: str = "",
        modelo: str = "",
        resumo: str = "",
        source: str = "queue",
    ) -> dict[str, Any]:
        return self.publish(
            "task.queued",
            {
                "id": task_id,
                "tipo": tipo,
                "modelo": modelo,
                "engine": engine_label_for_tipo(tipo),
                "resumo": resumo,
                "source": source,
            },
        )

    def emit_started(
        self,
        task_id: str,
        *,
        tipo: str,
        modelo: str,
        engine: str = "",
        tentativa: int = 1,
    ) -> dict[str, Any]:
        return self.publish(
            "task.started",
            {
                "id": task_id,
                "tipo": tipo,
                "modelo": modelo,
                "engine": engine or engine_label_for_tipo(tipo),
                "tentativa": tentativa,
            },
        )

    def emit_step(
        self,
        task_id: str,
        *,
        step: int,
        acao: str,
        modelo: str = "",
        engine: str = "",
        alvo: str = "",
        resultado: str = "",
        motivo: str = "",
        total_steps: int = 0,
        thumbnail: str = "",
    ) -> dict[str, Any]:
        thumb_url = ""
        if thumbnail:
            name = Path(str(thumbnail)).name
            thumb_url = thumbnail if str(thumbnail).startswith("/api/media/") else (f"/api/media/{name}" if name else "")
        return self.publish(
            "task.step",
            {
                "id": task_id,
                "step": int(step),
                "total_steps": int(total_steps),
                "acao": str(acao),
                "alvo": str(alvo)[:160],
                "modelo": str(modelo),
                "engine": str(engine),
                "resultado": str(resultado)[:260],
                "motivo": str(motivo)[:180],
                "thumbnail": thumb_url,
            },
        )

    def emit_finished(
        self,
        task_id: str,
        *,
        tipo: str,
        status: str,
        modelo: str,
        duracao_s: float,
        sumario: str = "",
        erro: str = "",
        detalhes: str = "",
        artefatos: list[str] | None = None,
        tokens: Mapping[str, Any] | None = None,
        engine: str = "",
    ) -> dict[str, Any]:
        ev_type = "task.completed" if status == "SUCESSO" else "task.failed"
        arts = [str(a) for a in (artefatos or [])]
        return self.publish(
            ev_type,
            {
                "id": task_id,
                "tipo": tipo,
                "status": status,
                "modelo": modelo,
                "engine": engine or engine_label_for_tipo(tipo),
                "duracao_s": duracao_s,
                "sumario": sumario,
                "erro": erro,
                "detalhes": detalhes[:6000] if detalhes else "",
                "artefatos": arts,
                "media": [_sanitize_artifact_ref(a) for a in arts],
                "tokens": dict(tokens or {}),
            },
        )

    def emit_shield_changed(self, state: Mapping[str, Any]) -> dict[str, Any]:
        clean = {
            k: v
            for k, v in state.items()
            if k not in {"pin_hash", "salt"}
        }
        return self.publish("screen.shield_changed", clean)

    def emit_model_failover(
        self,
        *,
        from_model: str,
        to_model: str,
        error_kind: str,
        retry_after_s: float | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        return self.publish(
            "model.failover",
            {
                "from_model": str(from_model),
                "to_model": str(to_model),
                "error_kind": str(error_kind),
                "retry_after_s": retry_after_s,
                "reason": str(reason)[:200],
            },
        )

    def emit_chat_delta(
        self,
        *,
        conversation_id: str,
        message_id: str,
        delta: str,
        index: int = 0,
        first_token_ms: float | None = None,
    ) -> dict[str, Any]:
        return self.publish(
            "chat.delta",
            {
                "conversation_id": str(conversation_id),
                "message_id": str(message_id),
                "delta": str(delta),
                "index": int(index),
                "first_token_ms": round(float(first_token_ms), 2) if first_token_ms is not None else None,
            },
        )

    def emit_chat_completed(
        self,
        *,
        conversation_id: str,
        message: Mapping[str, Any],
        ack_ms: float | None = None,
        first_token_ms: float | None = None,
        total_ms: float | None = None,
        requires_confirmation: bool = False,
        task_id: str = "",
    ) -> dict[str, Any]:
        return self.publish(
            "chat.completed",
            {
                "conversation_id": str(conversation_id),
                "message_id": str(message.get("id") or ""),
                "message": copy.deepcopy(dict(message)),
                "requires_confirmation": bool(requires_confirmation),
                "task_id": str(task_id or message.get("task_id") or ""),
                "ack_ms": round(float(ack_ms), 2) if ack_ms is not None else None,
                "first_token_ms": round(float(first_token_ms), 2) if first_token_ms is not None else None,
                "total_ms": round(float(total_ms), 2) if total_ms is not None else None,
            },
        )

    # -- consultas ----------------------------------------------------------

    def recent_events(self, limit: int = 80) -> list[dict[str, Any]]:
        with self._lock:
            itens = list(self._history)
        if limit > 0:
            itens = itens[-limit:]
        return copy.deepcopy(itens)

    def list_tasks(self) -> list[dict[str, Any]]:
        with self._lock:
            itens = list(self._tasks.values())
        itens.sort(key=lambda t: str(t.get("atualizado_em") or ""), reverse=True)
        return copy.deepcopy(itens)

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            item = self._tasks.get((task_id or "").strip())
            return copy.deepcopy(item) if item is not None else None


_default_bus = EventBus()


def get_event_bus() -> EventBus:
    """Retorna o barramento global em memória do processo."""
    return _default_bus


def request_cancel(task_id: str, reason: str = "Cancelado pelo usuário") -> bool:
    return _default_bus.request_cancel(task_id, reason=reason)


def is_cancelled(task_id: str | None) -> bool:
    return _default_bus.is_cancelled(task_id)


def clear_cancel(task_id: str | None) -> None:
    _default_bus.clear_cancel(task_id)


def check_cancelled(task_id: str | None) -> None:
    _default_bus.check_cancelled(task_id)
