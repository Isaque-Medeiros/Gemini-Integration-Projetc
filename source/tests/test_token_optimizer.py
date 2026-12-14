from __future__ import annotations

from autoagent.token_optimizer import compactar_elementos, compactar_texto


def test_compactar_texto_preserva_repeticao_legitima_nao_consecutiva():
    assert compactar_texto("A\nB\nA") == "A\nB\nA"
    assert compactar_texto("A\nA\nB") == "A\nB"


def test_compactar_elementos_preserva_controles_repetidos_com_indice():
    itens = [
        {"tipo": "button", "rotulo": "Excluir", "indice": 3},
        {"tipo": "button", "rotulo": "Excluir", "indice": 7},
    ]
    texto, total = compactar_elementos(itens, max_itens=10, preservar_indice=True)
    assert total == 2
    assert "[3]" in texto and "[7]" in texto
    assert texto.count("Excluir") == 2
