from __future__ import annotations

from types import SimpleNamespace

import pytest

from autoagent import vision_som
from autoagent.coordinates import MonitorInfo, ScreenGeometry
from autoagent.screen_shield import (
    ScreenShieldError,
    ativar_screen_shield,
    desbloquear_screen_shield,
    screen_shield_ativo,
)
from autoagent.tasks import desktop_jarvis as dj_mod
from autoagent.tasks.desktop_jarvis import (
    DesktopJarvis,
    Elemento,
    SecurityBoundaryError,
    gerar_pontos_forma,
    interpolar_trajetoria,
    verificar_pos_condicao,
)
from tests.helpers import make_config


def test_draw_path_interpola_limita_e_chama_mousedown_mouseup(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    eventos = []

    class _PyAutoFake:
        def moveTo(self, x, y, duration=0.0):
            eventos.append(("moveTo", x, y))

        def mouseDown(self, button="left"):
            eventos.append(("mouseDown", button))

        def mouseUp(self, button="left"):
            eventos.append(("mouseUp", button))

    monkeypatch.setattr(dj_mod, "_pyauto", lambda _cfg: _PyAutoFake())
    monkeypatch.setattr(dj_mod.time, "sleep", lambda _s: None)

    jarvis = DesktopJarvis(cfg, None, ordem_id="draw_test")
    # Monitor secundário à esquerda (-1920..0) + primário (0..1920)
    geom = ScreenGeometry.from_mss(
        [
            {"left": -1920, "top": 0, "width": 3840, "height": 1080},
            {"left": 0, "top": 0, "width": 1920, "height": 1080},
            {"left": -1920, "top": 0, "width": 1920, "height": 1080},
        ]
    )
    monkeypatch.setattr(jarvis, "_geometria", lambda: geom)
    monkeypatch.setattr(jarvis, "janela_em_foco", lambda: None)

    # Ponto fora do limite esquerdo (-2500) deve ser limitado a -1920
    alvo, res = jarvis.executar(
        {
            "acao": "draw_path",
            "pontos": [[-2500, 200], [-1500, 400]],
            "passos_interpolacao": 5,
            "pause": 0,
        }
    )
    assert "pontos" in alvo
    assert "traço contínuo" in res
    assert eventos[0] == ("moveTo", -1920, 200)
    assert eventos[1] == ("mouseDown", "left")
    assert eventos[-1] == ("mouseUp", "left")
    # Garante pontos intermediários interpolados (6 moveTos + down + up >= 8)
    assert sum(1 for ev in eventos if ev[0] == "moveTo") == 6

    # Primitivas geométricas (linha, retangulo, circulo, curva_bezier)
    for forma in ("linha", "retangulo", "circulo", "curva_bezier"):
        pts = gerar_pontos_forma(forma, {"left": 100, "top": 100, "width": 500, "height": 400})
        assert len(pts) >= 5
    assert len(interpolar_trajetoria([[0, 0], [100, 0]], passos_por_segmento=4)) == 5


def test_garantia_de_foco_recupera_janela_quando_popup_rouba_foco(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    estado_foco = {"titulo": "Notificação do Sistema"}
    cliques = []

    class _PyAutoFake:
        def moveTo(self, x, y, duration=0.0):
            pass

        def click(self, x, y, clicks=1, interval=0.0, button="left"):
            cliques.append((estado_foco["titulo"], x, y))

    monkeypatch.setattr(dj_mod, "_pyauto", lambda _cfg: _PyAutoFake())
    monkeypatch.setattr(dj_mod.time, "sleep", lambda _s: None)

    jarvis = DesktopJarvis(cfg, None, ordem_id="foco_test")
    monkeypatch.setattr(jarvis, "janela_em_foco", lambda: {"handle": 1, "titulo": estado_foco["titulo"]})

    def _focar_fake(titulo):
        estado_foco["titulo"] = titulo
        jarvis._janela_alvo = titulo
        return titulo

    monkeypatch.setattr(jarvis, "_focar_por_titulo", _focar_fake)
    jarvis.executar({"acao": "click_xy", "x": 300, "y": 400}, janela="Paint")
    assert cliques == [("Paint", 300, 400)]


def test_bloqueio_de_falso_done_quando_diff_perceptual_zero(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    estado_stroke = {"n": 0}

    class _PyAutoFake:
        def moveTo(self, x, y, duration=0.0):
            pass

        def mouseDown(self, button="left"):
            estado_stroke["n"] += 1

        def mouseUp(self, button="left"):
            pass

    monkeypatch.setattr(dj_mod, "_pyauto", lambda _cfg: _PyAutoFake())
    monkeypatch.setattr(dj_mod.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        vision_som,
        "diff_perceptual",
        lambda antes, depois, regiao=None: 0.0 if antes == depois else 0.15,
    )

    # Passo 1: draw_path sem mudança visual (diff=0)
    # Passo 2: modelo tenta 'objetivo_concluido' prematuro -> BLOQUEADO!
    # Passo 3: modelo seleciona ferramenta / desenha de novo e tela muda (diff=0.15)
    # Passo 4: modelo chama 'objetivo_concluido' -> aceito e encerra checklist!
    respostas = iter(
        [
            {"acao": "draw_path", "forma": "linha", "motivo": "tenta 1"},
            {"acao": "objetivo_concluido", "motivo": "acha que terminou"},
            {"acao": "draw_path", "forma": "retangulo", "motivo": "agora com pincel"},
            {"acao": "objetivo_concluido", "motivo": "traço confirmado", "resposta": "Retângulo desenhado no Paint"},
        ]
    )

    class _LlmFake:
        def select_route(self, cap, preferred_model=""):
            return "vision-cloud"

        def complete_json(self, prompt, sistema="", **_k):
            if "objetivos" in sistema:
                return {"objetivos": [str(prompt)]}
            return next(respostas)

        def chat_vision(self, *_a, **_k):
            import json

            return json.dumps(next(respostas))

    jarvis = DesktopJarvis(cfg, _LlmFake(), ordem_id="anti_fp")
    monkeypatch.setattr(jarvis, "observar", lambda **_k: "JANELA: Paint")
    monkeypatch.setattr(jarvis, "arvore_uia", lambda *_a, **_k: [Elemento(1, "Button", "Minimizar", 0, 0, 10, 10)])
    monkeypatch.setattr(jarvis, "_estado_rapido", lambda: (10, "Paint", 1))
    monkeypatch.setattr(
        jarvis,
        "_capturar_regiao_bytes",
        lambda regiao=None: (
            b"tela_branca" if estado_stroke["n"] < 2 else b"tela_desenhada",
            {"left": 0, "top": 0, "width": 800, "height": 600},
        ),
    )

    res = jarvis.rodar("Desenhe um retângulo no Paint", max_steps=8, deterministico=False)
    assert res.sucesso is True
    assert "Retângulo desenhado" in res.resposta
    acoes = [p.acao for p in res.passos]
    assert "objetivo_bloqueado" in acoes

    # Função direta verificar_pos_condicao também detecta diff == 0 e bloqueia done falso
    ok_v, diag = verificar_pos_condicao(
        (1, "Paint", 1),
        (1, "Paint", 1),
        "Desenhe um círculo",
        acao="draw_path",
        img_antes=b"a",
        img_depois=b"a",
    )
    assert ok_v is False and "não mudou" in diag
    ok_done, diag_done = verificar_pos_condicao(
        (1, "Paint", 1),
        (1, "Paint", 1),
        "Desenhe um círculo",
        acao="done",
        desenho_validado=False,
    )
    assert ok_done is False and "BLOQUEIO" in diag_done


def test_loop_multimodal_som_traduz_som_id_para_monitor_secundario(tmp_path, monkeypatch):
    cfg = make_config(tmp_path, vision_enabled=True, som_overlay_enabled=True)
    cliques = []

    class _PyAutoFake:
        def moveTo(self, x, y, duration=0.0):
            pass

        def click(self, x, y, clicks=1, interval=0.0, button="left"):
            cliques.append((x, y))

    monkeypatch.setattr(dj_mod, "_pyauto", lambda _cfg: _PyAutoFake())
    monkeypatch.setattr(dj_mod.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        vision_som,
        "detectar_regioes_visuais_opencv",
        lambda _raw: [{"x": 100, "y": 50, "width": 40, "height": 40}],
    )
    monkeypatch.setattr(
        vision_som,
        "anotar_som",
        lambda _raw, cands: (
            b"som_png",
            {1: {"x": 100, "y": 50, "width": 40, "height": 40, "cx": 120, "cy": 70, "origem": "opencv", "rotulo": "pincel"}},
        ),
    )

    geom = ScreenGeometry(
        [
            MonitorInfo(index=1, left=0, top=0, width=1920, height=1080, is_primary=True),
            MonitorInfo(index=2, left=-1920, top=0, width=1920, height=1080, is_primary=False),
        ]
    )

    jarvis = DesktopJarvis(cfg, None, ordem_id="som_sec")
    monkeypatch.setattr(jarvis, "_geometria", lambda: geom)
    monkeypatch.setattr(
        jarvis,
        "_capturar_regiao_bytes",
        lambda regiao=None: (b"raw_png", {"left": -1920, "top": 0, "width": 1920, "height": 1080}),
    )

    chamadas_vlm = []

    class _LlmVlm:
        def select_route(self, cap, preferred_model=""):
            assert cap == "vision"
            return "gemini-flash"

        def chat_vision(self, prompt, imagens=None, **_k):
            chamadas_vlm.append((prompt, imagens))
            return '{"acao":"click_xy","som_id":1,"motivo":"clica icone no monitor esquerdo"}'

    jarvis.llm = _LlmVlm()
    acao, som_mapa, regiao_som = jarvis._decidir_passo(
        entrada="Clique no ícone do pincel",
        modelo="auto",
        prazo=None,
        elementos=[],
        usar_visao=True,
        instrucao="Clique no ícone do pincel",
    )
    assert chamadas_vlm and chamadas_vlm[0][1] == [b"som_png"]
    assert som_mapa[1]["screen_cx"] == -1800 and som_mapa[1]["screen_cy"] == 70
    jarvis.executar(acao, som_mapa=som_mapa, regiao_som=regiao_som)
    assert cliques == [(-1800, 70)]


def test_desktop_jarvis_replay_via_skill_memory_sem_chamar_llm(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    monkeypatch.setattr(dj_mod.time, "sleep", lambda _s: None)
    monkeypatch.setattr(dj_mod, "_pyauto", lambda _cfg: SimpleNamespace(hotkey=lambda *a: None))

    # 1ª execução via LLM gera skill verificada
    respostas = iter(
        [
            {"acao": "hotkey", "teclas": ["ctrl", "k"], "motivo": "atalho"},
            {"acao": "objetivo_concluido", "motivo": "feito"},
            {"acao": "done", "motivo": "ok", "resposta": "Atalho enviado"},
        ]
    )

    class _LlmFake:
        def __init__(self):
            self.chamadas = 0

        def select_route(self, *_a, **_k):
            return "deepseek-api"

        def complete_json(self, prompt, sistema="", **_k):
            if "objetivos" in sistema:
                return {"objetivos": [str(prompt)]}
            self.chamadas += 1
            return next(respostas)

    llm1 = _LlmFake()
    jarvis1 = DesktopJarvis(cfg, llm1, ordem_id="skill_1")
    monkeypatch.setattr(jarvis1, "observar", lambda **_k: "JANELA: App")
    monkeypatch.setattr(jarvis1, "arvore_uia", lambda *_a, **_k: [Elemento(i, "Button", f"B{i}", 0, 0, 20, 20) for i in range(6)])
    monkeypatch.setattr(jarvis1, "_estado_rapido", lambda: (1, "App", 1))
    monkeypatch.setattr(jarvis1, "janela_em_foco", lambda: {"handle": 1, "titulo": "App"})

    res1 = jarvis1.rodar("Executar busca rápida interna do editor", max_steps=6)
    assert res1.sucesso is True
    assert llm1.chamadas >= 1

    # 2ª execução com LLM proibido de ser chamado: SkillMemory resolve com 0 tokens!
    class _LlmProibido:
        def complete_json(self, *_a, **_k):
            raise AssertionError("Não deveria chamar LLM quando há skill em cache!")

    jarvis2 = DesktopJarvis(cfg, _LlmProibido(), ordem_id="skill_2")
    monkeypatch.setattr(jarvis2, "janela_em_foco", lambda: {"handle": 1, "titulo": "App"})
    res2 = jarvis2.rodar("Executar busca rápida interna do editor", max_steps=6)
    assert res2.sucesso is True
    assert "skill em cache" in res2.resposta


def test_screen_shield_logico_bloqueio_e_desbloqueio_com_pin(tmp_path):
    cfg = make_config(tmp_path)
    jarvis = DesktopJarvis(cfg, None, ordem_id="shield_test")

    # Bloqueio lógico com PIN
    alvo, msg = jarvis.executar(
        {"acao": "lock_workstation", "modo_bloqueio": "logico", "pin": "4321", "overlay": False}
    )
    assert alvo == "screen_shield"
    assert "Screen Shield lógico ativado" in msg
    assert screen_shield_ativo(cfg) is True

    # PIN errado falha
    with pytest.raises(ScreenShieldError):
        desbloquear_screen_shield(cfg, pin="0000")
    assert screen_shield_ativo(cfg) is True

    # PIN correto desbloqueia via DesktopJarvis.executar
    _, msg_un = jarvis.executar({"acao": "unlock_workstation", "modo_bloqueio": "logico", "pin": "4321"})
    assert "desbloqueado" in msg_un
    assert screen_shield_ativo(cfg) is False

    # Sem Screen Shield ativo, tentativa de desbloqueio Winlogon ainda levanta SecurityBoundaryError
    with pytest.raises(SecurityBoundaryError):
        jarvis.executar({"acao": "unlock_workstation_unsupported"})

    # Utilitário direto ativar_screen_shield funciona fora do jarvis
    ativar_screen_shield(cfg, motivo="teste direto")
    assert screen_shield_ativo(cfg) is True
    desbloquear_screen_shield(cfg, forcar=True)
    assert screen_shield_ativo(cfg) is False


def test_draw_path_multi_stroke_canvas_e_primitivas(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    eventos = []

    class _PyAutoFake:
        def moveTo(self, x, y, duration=0.0):
            eventos.append(("moveTo", x, y))

        def mouseDown(self, button="left"):
            eventos.append(("mouseDown", button))

        def mouseUp(self, button="left"):
            eventos.append(("mouseUp", button))

    monkeypatch.setattr(dj_mod, "_pyauto", lambda _cfg: _PyAutoFake())
    monkeypatch.setattr(dj_mod.time, "sleep", lambda _s: None)

    canvas = dj_mod.detectar_canvas_desenho(
        None, regiao={"left": 100, "top": 50, "width": 1000, "height": 800}
    )
    assert canvas["left"] >= 100 and canvas["top"] > 50 and canvas["width"] >= 400

    jarvis = DesktopJarvis(cfg, None, ordem_id="dog_strokes")
    monkeypatch.setattr(jarvis, "janela_em_foco", lambda: None)

    alvo, res = jarvis.executar(
        {
            "acao": "draw_path",
            "coord_mode": "canvas",
            "regiao_canvas": {"left": 200, "top": 150, "width": 1000, "height": 600},
            "pause": 0,
            "pause_between": 0,
            "strokes": [
                {"forma": "circulo", "cx": 360, "cy": 350, "r": 120},
                {"forma": "elipse", "cx": 580, "cy": 520, "rx": 160, "ry": 100},
                [[280, 260], [230, 150], [320, 230]],
                {"forma": "arco", "cx": 360, "cy": 390, "rx": 40, "ry": 25, "inicio_graus": 15, "fim_graus": 165},
            ],
        }
    )
    assert "4 traços" in alvo
    assert "multi-traço" in res
    downs = [i for i, ev in enumerate(eventos) if ev[0] == "mouseDown"]
    ups = [i for i, ev in enumerate(eventos) if ev[0] == "mouseUp"]
    assert len(downs) == 4 and len(ups) == 4
    # Garante que cada traço ergue o botão antes de mover para o próximo traço
    for d, u in zip(downs, ups, strict=True):
        assert d < u
    # Todos os pontos mapeados ficam dentro da região do canvas
    xs = [ev[1] for ev in eventos if ev[0] == "moveTo"]
    ys = [ev[2] for ev in eventos if ev[0] == "moveTo"]
    assert min(xs) >= 200 and max(xs) <= 1200
    assert min(ys) >= 150 and max(ys) <= 750

