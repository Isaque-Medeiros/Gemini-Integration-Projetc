"""Orquestração multi-modelo, livro-razão de cotas (``QuotaLedger``) e failover total.

Objetivos:
- Classificar erros reais de **OpenAI**, **Gemini**, **DeepSeek** e **Ollama**
  (``429``, ``Retry-After``, ``insufficient_quota``, ``RESOURCE_EXHAUSTED``,
  ``auth``, ``model_not_found``, ``timeout``, ``network``, ``transient``).
- Persistir atomicamente estado de cota/cooldown em ``<state_dir>/model_quotas.json``.
- Percorrer **toda** a cadeia de candidatos (nuvem + Ollama local) antes de
  falhar com ``AllModelsExhaustedError``.
- Permitir tarefas multi-etapa (``planner`` → ``vision`` → ``coder`` → ``verify``)
  com ``TokenBudgetGuard`` e consolidação na telemetria de ``token_optimizer``.
- Nunca vazar chaves/tokens de API em logs, erros ou disco.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .logging_setup import get_logger

log = get_logger("model_orchestrator")

_SECRET_MASK_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_\-]{10,}\b"), "[REDACTED_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{16,}\b"), "[REDACTED_KEY]"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9\-_\.=]{10,}\b", re.IGNORECASE), "Bearer [REDACTED]"),
    (re.compile(r"(?i)(api[_-]?key|token|secret|password|senha)(\s*[:=]\s*)([^\s,;\"']{4,})"), r"\1\2[REDACTED]"),
)

_RETRY_AFTER_TEXT_RE = re.compile(
    r"(?i)(?:retry[- ]after|retry in|try again in|tente novamente em)\s*[:=]?\s*(\d+(?:\.\d+)?)\s*(ms|s|sec|secs|seconds|segundos|m|min|mins|minutes|minutos)?"
)


def sanitize_error_message(message: Any, *, max_len: int = 240) -> str:
    """Remove possíveis segredos/chaves de uma mensagem de erro antes de logar/persistir."""
    text = str(message or "").strip()
    for pat, repl in _SECRET_MASK_PATTERNS:
        text = pat.sub(repl, text)
    if len(text) > max_len:
        text = text[: max_len - 3] + "..."
    return text


def extract_retry_after_s(exc: Exception) -> float | None:
    """Extrai tempo de espera ``Retry-After`` (em segundos) de headers HTTP ou texto."""
    # 1) Header HTTP em exceções do SDK OpenAI / httpx / urllib
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None) if resp is not None else getattr(exc, "headers", None)
    if headers is not None:
        raw_hdr = None
        try:
            raw_hdr = headers.get("retry-after") or headers.get("Retry-After")
        except Exception:  # noqa: BLE001
            raw_hdr = None
        if raw_hdr is not None:
            try:
                val = float(str(raw_hdr).strip())
                if val >= 0:
                    return round(val, 2)
            except ValueError:
                pass

    # 2) Atributo direto (útil em mocks e adaptadores)
    direct = getattr(exc, "retry_after", None)
    if isinstance(direct, (int, float)) and direct >= 0:
        return round(float(direct), 2)

    # 3) Padrões em texto de erro (OpenAI, Gemini, DeepSeek)
    m = _RETRY_AFTER_TEXT_RE.search(str(exc))
    if m:
        num = float(m.group(1))
        unit = (m.group(2) or "s").lower()
        if unit == "ms":
            return round(num / 1000.0, 2)
        if unit.startswith("m"):
            return round(num * 60.0, 2)
        return round(num, 2)
    return None


def classify_llm_error(exc: Exception) -> str:
    """Classifica erro de OpenAI, Gemini, DeepSeek ou Ollama."""
    status_code = getattr(exc, "status_code", None)
    if status_code is None:
        resp = getattr(exc, "response", None)
        status_code = getattr(resp, "status_code", None)
    msg = str(exc or "").lower()

    # Cota esgotada (sem retry curto — exige cooldown longo)
    if any(
        tok in msg
        for tok in (
            "insufficient_quota",
            "insufficient balance",
            "quota exceeded",
            "billing",
            "credit balance",
            "exceeded your current quota",
            "daily limit",
            "monthly limit",
            "free tier quota",
        )
    ):
        return "quota_exhausted"

    # Rate limit / 429 / RESOURCE_EXHAUSTED
    if status_code == 429 or any(
        tok in msg
        for tok in (
            "429",
            "rate limit",
            "rate_limit",
            "too many requests",
            "resource_exhausted",
            "resource exhausted",
        )
    ):
        return "rate_limit"

    if status_code in (401, 403) or any(
        tok in msg
        for tok in ("invalid api key", "api_key_invalid", "authentication", "unauthorized", "forbidden", "401", "403")
    ):
        return "auth"

    if status_code == 404 or any(
        tok in msg
        for tok in ("model_not_found", "not_found", "not found", "does not exist", "is no longer available", "404")
    ):
        return "model_not_found"

    if isinstance(exc, TimeoutError) or any(
        tok in msg for tok in ("timeout", "timed out", "deadline", "prazo esgotado")
    ):
        return "timeout"

    if any(
        tok in msg
        for tok in (
            "connection",
            "refused",
            "unreachable",
            "name or service not known",
            "dns",
            "reset by peer",
            "network",
            "offline",
        )
    ):
        return "network"

    if status_code in (500, 502, 503, 504) or any(
        tok in msg for tok in ("overloaded", "temporarily unavailable", "503", "502", "504", "internal server error")
    ):
        return "transient"

    return "unknown"


class AllModelsExhaustedError(RuntimeError):
    """Lançada SOMENTE quando 100% dos modelos disponíveis (nuvem + local) falharam ou estão sem cota."""

    def __init__(
        self,
        message: str,
        *,
        attempts: list[dict[str, Any]] | None = None,
        next_reset_in_s: float | None = None,
    ) -> None:
        super().__init__(sanitize_error_message(message, max_len=600))
        self.attempts = list(attempts or [])
        self.next_reset_in_s = next_reset_in_s


class TokenBudgetExceededError(RuntimeError):
    """Lançada quando uma etapa excede o orçamento configurado no ``TokenBudgetGuard``."""


def _today_key(now_ts: float) -> str:
    return datetime.fromtimestamp(now_ts, tz=timezone.utc).strftime("%Y-%m-%d")


@dataclass
class ModelQuotaEntry:
    model_key: str
    provider: str
    status: str = "available"  # "available" | "cooldown" | "exhausted" | "unconfigured"
    cooldown_until: float = 0.0
    last_error_kind: str = ""
    last_retry_after_s: float | None = None
    tokens_used_today: int = 0
    requests_today: int = 0
    avg_latency_ms: float = 0.0
    consecutive_failures: int = 0
    day_key: str = ""

    def rollover_if_needed(self, now_ts: float) -> None:
        today = _today_key(now_ts)
        if self.day_key != today:
            self.day_key = today
            self.tokens_used_today = 0
            self.requests_today = 0

    def is_available(self, now_ts: float) -> bool:
        if self.status == "unconfigured":
            return False
        if self.status == "available":
            return True
        return self.cooldown_until <= now_ts

    def remaining_cooldown_s(self, now_ts: float) -> float:
        if self.status == "available" or self.cooldown_until <= now_ts:
            return 0.0
        return round(max(0.0, self.cooldown_until - now_ts), 2)

    def to_public_dict(self, now_ts: float) -> dict[str, Any]:
        self.rollover_if_needed(now_ts)
        rem = self.remaining_cooldown_s(now_ts)
        effective_status = (
            "available"
            if (self.status in {"cooldown", "exhausted"} and rem == 0.0)
            else self.status
        )
        return {
            "model_key": self.model_key,
            "provider": self.provider,
            "status": effective_status,
            "cooldown_until": round(self.cooldown_until, 2) if rem > 0 else 0.0,
            "cooldown_remaining_s": rem,
            "last_error_kind": self.last_error_kind,
            "last_retry_after_s": self.last_retry_after_s,
            "tokens_used_today": self.tokens_used_today,
            "requests_today": self.requests_today,
            "avg_latency_ms": round(self.avg_latency_ms, 1),
            "consecutive_failures": self.consecutive_failures,
        }


class QuotaLedger:
    """Livro-razão de cotas/cooldown persistido atomicamente em ``model_quotas.json``."""

    def __init__(
        self,
        path: Path | str | None = None,
        *,
        clock_fn: Callable[[], float] = time.time,
    ) -> None:
        self.path = Path(path) if path is not None else None
        self._clock = clock_fn
        self._lock = threading.RLock()
        self._entries: dict[str, ModelQuotaEntry] = {}
        self._load()

    def _load(self) -> None:
        if self.path is None or not self.path.is_file():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, Mapping):
                return
            for key, raw in data.items():
                if not isinstance(raw, Mapping):
                    continue
                self._entries[str(key)] = ModelQuotaEntry(
                    model_key=str(raw.get("model_key") or key),
                    provider=str(raw.get("provider") or "unknown"),
                    status=str(raw.get("status") or "available"),
                    cooldown_until=float(raw.get("cooldown_until") or 0.0),
                    last_error_kind=str(raw.get("last_error_kind") or ""),
                    last_retry_after_s=raw.get("last_retry_after_s"),
                    tokens_used_today=int(raw.get("tokens_used_today") or 0),
                    requests_today=int(raw.get("requests_today") or 0),
                    avg_latency_ms=float(raw.get("avg_latency_ms") or 0.0),
                    consecutive_failures=int(raw.get("consecutive_failures") or 0),
                    day_key=str(raw.get("day_key") or ""),
                )
        except Exception as exc:  # noqa: BLE001
            log.warning("Falha ao carregar model_quotas.json (%s); iniciando limpo.", sanitize_error_message(exc))

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {k: asdict(v) for k, v in self._entries.items()}
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception as exc:  # noqa: BLE001
            log.warning("Falha ao persistir model_quotas.json: %s", sanitize_error_message(exc))

    def _ensure(self, model_key: str, provider: str = "unknown") -> ModelQuotaEntry:
        key = (model_key or "").strip().lower()
        entry = self._entries.get(key)
        if entry is None:
            entry = ModelQuotaEntry(model_key=key, provider=provider, day_key=_today_key(self._clock()))
            self._entries[key] = entry
        elif provider and provider != "unknown":
            entry.provider = provider
        entry.rollover_if_needed(self._clock())
        return entry

    def is_available(self, model_key: str) -> bool:
        now = self._clock()
        with self._lock:
            entry = self._entries.get((model_key or "").strip().lower())
            if entry is None:
                return True
            if entry.is_available(now):
                if entry.status in {"cooldown", "exhausted"}:
                    entry.status = "available"
                    entry.cooldown_until = 0.0
                return True
            return False

    def remaining_cooldown_s(self, model_key: str) -> float:
        now = self._clock()
        with self._lock:
            entry = self._entries.get((model_key or "").strip().lower())
            return entry.remaining_cooldown_s(now) if entry is not None else 0.0

    def next_reset_in_s(self, keys: Sequence[str] | None = None) -> float | None:
        now = self._clock()
        with self._lock:
            target = (
                [self._entries[k.lower()] for k in keys if k.lower() in self._entries]
                if keys
                else list(self._entries.values())
            )
            waits = [e.remaining_cooldown_s(now) for e in target if e.remaining_cooldown_s(now) > 0]
            return round(min(waits), 2) if waits else None

    def mark_unconfigured(self, model_key: str, provider: str = "unknown") -> None:
        with self._lock:
            entry = self._ensure(model_key, provider)
            entry.status = "unconfigured"
            self._save()

    def record_success(
        self,
        model_key: str,
        provider: str,
        *,
        tokens: int = 0,
        latency_ms: float = 0.0,
    ) -> None:
        with self._lock:
            entry = self._ensure(model_key, provider)
            entry.status = "available"
            entry.cooldown_until = 0.0
            entry.last_error_kind = ""
            entry.consecutive_failures = 0
            entry.requests_today += 1
            entry.tokens_used_today += max(0, int(tokens))
            if latency_ms > 0:
                if entry.avg_latency_ms <= 0:
                    entry.avg_latency_ms = float(latency_ms)
                else:
                    entry.avg_latency_ms = 0.7 * entry.avg_latency_ms + 0.3 * float(latency_ms)
            self._save()

    def record_failure(
        self,
        model_key: str,
        provider: str,
        exc: Exception,
        *,
        default_rate_limit_s: float = 60.0,
        exhausted_cooldown_s: float = 3600.0,
        auth_cooldown_s: float = 1800.0,
        transient_cooldown_s: float = 15.0,
    ) -> tuple[str, float]:
        """Registra falha classificada e devolve ``(error_kind, cooldown_s)``."""
        kind = classify_llm_error(exc)
        retry_after = extract_retry_after_s(exc)
        now = self._clock()

        with self._lock:
            entry = self._ensure(model_key, provider)
            entry.consecutive_failures += 1
            entry.last_error_kind = kind
            entry.last_retry_after_s = retry_after

            if kind == "quota_exhausted":
                cd = retry_after if retry_after is not None else exhausted_cooldown_s
                entry.status = "exhausted"
            elif kind == "rate_limit":
                backoff = min(300.0, default_rate_limit_s * (1.5 ** max(0, entry.consecutive_failures - 1)))
                cd = retry_after if retry_after is not None else backoff
                entry.status = "cooldown"
            elif kind in {"auth", "model_not_found"}:
                cd = auth_cooldown_s
                entry.status = "exhausted"
            elif kind in {"network", "timeout", "transient"}:
                cd = retry_after if retry_after is not None else min(120.0, transient_cooldown_s * entry.consecutive_failures)
                entry.status = "cooldown"
            else:
                cd = min(60.0, transient_cooldown_s)
                entry.status = "cooldown"

            entry.cooldown_until = now + max(1.0, float(cd))
            self._save()
            return kind, round(float(cd), 2)

    def avg_latency_ms(self, model_key: str) -> float:
        with self._lock:
            entry = self._entries.get((model_key or "").strip().lower())
            return float(entry.avg_latency_ms) if entry is not None else 0.0

    def snapshot(self) -> dict[str, dict[str, Any]]:
        now = self._clock()
        with self._lock:
            return {k: v.to_public_dict(now) for k, v in sorted(self._entries.items())}


# --------------------------------------------------------------------------- #
# TokenBudgetGuard (orçamento por tarefa e por etapa)
# --------------------------------------------------------------------------- #

class TokenBudgetGuard:
    """Controla orçamento de tokens em fluxos multi-modelo."""

    def __init__(
        self,
        *,
        total_budget: int = 24000,
        stage_budgets: Mapping[str, int] | None = None,
    ) -> None:
        self.total_budget = max(1, int(total_budget))
        self.stage_budgets: dict[str, int] = {k: max(1, int(v)) for k, v in (stage_budgets or {}).items()}
        self.tokens_used: int = 0
        self.tokens_saved: int = 0
        self.by_stage: dict[str, int] = {}

    def check_stage(self, stage_name: str, estimated_tokens: int = 0) -> None:
        est = max(0, int(estimated_tokens))
        if self.tokens_used + est > self.total_budget:
            raise TokenBudgetExceededError(
                f"Orçamento total de tokens excedido na etapa '{stage_name}' "
                f"({self.tokens_used + est} > {self.total_budget})."
            )
        stage_limit = self.stage_budgets.get(stage_name)
        if stage_limit is not None and self.by_stage.get(stage_name, 0) + est > stage_limit:
            raise TokenBudgetExceededError(
                f"Orçamento da etapa '{stage_name}' excedido "
                f"({self.by_stage.get(stage_name, 0) + est} > {stage_limit})."
            )

    def record_usage(self, stage_name: str, tokens_used: int, *, tokens_saved: int = 0) -> None:
        used = max(0, int(tokens_used))
        saved = max(0, int(tokens_saved))
        self.tokens_used += used
        self.tokens_saved += saved
        self.by_stage[stage_name] = self.by_stage.get(stage_name, 0) + used

    def summary(self) -> dict[str, Any]:
        return {
            "total_budget": self.total_budget,
            "tokens_used": self.tokens_used,
            "tokens_saved": self.tokens_saved,
            "remaining": max(0, self.total_budget - self.tokens_used),
            "by_stage": dict(self.by_stage),
        }


# --------------------------------------------------------------------------- #
# Orquestrador Multi-Modelo com Failover Total
# --------------------------------------------------------------------------- #

@dataclass
class TaskStage:
    name: str
    capability: str  # "planner" | "fast_text" | "vision" | "coder"
    fn: Callable[[str, Mapping[str, Any]], Any]
    preferred_model: str = ""
    estimated_tokens: int = 0
    tokens_saved: int = 0


@dataclass
class MultiModelTaskResult:
    stages: list[dict[str, Any]] = field(default_factory=list)
    final_output: Any = None
    models_used: list[str] = field(default_factory=list)
    total_tokens: int = 0
    total_saved: int = 0
    failovers: int = 0


class MultiModelOrchestrator:
    """Executa chamadas e tarefas multi-etapa percorrendo toda a cadeia disponível."""

    def __init__(
        self,
        ledger: QuotaLedger,
        *,
        provider_lookup: Callable[[str], str] | None = None,
        clock_fn: Callable[[], float] = time.monotonic,
        event_emitter: Callable[[str, str, str, float | None, str], None] | None = None,
    ) -> None:
        self.ledger = ledger
        self._provider_lookup = provider_lookup or (lambda _k: "unknown")
        self._clock = clock_fn
        self._event_emitter = event_emitter

    def order_candidates(
        self,
        candidates: Sequence[str],
        *,
        preferred: str = "",
    ) -> list[str]:
        """Deduplica preservando preferência explícita e desempate por menor latência."""
        uniq: list[str] = []
        pref = (preferred or "").strip().lower()
        if pref and pref != "auto":
            uniq.append(pref)
        for c in candidates:
            ck = (c or "").strip().lower()
            if ck and ck != "auto" and ck not in uniq:
                uniq.append(ck)

        if len(uniq) <= 1:
            return uniq

        # Mantém preferência (se informada) no topo; ordena demais por latência conhecida
        head = uniq[:1] if (pref and pref != "auto") else []
        tail = uniq[len(head) :]
        tail_sorted = sorted(
            tail,
            key=lambda k: (
                0 if self.ledger.is_available(k) else 1,
                self.ledger.avg_latency_ms(k) or 99999.0,
                tail.index(k),
            ),
        )
        return head + tail_sorted

    def execute_with_failover(
        self,
        capability: str,
        preferred: str,
        fn: Callable[[str], Any],
        *,
        candidates: Sequence[str],
        token_estimator: Callable[[Any], int] | None = None,
        on_failover: Callable[[dict[str, Any]], None] | None = None,
        non_failover_exceptions: tuple[type[BaseException], ...] = (),
    ) -> tuple[Any, str, list[dict[str, Any]]]:
        """Executa ``fn(model_key)`` percorrendo **toda** a cadeia até sucesso ou esgotamento total.

        Retorna ``(resultado, model_key_usado, lista_de_failovers)``.
        """
        chain = self.order_candidates(candidates, preferred=preferred)
        if not chain:
            raise AllModelsExhaustedError(
                f"Nenhum modelo configurado para capacidade '{capability}'.",
                attempts=[],
                next_reset_in_s=None,
            )

        attempts: list[dict[str, Any]] = []
        failovers: list[dict[str, Any]] = []

        for idx, model_key in enumerate(chain):
            provider = self._provider_lookup(model_key)
            if not self.ledger.is_available(model_key):
                rem = self.ledger.remaining_cooldown_s(model_key)
                attempts.append(
                    {
                        "model": model_key,
                        "provider": provider,
                        "kind": "cooldown_skip",
                        "retry_after_s": rem,
                        "reason": f"em cooldown por {rem:.1f}s",
                    }
                )
                continue

            t0 = self._clock()
            try:
                result = fn(model_key)
                latency_ms = max(0.0, (self._clock() - t0) * 1000.0)
                tokens = int(token_estimator(result)) if token_estimator is not None else 0
                self.ledger.record_success(model_key, provider, tokens=tokens, latency_ms=latency_ms)
                return result, model_key, failovers
            except Exception as exc:  # noqa: BLE001
                if non_failover_exceptions and isinstance(exc, non_failover_exceptions):
                    raise
                kind, cooldown_s = self.ledger.record_failure(model_key, provider, exc)
                safe_reason = sanitize_error_message(exc)
                attempts.append(
                    {
                        "model": model_key,
                        "provider": provider,
                        "kind": kind,
                        "retry_after_s": cooldown_s,
                        "reason": safe_reason,
                    }
                )
                # Procura próximo candidato disponível para reportar failover limpo
                next_model = ""
                for nxt in chain[idx + 1 :]:
                    if self.ledger.is_available(nxt):
                        next_model = nxt
                        break
                fo = {
                    "from_model": model_key,
                    "to_model": next_model or "none",
                    "error_kind": kind,
                    "retry_after_s": cooldown_s,
                    "reason": safe_reason,
                }
                failovers.append(fo)
                if on_failover is not None:
                    on_failover(fo)
                if self._event_emitter is not None:
                    try:
                        self._event_emitter(model_key, next_model or "none", kind, cooldown_s, safe_reason)
                    except Exception:  # noqa: BLE001
                        pass

        next_reset = self.ledger.next_reset_in_s(chain)
        summary = ", ".join(f"{a['model']}({a['kind']})" for a in attempts)
        raise AllModelsExhaustedError(
            f"Todos os modelos falharam ou estão sem cota para '{capability}': {summary}",
            attempts=attempts,
            next_reset_in_s=next_reset,
        )

    def run_multi_model_task(
        self,
        stages: Sequence[TaskStage],
        *,
        chain_provider: Callable[[str], Sequence[str]],
        budget_guard: TokenBudgetGuard | None = None,
        on_failover: Callable[[dict[str, Any]], None] | None = None,
    ) -> MultiModelTaskResult:
        """Executa etapas encadeadas (ex.: planner → vision → coder → verify)."""
        res = MultiModelTaskResult()
        ctx: dict[str, Any] = {}

        for stage in stages:
            if budget_guard is not None:
                budget_guard.check_stage(stage.name, stage.estimated_tokens)

            candidates = list(chain_provider(stage.capability))
            out, used_model, fos = self.execute_with_failover(
                stage.capability,
                stage.preferred_model,
                lambda mk, _st=stage: _st.fn(mk, ctx),
                candidates=candidates,
                on_failover=on_failover,
            )

            stage_tokens = int(out.get("tokens_used", stage.estimated_tokens)) if isinstance(out, Mapping) else int(stage.estimated_tokens)
            stage_saved = int(out.get("tokens_saved", stage.tokens_saved)) if isinstance(out, Mapping) else int(stage.tokens_saved)

            if budget_guard is not None:
                budget_guard.record_usage(stage.name, stage_tokens, tokens_saved=stage_saved)

            # Consolida na telemetria thread-local de token_optimizer
            try:
                from .token_optimizer import registrar_etapa_multimodelo

                registrar_etapa_multimodelo(stage.name, used_model, stage_tokens, stage_saved)
            except Exception:  # noqa: BLE001
                pass

            ctx[stage.name] = out
            res.final_output = out
            res.models_used.append(used_model)
            res.total_tokens += stage_tokens
            res.total_saved += stage_saved
            res.failovers += len(fos)
            res.stages.append(
                {
                    "stage": stage.name,
                    "capability": stage.capability,
                    "model_used": used_model,
                    "tokens_used": stage_tokens,
                    "tokens_saved": stage_saved,
                    "failovers": fos,
                }
            )
        return res
