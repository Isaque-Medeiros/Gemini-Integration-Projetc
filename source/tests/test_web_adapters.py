from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

from autoagent.tasks.web_adapters import (
    CanvasDrawingAdapter,
    GoogleChatAdapter,
    detectar_adaptador,
)
from tests.helpers import make_config


def test_detectar_adaptador_google_chat_e_canvas():
    assert detectar_adaptador("https://chat.google.com/u/0/", "mande oi") == "google_chat"
    assert detectar_adaptador("https://mail.google.com/chat/u/0/#chat/home", "") == "google_chat"
    assert detectar_adaptador("https://excalidraw.com", "desenhe uma casa") == "canvas_drawing"
    assert (
        detectar_adaptador(
            "https://app.local/paint",
            "",
            [{"tag": "canvas", "eh_canvas": True, "bbox": {"width": 600, "height": 400}}],
        )
        == "canvas_drawing"
    )
    assert detectar_adaptador("https://example.com", "resuma a página") == ""


def test_google_chat_prioriza_recentes_em_iframes_sem_busca_duplicada():
    cliques = []
    buscas = []

    class _ItemLista:
        def __init__(self, txt):
            self.txt = txt

        def is_visible(self):
            return True

        def inner_text(self):
            return self.txt

        def click(self):
            cliques.append(self.txt)

    class _LocLista:
        def __init__(self, itens):
            self.itens = itens

        def count(self):
            return len(self.itens)

        def nth(self, idx):
            return self.itens[idx]

    class _FrameChat:
        def locator(self, sel):
            if '[role="row"]' in sel:
                return _LocLista([_ItemLista("Grupo Trabalho"), _ItemLista("João Silva")])
            return _LocLista([])

    page = SimpleNamespace(
        frames=[SimpleNamespace(locator=lambda _s: _LocLista([])), _FrameChat()],
        wait_for_timeout=lambda _ms: None,
    )

    aberta, usou_recentes, num_buscas = GoogleChatAdapter.buscar_e_abrir_conversa(page, "Joao Silva")
    assert aberta is True
    assert usou_recentes is True
    assert num_buscas == 0
    assert cliques == ["João Silva"]

    # Cenário 2: se busca já está preenchida com o destinatário, NÃO preenche de novo (evita busca duplicada)
    campo_ja_preenchido = SimpleNamespace(
        is_visible=lambda: True,
        input_value=lambda: "Maria Souza",
        click=lambda: buscas.append("click_busca"),
        fill=lambda v: buscas.append(("fill_busca", v)),
    )
    itens_apos_busca = [_ItemLista("Maria Souza")]
    fase = {"chamadas": 0}

    class _FrameBuscaExistente:
        def locator(self, sel):
            if "Pesquisar" in sel or "Search" in sel:
                return _LocLista([campo_ja_preenchido])
            if '[role="row"]' in sel:
                fase["chamadas"] += 1
                # Simula resultado visível apenas quando checa resultado da busca
                return _LocLista(itens_apos_busca if fase["chamadas"] >= 3 else [])
            return _LocLista([])

    cliques.clear()
    page2 = SimpleNamespace(
        frames=[_FrameBuscaExistente()],
        mouse=SimpleNamespace(wheel=lambda *_a: None),
        wait_for_timeout=lambda _ms: None,
    )
    aberta2, usou_rec2, num_buscas2 = GoogleChatAdapter.buscar_e_abrir_conversa(page2, "Maria Souza")
    assert aberta2 is True
    assert usou_rec2 is False
    assert num_buscas2 == 0
    assert buscas == []  # Não redigitou a busca!
    assert cliques == ["Maria Souza"]


def test_google_chat_upload_aguarda_preview_e_confirma_no_thread(tmp_path, monkeypatch):
    cfg = make_config(tmp_path)
    anexo = tmp_path / "comprovante.png"
    anexo.write_bytes(b"png")

    estado = {
        "conversa_aberta": False,
        "anexo_carregado": False,
        "enviado": False,
        "mensagens": [],
    }
    eventos = []

    class _Elem:
        def __init__(self, kind, txt=""):
            self.kind = kind
            self.txt = txt

        def is_visible(self):
            return True

        def inner_text(self):
            return self.txt

        def click(self):
            eventos.append(("click", self.kind, self.txt))
            if self.kind == "recent":
                estado["conversa_aberta"] = True
            elif self.kind == "enviar":
                estado["enviado"] = True
                estado["mensagens"].append("Segue a foto!")

        def fill(self, valor):
            eventos.append(("fill", valor))

        def set_input_files(self, path):
            eventos.append(("set_input_files", path))
            estado["anexo_carregado"] = True

        def locator(self, _sub):
            return _Loc([])

    class _Loc:
        def __init__(self, itens):
            self.itens = itens

        def count(self):
            return len(self.itens)

        def nth(self, idx):
            return self.itens[idx]

    class _FrameChat:
        def locator(self, sel):
            if sel == 'input[type="file"]':
                return _Loc([_Elem("file_input")])
            if 'blob:' in sel:
                return _Loc([_Elem("preview")] if estado["anexo_carregado"] else [])
            if 'contenteditable="true"' in sel:
                return _Loc([_Elem("compositor")])
            if 'Enviar' in sel or 'Send' in sel:
                return _Loc([_Elem("enviar")])
            if '[role="banner"]' in sel or sel == "h1" or sel == "h2":
                return _Loc([_Elem("header", "Ana")] if estado["conversa_aberta"] else [])
            if '[data-message-id]' in sel:
                return _Loc([_Elem("msg", m) for m in estado["mensagens"]])
            if '[role="row"]' in sel:
                return _Loc([_Elem("recent", "Ana")])
            return _Loc([])

    page = SimpleNamespace(
        frames=[_FrameChat()],
        keyboard=SimpleNamespace(press=lambda _k: None, type=lambda *_a, **_k: None),
        wait_for_timeout=lambda _ms: None,
        expect_file_chooser=lambda timeout=8000: contextmanager(lambda: (yield None))(),
    )

    res = GoogleChatAdapter.enviar_mensagem_e_anexo(
        page,
        "Ana",
        mensagem="Segue a foto!",
        anexo=anexo,
        config=cfg,
    )
    assert res.conversa_aberta is True
    assert res.usou_recentes is True
    assert res.anexo_enviado is True
    assert res.mensagem_enviada is True
    assert res.confirmado_no_thread is True
    assert any(ev[0] == "set_input_files" for ev in eventos)

    # Modo restrito bloqueia caminho fora das raízes permitidas
    monkeypatch.setenv("SEGURANCA_RESTRITA", "true")
    try:
        GoogleChatAdapter.enviar_mensagem_e_anexo(page, "Ana", mensagem="Oi", anexo="/etc/passwd", config=cfg)
        raise AssertionError("Deveria bloquear caminho fora de allowed_roots")
    except PermissionError:
        pass


def test_canvas_drawing_adapter_escolhe_maior_canvas_e_gera_formas():
    elementos = [
        {"indice": 0, "tag": "canvas", "eh_canvas": True, "visivel": True, "bbox": {"x": 0, "y": 0, "width": 16, "height": 16}},
        {"indice": 1, "tag": "canvas", "eh_canvas": True, "visivel": True, "bbox": {"x": 40, "y": 40, "width": 120, "height": 90}},
        {"indice": 2, "tag": "canvas", "eh_canvas": True, "visivel": True, "bbox": {"x": 100, "y": 80, "width": 800, "height": 600}},
    ]
    canvas = CanvasDrawingAdapter.encontrar_canvas_principal(elementos)
    assert canvas is not None and canvas["indice"] == 2

    area = CanvasDrawingAdapter.area_segura_desenho(canvas, margem_pct=0.15)
    assert area["x"] > 100 and area["y"] > 80
    assert area["x"] + area["width"] < 900

    for forma in ("casa", "retangulo", "circulo", "triangulo", "linha"):
        pts = CanvasDrawingAdapter.gerar_traco_forma(forma, area)
        assert len(pts) >= 2
        for px, py in pts:
            assert area["x"] - 2 <= px <= area["x"] + area["width"] + 2
            assert area["y"] - 2 <= py <= area["y"] + area["height"] + 2
