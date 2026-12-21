"""Testes de regressão para roteamento conversacional, cancelamento HTTP/1.1, CORS,
persistência de settings.json, não-retry em 404 e cancelamento de vídeo."""

from __future__ import annotations

import http.client
import json
import os
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from autoagent.config import Config
from autoagent.events import CancelledTaskError, get_event_bus
from autoagent.llm import LLMClient, LLMError
from autoagent.media_capture import gravar_video
from autoagent.settings_store import apply_settings_to_env, update_settings
from control_server import ControlPlaneService, create_fallback_server


def _make_service(tmp_path: Path) -> tuple[Config, ControlPlaneService]:
    data = tmp_path / "data"
    cfg = Config.load(data_dir=data)
    cfg.inbox_token = "tok-teste-123456"
    cfg.ensure_dirs()
    svc = ControlPlaneService(cfg, auto_dispatch=False)
    return cfg, svc


@pytest.mark.parametrize(
    "mensagem",
    [
        "oi",
        "Oi!",
        "olá",
        "Olá!",
        "ola",
        "Bom dia",
        "Boa tarde, Climo!",
        "Tudo bem?",
        "obrigado",
        "valeu!",
        "tchau",
        "quem é você?",
        "o que você faz?",
    ],
)
def test_saudacoes_e_conversa_nao_criam_tarefas(tmp_path: Path, mensagem: str) -> None:
    _cfg, svc = _make_service(tmp_path)
    antes = len(svc.list_tasks())
    code, resp = svc.handle_chat({"message": mensagem})
    assert code == 200
    assert resp["ok"] is True
    assert resp.get("conversational") is True
    assert "task_id" not in resp
    assert resp["message"]["role"] == "assistant"
    assert resp["message"]["conversational"] is True
    assert len(svc.list_tasks()) == antes


def test_pedido_de_acao_continua_gerando_tarefa(tmp_path: Path) -> None:
    _cfg, svc = _make_service(tmp_path)
    code, resp = svc.handle_chat({"message": "tire um print da tela", "executar_agora": False})
    assert code == 200
    assert resp["ok"] is True
    assert resp.get("conversational") is not True
    assert resp["task_id"].startswith("chat_")
    assert resp["order"]["tipo"] == "captura_midia"


def test_llm_modo_conversa_responde_sem_enfileirar(tmp_path: Path) -> None:
    _cfg, svc = _make_service(tmp_path)
    antes = len(svc.list_tasks())
    svc.llm.cloud_configured = MagicMock(return_value=True)
    svc.llm.complete_json = MagicMock(
        return_value={
            "modo": "conversa",
            "resposta": "Claro! Python é uma linguagem excelente para automação.",
        }
    )
    code, resp = svc.handle_chat({"message": "Me explica rapidinho por que usar Python?"})
    assert code == 200
    assert resp["conversational"] is True
    assert "Python" in resp["message"]["text"]
    assert len(svc.list_tasks()) == antes


def test_llm_acao_sempre_recebe_id_unico_do_servidor(tmp_path: Path) -> None:
    _cfg, svc = _make_service(tmp_path)
    svc.llm.cloud_configured = MagicMock(return_value=True)
    svc.llm.complete_json = MagicMock(
        return_value={
            "modo": "acao",
            "explicacao": "Verificando telemetria do PC.",
            "ordem": {
                "id": "chat_ola",
                "tipo": "pc_assistant",
                "acao": "telemetria_sistema",
            },
        }
    )
    code, resp = svc.handle_chat({"message": "verifica o status da cpu", "executar_agora": False})
    assert code == 200
    assert resp["task_id"] != "chat_ola"
    assert resp["order"]["id"] == resp["task_id"]


def test_fallback_cancel_com_corpo_json_preserva_keep_alive_e_cors(tmp_path: Path) -> None:
    cfg, svc = _make_service(tmp_path)
    srv, _ = create_fallback_server(cfg, service=svc, host="127.0.0.1", port=0)
    port = int(srv.server_address[1])
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            # 1) OPTIONS preflight CORS + Private Network Access
            conn.request(
                "OPTIONS",
                "/api/health",
                headers={
                    "Origin": "https://isaque-medeiros.github.io",
                    "Access-Control-Request-Method": "GET",
                    "Access-Control-Request-Headers": "Authorization, Content-Type",
                    "Access-Control-Request-Private-Network": "true",
                },
            )
            r_opt = conn.getresponse()
            r_opt.read()
            assert r_opt.status == 204
            assert r_opt.getheader("Access-Control-Allow-Origin") == "https://isaque-medeiros.github.io"
            assert r_opt.getheader("Access-Control-Allow-Private-Network") == "true"

            # 2) POST /api/tasks/.../cancel com body "{}" seguido de GET /api/tasks na mesma conexão
            auth = {"Authorization": f"Bearer {cfg.inbox_token}", "Content-Type": "application/json"}
            conn.request("POST", "/api/tasks/chat_inexistente/cancel", body="{}", headers=auth)
            r_cancel = conn.getresponse()
            r_cancel.read()
            assert r_cancel.status in {200, 404}

            conn.request("GET", "/api/tasks", headers={"Authorization": f"Bearer {cfg.inbox_token}"})
            r_tasks = conn.getresponse()
            body = json.loads(r_tasks.read().decode("utf-8"))
            assert r_tasks.status == 200
            assert "tasks" in body
        finally:
            conn.close()
    finally:
        srv.shutdown()
        srv.server_close()


def test_settings_store_aceita_minusculo_e_legado_maiusculo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("INBOX_HOST", raising=False)
    data = tmp_path / "cfg"
    data.mkdir(parents=True, exist_ok=True)
    update_settings(data, {"inbox_host": "0.0.0.0"})
    apply_settings_to_env(data)
    assert os.environ.get("INBOX_HOST") == "0.0.0.0"

    monkeypatch.delenv("INBOX_HOST", raising=False)
    (data / "settings.json").write_text(json.dumps({"INBOX_HOST": "0.0.0.0"}), encoding="utf-8")
    apply_settings_to_env(data)
    assert os.environ.get("INBOX_HOST") == "0.0.0.0"


def test_update_settings_persiste_chaves_minusculas(tmp_path: Path) -> None:
    cfg, svc = _make_service(tmp_path)
    svc.update_settings({"inbox_host": "0.0.0.0", "token_economy_modo": True})
    saved = json.loads((cfg.data_dir / "settings.json").read_text(encoding="utf-8"))
    assert saved["inbox_host"] == "0.0.0.0"
    assert saved["token_economy_modo"] is True
    assert "INBOX_HOST" not in saved
    assert "TOKEN_ECONOMY_MODE" not in saved


def test_llm_nao_faz_retry_em_erro_404_modelo_indisponivel(tmp_path: Path) -> None:
    cfg = Config.load(data_dir=tmp_path / "data")
    cfg.gemini_api_key = "fake-key"
    cfg.llm_max_retries = 3
    cfg.llm_fallback_local = False
    client = LLMClient(cfg)
    calls_by_model: dict[str, int] = {}

    def _boom(route, *_args, **_kwargs):
        calls_by_model[route.chave] = calls_by_model.get(route.chave, 0) + 1
        raise RuntimeError("404 NOT_FOUND. This model models/gemini-2.5-pro is no longer available to new users.")

    client._chamar_gemini = _boom  # type: ignore[method-assign]
    with pytest.raises(LLMError):
        client.chat([{"role": "user", "content": "oi"}], chave="gemini-pro")
    # Não faz retry no modelo indisponível (pode apenas saltar 1x via failover para outro modelo)
    assert calls_by_model.get("gemini-pro") == 1
    assert all(count == 1 for count in calls_by_model.values())


def test_gravar_video_respeita_cancelamento_cooperativo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = Config.load(data_dir=tmp_path / "data")
    cfg.ensure_dirs()
    bus = get_event_bus()
    tid = f"vid_cancel_{time.time_ns()}"
    stopped = {"called": False}

    class _FakeRecorder:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        def iniciar(self) -> None:
            bus.request_cancel(tid, reason="Cancelamento teste")

        def parar(self):
            stopped["called"] = True
            return None

    import autoagent.media_capture as mc

    monkeypatch.setattr(mc, "GravadorVideo", _FakeRecorder)
    t0 = time.monotonic()
    with pytest.raises(CancelledTaskError):
        gravar_video(cfg, tid, duracao_s=30)
    assert stopped["called"] is True
    assert time.monotonic() - t0 < 2.0


def test_pairing_urls_identifica_escopo_e_tunel_ativo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _cfg, svc = _make_service(tmp_path)
    monkeypatch.setattr(
        svc.tunnel,
        "status",
        lambda port=None: {
            "active": True,
            "running": True,
            "provider": "cloudflare",
            "url": "https://climo-demo.trycloudflare.com",
            "error": "",
            "started_at": "2026-12-19T10:00:00",
            "cloudflared_installed": True,
            "cloudflared_path": "cloudflared.exe",
            "tailscale_installed": True,
            "tailscale_ip": "100.88.1.2",
            "tailscale_dns": "pc.tail123.ts.net",
            "tailscale_url": "http://pc.tail123.ts.net:8787",
        },
    )
    settings = svc.get_settings()
    assert settings["tunnel"]["active"] is True
    urls = settings["pairing_urls"]
    assert urls[0]["scope"] == "internet"
    assert urls[0]["url"].startswith("https://climo-demo.trycloudflare.com/?token=")
    assert any(u["scope"] == "tailscale" and "pc.tail123.ts.net" in u["url"] for u in urls)
    assert urls[-1]["scope"] == "local"
    assert "não abre no celular" in urls[-1]["label"].lower()


def test_tunnel_endpoints_no_servidor_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg, svc = _make_service(tmp_path)
    monkeypatch.setattr(
        svc.tunnel,
        "start",
        lambda port=None, auto_install=True: {
            "active": True,
            "running": True,
            "provider": "cloudflare",
            "url": "https://climo-ok.trycloudflare.com",
            "error": "",
            "started_at": "2026-12-19T10:00:00",
            "cloudflared_installed": True,
            "cloudflared_path": "cloudflared.exe",
            "tailscale_installed": False,
            "tailscale_ip": "",
            "tailscale_dns": "",
            "tailscale_url": "",
        },
    )
    monkeypatch.setattr(
        svc.tunnel,
        "stop",
        lambda: {
            "active": False,
            "running": False,
            "provider": "",
            "url": "",
            "error": "",
            "started_at": "",
            "cloudflared_installed": True,
            "cloudflared_path": "cloudflared.exe",
            "tailscale_installed": False,
            "tailscale_ip": "",
            "tailscale_dns": "",
            "tailscale_url": "",
        },
    )
    srv, _ = create_fallback_server(cfg, service=svc, host="127.0.0.1", port=0)
    port = int(srv.server_address[1])
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        headers = {"Authorization": f"Bearer {cfg.inbox_token}", "Content-Type": "application/json"}
        conn.request("GET", "/api/tunnel/status", headers=headers)
        r1 = conn.getresponse()
        d1 = json.loads(r1.read().decode("utf-8"))
        assert r1.status == 200
        assert "pairing_urls" in d1

        conn.request("POST", "/api/tunnel/start", body='{"auto_install": false}', headers=headers)
        r2 = conn.getresponse()
        d2 = json.loads(r2.read().decode("utf-8"))
        assert r2.status == 200
        assert d2["ok"] is True
        assert d2["url"] == "https://climo-ok.trycloudflare.com"

        conn.request("POST", "/api/tunnel/stop", body="{}", headers=headers)
        r3 = conn.getresponse()
        d3 = json.loads(r3.read().decode("utf-8"))
        assert r3.status == 200
        assert d3["ok"] is True
        conn.close()
    finally:
        srv.shutdown()
        srv.server_close()

