from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from autoagent import media_capture
from autoagent.tasks import desktop_jarvis as dj_mod
from autoagent.tasks import whatsapp as wa_mod
from autoagent.tasks.desktop_jarvis import (
    DesktopError,
    DesktopJarvis,
    Elemento,
    SecurityBoundaryError,
    plano_deterministico,
)
from autoagent.token_optimizer import _tarefa_leve, planejar
from tests.helpers import make_config


def test_plano_deterministico_regex_video_e_fast_path_so():
    # Bug antigo: "v[íi]deo" literal nunca casava em "vídeo"
    assert plano_deterministico("colocar o vídeo em tela cheia") == [
        {"acao": "clicar_primeiro_video"},
        {"acao": "fullscreen"},
    ]

    assert plano_deterministico("bloqueie a máquina") == [{"acao": "lock_workstation"}]
    assert plano_deterministico("bloquear tela") == [{"acao": "lock_workstation"}]
    assert plano_deterministico("desbloquear a máquina") == [
        {"acao": "unlock_workstation_unsupported"}
    ]

    assert plano_deterministico("minimizar tudo") == [{"acao": "hotkey", "teclas": ["win", "d"]}]
    assert plano_deterministico("fechar aba") == [{"acao": "hotkey", "teclas": ["ctrl", "w"]}]
    assert plano_deterministico("nova aba") == [{"acao": "hotkey", "teclas": ["ctrl", "t"]}]
    assert plano_deterministico("alternar janela") == [{"acao": "hotkey", "teclas": ["alt", "tab"]}]
    assert plano_deterministico("aumentar volume") == [{"acao": "press", "tecla": "volumeup"}]
    assert plano_deterministico("silenciar") == [{"acao": "press", "tecla": "volumemute"}]


def test_unlock_workstation_falha_imediato_sem_chamar_llm(tmp_path):
    cfg = make_config(tmp_path)
    chamadas_llm = []

    class _LlmProibido:
        def complete_json(self, *args, **kwargs):
            chamadas_llm.append((args, kwargs))
            raise AssertionError("Não deveria chamar LLM ao tentar desbloquear Windows.")

    jarvis = DesktopJarvis(cfg, _LlmProibido(), ordem_id="unlock_test")
    with pytest.raises(SecurityBoundaryError, match="Secure Desktop"):
        jarvis.rodar("desbloquear a máquina", max_steps=5)
    assert chamadas_llm == []


def test_click_xy_aceita_zero_zero_e_atualiza_ultimo_clique(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    cliques = []

    class _PyAutoFake:
        def moveTo(self, x, y, duration=0.0):
            pass

        def click(self, x, y, clicks=1, interval=0.0, button="left"):
            cliques.append((x, y, clicks, button))

    monkeypatch.setattr(dj_mod, "_pyauto", lambda _cfg: _PyAutoFake())
    monkeypatch.setattr(dj_mod.time, "sleep", lambda _s: None)

    jarvis = DesktopJarvis(cfg, None, ordem_id="click_zero")
    alvo, res = jarvis.executar({"acao": "click_xy", "x": 0, "y": 0})
    assert alvo == "(0,0)"
    assert "clicou (0,0)" in res
    assert cliques == [(0, 0, 1, "left")]
    assert jarvis._ultimo_clique == (0, 0)

    with pytest.raises(DesktopError):
        jarvis.executar({"acao": "click_xy", "x": None, "y": 10})


def test_ocr_preserva_rotulos_curtos_e_observar_ativa_ocr_em_moldura_chrome(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    jarvis = DesktopJarvis(cfg, None, ordem_id="ocr_test")
    assert jarvis._orcamento_ocr >= 12

    itens = [
        {"texto": "B", "x": 10, "y": 20},
        {"texto": "+", "x": 30, "y": 20},
        {"texto": "|", "x": 40, "y": 20},
        {"texto": ".", "x": 50, "y": 20},
        {"texto": "OK", "x": 70, "y": 20},
    ]
    resumo, qtd = jarvis._resumir_ocr(itens)
    assert qtd == 3
    assert "B@(10,20)" in resumo
    assert "+@(30,20)" in resumo
    assert "OK@(70,20)" in resumo
    assert "|@" not in resumo

    # UIA retorna só 3 botões genéricos da janela do Chrome -> observar() deve ativar OCR
    monkeypatch.setattr(jarvis, "listar_janelas", lambda: [{"handle": 1, "titulo": "Chrome", "visivel": True}])
    monkeypatch.setattr(jarvis, "janela_em_foco", lambda: {"handle": 1, "titulo": "Chrome"})
    monkeypatch.setattr(
        jarvis,
        "arvore_uia",
        lambda *_a, **_k: [
            Elemento(1, "Button", "Minimizar", 0, 0, 10, 10),
            Elemento(2, "Button", "Maximizar", 10, 0, 10, 10),
            Elemento(3, "Button", "Fechar", 20, 0, 10, 10),
        ],
    )
    monkeypatch.setattr(jarvis, "ocr_textos", lambda max_itens=40: [{"texto": "B", "x": 50, "y": 80}])

    estado = jarvis.observar(incluir_ocr=False)
    assert "TEXTOS NA TELA (OCR" in estado
    assert '"B" @(50,80)' in estado


def test_whatsapp_enviar_por_busca_nao_duplica_consulta(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    consultas = []
    cliques = []

    class _ItemFake:
        def click(self, timeout=8000):
            cliques.append(timeout)

    class _ItensFake:
        def nth(self, _idx):
            return _ItemFake()

    class _PageFake:
        def goto(self, *_a, **_k):
            pass

        def wait_for_timeout(self, _ms):
            pass

    class _BotaoFake:
        def click(self):
            pass

    page = _PageFake()
    monkeypatch.setattr(wa_mod, "_sessao_autenticada", lambda *_a, **_k: True)
    monkeypatch.setattr(wa_mod, "_primeiro", lambda _p, chave, timeout_ms=8000: _BotaoFake())
    monkeypatch.setattr(
        wa_mod,
        "_consultar_contato",
        lambda _p, _b, dest: consultas.append(dest),
    )
    monkeypatch.setattr(wa_mod, "_resultados_busca", lambda *_a: [0])
    monkeypatch.setattr(wa_mod, "_itens_busca", lambda _p: _ItensFake())
    monkeypatch.setattr(wa_mod, "_titulo_conversa", lambda _p: "Maria")
    monkeypatch.setattr(wa_mod, "_digitar", lambda *_a: None)
    monkeypatch.setattr(wa_mod, "_confirmar_envio", lambda *_a: None)

    res = wa_mod._enviar_por_busca(page, "Maria", "Oi", None, cfg, 30)
    assert "enviada" in res
    assert consultas == ["Maria"]  # exatamente 1 consulta, sem duplicação!
    assert len(cliques) == 1


def test_whatsapp_anexar_e_enviar_aguarda_preview_antes_de_clicar(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    anexo = tmp_path / "foto.png"
    anexo.write_bytes(b"png")

    eventos = []

    class _LocatorFake:
        def __init__(self, name="loc"):
            self.name = name

        @property
        def first(self):
            return self

        @property
        def last(self):
            return self

        def set_input_files(self, path, timeout=15000):
            eventos.append(("set_input_files", Path(path).name))

        def click(self):
            eventos.append(("click", self.name))

        def is_enabled(self):
            return True

    class _KeyboardFake:
        def type(self, texto, delay=15):
            eventos.append(("type", texto))

    class _PageFake:
        keyboard = _KeyboardFake()

        def wait_for_timeout(self, _ms):
            pass

        def locator(self, seletor):
            return _LocatorFake(seletor)

    def _aguardar_fake(_page, timeout_ms=10_000):
        eventos.append(("preview_ok", timeout_ms))
        return True

    monkeypatch.setattr(wa_mod, "_aguardar_preview_anexo", _aguardar_fake)
    monkeypatch.setattr(
        wa_mod,
        "_primeiro",
        lambda _p, chave, timeout_ms=8000: _LocatorFake("botao_enviar_anexo")
        if chave == "botao_enviar_anexo"
        else None,
    )

    wa_mod._anexar_e_enviar(_PageFake(), _LocatorFake("caixa"), anexo, "Minha foto", cfg)
    assert ("set_input_files", "foto.png") in eventos
    assert ("preview_ok", 12_000) in eventos
    assert ("type", "Minha foto") in eventos
    assert ("click", "botao_enviar_anexo") in eventos
    assert (
        eventos.index(("preview_ok", 12_000))
        < eventos.index(("type", "Minha foto"))
        < eventos.index(("click", "botao_enviar_anexo"))
    )


def test_tarefa_leve_nao_rebaixa_tarefas_gui_ou_multietapa(tmp_path):
    assert not _tarefa_leve("abra o site e desenhe uma casa")
    assert not _tarefa_leve("abra o google chat na conversa X e envie imagem")
    assert not _tarefa_leve("bloqueie a máquina")
    assert not _tarefa_leve("abra o bloco de notas e escreva olá mundo")
    assert _tarefa_leve("Resuma o texto principal da página.")

    cfg = make_config(tmp_path, token_economy_modo=True)

    class _LlmOnline:
        def ollama_available(self):
            return True

    ordem_complexa = SimpleNamespace(
        tipo="browser",
        modelo="deepseek-api",
        modo_economia=True,
        instrucao="Abra o site de desenho e desenhe uma casa com pincel",
    )
    plano = planejar(ordem_complexa, cfg, llm=_LlmOnline())
    assert plano.modelo == "deepseek-api"
    assert not plano.forcou_local


def test_media_capture_suporta_monitor_index_e_dimensoes_pares(monkeypatch):
    monitores = [
        {"left": -1920, "top": 0, "width": 3840, "height": 1080},
        {"left": 0, "top": 0, "width": 1920, "height": 1080},
        {"left": -1920, "top": 0, "width": 1920, "height": 1080},
    ]

    class _SctFake:
        def __init__(self):
            self.monitors = monitores

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    monkeypatch.setattr(media_capture, "_abrir_mss", lambda: _SctFake())
    assert media_capture._tela_principal(0) == monitores[0]
    assert media_capture._tela_principal(1) == monitores[1]
    assert media_capture._tela_principal(2) == monitores[2]
    assert media_capture._tela_principal(99) == monitores[1]
