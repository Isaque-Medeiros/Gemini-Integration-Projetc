from __future__ import annotations

import base64
import http.client
import json
import os
import socket
import struct
import threading
import time
from pathlib import Path

import pytest

from autoagent.events import EventBus, check_cancelled
from autoagent.schemas import Order
from autoagent.screen_shield import ativar_screen_shield
from autoagent.skill_memory import SkillMemory
from control_server import (
    CONTROL_UI_DIST,
    ControlPlaneService,
    create_fallback_server,
)
from tests.helpers import make_config


def _req(
    port: int,
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    hdrs = dict(headers or {})
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    raw_body = None
    if body is not None:
        hdrs.setdefault("Content-Type", "application/json")
        raw_body = json.dumps(body).encode("utf-8")
    conn.request(method, path, body=raw_body, headers=hdrs)
    resp = conn.getresponse()
    data = resp.read()
    resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
    conn.close()
    return resp.status, resp_hdrs, data


def _ws_connect(port: int, path_with_query: str, token: str = "") -> tuple[socket.socket, str, bytearray]:
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
    lines = [
        f"GET {path_with_query} HTTP/1.1",
        f"Host: 127.0.0.1:{port}",
        "Upgrade: websocket",
        "Connection: Upgrade",
        f"Sec-WebSocket-Key: {ws_key}",
        "Sec-WebSocket-Version: 13",
    ]
    if token:
        lines.append(f"Authorization: Bearer {token}")
    req = "\r\n".join(lines) + "\r\n\r\n"
    sock.sendall(req.encode("ascii"))

    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
    hdr_bytes, leftover = buf.split(b"\r\n\r\n", 1) if b"\r\n\r\n" in buf else (buf, b"")
    header_text = hdr_bytes.decode("latin-1", errors="replace")
    return sock, header_text, bytearray(leftover)


def _ws_recv_exact(sock: socket.socket, buf: bytearray, n: int) -> bytes:
    while len(buf) < n:
        chunk = sock.recv(4096)
        if not chunk:
            raise EOFError("WS frame truncado")
        buf.extend(chunk)
    out = bytes(buf[:n])
    del buf[:n]
    return out


def _ws_read_frame(sock: socket.socket, buf: bytearray) -> str:
    hdr = _ws_recv_exact(sock, buf, 2)
    length = hdr[1] & 0x7F
    if length == 126:
        length = struct.unpack("!H", _ws_recv_exact(sock, buf, 2))[0]
    elif length == 127:
        length = struct.unpack("!Q", _ws_recv_exact(sock, buf, 8))[0]
    payload = _ws_recv_exact(sock, buf, length)
    return payload.decode("utf-8", errors="replace")


@pytest.fixture
def control_env(tmp_path: Path):
    cfg = make_config(tmp_path, inbox_token="token-controle-seguro")
    bus = EventBus()

    class MockExecutor:
        def __init__(self, config, reporter):
            self.config = config
            self.reporter = reporter

        def executar(self, ordem: Order, *, tentativa: int = 1):
            from autoagent.reporter import TaskReport

            bus.emit_started(ordem.id, tipo=ordem.tipo, modelo=ordem.modelo, engine="MockEngine")
            check_cancelled(ordem.id)
            bus.emit_step(
                ordem.id,
                step=1,
                total_steps=1,
                acao="exec",
                alvo=ordem.instrucao or ordem.comando,
                modelo=ordem.modelo,
                engine="MockEngine",
                resultado="ok",
            )
            rep = TaskReport(
                ordem_id=ordem.id,
                tipo=ordem.tipo,
                modelo=ordem.modelo,
                status="SUCESSO",
                sumario="Executado via MockExecutor",
                detalhes=f"Ordem {ordem.id} concluída.",
                meta={"engine": "MockEngine"},
            )
            self.reporter.save(rep)
            bus.emit_finished(
                ordem.id,
                tipo=ordem.tipo,
                status="SUCESSO",
                modelo=ordem.modelo,
                duracao_s=0.05,
                sumario=rep.sumario,
                detalhes=rep.detalhes,
                engine="MockEngine",
            )
            return rep

    svc = ControlPlaneService(cfg, event_bus=bus, auto_dispatch=False)
    svc.queue_processor.executor = MockExecutor(cfg, svc.reporter)  # type: ignore[assignment]
    srv, _ = create_fallback_server(cfg, service=svc, host="127.0.0.1", port=0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield cfg, svc, bus, srv.server_address[1]
    finally:
        svc.stop_worker()
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)


def test_health_sem_segredos_nem_caminhos(control_env):
    _cfg, _svc, _bus, port = control_env
    status, _hdrs, data = _req(port, "GET", "/api/health")
    assert status == 200
    payload = json.loads(data.decode("utf-8"))
    assert payload["status"] == "ok"
    assert "inbox_token" not in payload
    assert "queue_dir" not in payload
    assert "fila" not in payload


def test_rejeita_401_sem_token(control_env):
    _cfg, _svc, _bus, port = control_env
    for method, path, body in (
        ("GET", "/api/tasks", None),
        ("GET", "/api/media", None),
        ("GET", "/api/skills", None),
        ("GET", "/api/models", None),
        ("POST", "/api/chat", {"message": "teste"}),
        ("POST", "/api/screen-shield/unlock", {"pin": "1234"}),
    ):
        status, _h, _d = _req(port, method, path, body=body)
        assert status == 401


def test_chat_nl_para_ordem_persiste_historico_e_confirma_destrutivo(control_env):
    cfg, _svc, _bus, port = control_env

    # Pedido não destrutivo enfileira e salva conversations.json
    status, _h, data = _req(
        port,
        "POST",
        "/api/chat",
        token=cfg.inbox_token,
        body={"message": "Abra https://example.com e leia o título", "executar_agora": False},
    )
    assert status == 200
    res = json.loads(data.decode("utf-8"))
    assert res["ok"] is True
    assert res["requires_confirmation"] is False
    assert res["order"]["tipo"] == "browser"
    assert (cfg.queue_dir / f"{res['task_id']}.json").is_file()
    conv_file = cfg.state_dir / "conversations.json"
    assert conv_file.is_file()
    msgs = json.loads(conv_file.read_text(encoding="utf-8"))
    assert len(msgs) >= 2

    # Pedido destrutivo exige confirmação antes de enfileirar
    status2, _h2, data2 = _req(
        port,
        "POST",
        "/api/chat",
        token=cfg.inbox_token,
        body={"message": "Execute no PowerShell: Remove-Item C:\\temp\\teste -Recurse"},
    )
    assert status2 == 200
    res2 = json.loads(data2.decode("utf-8"))
    assert res2["requires_confirmation"] is True
    pending = res2["order"]
    assert not (cfg.queue_dir / f"{pending['id']}.json").exists()

    # Após confirmação explícita, vai para a fila
    status3, _h3, data3 = _req(
        port,
        "POST",
        "/api/chat",
        token=cfg.inbox_token,
        body={"pending_order": pending, "confirmar": True, "executar_agora": False},
    )
    assert status3 == 200
    res3 = json.loads(data3.decode("utf-8"))
    assert res3["requires_confirmation"] is False
    assert (cfg.queue_dir / f"{pending['id']}.json").is_file()


def test_media_range_e_bloqueio_path_traversal(control_env):
    cfg, _svc, _bus, port = control_env
    video = cfg.reports_dir / "demo.mp4"
    conteudo = b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    video.write_bytes(conteudo)
    segredo = cfg.base_dir / "segredo.txt"
    segredo.write_text("nao-vazar", encoding="utf-8")

    # Lista mídia
    st_list, _h, d_list = _req(port, "GET", "/api/media", token=cfg.inbox_token)
    assert st_list == 200
    nomes = [m["name"] for m in json.loads(d_list.decode("utf-8"))["media"]]
    assert "demo.mp4" in nomes

    # HTTP Range 206 Partial Content
    st_rng, hdrs_rng, d_rng = _req(
        port,
        "GET",
        "/api/media/demo.mp4",
        token=cfg.inbox_token,
        headers={"Range": "bytes=4-11"},
    )
    assert st_rng == 206
    assert hdrs_rng.get("accept-ranges") == "bytes"
    assert hdrs_rng.get("content-range") == f"bytes 4-11/{len(conteudo)}"
    assert d_rng == conteudo[4:12]

    # Path traversal estritamente bloqueado
    for bad in ("../segredo.txt", "%2e%2e/segredo.txt", "..\\segredo.txt", "sub/../demo.mp4"):
        st_bad, _hb, _db = _req(port, "GET", f"/api/media/{bad}", token=cfg.inbox_token)
        assert st_bad in {400, 403, 404}


def test_cancelamento_cooperativo_e_screen_shield_e_skills(control_env):
    cfg, _svc, bus, port = control_env

    # Skill + Models + Settings
    SkillMemory(cfg).registrar_sucesso(
        'abrir notepad e digitar "oi"',
        [{"acao": "open_app", "app": "notepad"}],
    )
    st_sk, _hs, d_sk = _req(port, "GET", "/api/skills", token=cfg.inbox_token)
    assert st_sk == 200 and len(json.loads(d_sk.decode("utf-8"))["skills"]) == 1

    st_md, _hm, d_md = _req(port, "GET", "/api/models", token=cfg.inbox_token)
    assert st_md == 200 and "default_model" in json.loads(d_md.decode("utf-8"))

    # Cancelamento cooperativo
    st_c, _hc, d_c = _req(port, "POST", "/api/tasks/tarefa_live_1/cancel", token=cfg.inbox_token, body={})
    assert st_c == 200
    assert json.loads(d_c.decode("utf-8"))["cancel_requested"] is True
    assert bus.is_cancelled("tarefa_live_1") is True

    # Screen Shield com PIN
    ativar_screen_shield(cfg, motivo="teste remoto", pin="9988")
    st_bad_pin, _h1, _d1 = _req(
        port,
        "POST",
        "/api/screen-shield/unlock",
        token=cfg.inbox_token,
        body={"pin": "0000"},
    )
    assert st_bad_pin == 403
    st_ok_pin, _h2, d_ok = _req(
        port,
        "POST",
        "/api/screen-shield/unlock",
        token=cfg.inbox_token,
        body={"pin": "9988"},
    )
    assert st_ok_pin == 200
    assert json.loads(d_ok.decode("utf-8"))["shield"]["ativo"] is False


def test_websocket_events_entrega_ao_vivo(control_env):
    cfg, svc, _bus, port = control_env

    # Sem token -> recusa handshake
    bad_sock, bad_hdr, _bad_buf = _ws_connect(port, "/ws/events")
    bad_sock.close()
    assert "401" in bad_hdr

    # Com token válido -> recebe hello e eventos de tarefa executada
    sock, hdr, ws_buf = _ws_connect(port, "/ws/events", token=cfg.inbox_token)
    try:
        assert "101 Switching Protocols" in hdr
        hello = json.loads(_ws_read_frame(sock, ws_buf))
        assert hello["type"] == "hello"

        # Dispara ordem mockada
        svc.start_worker()
        st_post, _hp, d_post = _req(
            port,
            "POST",
            "/api/chat",
            token=cfg.inbox_token,
            body={"message": "Execute no PowerShell: Get-Date", "executar_agora": True},
        )
        assert st_post == 200
        tid = json.loads(d_post.decode("utf-8"))["task_id"]

        tipos_recebidos: list[str] = []
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and "task.completed" not in tipos_recebidos:
            ev = json.loads(_ws_read_frame(sock, ws_buf))
            if (ev.get("data") or {}).get("id") == tid:
                tipos_recebidos.append(ev["type"])

        assert "task.queued" in tipos_recebidos
        assert "task.started" in tipos_recebidos
        assert "task.step" in tipos_recebidos
        assert "task.completed" in tipos_recebidos
    finally:
        sock.close()


def test_ordem_compatibilidade_inbox(control_env):
    cfg, _svc, _bus, port = control_env
    payload = {"id": "compat_01", "tipo": "browser", "instrucao": "Acesse https://example.com"}
    st1, _h1, d1 = _req(port, "POST", "/ordem", token=cfg.inbox_token, body=payload)
    assert st1 == 200 and json.loads(d1.decode("utf-8"))["ok"] is True
    assert (cfg.queue_dir / "compat_01.json").is_file()

    st2, _h2, _d2 = _req(port, "POST", "/ordem", token=cfg.inbox_token, body=payload)
    assert st2 == 409


def test_control_ui_dist_compilada_servida():
    assert (CONTROL_UI_DIST / "index.html").is_file()


def test_conversas_abas_limpar_e_excluir_historico(control_env):
    cfg, _svc, _bus, port = control_env
    tok = cfg.inbox_token

    # Criar duas abas
    st_c1, _h1, d_c1 = _req(port, "POST", "/api/conversations", token=tok, body={})
    assert st_c1 == 201
    tab1 = json.loads(d_c1.decode("utf-8"))["conversation"]

    st_c2, _h2, d_c2 = _req(
        port, "POST", "/api/conversations", token=tok, body={"title": "Estudos"}
    )
    assert st_c2 == 201
    tab2 = json.loads(d_c2.decode("utf-8"))["conversation"]
    assert tab2["title"] == "Estudos"

    # Enviar mensagens em abas isoladas (tab1 deve ganhar título automático)
    st_m1, _hm1, _dm1 = _req(
        port,
        "POST",
        "/api/chat",
        token=tok,
        body={
            "conversation_id": tab1["id"],
            "message": "Execute no PowerShell: Get-Date",
            "executar_agora": False,
        },
    )
    assert st_m1 == 200
    st_m2, _hm2, _dm2 = _req(
        port,
        "POST",
        "/api/chat",
        token=tok,
        body={
            "conversation_id": tab2["id"],
            "message": "Abra https://example.com",
            "executar_agora": False,
        },
    )
    assert st_m2 == 200

    st_list, _hl, d_list = _req(port, "GET", "/api/conversations", token=tok)
    assert st_list == 200
    tabs = json.loads(d_list.decode("utf-8"))["conversations"]
    ids = {t["id"] for t in tabs}
    assert tab1["id"] in ids and tab2["id"] in ids
    tab1_info = next(t for t in tabs if t["id"] == tab1["id"])
    assert tab1_info["title"] != "Nova conversa"
    assert tab1_info["message_count"] == 2

    # Isolamento por aba
    st_g1, _hg1, d_g1 = _req(
        port, "GET", f"/api/chat?conversation_id={tab1['id']}", token=tok
    )
    assert st_g1 == 200
    msgs1 = json.loads(d_g1.decode("utf-8"))["messages"]
    assert len(msgs1) == 2 and all(m["conversation_id"] == tab1["id"] for m in msgs1)

    # Renomear aba
    st_ren, _hr, d_ren = _req(
        port,
        "PATCH",
        f"/api/conversations/{tab1['id']}",
        token=tok,
        body={"title": "Automação PC"},
    )
    assert st_ren == 200
    assert json.loads(d_ren.decode("utf-8"))["conversation"]["title"] == "Automação PC"

    # Limpar mensagens de 1 aba mantendo a aba
    st_clr, _hclr, d_clr = _req(
        port, "POST", f"/api/conversations/{tab1['id']}/clear", token=tok, body={}
    )
    assert st_clr == 200
    assert json.loads(d_clr.decode("utf-8"))["removed_messages"] == 2
    st_g1_after, _hga, d_g1_after = _req(
        port, "GET", f"/api/chat?conversation_id={tab1['id']}", token=tok
    )
    assert st_g1_after == 200
    assert json.loads(d_g1_after.decode("utf-8"))["messages"] == []

    # Mensagens da outra aba permanecem intactas
    st_g2, _hg2, d_g2 = _req(
        port, "GET", f"/api/chat?conversation_id={tab2['id']}", token=tok
    )
    assert st_g2 == 200
    assert len(json.loads(d_g2.decode("utf-8"))["messages"]) == 2

    # Excluir 1 aba
    st_del1, _hd1, _dd1 = _req(
        port, "DELETE", f"/api/conversations/{tab1['id']}", token=tok
    )
    assert st_del1 == 200
    st_del1_404, _hd404, _dd404 = _req(
        port, "DELETE", f"/api/conversations/{tab1['id']}", token=tok
    )
    assert st_del1_404 == 404

    # Excluir todo o histórico
    st_all, _hall, d_all = _req(port, "DELETE", "/api/conversations", token=tok)
    assert st_all == 200
    assert json.loads(d_all.decode("utf-8"))["removed_messages"] == 2
    st_empty, _he, d_empty = _req(port, "GET", "/api/conversations", token=tok)
    assert st_empty == 200
    assert json.loads(d_empty.decode("utf-8"))["conversations"] == []

    # ID inválido rejeitado
    st_bad, _hb, _db = _req(
        port, "GET", "/api/chat?conversation_id=../hack", token=tok
    )
    assert st_bad == 400

