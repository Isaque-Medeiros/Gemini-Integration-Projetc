from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from autoagent import vision_som
from autoagent.tasks import browser as browser_mod
from autoagent.tasks.browser import (
    _JS_OBSERVAR,
    _deve_usar_visao_som,
    _executar,
    _executar_loop_navegacao,
    _observar,
    _validar_navegacao,
)
from autoagent.tasks.web_adapters import CanvasDrawingAdapter
from tests.helpers import make_config


class _LocatorFake:
    def __init__(self, *, visible=True, count_val=1, on_eval=None, on_click=None, on_upload=None):
        self._visible = visible
        self._count = count_val
        self._on_eval = on_eval
        self._on_click = on_click
        self._on_upload = on_upload
        self.hovers = 0
        self.selected = []
        self.filled = []

    @property
    def first(self):
        return self

    def nth(self, _idx):
        return self

    def count(self):
        return self._count

    def is_visible(self):
        return self._visible

    def scroll_into_view_if_needed(self, timeout=5000):
        pass

    def click(self, timeout=10_000):
        if self._on_click:
            self._on_click()

    def hover(self, timeout=8000):
        self.hovers += 1

    def fill(self, texto):
        self.filled.append(texto)

    def select_option(self, valor):
        self.selected.append(valor)

    def set_input_files(self, caminho):
        if self._on_upload:
            self._on_upload(caminho)

    def evaluate(self, js, arg=None):
        if self._on_eval:
            return self._on_eval(js, arg)
        return None


class _MouseFake:
    def __init__(self):
        self.eventos = []

    def click(self, x, y, button="left", click_count=1):
        self.eventos.append(("click", x, y, button, click_count))

    def move(self, x, y, steps=1):
        self.eventos.append(("move", x, y, steps))

    def down(self):
        self.eventos.append(("down",))

    def up(self):
        self.eventos.append(("up",))

    def wheel(self, dx, dy):
        self.eventos.append(("wheel", dx, dy))


class _KeyboardFake:
    def __init__(self):
        self.teclas = []
        self.digitado = []

    def press(self, tecla):
        self.teclas.append(tecla)

    def type(self, texto, delay=15):
        self.digitado.append(texto)


def test_js_observar_v2_cobre_shadow_dom_canvas_svg_e_file_oculto():
    assert "shadowRoot" in _JS_OBSERVAR
    assert "'canvas'" in _JS_OBSERVAR
    assert "'svg'" in _JS_OBSERVAR
    assert "eh_file_input" in _JS_OBSERVAR
    assert "eh_canvas" in _JS_OBSERVAR
    assert '[role="row"]' in _JS_OBSERVAR
    assert "removeAttribute('data-aa-idx')" in _JS_OBSERVAR


def test_observar_multiframe_converte_bbox_para_viewport_global():
    main_frame = SimpleNamespace(
        url="https://app.local/",
        parent_frame=None,
        evaluate=lambda _js, p: {
            "url": "https://app.local/",
            "titulo": "App Desenho",
            "itens": [
                {
                    "i": p["startIndex"],
                    "indice": p["startIndex"],
                    "frame_idx": p["frameIdx"],
                    "frame_url": p["frameUrl"],
                    "tag": "button",
                    "tipo": "button",
                    "rotulo": "Pincel",
                    "bbox": {"x": 10 + p["offsetX"], "y": 15 + p["offsetY"], "width": 32, "height": 32},
                    "visivel": True,
                    "eh_canvas": False,
                    "eh_file_input": False,
                }
            ],
            "texto": "Toolbar principal",
        },
    )

    iframe_el = SimpleNamespace(bounding_box=lambda: {"x": 120.0, "y": 80.0, "width": 600.0, "height": 400.0})
    child_frame = SimpleNamespace(
        url="https://app.local/embed",
        parent_frame=main_frame,
        frame_element=lambda: iframe_el,
        evaluate=lambda _js, p: {
            "url": "https://app.local/embed",
            "titulo": "",
            "itens": [
                {
                    "i": p["startIndex"],
                    "indice": p["startIndex"],
                    "frame_idx": p["frameIdx"],
                    "frame_url": p["frameUrl"],
                    "tag": "canvas",
                    "tipo": "canvas",
                    "rotulo": "canvas 500x350",
                    "bbox": {"x": round(20 + p["offsetX"]), "y": round(10 + p["offsetY"]), "width": 500, "height": 350},
                    "visivel": True,
                    "eh_canvas": True,
                    "eh_file_input": False,
                },
                {
                    "i": p["startIndex"] + 1,
                    "indice": p["startIndex"] + 1,
                    "frame_idx": p["frameIdx"],
                    "frame_url": p["frameUrl"],
                    "tag": "input",
                    "tipo": "file_input",
                    "rotulo": "upload de arquivo",
                    "bbox": {"x": 0, "y": 0, "width": 0, "height": 0},
                    "visivel": False,
                    "eh_canvas": False,
                    "eh_file_input": True,
                },
            ],
            "texto": "Área do iframe",
        },
    )

    page = SimpleNamespace(
        url="https://app.local/",
        frames=[main_frame, child_frame],
        main_frame=main_frame,
    )

    estado = _observar(page, max_itens=50, max_texto=2000)
    assert estado["frames_total"] == 2
    assert len(estado["elementos"]) == 3
    el0, el1, el2 = estado["elementos"]
    assert el0.indice == 0 and el0.frame_idx == 0 and el0.bbox == {"x": 10, "y": 15, "width": 32, "height": 32}
    # Coordenadas do iframe convertidas ao viewport global (+120, +80)
    assert el1.indice == 1 and el1.frame_idx == 1 and el1.eh_canvas is True
    assert el1.bbox["x"] == 140 and el1.bbox["y"] == 90
    assert el2.indice == 2 and el2.eh_file_input is True


def test_novas_acoes_click_xy_hover_scroll_area_e_upload(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    anexo = tmp_path / "arte.png"
    anexo.write_bytes(b"pngdata")

    mouse = _MouseFake()
    keyboard = _KeyboardFake()
    uploads = []
    scrolls = []

    loc_file = _LocatorFake(visible=False, on_upload=lambda p: uploads.append(("direct", p)))
    loc_btn = _LocatorFake(visible=True, on_click=lambda: uploads.append(("clicked_btn", True)))
    loc_lista = _LocatorFake(visible=True, on_eval=lambda js, dy: scrolls.append((js, dy)))

    class _FrameFake:
        def locator(self, sel):
            if sel == '[data-aa-idx="5"]':
                return loc_file
            if sel == '[data-aa-idx="6"]':
                return loc_btn
            if sel == '[data-aa-idx="7"]':
                return loc_lista
            return _LocatorFake(count_val=0)

    class _PageFake:
        url = "https://example.com"
        frames = [_FrameFake()]

        def __init__(self):
            self.mouse = mouse
            self.keyboard = keyboard

        def wait_for_timeout(self, _ms):
            pass

        @contextmanager
        def expect_file_chooser(self, timeout=8000):
            yield SimpleNamespace(value=SimpleNamespace(set_files=lambda p: uploads.append(("chooser", p))))

    page = _PageFake()
    mapa_elementos = {
        5: {"indice": 5, "frame_idx": 0, "eh_file_input": True, "tipo": "file_input"},
        6: {"indice": 6, "frame_idx": 0, "eh_file_input": False, "tipo": "button"},
        7: {"indice": 7, "frame_idx": 0, "bbox": {"x": 10, "y": 10, "width": 200, "height": 300}},
    }

    # click_xy com (0, 0) e som_id
    som_mapa = {2: {"cx": 333, "cy": 444}}
    alvo0, res0, ok0 = _executar(page, {"acao": "click_xy", "x": 0, "y": 0}, cfg, None, 1, [])
    assert ok0 and alvo0 == "(0,0)"
    _, _, ok_som = _executar(page, {"acao": "click_xy", "som_id": 2}, cfg, None, 2, [], som_mapa=som_mapa)
    assert ok_som
    assert ("click", 333.0, 444.0, "left", 1) in mouse.eventos

    # hover por índice
    _, _, ok_hov = _executar(page, {"acao": "hover", "indice": 6}, cfg, None, 3, [], mapa_elementos=mapa_elementos)
    assert ok_hov and loc_btn.hovers == 1

    # scroll_area
    _, _, ok_scr = _executar(
        page, {"acao": "scroll_area", "indice": 7, "delta_y": 350}, cfg, None, 4, [], mapa_elementos=mapa_elementos
    )
    assert ok_scr and scrolls and scrolls[0][1] == 350

    # upload direto no input[type="file"] oculto
    _, _, ok_up1 = _executar(
        page,
        {"acao": "upload", "indice": 5, "caminho_arquivo": str(anexo)},
        cfg,
        None,
        5,
        [],
        mapa_elementos=mapa_elementos,
    )
    assert ok_up1 and ("direct", str(anexo)) in uploads

    # upload via expect_file_chooser no botão de anexo
    _, _, ok_up2 = _executar(
        page,
        {"acao": "upload", "indice": 6, "caminho_arquivo": str(anexo)},
        cfg,
        None,
        6,
        [],
        mapa_elementos=mapa_elementos,
    )
    assert ok_up2 and ("chooser", str(anexo)) in uploads

    # SEGURANCA_RESTRITA=true bloqueia caminho fora das raízes permitidas
    monkeypatch.setenv("SEGURANCA_RESTRITA", "true")
    _, res_blk, ok_blk = _executar(
        page,
        {"acao": "upload", "indice": 5, "caminho_arquivo": "/etc/passwd"},
        cfg,
        None,
        7,
        [],
        mapa_elementos=mapa_elementos,
    )
    assert not ok_blk and "bloqueado" in res_blk


def test_mouse_stroke_bloqueia_falso_positivo_e_valida_desenho(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    estado_stroke = {"n": 0}

    class _MouseStrokeFake(_MouseFake):
        def down(self):
            estado_stroke["n"] += 1
            super().down()

    mouse = _MouseStrokeFake()

    canvas_item = {
        "i": 0,
        "indice": 0,
        "frame_idx": 0,
        "frame_url": "https://draw.local",
        "tag": "canvas",
        "tipo": "canvas",
        "rotulo": "canvas 600x400",
        "bbox": {"x": 100, "y": 100, "width": 600, "height": 400},
        "visivel": True,
        "eh_canvas": True,
        "eh_file_input": False,
    }

    class _FrameFake:
        url = "https://draw.local"
        parent_frame = None

        def evaluate(self, _js, _p):
            return {"url": "https://draw.local", "titulo": "Paint", "itens": [canvas_item], "texto": ""}

    class _PageFake:
        url = "https://draw.local"
        frames = [_FrameFake()]
        main_frame = frames[0]

        def __init__(self):
            self.mouse = mouse
            self.keyboard = _KeyboardFake()

        def screenshot(self, type="png", **_kw):
            # 1º traço (sem pincel selecionado): canvas continua branco;
            # 2º traço (com pincel): canvas muda visualmente.
            return b"frame_branco" if estado_stroke["n"] < 2 else b"frame_desenhado"

        def wait_for_timeout(self, _ms):
            pass

        def locator(self, _sel):
            return _LocatorFake(count_val=0)

    monkeypatch.setattr(
        CanvasDrawingAdapter,
        "validar_traco_canvas",
        staticmethod(
            lambda antes, depois, canvas_bbox=None, limiar=0.0005: (antes != depois, 0.0 if antes == depois else 0.12)
        ),
    )

    page = _PageFake()
    # Passo 1: modelo tenta finish sem interagir -> bloqueado!
    # Passo 2: modelo desenha, mas canvas não muda (diff=0) -> falha visual!
    # Passo 3: modelo tenta finish mesmo sem desenho validado -> bloqueado!
    # Passo 4: modelo desenha novamente e canvas muda -> sucesso!
    # Passo 5: finish permitido!
    respostas = iter(
        [
            {"acao": "finish", "motivo": "prematuro", "resposta": "Pronto"},
            {"acao": "mouse_stroke", "motivo": "desenha", "tipo_forma": "linha"},
            {"acao": "finish", "motivo": "falso", "resposta": "Desenhei"},
            {"acao": "mouse_stroke", "motivo": "agora com pincel", "pontos": [[150, 150], [250, 250]]},
            {"acao": "finish", "motivo": "concluido", "resposta": "Casa desenhada"},
        ]
    )

    class _LlmFake:
        def select_route(self, *_a, **_k):
            return "vision-cloud"

        def chat_vision(self, *_a, **_k):
            import json

            return json.dumps(next(respostas))

        def complete_json(self, *_a, **_k):
            return next(respostas)

    res = _executar_loop_navegacao(
        page,
        "Desenhe uma casa no canvas",
        cfg,
        _LlmFake(),
        modelo="vision-cloud",
        passos_limite=6,
        screenshot_dir=None,
        modo_economia=False,
        prazo=None,
        dominios_ordem=[],
    )
    assert res.sucesso is True
    assert res.resposta == "Casa desenhada"
    acoes_executadas = [p.acao for p in res.passos]
    assert acoes_executadas.count("finish_bloqueado") == 2
    assert any(ev[0] == "down" for ev in mouse.eventos)
    assert any(ev[0] == "up" for ev in mouse.eventos)


def test_anti_loop_injeta_alerta_ao_repetir_acao_no_mesmo_estado(tmp_path):
    cfg = make_config(tmp_path)
    prompts_recebidos = []

    item_btn = {
        "i": 0,
        "indice": 0,
        "frame_idx": 0,
        "frame_url": "https://chat.local",
        "tag": "button",
        "tipo": "button",
        "rotulo": "Buscar",
        "bbox": {"x": 10, "y": 10, "width": 50, "height": 30},
        "visivel": True,
        "eh_canvas": False,
        "eh_file_input": False,
    }

    frame = SimpleNamespace(
        url="https://chat.local",
        parent_frame=None,
        evaluate=lambda _js, _p: {"url": "https://chat.local", "titulo": "Chat", "itens": [item_btn], "texto": "Lista fixa"},
        locator=lambda sel: _LocatorFake() if sel == '[data-aa-idx="0"]' else _LocatorFake(count_val=0),
    )
    page = SimpleNamespace(
        url="https://chat.local",
        frames=[frame],
        main_frame=frame,
        mouse=_MouseFake(),
        keyboard=_KeyboardFake(),
        wait_for_timeout=lambda _ms: None,
        screenshot=lambda **_k: b"shot",
    )

    respostas = iter(
        [
            {"acao": "click", "indice": 0, "motivo": "tenta 1"},
            {"acao": "click", "indice": 0, "motivo": "tenta 2"},
            {"acao": "finish", "motivo": "mudou estrategia", "resposta": "Concluído"},
        ]
    )

    class _LlmFake:
        def select_route(self, *_a, **_k):
            return "deepseek-api"

        def complete_json(self, entrada, **_k):
            prompts_recebidos.append(entrada)
            return next(respostas)

    cfg_sem_visao = make_config(tmp_path, vision_enabled=False)
    res = _executar_loop_navegacao(
        page,
        "Clique e conclua",
        cfg_sem_visao,
        _LlmFake(),
        modelo="deepseek-api",
        passos_limite=5,
        screenshot_dir=None,
        modo_economia=False,
        prazo=None,
        dominios_ordem=[],
    )
    assert res.sucesso is True
    assert len(prompts_recebidos) == 3
    assert "ALERTA ANTI-LOOP" in prompts_recebidos[2]


def test_modo_hibrido_som_e_vlm_para_canvas(tmp_path, monkeypatch):
    cfg = make_config(tmp_path, vision_enabled=True, som_overlay_enabled=True)
    estado = {
        "itens": [
            {"tag": "canvas", "eh_canvas": True, "rotulo": "canvas 800x600", "bbox": {"x": 50, "y": 50, "width": 800, "height": 600}}
        ]
    }
    assert _deve_usar_visao_som(estado, cfg) is True

    monkeypatch.setattr(vision_som, "detectar_regioes_visuais_opencv", lambda _img: [{"x": 10, "y": 10, "width": 30, "height": 30, "origem": "opencv"}])
    monkeypatch.setattr(
        vision_som,
        "anotar_som",
        lambda _img, cands, bbox_canvas=None: (
            b"som_jpeg",
            {1: {"x": 10, "y": 10, "width": 30, "height": 30, "cx": 25, "cy": 25, "origem": "opencv", "rotulo": "pincel"}},
        ),
    )

    chamadas_vision = []

    class _LlmVision:
        def select_route(self, cap, preferred_model=""):
            assert cap == "vision"
            return "gemini-flash"

        def chat_vision(self, prompt, imagens=None, **_kw):
            chamadas_vision.append((prompt, imagens))
            return '{"acao": "click_xy", "som_id": 1, "motivo": "seleciona pincel"}'

    mouse = _MouseFake()
    page = SimpleNamespace(screenshot=lambda **_k: b"png_raw", mouse=mouse, wait_for_timeout=lambda _ms: None)

    acao, som_mapa = browser_mod._decidir_passo(
        page,
        _LlmVision(),
        cfg,
        entrada="ESTADO",
        modelo="auto",
        prazo=None,
        estado=estado,
        canvas_bbox={"x": 50, "y": 50, "width": 800, "height": 600},
        usar_visao=True,
    )
    assert chamadas_vision and chamadas_vision[0][1] == [b"som_jpeg"]
    assert "som_id=1 -> (25,25)" in chamadas_vision[0][0]
    alvo, _, ok = _executar(page, acao, cfg, None, 1, [], som_mapa=som_mapa)
    assert ok and alvo == "(25,25)"
    assert ("click", 25.0, 25.0, "left", 1) in mouse.eventos


def test_browser_seguranca_mantem_validacao_url():
    cfg = SimpleNamespace(allowed_domains=["example.com"], browser_allow_file_urls=False)
    with pytest.raises(ValueError):
        _validar_navegacao("file:///C:/teste.html", cfg, [])
    with pytest.raises(ValueError):
        _validar_navegacao("https://outro.com", cfg, ["example.com"])
