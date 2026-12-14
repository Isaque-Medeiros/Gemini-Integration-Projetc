from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from autoagent import executor as executor_module
from autoagent.executor import Executor
from autoagent.reporter import Reporter
from autoagent.schemas import Order
from autoagent.tasks.browser import BrowserError
from autoagent.tasks.system_shell import SystemShellTimeout
from tests.helpers import make_config


class _PlanoFake:
    zero_token = False
    forcou_local = False
    modelo = "deepseek-api"
    modo_economia = False
    motivo = ""

    def descrever(self) -> str:
        return "plano fake"


def test_hibrido_falha_quando_etapa_browser_nao_conclui(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    executor = Executor(cfg, llm=SimpleNamespace(), reporter=Reporter(cfg))
    ordem = Order.parse(
        {
            "id": "hibrido_teste",
            "tipo": "hibrido",
            "modelo": "deepseek-api",
            "pasta_projeto": "ProjetoTeste",
            "instrucao_codigo": "Crie um index.html",
            "instrucao_browser": "Abra http://localhost:8000",
        }
    )

    monkeypatch.setattr(
        executor_module, "rodar_harness_desenvolvimento", lambda *a, **k: "etapa codigo ok"
    )
    monkeypatch.setattr(
        executor_module,
        "rodar_browser_autonomo",
        lambda *a, **k: SimpleNamespace(
            sucesso=False, screenshots=[], resumo=lambda: "navegação falhou"
        ),
    )

    with pytest.raises(BrowserError):
        executor._despachar(ordem, plano=None, prazo=time.monotonic() + 60)


def test_executor_usa_status_timeout_e_preserva_saida_da_excecao(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    executor = Executor(cfg, llm=SimpleNamespace(), reporter=Reporter(cfg))
    ordem = Order.parse(
        {"id": "shell_timeout", "tipo": "system_shell", "comando": "echo hi"}
    )

    monkeypatch.setattr(executor_module, "planejar", lambda *a, **k: _PlanoFake())
    monkeypatch.setattr(executor_module, "executar_bypass", lambda *a, **k: None)

    def explodir(*_args, **_kwargs):
        raise SystemShellTimeout(
            "estourou", saida="saida de teste", artefatos=["a.txt"]
        )

    monkeypatch.setattr(executor, "_despachar", explodir)

    relatorio = executor.executar(ordem)

    assert relatorio.status == "TIMEOUT"
    assert relatorio.detalhes == "saida de teste"
    assert relatorio.artefatos == ["a.txt"]
    assert "SystemShellTimeout" in relatorio.erro
