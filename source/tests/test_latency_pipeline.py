"""Testes unitários do Dia 4 (FastIntentRouter, cache LRU/TTL, ACK < 50 ms e streaming chat.delta)."""

from __future__ import annotations

import math
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from autoagent.events import EventBus
from autoagent.fast_router import FastIntentRouter, FastRouteMatch
from autoagent.llm import LLMClient
from tests.helpers import make_config


def _p95(values: list[float]) -> float:
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(len(ordered) * 0.95) - 1))
    return ordered[idx]


def test_fast_router_deterministic_and_lru_ttl_cache() -> None:
    now = [100.0]
    router = FastIntentRouter(max_cache_size=3, ttl_s=10.0, clock_fn=lambda: now[0])

    # Fast-path PT-BR (< 10 ms)
    for msg, expected_kind in (
        ("oi climo", "conversation"),
        ("que horas são?", "conversation"),
        ("tira um print", "order"),
        ("aumentar volume", "order"),
        ("abre o bloco de notas", "order"),
        ("status", "conversation"),
        ("cancelar", "conversation"),
    ):
        t0 = time.perf_counter()
        hit = router.resolve(msg)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        assert hit is not None, f"Fast-path falhou para: {msg!r}"
        assert hit.kind == expected_kind
        assert dt_ms < 10.0

    # Cache hit (< 5 ms) e imutabilidade
    router.remember(
        "resumo executivo diario",
        "gemini-flash",
        FastRouteMatch(kind="conversation", response_text="Resumo pronto.", explanation="LLM"),
    )
    t1 = time.perf_counter()
    c1 = router.resolve("Resumo Executivo Diário!", modelo="gemini-flash")
    dt_cache_ms = (time.perf_counter() - t1) * 1000.0
    assert c1 is not None and c1.source == "cache"
    assert c1.response_text == "Resumo pronto."
    assert dt_cache_ms < 5.0

    # TTL expiração
    now[0] += 11.0
    assert router.resolve("resumo executivo diario", modelo="gemini-flash") is None

    # LRU eviction (max_cache_size=3)
    for i in range(4):
        router.remember(f"comando unico {i}", "auto", FastRouteMatch(kind="conversation", response_text=str(i)))
    assert router.resolve("comando unico 0", modelo="auto") is None
    assert router.resolve("comando unico 3", modelo="auto") is not None


def test_events_chat_delta_before_completed() -> None:
    bus = EventBus()
    received: list[dict] = []
    bus.subscribe(lambda ev: received.append(ev))

    bus.emit_chat_delta(conversation_id="c1", message_id="m1", delta="Olá, ", index=0, first_token_ms=12.4)
    bus.emit_chat_delta(conversation_id="c1", message_id="m1", delta="mundo!", index=1, first_token_ms=12.4)
    bus.emit_chat_completed(
        conversation_id="c1",
        message={"id": "m1", "role": "assistant", "text": "Olá, mundo!"},
        ack_ms=3.1,
        first_token_ms=12.4,
        total_ms=48.2,
    )
    types = [e["type"] for e in received]
    assert types == ["chat.delta", "chat.delta", "chat.completed"]
    assert received[-1]["data"]["ack_ms"] == 3.1
    assert received[-1]["data"]["first_token_ms"] == 12.4
    assert received[-1]["data"]["total_ms"] == 48.2


def test_llm_stream_text_native_and_fallback() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        cfg = SimpleNamespace(
            state_dir=Path(tmp),
            default_model="deepseek-api",
            deepseek_api_key="sk-test-stream",
            deepseek_base_url="https://api.deepseek.com",
            gemini_api_key="",
            openai_api_key="",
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
            llm_fallback_local=False,
            llm_max_retries=1,
            llm_timeout_s=10,
        )
        llm = LLMClient(cfg)

        # 1) Streaming nativo
        fake_chunks = [
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="Parte 1 "))]),
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="Parte 2"))]),
        ]
        llm._client_for = lambda _r: SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **_kw: iter(fake_chunks)))
        )  # type: ignore[method-assign]
        assert list(llm.stream_text([{"role": "user", "content": "oi"}], chave="deepseek-api")) == ["Parte 1 ", "Parte 2"]

        # 2) Fallback chunked quando stream falha
        llm._client_for = lambda _r: (_ for _ in ()).throw(RuntimeError("no stream"))  # type: ignore[method-assign]
        llm.chat = lambda *_a, **_kw: "A" * 30  # type: ignore[method-assign]
        parts = list(llm.stream_text([{"role": "user", "content": "oi"}], chave="deepseek-api", chunk_chars=12))
        assert "".join(parts) == "A" * 30
        assert len(parts) == 3


def test_control_service_async_ack_under_50ms_with_slow_llm() -> None:
    import control_server as cs

    with tempfile.TemporaryDirectory() as tmp:
        cfg = make_config(Path(tmp), default_model="auto", deepseek_api_key="", gemini_api_key="", openai_api_key="")
        bus = EventBus()

        done_evt = threading.Event()
        seen: list[dict] = []

        def _on_ev(ev: dict) -> None:
            seen.append(ev)
            if ev.get("type") == "chat.completed":
                done_evt.set()

        bus.subscribe(_on_ev)

        class _SlowLLM:
            def __init__(self) -> None:
                self.calls = 0

            def cloud_configured(self) -> bool:
                return True

            def ollama_available(self, ttl_s: float = 30.0) -> bool:
                return False

            def complete_json(self, *_a, **_kw):
                self.calls += 1
                time.sleep(0.15)  # simula LLM lento (150 ms por chamada)
                return {"modo": "conversa", "resposta": "Resposta completa em streaming após processamento lento."}

            def describe(self) -> dict:
                return {"deepseek_api": "configurada", "gemini_api": "SEM CHAVE", "openai_api": "SEM CHAVE", "ollama": "offline"}

            def prewarm_async(self) -> None:
                pass

        slow_llm = _SlowLLM()
        svc = cs.ControlPlaneService(cfg, event_bus=bus, llm_client=slow_llm, auto_dispatch=False)

        ack_times: list[float] = []
        for i in range(5):
            t0 = time.perf_counter()
            code, body = svc.handle_chat(
                {"message": f"pergunta analitica exclusiva numero {i}", "conversation_id": "perf"},
                async_ack=True,
            )
            dt_ms = (time.perf_counter() - t0) * 1000.0
            ack_times.append(dt_ms)
            assert code == 202
            assert body["accepted"] is True
            assert body["async_ack"] is True
            assert body["pending_assistant_id"]
            assert body["user_message"]["role"] == "user"

        assert _p95(ack_times) < 50.0, f"ACK p95 acima de 50 ms: {_p95(ack_times):.1f} ms"
        assert done_evt.wait(timeout=3.0), "chat.completed não chegou no EventBus"

        # Garante que chat.delta chegou antes de chat.completed
        event_types = [e["type"] for e in seen]
        assert "chat.delta" in event_types
        assert "chat.completed" in event_types
        assert event_types.index("chat.delta") < event_types.index("chat.completed")

        # Segunda chamada idêntica usa cache LRU+TTL e não chama o LLM de novo
        calls_before = slow_llm.calls
        t_rep = time.perf_counter()
        code2, body2 = svc.handle_chat(
            {"message": "pergunta analitica exclusiva numero 0", "conversation_id": "perf"},
            async_ack=False,
        )
        rep_ms = (time.perf_counter() - t_rep) * 1000.0
        assert code2 == 200
        assert body2["conversational"] is True
        assert slow_llm.calls == calls_before
        assert rep_ms < 25.0

        # Modo síncrono padrão (sem async_ack) continua 100% retrocompatível
        code_sync, body_sync = svc.handle_chat({"message": "oi climo", "conversation_id": "sync"})
        assert code_sync == 200
        assert body_sync["ok"] is True
        assert body_sync["conversational"] is True
