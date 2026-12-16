from __future__ import annotations

import importlib.util
import io
from types import SimpleNamespace

import pytest

from autoagent import vision_som
from autoagent.vision_som import (
    anotar_som,
    calcular_grade_canvas,
    calcular_iou,
    detectar_regioes_visuais_opencv,
    diff_perceptual,
    mesclar_candidatos,
)


def _tem_pil_e_cv2() -> bool:
    return (
        importlib.util.find_spec("PIL") is not None
        and importlib.util.find_spec("cv2") is not None
        and importlib.util.find_spec("numpy") is not None
    )


def _instalar_raster_fake(monkeypatch):
    """Fornece PIL/cv2/numpy mínimos respaldados por pixels reais quando ausentes."""

    class _FakeImg:
        def __init__(self, size=(200, 120), color=(255, 255, 255), pixels=None):
            self.size = size
            w, h = size
            if pixels is not None:
                self.pixels = [row[:] for row in pixels]
            else:
                self.pixels = [[color for _ in range(w)] for _ in range(h)]
            self.mode = "RGB"

        def convert(self, mode):
            out = _FakeImg(self.size, pixels=self.pixels)
            out.mode = mode
            return out

        def copy(self):
            return _FakeImg(self.size, pixels=self.pixels)

        def resize(self, new_size, resample=None):
            nw, nh = new_size
            ow, oh = self.size
            pixels = []
            for y in range(nh):
                sy = min(oh - 1, int(y * oh / max(1, nh)))
                row = []
                for x in range(nw):
                    sx = min(ow - 1, int(x * ow / max(1, nw)))
                    row.append(self.pixels[sy][sx])
                pixels.append(row)
            return _FakeImg((nw, nh), pixels=pixels)

        def crop(self, box):
            x0, y0, x1, y1 = box
            cropped = [row[x0:x1] for row in self.pixels[y0:y1]]
            return _FakeImg((max(1, x1 - x0), max(1, y1 - y0)), pixels=cropped)

        def getdata(self):
            for row in self.pixels:
                for px in row:
                    if self.mode == "L":
                        yield int(sum(px[:3]) // 3) if isinstance(px, tuple) else int(px)
                    else:
                        yield px

        def save(self, buf, format="JPEG", **_kw):
            w, h = self.size
            buf.write(f"FAKE_{format}_{w}x{h}".encode("ascii"))

        def paint_rect(self, x0, y0, x1, y1, color):
            w, h = self.size
            for y in range(max(0, y0), min(h, y1)):
                for x in range(max(0, x0), min(w, x1)):
                    self.pixels[y][x] = color

    class _FakeDraw:
        def __init__(self, img):
            self.img = img
            self.chamadas = []

        def rectangle(self, box, outline=None, fill=None, width=1):
            self.chamadas.append(("rect", box, outline, fill, width))

        def line(self, pts, fill=None, width=1):
            self.chamadas.append(("line", pts, fill, width))

        def text(self, pos, txt, fill=None, font=None):
            self.chamadas.append(("text", pos, txt, fill))

        def textbbox(self, pos, txt, font=None):
            return (pos[0], pos[1], pos[0] + 7 * len(txt), pos[1] + 10)

    fake_pil_image = SimpleNamespace(
        new=lambda mode, size, color=(255, 255, 255): _FakeImg(size, color),
        open=lambda buf: _FakeImg(),
        BICUBIC=3,
        Resampling=SimpleNamespace(LANCZOS=1, BILINEAR=2),
    )
    fake_pil_draw = SimpleNamespace(Draw=lambda img: _FakeDraw(img))
    fake_pil_font = SimpleNamespace(load_default=lambda: object())

    class _FakeArr(list):
        @property
        def size(self):
            return sum(len(r) for r in self)

    def _to_arr(img, dtype=None):
        if img.mode == "L":
            return _FakeArr([[int(sum(px[:3]) // 3) if isinstance(px, tuple) else int(px) for px in row] for row in img.pixels])
        return _FakeArr(img.pixels)

    fake_np = SimpleNamespace(
        int16=int,
        array=_to_arr,
        asarray=_to_arr,
        abs=lambda arr: _FakeArr([[abs(v) for v in row] for row in arr]),
        count_nonzero=lambda cond: sum(1 for row in cond for v in row if v),
    )

    # Para o mock de cv2, detectar caixas conectadas não-brancas na matriz real
    def _find_boxes_from_gray(arr):
        h = len(arr)
        w = len(arr[0]) if h else 0
        visited = [[False] * w for _ in range(h)]
        boxes = []
        for y in range(h):
            for x in range(w):
                if arr[y][x] < 240 and not visited[y][x]:
                    stack = [(x, y)]
                    visited[y][x] = True
                    minx = maxx = x
                    miny = maxy = y
                    while stack:
                        cx, cy = stack.pop()
                        minx, maxx = min(minx, cx), max(maxx, cx)
                        miny, maxy = min(miny, cy), max(maxy, cy)
                        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                            nx, ny = cx + dx, cy + dy
                            if 0 <= nx < w and 0 <= ny < h and not visited[ny][nx] and arr[ny][nx] < 240:
                                visited[ny][nx] = True
                                stack.append((nx, ny))
                    boxes.append((minx, miny, maxx - minx + 1, maxy - miny + 1))
        return boxes

    fake_cv2 = SimpleNamespace(
        COLOR_RGB2GRAY=1,
        MORPH_RECT=0,
        MORPH_CLOSE=1,
        RETR_EXTERNAL=0,
        CHAIN_APPROX_SIMPLE=1,
        cvtColor=lambda rgb, _code: _FakeArr([[int(sum(px[:3]) // 3) for px in row] for row in rgb]),
        GaussianBlur=lambda g, *_a: g,
        Canny=lambda g, *_a: g,
        getStructuringElement=lambda *_a: None,
        morphologyEx=lambda g, *_a, **_kw: g,
        findContours=lambda g, *_a: (_find_boxes_from_gray(g), None),
        boundingRect=lambda box: box,
    )

    monkeypatch.setattr(vision_som, "_import_pil", lambda: (fake_pil_image, fake_pil_draw, fake_pil_font))
    monkeypatch.setattr(vision_som, "_import_cv2", lambda: (fake_cv2, fake_np))

    # Injeta numpy fake em diff_perceptual via sys.modules apenas durante o teste
    import sys

    class _DiffGrid(list):
        @property
        def size(self):
            return sum(len(r) for r in self)

        def __ge__(self, other):
            return _FakeArr([[v >= other for v in row] for row in self])

    class _Arr2D(list):
        @property
        def size(self):
            return sum(len(r) for r in self)

        def __sub__(self, other):
            return _Arr2D([[self[y][x] - other[y][x] for x in range(len(self[0]))] for y in range(len(self))])

    fake_np_mod = SimpleNamespace(
        int16=int,
        array=lambda img, dtype=None: _to_arr(img),
        asarray=lambda img, dtype=None: _Arr2D([[int(sum(px[:3]) // 3) if isinstance(px, tuple) else int(px) for px in row] for row in img.pixels]),
        abs=lambda arr: _DiffGrid([[abs(v) for v in row] for row in arr]),
        count_nonzero=lambda cond: sum(1 for row in cond for v in row if v),
    )
    monkeypatch.setitem(sys.modules, "numpy", fake_np_mod)
    return fake_pil_image


def test_anotar_som_integridade_mapa_e_compressao(monkeypatch):
    if _tem_pil_e_cv2():
        from PIL import Image

        img = Image.new("RGB", (1920, 1080), (245, 245, 245))
    else:
        fake_img = _instalar_raster_fake(monkeypatch)
        img = fake_img.new("RGB", (1920, 1080), (245, 245, 245))

    elementos = [
        {"x": 20, "y": 40, "width": 60, "height": 30, "origem": "dom", "rotulo": "Pincel"},
        {"left": 100, "top": 40, "width": 41, "height": 41, "origem": "opencv", "rotulo": "Borracha"},
        (300, 200, 120, 80),
    ]

    dados, mapa = anotar_som(
        img,
        elementos,
        max_lado=1280,
        bbox_canvas={"x": 200, "y": 150, "width": 800, "height": 600},
    )

    assert isinstance(dados, bytes) and len(dados) > 10
    assert set(mapa.keys()) == {1, 2, 3}

    for bbox in mapa.values():
        assert bbox["x"] <= bbox["cx"] <= bbox["x"] + bbox["width"]
        assert bbox["y"] <= bbox["cy"] <= bbox["y"] + bbox["height"]

    assert mapa[1]["rotulo"] == "Pincel"
    assert mapa[2]["origem"] == "opencv"

    if _tem_pil_e_cv2():
        from PIL import Image

        with Image.open(io.BytesIO(dados)) as out:
            assert max(out.size) <= 1280


def test_detectar_regioes_visuais_opencv_em_toolbar_mock(monkeypatch):
    if _tem_pil_e_cv2():
        from PIL import Image, ImageDraw

        img = Image.new("RGB", (320, 120), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        # Simula 3 ícones distintos numa barra de ferramentas de desenho
        draw.rectangle([20, 20, 56, 56], outline=(20, 20, 20), fill=(40, 100, 220), width=2)
        draw.rectangle([80, 20, 116, 56], outline=(20, 20, 20), fill=(220, 60, 40), width=2)
        draw.ellipse([140, 20, 176, 56], outline=(20, 20, 20), fill=(30, 160, 80), width=2)
    else:
        fake_img = _instalar_raster_fake(monkeypatch)
        img = fake_img.new("RGB", (320, 120), (255, 255, 255))
        img.paint_rect(20, 20, 56, 56, (40, 100, 220))
        img.paint_rect(80, 20, 116, 56, (220, 60, 40))
        img.paint_rect(140, 20, 176, 56, (30, 160, 80))

    regioes = detectar_regioes_visuais_opencv(img, min_area=196, max_area=40000)
    assert len(regioes) >= 3
    for r in regioes:
        assert r["origem"] == "opencv"
        assert r["width"] >= 10 and r["height"] >= 10
        assert 196 <= r["width"] * r["height"] <= 40000


def test_diff_perceptual_identica_vs_com_traco(monkeypatch):
    if _tem_pil_e_cv2():
        from PIL import Image, ImageDraw

        antes = Image.new("RGB", (200, 200), (255, 255, 255))
        depois = antes.copy()
        draw = ImageDraw.Draw(depois)
        draw.line([(20, 20), (180, 180)], fill=(0, 0, 0), width=5)
    else:
        fake_img = _instalar_raster_fake(monkeypatch)
        antes = fake_img.new("RGB", (200, 200), (255, 255, 255))
        depois = antes.copy()
        depois.paint_rect(20, 90, 180, 96, (0, 0, 0))

    assert diff_perceptual(antes, antes) == 0.0
    delta = diff_perceptual(antes, depois)
    assert 0.0 < delta <= 1.0

    # Região onde nada mudou vs região com o traço
    assert diff_perceptual(antes, depois, regiao=(0, 0, 15, 15)) == 0.0
    assert diff_perceptual(antes, depois, regiao=(15, 15, 170, 170)) > 0.0


def test_calcular_grade_canvas_e_mesclar_candidatos():
    grade = calcular_grade_canvas({"x": 100, "y": 50, "width": 800, "height": 400}, subdivisoes=(8, 8))
    assert grade["colunas"] == 8
    assert grade["linhas"] == 8
    assert len(grade["celulas"]) == 64
    assert "A1" in grade["celulas"]
    assert "H8" in grade["celulas"]

    c_a1 = grade["celulas"]["A1"]
    assert c_a1["x"] == 100 and c_a1["y"] == 50
    assert c_a1["x"] <= c_a1["cx"] <= c_a1["x"] + c_a1["width"]
    assert c_a1["y"] <= c_a1["cy"] <= c_a1["y"] + c_a1["height"]

    # Mesclagem evita duplicar elemento já indexado pelo DOM
    dom = [{"x": 10, "y": 10, "width": 40, "height": 40, "origem": "dom", "rotulo": "Pincel"}]
    cv_cands = [
        {"x": 12, "y": 11, "width": 38, "height": 39, "origem": "opencv"},  # sobreposto
        {"x": 70, "y": 10, "width": 40, "height": 40, "origem": "opencv"},  # novo ícone
    ]
    assert calcular_iou(dom[0], cv_cands[0]) > 0.55
    mesclados = mesclar_candidatos(dom, cv_cands)
    assert len(mesclados) == 2
    assert mesclados[0]["rotulo"] == "Pincel"
    assert mesclados[1]["x"] == 70
