from __future__ import annotations

from autoagent.skill_memory import SkillMemory, normalizar_instrucao
from tests.helpers import make_config


def test_normalizar_instrucao_gera_placeholders_e_parametros():
    padrao, params = normalizar_instrucao(
        'Enviar "Bom dia!" em https://chat.google.com/u/0/ para Joao Silva',
        entidades={"destinatario": "Joao Silva"},
    )
    assert "{destinatario}" in padrao
    assert "{url}" in padrao
    assert "{texto}" in padrao
    assert params["destinatario"] == "Joao Silva"
    assert params["url"] == "https://chat.google.com/u/0/"
    assert params["texto"] == "Bom dia!"


def test_skill_memory_grava_e_faz_replay_parametrizado(tmp_path):
    cfg = make_config(tmp_path)
    mem = SkillMemory(cfg)

    acoes = [
        {"acao": "navigate", "url": "https://chat.google.com"},
        {"acao": "type", "campo": "Mensagem", "texto": "Relatório pronto", "enviar": True},
    ]
    rec = mem.registrar_sucesso(
        'Abrir https://chat.google.com e digitar "Relatório pronto"',
        acoes,
        duracao_s=3.2,
    )
    assert rec is not None
    arq = cfg.state_dir / "skills" / f"{rec.slug}.json"
    assert arq.exists()
    assert rec.sucessos == 1
    assert rec.taxa_sucesso == 1.0

    # Replay com URL e texto diferentes mantendo placeholders resolvidos
    hit = mem.buscar('Abrir https://web.whatsapp.com e digitar "Tudo certo por aqui"')
    assert hit is not None
    skill_encontrada, acoes_instanciadas, params = hit
    assert skill_encontrada.slug == rec.slug
    assert params["url"] == "https://web.whatsapp.com"
    assert params["texto"] == "Tudo certo por aqui"
    assert acoes_instanciadas[0]["url"] == "https://web.whatsapp.com"
    assert acoes_instanciadas[1]["texto"] == "Tudo certo por aqui"


def test_skill_memory_filtra_skill_com_baixa_taxa_de_sucesso(tmp_path):
    cfg = make_config(tmp_path)
    mem = SkillMemory(cfg)
    rec = mem.registrar_sucesso("Abrir https://example.com", [{"acao": "navigate", "url": "https://example.com"}])
    assert rec is not None

    mem.registrar_falha(rec.slug)
    mem.registrar_falha(rec.slug)
    # 1 sucesso / 3 execuções = 0.3333 < 0.5 -> não deve ser reaproveitada
    assert mem.buscar("Abrir https://example.org") is None
