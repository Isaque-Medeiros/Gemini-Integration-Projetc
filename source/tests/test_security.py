from __future__ import annotations

from pathlib import Path

import pytest

from autoagent.security import (
    is_within,
    redact_json_text,
    redact_sensitive,
    safe_filename,
    strip_sensitive,
    validate_recipient,
    validate_url,
)


def test_safe_filename_remove_caracteres_invalidos():
    assert safe_filename('a<b>c:d"e/f\\g|h?i*j') == "a_b_c_d_e_f_g_h_i_j"
    assert safe_filename("   ") == "arquivo"


def test_is_within_aceita_filho_mas_nao_pai():
    base = Path("C:/projeto")
    assert is_within(base / "sub" / "arquivo.txt", [base])
    assert not is_within(base.parent, [base])


def test_validate_url_sempre_bloqueia_esquemas_perigosos():
    with pytest.raises(ValueError):
        validate_url("file:///C:/Windows/win.ini", [])
    with pytest.raises(ValueError):
        validate_url("data:text/html,<h1>x</h1>", [])
    assert validate_url("https://example.com/a", []) == "https://example.com/a"


def test_validate_url_file_so_com_opt_in(monkeypatch):
    monkeypatch.delenv("SEGURANCA_RESTRITA", raising=False)
    assert validate_url("file:///C:/x.html", [], permitir_file=True).startswith("file://")
    monkeypatch.setenv("SEGURANCA_RESTRITA", "true")
    with pytest.raises(ValueError):
        validate_url("file:///C:/x.html", [], permitir_file=True)


def test_validate_url_modo_restrito_exige_allowlist(monkeypatch):
    monkeypatch.setenv("SEGURANCA_RESTRITA", "true")
    with pytest.raises(ValueError):
        validate_url("https://github.com", [])
    assert validate_url("https://github.com", ["github.com"]).startswith("https://")
    with pytest.raises(ValueError):
        validate_url("https://example.com", ["github.com"])


def test_validate_recipient_modo_restrito_exige_allowlist(monkeypatch):
    monkeypatch.setenv("SEGURANCA_RESTRITA", "true")
    with pytest.raises(ValueError):
        validate_recipient("Mae", [])
    assert validate_recipient("Mãe", ["mae"]) == "Mãe"


def test_redacao_de_segredos_em_dict_e_json():
    dados = {
        "id": "x",
        "senha": "segredo",
        "nested": [{"token": "abc", "ok": "sim"}],
    }
    redigido = redact_sensitive(dados)
    assert redigido["senha"] == "***"
    assert redigido["nested"][0]["token"] == "***"
    assert redigido["nested"][0]["ok"] == "sim"

    sem = strip_sensitive(dados)
    assert "senha" not in sem
    assert "token" not in sem["nested"][0]
    assert sem["nested"][0]["ok"] == "sim"

    texto = redact_json_text('{"senha": "abc", "outro": "ok"}')
    assert "abc" not in texto
    assert "***" in texto
    assert "outro" in texto
