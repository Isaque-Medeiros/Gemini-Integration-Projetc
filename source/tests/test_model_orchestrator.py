"""Testes unitários do Dia 3 (QuotaLedger, failover total e orquestração multi-modelo)."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from autoagent.events import get_event_bus
from autoagent.llm import LLMClient
from autoagent.model_orchestrator import (
    AllModelsExhaustedError,
    MultiModelOrchestrator,
    QuotaLedger,
    TaskStage,
    TokenBudgetExceededError,
    TokenBudgetGuard,
    classify_llm_error,
    extract_retry_after_s,
    sanitize_error_message,
)
from autoagent.token_optimizer import obter_telemetria, zerar_telemetria


class _FakeRateLimitError(RuntimeError):
    def __init__(self, msg: str, *, status_code: int = 429, headers: dict | None = None) -> None:
        super().__init__(msg)
        self.status_code = status_code
        self.response = SimpleNamespace(status_code=status_code, headers=headers or {})


def test_classify_errors_and_retry_after_and_sanitization() -> None:
    e429 = _FakeRateLimitError("Too many requests", status_code=429, headers={"Retry-After": "45"})
    assert classify_llm_error(e429) == "rate_limit"
    assert extract_retry_after_s(e429) == 45.0

    egem = RuntimeError("429 RESOURCE_EXHAUSTED: Please retry in 12.5s")
    assert classify_llm_error(egem) == "rate_limit"
    assert extract_retry_after_s(egem) == 12.5

    eoai = RuntimeError("insufficient_quota: You exceeded your current quota")
    assert classify_llm_error(eoai) == "quota_exhausted"

    eds = RuntimeError("Insufficient Balance sk-1234567890abcdefghij")
    assert classify_llm_error(eds) == "quota_exhausted"
    sanitized = sanitize_error_message(eds)
    assert "sk-1234567890abcdefghij" not in sanitized

    assert classify_llm_error(RuntimeError("Connection refused")) == "network"
    assert classify_llm_error(TimeoutError("timed out")) == "timeout"
    assert classify_llm_error(RuntimeError("401 invalid api key AIzaSyAbCdEfGhIjKlMnOpQrSt")) == "auth"
    assert classify_llm_error(RuntimeError("404 model_not_found")) == "model_not_found"


def test_failover_chain_429_then_quota_then_success() -> None:
    now = [1_700_000_000.0]
    with tempfile.TemporaryDirectory() as tmp:
        ledger_path = Path(tmp) / "model_quotas.json"
        ledger = QuotaLedger(ledger_path, clock_fn=lambda: now[0])
        failover_events: list[dict] = []

        orch = MultiModelOrchestrator(
            ledger,
            provider_lookup=lambda k: {"m1": "openai-cloud", "m2": "gemini", "m3": "ollama"}.get(k, "unknown"),
            event_emitter=lambda frm, to, kind, retry_s, reason: failover_events.append(
                {"from": frm, "to": to, "kind": kind, "retry_after_s": retry_s, "reason": reason}
            ),
        )

        called: list[str] = []

        def fake_call(model_key: str) -> str:
            called.append(model_key)
            if model_key == "m1":
                raise _FakeRateLimitError("Rate limit sk-secretsecretsecret", headers={"Retry-After": "45"})
            if model_key == "m2":
                raise RuntimeError("insufficient_quota on gemini")
            return f"ok:{model_key}"

        result, used, fos = orch.execute_with_failover(
            "planner",
            "",
            fake_call,
            candidates=["m1", "m2", "m3"],
            token_estimator=lambda _r: 120,
        )
        assert result == "ok:m3"
        assert used == "m3"
        assert called == ["m1", "m2", "m3"]
        assert len(fos) == 2
        assert fos[0]["error_kind"] == "rate_limit"
        assert fos[0]["retry_after_s"] == 45.0
        assert fos[1]["error_kind"] == "quota_exhausted"
        assert "sk-secretsecretsecret" not in fos[0]["reason"]
        assert len(failover_events) == 2

        # Verifica persistência atômica e sobrevivência ao recriar QuotaLedger
        reloaded = QuotaLedger(ledger_path, clock_fn=lambda: now[0])
        assert reloaded.is_available("m1") is False
        assert reloaded.remaining_cooldown_s("m1") == 45.0
        assert reloaded.is_available("m2") is False
        assert reloaded.is_available("m3") is True
        snap = reloaded.snapshot()
        assert snap["m3"]["tokens_used_today"] == 120
        raw_json = ledger_path.read_text(encoding="utf-8")
        assert "sk-secretsecretsecret" not in raw_json

        # Após 46s, m1 volta a ficar disponível automaticamente
        now[0] += 46.0
        assert reloaded.is_available("m1") is True
        assert reloaded.is_available("m2") is False  # quota_exhausted continua em cooldown longo


def test_all_models_exhausted_only_when_every_provider_fails() -> None:
    now = [1_700_000_000.0]
    with tempfile.TemporaryDirectory() as tmp:
        ledger = QuotaLedger(Path(tmp) / "model_quotas.json", clock_fn=lambda: now[0])
        orch = MultiModelOrchestrator(
            ledger,
            provider_lookup=lambda k: "ollama" if "local" in k else "cloud",
        )

        def always_fail(model_key: str) -> str:
            if model_key == "cloud-a":
                raise _FakeRateLimitError("429 sk-ABCDEFGH123456789", headers={"Retry-After": "30"})
            if model_key == "cloud-b":
                raise RuntimeError("insufficient_quota")
            raise RuntimeError("Connection refused to ollama")

        try:
            orch.execute_with_failover(
                "planner",
                "",
                always_fail,
                candidates=["cloud-a", "cloud-b", "deepseek-local"],
            )
            raise AssertionError("Deveria lançar AllModelsExhaustedError")
        except AllModelsExhaustedError as exc:
            assert len(exc.attempts) == 3
            assert exc.next_reset_in_s is not None and exc.next_reset_in_s > 0
            assert "sk-ABCDEFGH123456789" not in str(exc)


def test_run_multi_model_task_with_budget_and_telemetry() -> None:
    zerar_telemetria()
    with tempfile.TemporaryDirectory() as tmp:
        ledger = QuotaLedger(Path(tmp) / "model_quotas.json")
        orch = MultiModelOrchestrator(ledger, provider_lookup=lambda k: "ollama" if "local" in k else "cloud")
        guard = TokenBudgetGuard(total_budget=5000, stage_budgets={"planner": 800, "coder": 3000, "verify": 800})

        chains = {
            "planner": ["gemma4-local", "gemini-flash"],
            "coder": ["deepseek-reasoner", "gemini-pro"],
            "verify": ["gemini-flash", "gemma4-local"],
        }
        stages = [
            TaskStage(
                name="planner",
                capability="planner",
                estimated_tokens=300,
                tokens_saved=450,
                fn=lambda mk, _ctx: {"plan": ["step1", "step2"], "tokens_used": 250, "tokens_saved": 450, "by": mk},
            ),
            TaskStage(
                name="coder",
                capability="coder",
                estimated_tokens=1200,
                fn=lambda mk, ctx: {"code": f"print({len(ctx['planner']['plan'])})", "tokens_used": 1100, "by": mk},
            ),
            TaskStage(
                name="verify",
                capability="verify",
                preferred_model="gemini-flash",
                estimated_tokens=200,
                tokens_saved=300,
                fn=lambda mk, ctx: {"ok": "print(" in ctx["coder"]["code"], "tokens_used": 180, "tokens_saved": 300, "by": mk},
            ),
        ]
        res = orch.run_multi_model_task(
            stages,
            chain_provider=lambda cap: chains[cap],
            budget_guard=guard,
        )
        assert res.models_used == ["gemma4-local", "deepseek-reasoner", "gemini-flash"]
        assert res.total_tokens == 1530
        assert res.total_saved == 750
        assert res.final_output["ok"] is True

        tel = obter_telemetria().resumo()
        assert tel["chamadas_llm"] == 3
        assert tel["chamadas_locais"] == 1
        assert tel["tokens_economizados"] == 750

        # Verifica estouro de orçamento
        try:
            guard.check_stage("verify", 9999)
            raise AssertionError("Deveria lançar TokenBudgetExceededError")
        except TokenBudgetExceededError:
            pass


def test_llm_client_chat_failover_and_describe_quotas_and_eventbus() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        cfg = SimpleNamespace(
            state_dir=Path(tmp),
            default_model="deepseek-api",
            deepseek_api_key="sk-test-deepseek-key",
            deepseek_base_url="https://api.deepseek.com",
            gemini_api_key="AIzaTestGeminiKey1234567890",
            openai_api_key="sk-test-openai-key",
            openai_base_url="https://api.openai.com/v1",
            ollama_base_url="http://127.0.0.1:11434",
            model_deepseek_api="deepseek-chat",
            model_deepseek_reasoner="deepseek-reasoner",
            model_deepseek_local="deepseek-r1:7b",
            model_gemma_local="gemma4:e4b",
            model_gemini_fast="gemini-2.5-flash",
            model_gemini_reasoning="gemini-2.5-pro",
            model_vision_local="llava:7b",
            model_vision_cloud="gpt-4o-mini",
            vision_enabled=True,
            som_overlay_enabled=True,
            prefer_local_when_offline=False,
            llm_fallback_local=True,
            llm_max_retries=1,
            llm_timeout_s=10,
        )
        llm = LLMClient(cfg)
        llm._ollama_ok = False
        llm._ollama_checked_at = 1e12

        # DeepSeek retorna 429; Gemini retorna resposta válida
        def fake_client_for(route):
            if route.provider == "deepseek-cloud":
                return SimpleNamespace(
                    chat=SimpleNamespace(
                        completions=SimpleNamespace(
                            create=lambda **_kw: (_ for _ in ()).throw(
                                _FakeRateLimitError("429 rate limit", headers={"Retry-After": "20"})
                            )
                        )
                    )
                )
            raise AssertionError(f"Não deveria chamar {route.provider}")

        llm._client_for = fake_client_for  # type: ignore[method-assign]
        llm._chamar_gemini = lambda *_a, **_kw: ("resposta via gemini", None)  # type: ignore[method-assign]

        bus = get_event_bus()
        before_count = len(bus.recent_events(limit=200))
        out = llm.chat([{"role": "user", "content": "oi"}], chave="deepseek-api")
        assert out == "resposta via gemini"

        # describe() mantém campos legados e expõe quotas
        desc = llm.describe()
        for key in ("deepseek_api", "gemini_api", "openai_api", "ollama", "quotas"):
            assert key in desc
        assert desc["quotas"]["deepseek-api"]["status"] == "cooldown"
        assert desc["quotas"]["gemini-flash"]["status"] == "available"

        # Confirma persistência em state_dir/model_quotas.json
        assert (Path(tmp) / "model_quotas.json").is_file()
        parsed = json.loads((Path(tmp) / "model_quotas.json").read_text(encoding="utf-8"))
        assert "deepseek-api" in parsed and "gemini-flash" in parsed

        # Evento model.failover publicado no EventBus
        events = bus.recent_events(limit=200)
        new_events = events[before_count:]
        assert any(ev.get("type") == "model.failover" for ev in new_events)
