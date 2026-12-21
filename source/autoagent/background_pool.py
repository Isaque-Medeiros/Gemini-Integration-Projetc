"""Pool multitarefa em segundo plano com locks por recurso (Dia 5).

Permite executar múltiplas tarefas pesadas em paralelo (ex.: ``code``,
``research``, ``self_perf``, ``cpu``, ``network``) enquanto o chat responde
normalmente e tarefas que disputam a mesma tela (``screen``) ou mesmo perfil
de navegador (``browser:<perfil>``) são **serializadas automaticamente**.

Estado persistido atomicamente em ``<state_dir>/background_jobs.json`` para
sobreviver a refreshes da UI e marcar jobs interrompidos em caso de restart.
"""

from __future__ import annotations

import copy
import json
import os
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

from .intent_router import resource_lock_for_order
from .logging_setup import get_logger

log = get_logger("background_pool")

ACTIVE_STATUSES = frozenset({"queued", "running", "paused"})
FINISHED_STATUSES = frozenset({"completed", "failed", "cancelled", "interrupted"})
EXCLUSIVE_LOCK_PREFIXES = ("screen", "browser:")


def _agora_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _is_exclusive_lock(lock_key: str) -> bool:
    key = (lock_key or "general").strip().lower()
    return key == "screen" or key.startswith("browser:")


def _novo_job_id() -> str:
    return f"job_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"


class JobCancelledError(RuntimeError):
    """Exceção cooperativa levantada quando um job é cancelado."""


class JobContext:
    """Controle cooperativo entregue à função executada dentro do pool."""

    def __init__(
        self,
        job_id: str,
        pool: "BackgroundJobPool",
        cancel_event: threading.Event,
        pause_event: threading.Event,
    ) -> None:
        self.job_id = job_id
        self._pool = pool
        self._cancel_event = cancel_event
        self._pause_event = pause_event

    @property
    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    @property
    def is_paused(self) -> bool:
        return not self._pause_event.is_set()

    def check_state(self) -> None:
        """Bloqueia enquanto pausado e lança ``JobCancelledError`` se cancelado."""
        if self._cancel_event.is_set():
            raise JobCancelledError(f"Job '{self.job_id}' cancelado pelo usuário.")
        while not self._pause_event.is_set():
            if self._cancel_event.wait(timeout=0.05):
                raise JobCancelledError(f"Job '{self.job_id}' cancelado enquanto pausado.")

    def update_progress(self, progress: float, stage: str = "") -> None:
        self.check_state()
        self._pool.update_progress(self.job_id, progress, stage=stage)


class BackgroundJobPool:
    """Executor paralelo com serialização seletiva por recurso e persistência em disco."""

    def __init__(
        self,
        state_file: Path,
        *,
        max_workers: int = 3,
        event_bus: Any = None,
        max_history: int = 120,
    ) -> None:
        self.state_file = Path(state_file)
        self.max_workers = max(1, int(max_workers))
        self.event_bus = event_bus
        self.max_history = max(20, int(max_history))

        self._lock = threading.RLock()
        self._resource_locks: dict[str, threading.Lock] = {}
        self._jobs: dict[str, dict[str, Any]] = {}
        self._controls: dict[str, tuple[threading.Event, threading.Event]] = {}
        self._futures: dict[str, Future[Any]] = {}
        self._executor = ThreadPoolExecutor(
            max_workers=self.max_workers,
            thread_name_prefix="climo-bg",
        )
        self._closed = False
        self._load_and_recover()

    # -- persistência -------------------------------------------------------

    def _load_and_recover(self) -> None:
        if not self.state_file.is_file():
            return
        try:
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, list):
            return
        dirty = False
        now_iso = _agora_iso()
        with self._lock:
            for item in raw:
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                jid = str(item["id"])
                job = dict(item)
                if str(job.get("status") or "") in ACTIVE_STATUSES:
                    job["status"] = "interrupted"
                    job["stage"] = "Interrompido após reinício"
                    job["finished_at"] = now_iso
                    job["updated_at"] = now_iso
                    dirty = True
                self._jobs[jid] = job
            if dirty:
                self._persist_locked()

    def _persist_locked(self) -> None:
        itens = sorted(
            self._jobs.values(),
            key=lambda j: str(j.get("created_at") or ""),
            reverse=True,
        )[: self.max_history]
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_file.with_name(f".{self.state_file.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(itens, ensure_ascii=False, indent=2), encoding="utf-8")
            try:
                tmp.replace(self.state_file)
            except PermissionError:
                self.state_file.write_text(json.dumps(itens, ensure_ascii=False, indent=2), encoding="utf-8")
                tmp.unlink(missing_ok=True)
        except OSError:
            pass

    def _emit_job(self, job: dict[str, Any]) -> None:
        if self.event_bus is None:
            return
        try:
            self.event_bus.publish("job.updated", {"job": copy.deepcopy(job)})
        except Exception:  # noqa: BLE001
            pass

    def _get_resource_lock(self, resource_key: str) -> threading.Lock | None:
        key = (resource_key or "general").strip().lower()
        if not _is_exclusive_lock(key):
            return None
        with self._lock:
            lk = self._resource_locks.get(key)
            if lk is None:
                lk = threading.Lock()
                self._resource_locks[key] = lk
            return lk

    # -- submissão ----------------------------------------------------------

    def submit(
        self,
        title: str,
        fn: Callable[[JobContext], Any],
        *,
        job_id: str | None = None,
        task_id: str = "",
        category: str = "background",
        resource_lock: str = "general",
        conversation_id: str = "default",
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Submete um trabalho ao pool paralelo respeitando locks exclusivos."""
        with self._lock:
            if self._closed:
                raise RuntimeError("BackgroundJobPool já foi encerrado.")
            jid = (job_id or _novo_job_id()).strip()
            now_iso = _agora_iso()
            cancel_evt = threading.Event()
            pause_evt = threading.Event()
            pause_evt.set()  # começa despausado

            job: dict[str, Any] = {
                "id": jid,
                "task_id": task_id,
                "title": (title or "Tarefa em segundo plano").strip()[:120],
                "category": (category or "background").strip(),
                "resource_lock": (resource_lock or "general").strip().lower(),
                "conversation_id": (conversation_id or "default").strip(),
                "status": "queued",
                "progress": 0,
                "stage": "Na fila",
                "error": "",
                "result_summary": "",
                "created_at": now_iso,
                "updated_at": now_iso,
                "started_at": "",
                "finished_at": "",
                "exclusive_lock": _is_exclusive_lock(resource_lock),
                "metadata": dict(metadata or {}),
            }
            self._jobs[jid] = job
            self._controls[jid] = (cancel_evt, pause_evt)
            self._persist_locked()
            snap = copy.deepcopy(job)

        self._emit_job(snap)
        ctx = JobContext(jid, self, cancel_evt, pause_evt)
        fut = self._executor.submit(self._run_wrapper, jid, ctx, fn, job["resource_lock"])
        with self._lock:
            self._futures[jid] = fut
        return snap

    def _run_wrapper(
        self,
        jid: str,
        ctx: JobContext,
        fn: Callable[[JobContext], Any],
        resource_key: str,
    ) -> Any:
        res_lock = self._get_resource_lock(resource_key)
        acquired = False
        try:
            if res_lock is not None:
                with self._lock:
                    j = self._jobs.get(jid)
                    if j is not None and j["status"] == "queued":
                        j["stage"] = f"Aguardando recurso '{resource_key}'"
                        j["updated_at"] = _agora_iso()
                        self._persist_locked()
                        snap_wait = copy.deepcopy(j)
                    else:
                        snap_wait = None
                if snap_wait is not None:
                    self._emit_job(snap_wait)

                # Espera cooperativa pelo lock exclusivo (permite cancelar na espera!)
                while not acquired:
                    ctx.check_state()
                    acquired = res_lock.acquire(timeout=0.05)

            ctx.check_state()
            self._set_status(jid, "running", stage="Executando", started=True)
            result = fn(ctx)
            ctx.check_state()

            summary = ""
            if isinstance(result, str):
                summary = result[:240]
            elif isinstance(result, Mapping):
                summary = str(result.get("summary") or result.get("resumo") or "")[:240]
            self._set_status(
                jid,
                "completed",
                progress=100,
                stage="Concluído",
                result_summary=summary,
                finished=True,
            )
            return result
        except JobCancelledError as exc:
            self._set_status(jid, "cancelled", stage="Cancelado", error=str(exc)[:180], finished=True)
            return None
        except Exception as exc:  # noqa: BLE001
            log.exception("Job '%s' falhou", jid)
            self._set_status(jid, "failed", stage="Falhou", error=str(exc)[:240], finished=True)
            return None
        finally:
            if acquired and res_lock is not None:
                res_lock.release()
            with self._lock:
                self._controls.pop(jid, None)
                self._futures.pop(jid, None)

    def _set_status(
        self,
        jid: str,
        status: str,
        *,
        progress: float | None = None,
        stage: str | None = None,
        error: str | None = None,
        result_summary: str | None = None,
        started: bool = False,
        finished: bool = False,
    ) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(jid)
            if job is None:
                return None
            now_iso = _agora_iso()
            job["status"] = status
            job["updated_at"] = now_iso
            if progress is not None:
                job["progress"] = max(0, min(100, int(round(progress))))
            if stage is not None:
                job["stage"] = stage[:160]
            if error is not None:
                job["error"] = error
            if result_summary is not None:
                job["result_summary"] = result_summary
            if started and not job.get("started_at"):
                job["started_at"] = now_iso
            if finished:
                job["finished_at"] = now_iso
            self._persist_locked()
            snap = copy.deepcopy(job)
        self._emit_job(snap)
        return snap

    # -- controles & consultas ----------------------------------------------

    def update_progress(self, job_id: str, progress: float, stage: str = "") -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job["status"] in FINISHED_STATUSES:
                return None
            job["progress"] = max(0, min(100, int(round(progress))))
            if stage:
                job["stage"] = stage[:160]
            job["updated_at"] = _agora_iso()
            self._persist_locked()
            snap = copy.deepcopy(job)
        self._emit_job(snap)
        return snap

    def pause_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            ctrl = self._controls.get(job_id)
            if job is None:
                return None
            if job["status"] in FINISHED_STATUSES:
                return copy.deepcopy(job)
            if ctrl is not None:
                ctrl[1].clear()
            job["status"] = "paused"
            job["stage"] = "Pausado"
            job["updated_at"] = _agora_iso()
            self._persist_locked()
            snap = copy.deepcopy(job)
        self._emit_job(snap)
        return snap

    def resume_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            ctrl = self._controls.get(job_id)
            if job is None:
                return None
            if job["status"] in FINISHED_STATUSES:
                return copy.deepcopy(job)
            if ctrl is not None:
                ctrl[1].set()
            job["status"] = "running" if job.get("started_at") else "queued"
            job["stage"] = "Retomado"
            job["updated_at"] = _agora_iso()
            self._persist_locked()
            snap = copy.deepcopy(job)
        self._emit_job(snap)
        return snap

    def cancel_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            ctrl = self._controls.get(job_id)
            if job is None:
                return None
            if job["status"] in FINISHED_STATUSES:
                return copy.deepcopy(job)
            if ctrl is not None:
                ctrl[0].set()
                ctrl[1].set()  # acorda se estava pausado
            job["status"] = "cancelled"
            job["stage"] = "Cancelamento solicitado"
            job["updated_at"] = _agora_iso()
            if not job.get("finished_at"):
                job["finished_at"] = _agora_iso()
            self._persist_locked()
            snap = copy.deepcopy(job)
        self._emit_job(snap)
        return snap

    def list_jobs(self, *, active_only: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            itens = list(self._jobs.values())
            if active_only:
                itens = [j for j in itens if str(j.get("status") or "") in ACTIVE_STATUSES]
            itens.sort(key=lambda j: str(j.get("updated_at") or j.get("created_at") or ""), reverse=True)
            return copy.deepcopy(itens)

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            item = self._jobs.get(job_id)
            return copy.deepcopy(item) if item is not None else None

    def wait_for(self, job_id: str, timeout: float | None = None) -> dict[str, Any] | None:
        with self._lock:
            fut = self._futures.get(job_id)
        if fut is not None:
            try:
                fut.result(timeout=timeout)
            except Exception:  # noqa: BLE001
                pass
        return self.get_job(job_id)

    def wait_all(self, timeout: float = 10.0) -> None:
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            with self._lock:
                futs = list(self._futures.values())
            if not futs:
                return
            rem = max(0.01, deadline - time.monotonic())
            if time.monotonic() >= deadline:
                return
            try:
                futs[0].result(timeout=min(0.1, rem))
            except Exception:  # noqa: BLE001
                pass

    def shutdown(self, *, wait: bool = True) -> None:
        with self._lock:
            self._closed = True
        self._executor.shutdown(wait=wait)


__all__ = [
    "ACTIVE_STATUSES",
    "FINISHED_STATUSES",
    "BackgroundJobPool",
    "JobCancelledError",
    "JobContext",
    "resource_lock_for_order",
]
