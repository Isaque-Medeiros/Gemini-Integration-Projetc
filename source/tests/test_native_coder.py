from __future__ import annotations

import os
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from autoagent import executor as executor_module
from autoagent.cli_main import cmd_doctor
from autoagent.executor import Executor
from autoagent.reporter import Reporter
from autoagent.schemas import Order
from autoagent.tasks.code import CodeEngineError, resolver_backend_codigo, rodar_harness_desenvolvimento
from autoagent.tasks.native_coder import NativeCoderAgent, NativeCoderError, rodar_codigo_nativo
from autoagent.token_optimizer import planejar
from tests.helpers import make_config


def test_native_coder_cria_detecta_bug_corrige_e_aprova_com_verificacao_real(tmp_path):
    cfg = make_config(tmp_path, deepseek_api_key="sk-fake")
    projeto = tmp_path / "projects" / "MicroCalc"

    # Passo 1: cria app.py com bug intencional (a - b em vez de a + b) e test_app.py
    # Passo 2: cria test_app.py (unittest nativo do Python para rodar sem depender de plugins)
    # Passo 3: tenta chamar finish_project ANTES de rodar testes -> BLOQUEADO!
    # Passo 4: roda python -m unittest -> FALHA real capturada no histórico!
    # Passo 5: lê app.py com read_file
    # Passo 6: corrige com patch_file
    # Passo 7: roda python -m unittest -> PASSA (exit_code=0)!
    # Passo 8: chama finish_project -> ACEITO!
    roteiro = iter(
        [
            {
                "tool": "write_file",
                "args": {
                    "path": "app.py",
                    "content": "def somar(a: int, b: int) -> int:\n    return a - b\n",
                },
            },
            {
                "tool": "write_file",
                "args": {
                    "path": "test_app.py",
                    "content": (
                        "import unittest\n"
                        "from app import somar\n\n"
                        "class CalcTest(unittest.TestCase):\n"
                        "    def test_somar(self):\n"
                        "        self.assertEqual(somar(2, 3), 5)\n"
                    ),
                },
            },
            {
                "tool": "finish_project",
                "args": {"summary": "tentativa prematura"},
            },
            {
                "tool": "run_project_command",
                "args": {"command": "python -m unittest -v"},
            },
            {
                "tool": "read_file",
                "args": {"path": "app.py", "start_line": 1, "end_line": 20},
            },
            {
                "tool": "patch_file",
                "args": {
                    "path": "app.py",
                    "old_text": "return a - b",
                    "new_text": "return a + b",
                },
            },
            {
                "tool": "run_project_command",
                "args": {"command": "python -m unittest -v"},
            },
            {
                "tool": "finish_project",
                "args": {"summary": "Micro-projeto criado, bug corrigido e unittest aprovado."},
            },
        ]
    )
    prompts_vistos = []

    class _LlmFake:
        def select_route(self, capability, preferred_model=""):
            return preferred_model or "deepseek-reasoner"

        def route(self, chave):
            return SimpleNamespace(chave=chave, provider="deepseek-cloud", api_key="sk-fake")

        def ollama_available(self):
            return False

        def complete_json(self, prompt, **_kwargs):
            prompts_vistos.append(prompt)
            return next(roteiro)

    res = rodar_codigo_nativo(
        "Crie um módulo somar com testes unitários.",
        projeto,
        cfg,
        llm=_LlmFake(),
        modelo="deepseek-reasoner",
        max_code_steps=12,
    )

    assert res.sucesso is True
    assert res.modelo == "deepseek-reasoner"
    assert "app.py" in res.arquivos_alterados
    assert "test_app.py" in res.arquivos_alterados
    assert len(res.comandos_executados) == 2
    assert res.comandos_executados[0]["exit_code"] != 0
    assert res.comandos_executados[1]["exit_code"] == 0
    # Agente leu o erro real da falha no prompt antes de corrigir
    assert any("CONCLUSÃO BLOQUEADA" in p for p in prompts_vistos)
    assert any("AssertionError" in p or "FAILED" in p for p in prompts_vistos)
    assert (projeto / "app.py").read_text(encoding="utf-8") == "def somar(a: int, b: int) -> int:\n    return a + b\n"


def test_native_coder_bloqueia_path_traversal_e_command_injection(tmp_path):
    cfg = make_config(tmp_path)
    projeto = tmp_path / "projects" / "Confinado"
    projeto.mkdir(parents=True)
    agente = NativeCoderAgent(projeto, cfg, llm=SimpleNamespace())

    for ruim in ("../../outside.txt", "../segredo.txt", "/etc/passwd"):
        with pytest.raises(NativeCoderError):
            agente.read_file(ruim)
        with pytest.raises(NativeCoderError):
            agente.write_file(ruim, "x")
        with pytest.raises(NativeCoderError):
            agente.list_files(ruim)

    for cmd_ruim in (
        "pytest && rm -rf /",
        "python -c 'print(1)'; echo pwn",
        "powershell -enc AAA",
        "bash -c whoami",
        "python ../fora.py",
    ):
        with pytest.raises(NativeCoderError):
            agente.run_project_command(cmd_ruim)


def test_codigo_funciona_sem_dsh_instalado_e_respeita_backend_codigo(tmp_path):
    dsh_falso = tmp_path / "bin" / "dsh.cmd"
    dsh_falso.parent.mkdir(parents=True)
    dsh_falso.write_text("@echo off", encoding="utf-8")

    cfg_sem_dsh = make_config(tmp_path, dsh_cmd="", gemini_api_key="AIza-fake")
    assert resolver_backend_codigo("auto", "gemini-pro", cfg_sem_dsh) == "native"
    assert resolver_backend_codigo("auto", "deepseek-api", cfg_sem_dsh) == "native"

    cfg_com_dsh = make_config(tmp_path, dsh_cmd=str(dsh_falso), prefer_dsh=True)
    assert resolver_backend_codigo("auto", "gemini-pro", cfg_com_dsh) == "native"
    assert resolver_backend_codigo("auto", "deepseek-local", cfg_com_dsh) == "native"
    assert resolver_backend_codigo("auto", "deepseek-api", cfg_com_dsh) == "dsh"
    assert resolver_backend_codigo("native", "deepseek-api", cfg_com_dsh) == "native"

    # Execução completa tipo='codigo' sem dsh instalado usando LLM mockado
    passos = iter(
        [
            {"tool": "write_file", "args": {"path": "main.py", "content": "print('climo ok')\n"}},
            {"tool": "finish_project", "args": {"summary": "Script gerado e validado"}},
        ]
    )

    class _LlmGemini:
        def select_route(self, cap, preferred_model=""):
            return "gemini-pro"

        def route(self, chave):
            return SimpleNamespace(chave=chave, provider="gemini", api_key="AIza-fake")

        def ollama_available(self):
            return False

        def complete_json(self, *_a, **_k):
            return next(passos)

    saida = rodar_harness_desenvolvimento(
        "Crie main.py simples.",
        cfg_sem_dsh,
        modelo="gemini-pro",
        pasta_projeto="SemDshApp",
        llm=_LlmGemini(),
    )
    assert "MOTOR: native_coder (gemini-pro)" in saida
    assert "py_compile OK" in saida

    # Com backend_codigo='dsh' e dsh ausente, continua falhando explicitamente
    with pytest.raises(CodeEngineError, match="DSH_CMD"):
        rodar_harness_desenvolvimento(
            "Crie main.py",
            cfg_sem_dsh,
            pasta_projeto="FalhaDsh",
            backend_codigo="dsh",
        )


def test_token_optimizer_e_doctor_para_native_coder(tmp_path):
    cfg = make_config(tmp_path, dsh_cmd="", deepseek_api_key="sk-fake", token_economy_modo=True)
    ordem = Order.parse(
        {
            "id": "cod_opt_1",
            "tipo": "codigo",
            "modelo": "deepseek-reasoner",
            "pasta_projeto": "App",
            "instrucao": "Crie uma API.",
        }
    )
    plano = planejar(ordem, cfg, llm=None)
    assert plano.zero_token is False

    # cmd_doctor e warnings() não tratam DSH_CMD ausente como falha fatal quando há LLM
    assert not any("vão falhar" in w for w in cfg.warnings())
    (tmp_path / ".env").write_text("DEEPSEEK_API_KEY=sk-fake\n", encoding="utf-8")
    import contextlib
    import io

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cmd_doctor(cfg)
    saida_doc = buf.getvalue()
    assert "[ok] Motor de código nativo Multi-LLM pronto" in saida_doc
    assert "[!!] DSH_CMD" not in saida_doc


def test_hibrido_inicia_e_encerra_servidor_temporario_sem_vazamento(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    projeto = tmp_path / "projects" / "WebDemo"
    projeto.mkdir(parents=True)
    (projeto / "index.html").write_text("<h1>Climo Online</h1>", encoding="utf-8")

    # Reserva uma porta efêmera livre no localhost
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        porta = s.getsockname()[1]

    executor = Executor(cfg, llm=SimpleNamespace(), reporter=Reporter(cfg))
    ordem = Order.parse(
        {
            "id": "hibrido_srv_1",
            "tipo": "hibrido",
            "modelo": "deepseek-api",
            "pasta_projeto": "WebDemo",
            "instrucao_codigo": "Crie index.html",
            "instrucao_browser": f"Abra http://127.0.0.1:{porta} e leia o título",
        }
    )

    monkeypatch.setattr(executor_module, "rodar_harness_desenvolvimento", lambda *a, **k: "codigo ok")

    capturado: dict[str, object] = {}

    def _browser_fake(*_a, **_k):
        with urllib.request.urlopen(f"http://127.0.0.1:{porta}/", timeout=3) as resp:
            capturado["status"] = resp.status
            capturado["body"] = resp.read().decode("utf-8")
        return SimpleNamespace(sucesso=True, screenshots=[], resumo=lambda: "browser ok")

    monkeypatch.setattr(executor_module, "rodar_browser_autonomo", _browser_fake)

    saida, _ = executor._despachar(ordem, plano=None)
    assert capturado["status"] == 200
    assert "Climo Online" in str(capturado["body"])
    assert "browser ok" in saida

    # Após encerrar o bloco with, a porta deve estar fechada (sem processo filho vazado)
    with pytest.raises(OSError):
        with socket.create_connection(("127.0.0.1", porta), timeout=0.4):
            pass
