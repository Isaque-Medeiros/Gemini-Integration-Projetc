from __future__ import annotations

from types import SimpleNamespace

import pytest

from autoagent import google_accounts as ga


def _perfis() -> list[dict]:
    return [
        {"perfil": "Profile 1", "email": "joao@example.com", "nome": "João", "nome_conta": "João Silva"},
        {"perfil": "Profile 2", "email": "silva@example.com", "nome": "Ana", "nome_conta": "Ana Silva"},
    ]


def test_resolver_perfil_por_nome_parcial_ambiguo_falha(monkeypatch):
    monkeypatch.setattr(ga, "listar_perfis", lambda config: _perfis())
    with pytest.raises(ga.GoogleAccountsError) as exc:
        ga.resolver_perfil(SimpleNamespace(), "silva")
    assert "ambígua" in str(exc.value)


def test_resolver_perfil_exato_por_diretorio(monkeypatch):
    monkeypatch.setattr(ga, "listar_perfis", lambda config: _perfis())
    perfil = ga.resolver_perfil(SimpleNamespace(), "Profile 2")
    assert perfil["email"] == "silva@example.com"


def test_guardar_senha_em_ordem_e_recusado_por_padrao():
    ordem = SimpleNamespace(acao="guardar_senha", conta="x@example.com", senha="segredo", dry_run=False)
    config = SimpleNamespace(permitir_senha_em_ordem=False)
    with pytest.raises(ga.GoogleAccountsError) as exc:
        ga.executar_gerenciar_contas(ordem, config)
    assert "credencial" in str(exc.value)
