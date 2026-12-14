from __future__ import annotations

import http.client
import json
import threading

import pytest

from inbox_server import Handler, ServidorInbox
from tests.helpers import make_config


def _post(port: int, payload: dict, token: str | None = None) -> tuple[int, dict]:
    conexao = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    cabecalhos = {"Content-Type": "application/json"}
    if token:
        cabecalhos["Authorization"] = f"Bearer {token}"
    conexao.request("POST", "/ordem", body=json.dumps(payload), headers=cabecalhos)
    resposta = conexao.getresponse()
    corpo = resposta.read().decode("utf-8")
    conexao.close()
    return resposta.status, json.loads(corpo)


@pytest.fixture
def servidor(tmp_path):
    cfg = make_config(tmp_path, inbox_token="token-de-teste")
    Handler.config = cfg
    httpd = ServidorInbox(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield cfg, httpd.server_address[1]
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=3)


def test_health_nao_expoe_caminho_da_fila(servidor):
    _cfg, porta = servidor
    conexao = http.client.HTTPConnection("127.0.0.1", porta, timeout=5)
    conexao.request("GET", "/health")
    resposta = conexao.getresponse()
    dados = json.loads(resposta.read().decode("utf-8"))
    conexao.close()
    assert resposta.status == 200
    assert dados["status"] == "ok"
    assert "fila" not in dados


def test_post_sem_token_retorna_401(servidor):
    cfg, porta = servidor
    status, dados = _post(porta, {"id": "inbox_01", "tipo": "browser", "instrucao": "x"})
    assert status == 401
    assert "token" in dados["erro"]
    assert not (cfg.queue_dir / "inbox_01.json").exists()


def test_post_usa_token_do_cabecalho_e_rejeita_id_duplicado(servidor):
    cfg, porta = servidor
    payload = {"id": "inbox_02", "tipo": "browser", "instrucao": "Acesse https://example.com"}
    status, dados = _post(porta, payload, token=cfg.inbox_token)
    assert status == 200 and dados["ok"] is True
    assert (cfg.queue_dir / "inbox_02.json").exists()
    assert "token" not in json.loads((cfg.queue_dir / "inbox_02.json").read_text(encoding="utf-8"))

    status2, dados2 = _post(porta, payload, token=cfg.inbox_token)
    assert status2 == 409
    assert "id" in dados2
