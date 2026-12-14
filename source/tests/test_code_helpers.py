from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from autoagent.tasks.code import (
    CodeEngineError,
    _env_para_dsh,
    _garantir_gitignore,
    _permission_mode_efetivo,
    _varrer_segredos_staged,
    publicar_no_github,
)


def test_env_do_dsh_remove_credenciais_mas_mantem_a_chave_do_provedor(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "nao-deve-ir")
    monkeypatch.setenv("MEU_TOKEN", "nao-deve-ir")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "valor-do-ambiente")
    cfg = SimpleNamespace(deepseek_api_key="chave-configurada")
    env = _env_para_dsh(cfg)
    assert "OPENAI_API_KEY" not in env
    assert "MEU_TOKEN" not in env
    assert env["DEEPSEEK_API_KEY"] == "chave-configurada"


def test_modo_restrito_forca_workspace_write(monkeypatch):
    monkeypatch.setenv("SEGURANCA_RESTRITA", "true")
    cfg = SimpleNamespace(dsh_permission_mode="danger-full-access")
    assert _permission_mode_efetivo(cfg) == "workspace-write"
    monkeypatch.setenv("SEGURANCA_RESTRITA", "false")
    assert _permission_mode_efetivo(cfg) == "danger-full-access"


def test_garantir_gitignore_preserva_existente_e_nao_duplica(tmp_path):
    caminho = tmp_path / ".gitignore"
    caminho.write_text("minha-pasta/\n", encoding="utf-8")
    _garantir_gitignore(tmp_path)
    conteudo = caminho.read_text(encoding="utf-8")
    assert "minha-pasta/" in conteudo
    assert ".env" in conteudo
    _garantir_gitignore(tmp_path)
    assert caminho.read_text(encoding="utf-8") == conteudo


def test_publicar_sem_git_falha_com_orientacao(monkeypatch, tmp_path):
    monkeypatch.setattr("autoagent.tasks.code.shutil.which", lambda nome: None)
    with pytest.raises(CodeEngineError) as exc:
        publicar_no_github(tmp_path, "meu-repo", SimpleNamespace(allow_git_push=True))
    assert "winget" in str(exc.value)


def test_scanner_de_segredos_aborta_publicacao(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git não instalado")
    segredo = "sk-" + "A" * 24
    (tmp_path / "app.py").write_text(f'API_KEY = "{segredo}"\n', encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    achados = _varrer_segredos_staged(tmp_path)
    assert any("app.py" in achado and "chave API" in achado for achado in achados)
