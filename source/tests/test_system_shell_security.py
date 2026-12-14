from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from autoagent.tasks.system_shell import (
    SystemShellCommandError,
    SystemShellError,
    SystemShellTimeout,
    rodar_system_shell,
)


@pytest.fixture(autouse=True)
def limpar_modo_restrito(monkeypatch):
    monkeypatch.delenv("SEGURANCA_RESTRITA", raising=False)


def _ordem(**extra):
    base = dict(
        dry_run=False,
        comando="",
        gui_actions=[],
        timeout_s=10,
        shell="cmd",
        cwd="",
        id="shell_test",
    )
    base.update(extra)
    return SimpleNamespace(**base)


def test_modo_restrito_desabilita_system_shell(monkeypatch):
    monkeypatch.setenv("SEGURANCA_RESTRITA", "true")
    with pytest.raises(SystemShellError):
        rodar_system_shell(_ordem(comando="exit 0"), SimpleNamespace())


@pytest.mark.skipif(os.name != "nt", reason="system_shell usa cmd.exe do Windows")
def test_comando_com_exit_code_nao_zero_vira_erro_com_saida():
    with pytest.raises(SystemShellCommandError) as exc:
        rodar_system_shell(_ordem(comando="exit 7"), SimpleNamespace())
    assert "exit_code: 7" in exc.value.saida


def test_classes_de_erro_tem_status_correto():
    assert SystemShellTimeout.status == "TIMEOUT"
    assert SystemShellCommandError.status == "ERRO"
