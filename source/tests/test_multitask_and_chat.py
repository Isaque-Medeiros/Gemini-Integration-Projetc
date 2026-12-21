"""Testes do Dia 5 — pensamento livre/opinião, multitarefa paralela e locks por recurso."""

from __future__ import annotations

import http.client
import json
import sys
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from autoagent.background_pool import BackgroundJobPool, JobContext, resource_lock_for_order
from autoagent.config import Config
from autoagent.intent_router import classify_intent, is_opinion_question
from control_server import ControlPlaneService, create_fallback_server


def _make_service(tmp_path: Path) -> tuple[Config, ControlPlaneService]:
    data = tmp_path / "data"
    cfg = Config.load(data_dir=data)
    cfg.inbox_token = "tok-dia5-teste-1234"
    cfg.max_parallel = 3
    cfg.ensure_dirs()
    svc = ControlPlaneService(cfg, auto_dispatch=False)
    return cfg, svc


def test_intent_router_classifies_four_modes() -> None:
    assert is_opinion_question("O que você acha dessa ideia de app?") is True
    assert is_opinion_question("Qual stack você recomenda para um SaaS pequeno?") is True
    assert classify_intent("O que você acha dessa ideia?").mode == "chat_opinion"
    assert classify_intent("Me lembre todo dia às 9h de revisar emails").mode == "scheduled_task"
    assert classify_intent("Execute um benchmark de auto desempenho em segundo plano").mode == "background_job"
    assert classify_intent("Tire um print da tela").mode == "quick_action"

    # Locks por categoria
    assert resource_lock_for_order({"tipo": "desktop_jarvis", "instrucao": "clicar"}) == "screen"
    assert resource_lock_for_order({"tipo": "captura_midia", "acao": "print"}) == "screen"
    assert resource_lock_for_order({"tipo": "browser", "perfil": "Trabalho"}) == "browser:trabalho"
    assert resource_lock_for_order({"tipo": "codigo", "instrucao": "refatorar"}) == "code"
    assert resource_lock_for_order({"tipo": "pc_assistant", "acao": "telemetria_sistema"}) == "self_perf"


def test_opiniao_offline_e_llm_nao_criam_arquivos_na_fila(tmp_path: Path) -> None:
    cfg, svc = _make_service(tmp_path)
    antes = list(cfg.queue_dir.glob("*.json"))

    # 1) Offline fallback estruturado
    svc.llm.cloud_configured = MagicMock(return_value=False)
    svc.llm.ollama_available = MagicMock(return_value=False)
    code, resp = svc.handle_chat({"message": "Qual stack você recomenda para começar rápido?"})
    assert code == 200
    assert resp["ok"] is True
    assert resp["conversational"] is True
    assert resp["intent_mode"] == "chat_opinion"
    assert "Python" in resp["message"]["text"]
    assert list(cfg.queue_dir.glob("*.json")) == antes

    # 2) Via LLM com modo opinião
    svc.llm.cloud_configured = MagicMock(return_value=True)
    svc.llm.complete_json = MagicMock(
        return_value={
            "modo": "conversa",
            "intent_mode": "chat_opinion",
            "resposta": "Eu apostaria em validar com 5 usuários reais antes de escalar a infraestrutura.",
        }
    )
    code2, resp2 = svc.handle_chat({"message": "O que você acha dessa ideia de marketplace local?"})
    assert code2 == 200
    assert resp2["conversational"] is True
    assert resp2["intent_mode"] == "chat_opinion"
    assert "5 usuários reais" in resp2["message"]["text"]
    assert list(cfg.queue_dir.glob("*.json")) == antes


def test_jobs_paralelos_nao_bloqueiam_chat(tmp_path: Path) -> None:
    cfg, svc = _make_service(tmp_path)
    barrier = threading.Barrier(2, timeout=3.0)
    entered: list[str] = []
    lock = threading.Lock()
    release = threading.Event()

    def _long_job(label: str):
        def _fn(ctx: JobContext) -> str:
            with lock:
                entered.append(label)
            barrier.wait()  # Só passa se os dois rodarem AO MESMO TEMPO
            ctx.update_progress(50, stage=f"Executando {label}")
            release.wait(timeout=3.0)
            return f"{label} finalizado"
        return _fn

    j1 = svc.job_pool.submit("Refatorar módulo", _long_job("code"), resource_lock="code")
    j2 = svc.job_pool.submit("Auto-desempenho", _long_job("self_perf"), resource_lock="self_perf")

    # Espera ambos entrarem simultaneamente (ou falha via timeout se serializado)
    deadline = time.monotonic() + 3.0
    while len(entered) < 2 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert set(entered) == {"code", "self_perf"}

    # Chat responde imediatamente enquanto os 2 jobs estão rodando!
    t0 = time.perf_counter()
    code, resp = svc.handle_chat({"message": "oi"})
    dt_ms = (time.perf_counter() - t0) * 1000.0
    assert code == 200
    assert resp["ok"] is True
    assert dt_ms < 250.0

    release.set()
    f1 = svc.job_pool.wait_for(j1["id"], timeout=3.0)
    f2 = svc.job_pool.wait_for(j2["id"], timeout=3.0)
    assert f1 is not None and f1["status"] == "completed"
    assert f2 is not None and f2["status"] == "completed"
    svc.job_pool.shutdown(wait=True)


def test_screen_lock_serializa_tarefas_de_tela(tmp_path: Path) -> None:
    pool = BackgroundJobPool(tmp_path / "background_jobs.json", max_workers=3)
    active = 0
    max_active = 0
    mu = threading.Lock()
    order: list[str] = []

    def _screen_job(tag: str):
        def _fn(ctx: JobContext) -> str:
            nonlocal active, max_active
            with mu:
                active += 1
                max_active = max(max_active, active)
                order.append(f"start:{tag}")
            time.sleep(0.08)
            ctx.update_progress(80, stage=f"Tela {tag}")
            with mu:
                order.append(f"end:{tag}")
                active -= 1
            return tag
        return _fn

    j1 = pool.submit("Clique A", _screen_job("A"), resource_lock="screen")
    j2 = pool.submit("Clique B", _screen_job("B"), resource_lock="screen")
    pool.wait_for(j1["id"], timeout=3.0)
    pool.wait_for(j2["id"], timeout=3.0)
    pool.shutdown(wait=True)

    assert max_active == 1, f"Tarefas 'screen' rodaram em paralelo (max_active={max_active})!"
    assert len(order) == 4


def test_browser_locks_por_perfil_sao_isolados(tmp_path: Path) -> None:
    pool = BackgroundJobPool(tmp_path / "background_jobs.json", max_workers=3)
    barrier = threading.Barrier(2, timeout=2.0)

    def _browser(name: str):
        def _fn(_ctx: JobContext) -> str:
            barrier.wait()  # Perfis diferentes DEVEM rodar juntos
            return name
        return _fn

    j1 = pool.submit("Chrome Work", _browser("work"), resource_lock="browser:work")
    j2 = pool.submit("Chrome Personal", _browser("personal"), resource_lock="browser:personal")
    r1 = pool.wait_for(j1["id"], timeout=3.0)
    r2 = pool.wait_for(j2["id"], timeout=3.0)
    pool.shutdown(wait=True)

    assert r1 is not None and r1["status"] == "completed"
    assert r2 is not None and r2["status"] == "completed"


def test_persistencia_recovery_e_endpoints_api_jobs(tmp_path: Path) -> None:
    state_file = tmp_path / "data" / "state" / "background_jobs.json"
    state_file.parent.mkdir(parents=True, exist_ok=True)
    # Simula job que ficou "running" antes de um restart
    state_file.write_text(
        json.dumps(
            [
                {
                    "id": "job_antigo_1",
                    "title": "Auditoria antiga",
                    "resource_lock": "self_perf",
                    "status": "running",
                    "progress": 42,
                    "created_at": "2026-12-20T10:00:00-08:00",
                    "updated_at": "2026-12-20T10:05:00-08:00",
                }
            ]
        ),
        encoding="utf-8",
    )

    cfg, svc = _make_service(tmp_path)
    recovered = svc.get_job("job_antigo_1")
    assert recovered is not None
    assert recovered["status"] == "interrupted"

    started = threading.Event()
    gate = threading.Event()

    def _stoppable(ctx: JobContext) -> str:
        started.set()
        while not gate.is_set():
            ctx.check_state()
            time.sleep(0.02)
        return "ok"

    j_cancel = svc.job_pool.submit("Análise cancelável", _stoppable, resource_lock="research")
    j_keep = svc.job_pool.submit("Job independente", lambda _ctx: (gate.wait(2.0), "ok")[1], resource_lock="code")
    assert started.wait(timeout=2.0)

    srv, _ = create_fallback_server(cfg, service=svc, host="127.0.0.1", port=0)
    port = int(srv.server_address[1])
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        headers = {"Authorization": f"Bearer {cfg.inbox_token}", "Content-Type": "application/json"}

        # GET /api/jobs
        conn.request("GET", "/api/jobs", headers=headers)
        r_list = conn.getresponse()
        d_list = json.loads(r_list.read().decode("utf-8"))
        assert r_list.status == 200
        ids = {j["id"] for j in d_list["jobs"]}
        assert j_cancel["id"] in ids and j_keep["id"] in ids

        # Pause & resume
        conn.request("POST", f"/api/jobs/{j_cancel['id']}/pause", body="{}", headers=headers)
        r_pause = conn.getresponse()
        assert json.loads(r_pause.read().decode("utf-8"))["job"]["status"] == "paused"

        conn.request("POST", f"/api/jobs/{j_cancel['id']}/resume", body="{}", headers=headers)
        r_res = conn.getresponse()
        assert json.loads(r_res.read().decode("utf-8"))["job"]["status"] in {"running", "queued"}

        # Cancelar apenas j_cancel sem afetar j_keep
        conn.request("POST", f"/api/jobs/{j_cancel['id']}/cancel", body="{}", headers=headers)
        r_can = conn.getresponse()
        assert json.loads(r_can.read().decode("utf-8"))["job"]["status"] == "cancelled"

        gate.set()
        done_keep = svc.job_pool.wait_for(j_keep["id"], timeout=3.0)
        assert done_keep is not None and done_keep["status"] == "completed"
        conn.close()
    finally:
        srv.shutdown()
        srv.server_close()
        svc.job_pool.shutdown(wait=True)
