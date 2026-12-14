from __future__ import annotations

from types import SimpleNamespace

import pytest

from autoagent.tasks.browser import (
    _JS_OBSERVAR,
    _dominios_da_ordem,
    _host_permitido,
    _validar_navegacao,
)


@pytest.fixture(autouse=True)
def limpar_modo_restrito(monkeypatch):
    monkeypatch.delenv("SEGURANCA_RESTRITA", raising=False)


def test_dominios_da_ordem_normaliza_e_remove_vazios():
    assert _dominios_da_ordem(["GitHub.com", "", " .example.com "]) == [
        "github.com",
        "example.com",
    ]
    assert _dominios_da_ordem(None) == []


def test_allowlist_da_ordem_vale_mesmo_sem_modo_restrito():
    cfg = SimpleNamespace(allowed_domains=[], browser_allow_file_urls=False)
    assert _host_permitido("github.com", cfg, ["github.com"])
    assert _host_permitido("api.github.com", cfg, ["github.com"])
    assert not _host_permitido("example.com", cfg, ["github.com"])


def test_modo_restrito_usa_allowlist_global(monkeypatch):
    monkeypatch.setenv("SEGURANCA_RESTRITA", "true")
    cfg = SimpleNamespace(allowed_domains=["example.com"], browser_allow_file_urls=False)
    assert _host_permitido("sub.example.com", cfg, [])
    assert not _host_permitido("evil.com", cfg, [])


def test_navegacao_bloqueia_file_por_padrao():
    cfg = SimpleNamespace(allowed_domains=[], browser_allow_file_urls=False)
    with pytest.raises(ValueError):
        _validar_navegacao("file:///C:/x.html", cfg, [])
    _validar_navegacao("https://example.com", cfg, [])


def test_js_observar_limpa_indices_antigos():
    assert "removeAttribute('data-aa-idx')" in _JS_OBSERVAR
