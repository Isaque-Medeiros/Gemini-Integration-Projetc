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


def test_publicar_bloqueia_arquivo_env_staged_e_protege_gitignore_por_stack(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git não instalado")
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    (tmp_path / "package.json").write_text('{"name":"x"}\n', encoding="utf-8")
    _garantir_gitignore(tmp_path)
    gi = (tmp_path / ".gitignore").read_text(encoding="utf-8")
    assert ".pytest_cache/" in gi and "coverage/" in gi

    # Simula .env adicionado à força no índice (git add -f .env)
    (tmp_path / ".env").write_text("DEEPSEEK_API_KEY=sk-12345678901234567890\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-f", ".env"], cwd=tmp_path, check=True)
    with pytest.raises(CodeEngineError, match=r"\.env"):
        publicar_no_github(tmp_path, "repo-seguro", SimpleNamespace(allow_git_push=True))


def test_publicar_modo_pr_executa_branch_e_gh_pr_create(monkeypatch, tmp_path):
    from autoagent.tasks import code as code_mod

    (tmp_path / ".git").mkdir()
    (tmp_path / "app.py").write_text("print(1)\n", encoding="utf-8")
    comandos = []

    def _run_fake(cmd, cwd, timeout=180):
        comandos.append(list(cmd))
        if cmd[:2] == ["git", "diff"]:
            return 1, ""  # há alterações staged para commitar
        if cmd[:3] == ["git", "remote", "get-url"]:
            return 0, "https://github.com/usuario/meu-repo.git"
        return 0, "ok"

    monkeypatch.setattr(code_mod.shutil, "which", lambda _n: "/usr/bin/git")
    monkeypatch.setattr(code_mod, "_run", _run_fake)
    monkeypatch.setattr(code_mod, "_varrer_segredos_staged", lambda _p: [])

    log_op = publicar_no_github(
        tmp_path,
        "meu-repo",
        SimpleNamespace(allow_git_push=True),
        modo_git="pr",
        branch_pr="feat/climo-auto",
    )
    assert ["git", "checkout", "-B", "feat/climo-auto"] in comandos
    assert any(c[:3] == ["gh", "pr", "create"] for c in comandos)
    assert "gh pr create" in log_op

