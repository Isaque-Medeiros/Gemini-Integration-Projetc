"""Agendador persistente e automação temporal do Climo.

Permite criar, listar, pausar, retomar e remover tarefas agendadas ou lembretes:
- ``once``: dispara após ``delay_s`` segundos ou em ``run_at_iso``;
- ``interval``: recorrente a cada ``interval_s`` segundos (>= 60 s);
- ``daily``: recorrente todos os dias no horário ``HH:MM`` (fuso local).

Os agendamentos ficam persistidos de forma atômica em ``<state_dir>/schedules.json``.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import threading
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Any

from .config import Config
from .logging_setup import get_logger
from .schemas import Order, OrderValidationError

log = get_logger("scheduler")

_RE_DAILY = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


class SchedulerError(RuntimeError):
    """Erro operacional ao gerenciar agendamentos."""


def _now_local() -> datetime:
    return datetime.now().astimezone()


def _parse_iso(raw: str) -> datetime | None:
    txt = (raw or "").strip()
    if not txt:
        return None
    try:
        dt = datetime.fromisoformat(txt)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_now_local().tzinfo)
        return dt
    except ValueError:
        return None


def _compute_daily_next(daily_time: str, now: datetime) -> datetime:
    m = _RE_DAILY.match((daily_time or "").strip())
    if not m:
        raise SchedulerError(f"Horário diário inválido: {daily_time!r}. Use 'HH:MM'.")
    hh, mm = int(m.group(1)), int(m.group(2))
    alvo = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if alvo <= now:
        alvo += timedelta(days=1)
    return alvo


class SchedulerService:
    """Gerenciador thread-safe de agendamentos persistentes em JSON."""

    def __init__(
        self,
        config: Config,
        *,
        enqueue_callback: Callable[[dict[str, Any], str], Any] | None = None,
    ) -> None:
        self.config = config
        self.enqueue_callback = enqueue_callback
        self._path = config.state_dir / "schedules.json"
        self._lock = threading.RLock()

    def _read_all(self) -> list[dict[str, Any]]:
        if not self._path.exists():
            return []
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                return [item for item in raw if isinstance(item, dict)]
        except (OSError, json.JSONDecodeError):
            log.warning("Falha ao ler %s; reiniciando lista em memória.", self._path)
        return []

    def _write_all(self, items: list[dict[str, Any]]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self._path)

    def list_schedules(self) -> list[dict[str, Any]]:
        with self._lock:
            items = self._read_all()
        items.sort(key=lambda x: (not bool(x.get("enabled", True)), str(x.get("next_run_iso") or "9999")))
        return items

    def get_schedule(self, schedule_id: str) -> dict[str, Any] | None:
        sid = (schedule_id or "").strip()
        if not sid:
            return None
        with self._lock:
            for item in self._read_all():
                if item.get("id") == sid:
                    return dict(item)
        return None

    def create_schedule(
        self,
        *,
        nome: str = "",
        trigger_type: str = "once",
        delay_s: int = 0,
        interval_s: int = 0,
        daily_time: str = "",
        run_at_iso: str = "",
        order_payload: Mapping[str, Any],
        enabled: bool = True,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if not isinstance(order_payload, Mapping):
            raise SchedulerError("Campo 'ordem_agendada' deve ser um objeto JSON.")

        payload = dict(order_payload)
        if not payload.get("id"):
            payload["id"] = f"sched_tpl_{secrets.token_hex(4)}"

        # Evita recursão infinita de agendamento dentro de agendamento sem intenção
        if str(payload.get("tipo") or "").lower() == "agendamento":
            raise SchedulerError("Uma tarefa agendada não pode agendar outra tarefa 'agendamento'.")

        try:
            Order.parse(payload)
        except OrderValidationError as exc:
            raise SchedulerError("Ordem agendada inválida: " + "; ".join(exc.erros)) from exc

        ref_now = now or _now_local()
        ttype = (trigger_type or "once").strip().lower()
        if ttype not in {"once", "interval", "daily"}:
            raise SchedulerError(f"trigger_type inválido: {ttype!r}. Use 'once', 'interval' ou 'daily'.")

        if ttype == "once":
            if run_at_iso:
                dt = _parse_iso(run_at_iso)
                if dt is None:
                    raise SchedulerError(f"Data/hora ISO inválida: {run_at_iso!r}.")
                next_dt = dt
            else:
                delay = max(1, int(delay_s or 60))
                next_dt = ref_now + timedelta(seconds=delay)
        elif ttype == "interval":
            ival = int(interval_s or 0)
            if ival < 60:
                raise SchedulerError("Para trigger_type='interval', interval_s mínimo é 60 segundos.")
            next_dt = ref_now + timedelta(seconds=ival)
        else:
            next_dt = _compute_daily_next(daily_time, ref_now)

        sid = f"sch_{ref_now:%Y%m%d_%H%M%S}_{secrets.token_hex(3)}"
        entry: dict[str, Any] = {
            "id": sid,
            "nome": (nome or payload.get("instrucao") or payload.get("titulo_doc") or payload.get("tipo") or sid)[:100],
            "trigger_type": ttype,
            "delay_s": int(delay_s or 0),
            "interval_s": int(interval_s or 0),
            "daily_time": (daily_time or "").strip(),
            "enabled": bool(enabled),
            "created_at": ref_now.isoformat(timespec="seconds"),
            "next_run_iso": next_dt.isoformat(timespec="seconds"),
            "last_run_iso": "",
            "last_order_id": "",
            "run_count": 0,
            "order_payload": payload,
        }

        with self._lock:
            items = self._read_all()
            items.append(entry)
            self._write_all(items)
        return entry

    def delete_schedule(self, schedule_id: str) -> bool:
        sid = (schedule_id or "").strip()
        with self._lock:
            items = self._read_all()
            novo = [x for x in items if x.get("id") != sid]
            if len(novo) == len(items):
                return False
            self._write_all(novo)
            return True

    def toggle_schedule(self, schedule_id: str, *, enabled: bool | None = None, now: datetime | None = None) -> dict[str, Any] | None:
        sid = (schedule_id or "").strip()
        ref_now = now or _now_local()
        with self._lock:
            items = self._read_all()
            for item in items:
                if item.get("id") == sid:
                    novo_estado = (not bool(item.get("enabled", True))) if enabled is None else bool(enabled)
                    item["enabled"] = novo_estado
                    if novo_estado:
                        ttype = str(item.get("trigger_type") or "once")
                        if ttype == "daily" and item.get("daily_time"):
                            item["next_run_iso"] = _compute_daily_next(str(item["daily_time"]), ref_now).isoformat(timespec="seconds")
                        elif ttype == "interval":
                            ival = max(60, int(item.get("interval_s") or 60))
                            item["next_run_iso"] = (ref_now + timedelta(seconds=ival)).isoformat(timespec="seconds")
                    self._write_all(items)
                    return dict(item)
        return None

    def due_tick(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """Verifica e dispara agendamentos vencidos. Retorna lista de execuções iniciadas."""
        ref_now = now or _now_local()
        disparados: list[dict[str, Any]] = []

        with self._lock:
            items = self._read_all()
            mudou = False
            for item in items:
                if not item.get("enabled", True):
                    continue
                next_dt = _parse_iso(str(item.get("next_run_iso") or ""))
                if next_dt is None or next_dt > ref_now:
                    continue

                base_payload = dict(item.get("order_payload") or {})
                exec_id = f"{item['id']}_{int(item.get('run_count') or 0) + 1}_{secrets.token_hex(2)}"
                base_payload["id"] = exec_id
                base_payload["criado_em"] = ref_now.isoformat(timespec="seconds")

                item["last_run_iso"] = ref_now.isoformat(timespec="seconds")
                item["last_order_id"] = exec_id
                item["run_count"] = int(item.get("run_count") or 0) + 1

                ttype = str(item.get("trigger_type") or "once")
                if ttype == "interval":
                    ival = max(60, int(item.get("interval_s") or 60))
                    item["next_run_iso"] = (ref_now + timedelta(seconds=ival)).isoformat(timespec="seconds")
                elif ttype == "daily" and item.get("daily_time"):
                    item["next_run_iso"] = _compute_daily_next(str(item["daily_time"]), ref_now).isoformat(timespec="seconds")
                else:
                    item["enabled"] = False
                    item["next_run_iso"] = ""

                mudou = True
                disparados.append({"schedule_id": item["id"], "order": base_payload, "nome": item.get("nome", "")})

            if mudou:
                self._write_all(items)

        if self.enqueue_callback is not None:
            for disp in disparados:
                try:
                    self.enqueue_callback(disp["order"], f"scheduler:{disp['schedule_id']}")
                except Exception as exc:  # noqa: BLE001
                    log.exception("Falha ao enfileirar ordem agendada %s: %s", disp["schedule_id"], exc)

        return disparados


def listar_tarefas_windows(filtro: str = "Climo") -> list[dict[str, str]]:
    """Consulta o Agendador de Tarefas do Windows (``schtasks``) em modo somente leitura."""
    if os.name != "nt":
        return []
    proc = subprocess.run(
        ["schtasks", "/Query", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
        check=False,
    )
    if proc.returncode != 0:
        return []
    alvo = (filtro or "").lower()
    saida: list[dict[str, str]] = []
    for linha in proc.stdout.splitlines():
        partes = [p.strip('"') for p in linha.split('","')]
        if len(partes) >= 3:
            nome, prox, status = partes[0], partes[1], partes[2]
            if not alvo or alvo in nome.lower():
                saida.append({"nome": nome, "proxima_execucao": prox, "status": status})
        if len(saida) >= 40:
            break
    return saida


def executar_agendamento(ordem: Order, config: Config) -> tuple[str, list[str]]:
    """Engine de execução de ordens ``agendamento`` (zero-token)."""
    svc = SchedulerService(config)
    acao = (ordem.acao or "listar").strip().lower()
    params = dict(getattr(ordem, "parametros", {}) or {})

    if acao == "listar":
        itens = svc.list_schedules()
        if not itens:
            return "Nenhum agendamento cadastrado no momento.", []
        linhas = [f"Agendamentos ({len(itens)}):"]
        for it in itens:
            st = "ATIVO" if it.get("enabled") else "PAUSADO"
            prox = it.get("next_run_iso") or "(concluído)"
            linhas.append(f"- [{it['id']}] {it['nome']} | {it['trigger_type']} | {st} | próx: {prox} | execuções: {it.get('run_count', 0)}")
        return "\n".join(linhas), []

    if acao == "criar":
        if ordem.dry_run:
            return f"[DRY-RUN] Criaria agendamento ({ordem.trigger_type or 'once'}) para: {ordem.instrucao or ordem.titulo_doc}", []
        ordem_ag = getattr(ordem, "ordem_agendada", None) or params.get("ordem_agendada")
        if not isinstance(ordem_ag, Mapping) or not ordem_ag:
            # Se o usuário pediu um lembrete ou comando simples, cria uma notificação toast / desktop por padrão
            texto_lembrete = ordem.mensagem or ordem.instrucao or "Lembrete do Climo"
            ordem_ag = {
                "id": f"rem_{secrets.token_hex(4)}",
                "tipo": "pc_assistant",
                "acao": "notificar_toast",
                "titulo_doc": ordem.titulo_doc or "Lembrete Climo",
                "mensagem": texto_lembrete,
                "modelo": ordem.modelo or "auto",
            }
        criado = svc.create_schedule(
            nome=str(params.get("nome") or ordem.titulo_doc or ordem.instrucao or "Agendamento Climo"),
            trigger_type=str(getattr(ordem, "trigger_type", "") or params.get("trigger_type") or "once"),
            delay_s=int(getattr(ordem, "delay_s", 0) or params.get("delay_s") or 0),
            interval_s=int(getattr(ordem, "interval_s", 0) or params.get("interval_s") or 0),
            daily_time=str(getattr(ordem, "daily_time", "") or params.get("daily_time") or ""),
            run_at_iso=str(params.get("run_at_iso") or ""),
            order_payload=ordem_ag,
        )
        return json.dumps(criado, ensure_ascii=False, indent=2), []

    if acao == "remover":
        sid = str(getattr(ordem, "schedule_id", "") or ordem.alvo or params.get("schedule_id") or "").strip()
        if not sid:
            raise SchedulerError("Informe 'schedule_id' para remover o agendamento.")
        ok = svc.delete_schedule(sid)
        return (f"Agendamento {sid} removido." if ok else f"Agendamento {sid} não encontrado."), []

    if acao in {"pausar", "retomar"}:
        sid = str(getattr(ordem, "schedule_id", "") or ordem.alvo or params.get("schedule_id") or "").strip()
        if not sid:
            raise SchedulerError(f"Informe 'schedule_id' para {acao} o agendamento.")
        atualizado = svc.toggle_schedule(sid, enabled=(acao == "retomar"))
        if atualizado is None:
            return f"Agendamento {sid} não encontrado.", []
        return json.dumps(atualizado, ensure_ascii=False, indent=2), []

    raise SchedulerError(f"Ação de agendamento desconhecida: {acao!r}")


__all__ = [
    "SchedulerError",
    "SchedulerService",
    "executar_agendamento",
    "listar_tarefas_windows",
]
