from __future__ import annotations

from pathlib import Path

from autoagent.config import Config


def test_booleano_invalido_gera_aviso_e_nao_desliga_em_silencio(monkeypatch, tmp_path):
    monkeypatch.setenv("SEGURANCA_RESTRITA", "talvez")
    cfg = Config.load(env_file=tmp_path / "vazio.env")
    assert cfg.seguranca_restrita is False
    assert any("SEGURANCA_RESTRITA" in aviso for aviso in cfg.warnings())


def test_inteiro_e_porta_invalidos_usam_padrao_com_aviso(monkeypatch, tmp_path):
    monkeypatch.setenv("INBOX_PORT", "99999")
    monkeypatch.setenv("MAX_RETRIES", "muitos")
    cfg = Config.load(env_file=tmp_path / "vazio.env")
    assert cfg.inbox_port == 8787
    assert cfg.max_retries == 2
    avisos = "\n".join(cfg.warnings())
    assert "INBOX_PORT" in avisos
    assert "MAX_RETRIES" in avisos


def test_climo_home_substitui_autoagent_home(monkeypatch, tmp_path):
    monkeypatch.delenv("AUTOAGENT_HOME", raising=False)
    monkeypatch.setenv("CLIMO_HOME", str(tmp_path / "Climo"))
    cfg = Config.load(env_file=tmp_path / "vazio.env")
    assert cfg.base_dir == tmp_path / "Climo"
    assert cfg.queue_dir == tmp_path / "Climo" / "queue"


def test_allow_order_passwords_gera_aviso(monkeypatch, tmp_path):
    monkeypatch.setenv("ALLOW_ORDER_PASSWORDS", "true")
    cfg = Config.load(env_file=tmp_path / "vazio.env")
    assert cfg.permitir_senha_em_ordem is True
    assert any("ALLOW_ORDER_PASSWORDS" in aviso for aviso in cfg.warnings())
