from __future__ import annotations

from autoagent.tasks.whatsapp import _parece_contato, _resultado_menciona


def test_parece_contato_exige_nome_exato_ou_numero():
    assert _parece_contato("Mãe", "mae")
    assert _parece_contato("João Silva", "João Silva")
    assert not _parece_contato("João Silva", "João")
    assert _parece_contato("+55 11 91234-5678", "5511912345678")


def test_resultado_menciona_filtra_pelo_texto_da_busca():
    assert _resultado_menciona("João Silva\nÚltima mensagem", "joao")
    assert not _resultado_menciona("Maria Souza\nÚltima mensagem", "joao")
