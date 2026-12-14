from __future__ import annotations

import pytest

from autoagent.schemas import Order, OrderValidationError


def ordem_base() -> dict:
    return {
        "id": "teste_01",
        "tipo": "browser",
        "modelo": "deepseek-api",
        "instrucao": "Acesse https://example.com e resuma.",
    }


def test_order_valida_e_resumo():
    ordem = Order.parse(ordem_base())
    assert ordem.id == "teste_01"
    assert ordem.tipo == "browser"
    assert "teste_01" in ordem.resumo


def test_tipo_invalido_gera_erros_claros():
    dados = ordem_base()
    dados["tipo"] = "nao_existe"
    with pytest.raises(OrderValidationError) as exc:
        Order.parse(dados)
    assert any("tipo" in erro.lower() for erro in exc.value.erros)


def test_assinatura_hmac_detecta_adulteracao():
    dados = ordem_base()
    sem_assinar = Order.parse(dados)
    dados["assinatura"] = sem_assinar.signature("segredo")
    assinada = Order.parse(dados)
    assert assinada.verify("segredo")
    assert not assinada.verify("outro_segredo")

    adulterado = dict(dados)
    adulterado["instrucao"] = "Acesse outro site."
    assert not Order.parse(adulterado).verify("segredo")


def test_to_safe_dict_remove_assinatura_e_redige_segredos():
    dados = ordem_base()
    dados.update({"token": "abc", "assinatura": "xyz", "nested": {"senha": "123"}})
    seguro = Order.parse(dados).to_safe_dict()
    assert "assinatura" not in seguro
    assert seguro["token"] == "***"
    assert seguro["nested"]["senha"] == "***"


def test_guardar_senha_exige_senha_no_schema():
    dados = {
        "id": "conta_01",
        "tipo": "gerenciar_contas_google",
        "acao": "guardar_senha",
        "conta": "teste@example.com",
    }
    with pytest.raises(OrderValidationError) as exc:
        Order.parse(dados)
    assert any("senha" in erro.lower() for erro in exc.value.erros)
