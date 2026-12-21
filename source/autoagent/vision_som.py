"""Set-of-Marks (SoM), detecção visual OpenCV e diff perceptual para o Climo.

Responsável por transformar capturas de tela em imagens compactas anotadas com
tags numéricas ``[1]``, ``[2]``, ``[3]`` e um mapa exato de coordenadas para
grounding visual de VLMs, além de detectar botões/ícones sem acessibilidade
(toolbars de desenho, SVGs sem ``aria-label``), gerar grades ``A1..H8`` sobre
``<canvas>`` e medir mudança visual pós-ação (``diff_perceptual``).
"""

from __future__ import annotations

import io
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, TypedDict

from .logging_setup import get_logger

log = get_logger("vision_som")

ImageLike = bytes | bytearray | str | Path | Any


class VisionSoMError(RuntimeError):
    """Erro ao processar imagem ou executar anotação SoM."""


class BBox(TypedDict):
    """Caixa delimitadora normalizada associada a uma marca ``[id]``."""

    x: int
    y: int
    width: int
    height: int
    cx: int
    cy: int
    origem: str
    rotulo: str


# Paleta de alto contraste para anotações SoM (R, G, B)
_CORES_SOM: tuple[tuple[int, int, int], ...] = (
    (220, 38, 38),    # vermelho
    (37, 99, 235),    # azul
    (5, 150, 105),    # verde esmeralda
    (217, 119, 6),    # âmbar
    (124, 58, 237),   # violeta
    (219, 39, 119),   # magenta
)


# --------------------------------------------------------------------------- #
# Importação preguiçosa de dependências gráficas
# --------------------------------------------------------------------------- #

def _import_pil():
    try:
        from PIL import Image, ImageDraw, ImageFont

        return Image, ImageDraw, ImageFont
    except ImportError as exc:  # pragma: no cover
        raise VisionSoMError(
            "Dependência ausente: Pillow. Rode: pip install -r requirements.txt"
        ) from exc


def _import_cv2():
    try:
        import cv2
        import numpy as np

        return cv2, np
    except ImportError as exc:  # pragma: no cover
        raise VisionSoMError(
            "Dependência ausente: opencv-python-headless/numpy. "
            "Rode: pip install -r requirements.txt"
        ) from exc


def _carregar_imagem(imagem: ImageLike):
    """Converte bytes/Path/PIL.Image para ``PIL.Image.Image`` em RGB."""
    Image, _, _ = _import_pil()

    if isinstance(imagem, (bytes, bytearray)):
        if not imagem:
            raise VisionSoMError("Imagem vazia recebida para processamento SoM.")
        with Image.open(io.BytesIO(bytes(imagem))) as im:
            return im.convert("RGB")
    if isinstance(imagem, (str, Path)):
        caminho = Path(imagem)
        if not caminho.exists():
            raise VisionSoMError(f"Arquivo de imagem não encontrado: {caminho}")
        with Image.open(caminho) as im:
            return im.convert("RGB")
    if hasattr(imagem, "convert") and hasattr(imagem, "size"):
        return imagem.convert("RGB")
    raise VisionSoMError(f"Tipo de imagem não suportado: {type(imagem).__name__}")


def _extrair_bbox(item: Mapping[str, Any] | Sequence[int | float]) -> tuple[int, int, int, int, str, str] | None:
    """Extrai ``(x, y, width, height, origem, rotulo)`` de dicts ou tuplas variadas."""
    if isinstance(item, (tuple, list)) and len(item) >= 4:
        x, y, w, h = (int(round(float(item[i]))) for i in range(4))
        return x, y, w, h, "desconhecida", ""

    if not isinstance(item, Mapping):
        return None

    fonte: Mapping[str, Any] = item
    if isinstance(item.get("bbox"), Mapping):
        fonte = item["bbox"]
    elif isinstance(item.get("rect"), Mapping):
        fonte = item["rect"]
    elif isinstance(item.get("bbox"), (tuple, list)) and len(item["bbox"]) >= 4:
        bx, by, bw, bh = (int(round(float(item["bbox"][i]))) for i in range(4))
        origem = str(item.get("origem") or item.get("source") or "dom")
        rotulo = str(item.get("rotulo") or item.get("nome") or item.get("texto") or "").strip()
        return bx, by, bw, bh, origem, rotulo

    raw_x = fonte.get("x", fonte.get("left"))
    raw_y = fonte.get("y", fonte.get("top"))
    raw_w = fonte.get("width", fonte.get("w"))
    raw_h = fonte.get("height", fonte.get("h"))

    if raw_w is None and "right" in fonte and raw_x is not None:
        raw_w = float(fonte["right"]) - float(raw_x)
    if raw_h is None and "bottom" in fonte and raw_y is not None:
        raw_h = float(fonte["bottom"]) - float(raw_y)

    if raw_x is None or raw_y is None or raw_w is None or raw_h is None:
        return None

    x = int(round(float(raw_x)))
    y = int(round(float(raw_y)))
    w = int(round(float(raw_w)))
    h = int(round(float(raw_h)))
    if w <= 0 or h <= 0:
        return None

    origem = str(item.get("origem") or item.get("source") or item.get("tipo") or "dom").strip() or "dom"
    rotulo = str(
        item.get("rotulo")
        or item.get("nome")
        or item.get("texto")
        or item.get("label")
        or ""
    ).strip()
    return x, y, w, h, origem, rotulo


# --------------------------------------------------------------------------- #
# Geometria e deduplicação
# --------------------------------------------------------------------------- #

def calcular_iou(a: Mapping[str, Any], b: Mapping[str, Any]) -> float:
    """Calcula Intersection-over-Union entre duas caixas ``{x, y, width, height}``."""
    ax1, ay1 = float(a["x"]), float(a["y"])
    ax2, ay2 = ax1 + max(0.0, float(a["width"])), ay1 + max(0.0, float(a["height"]))
    bx1, by1 = float(b["x"]), float(b["y"])
    bx2, by2 = bx1 + max(0.0, float(b["width"])), by1 + max(0.0, float(b["height"]))

    ix1 = max(ax1, bx1)
    iy1 = max(ay1, by1)
    ix2 = min(ax2, bx2)
    iy2 = min(ay2, by2)

    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    uniao = area_a + area_b - inter
    return inter / uniao if uniao > 0.0 else 0.0


def _deduplicar_por_iou(
    caixas: list[dict[str, Any]],
    iou_limiar: float = 0.55,
) -> list[dict[str, Any]]:
    """Remove caixas duplicadas preservando ordem de prioridade da lista."""
    filtradas: list[dict[str, Any]] = []
    for cand in caixas:
        sobreposto = False
        for aceita in filtradas:
            if calcular_iou(cand, aceita) >= iou_limiar:
                sobreposto = True
                break
        if not sobreposto:
            filtradas.append(cand)
    return filtradas


def mesclar_candidatos(
    elementos_base: Sequence[Mapping[str, Any]],
    regioes_visuais: Sequence[Mapping[str, Any]],
    *,
    iou_limiar: float = 0.55,
) -> list[dict[str, Any]]:
    """Combina candidatos DOM/UIA com regiões OpenCV evitando duplicatas."""
    saida: list[dict[str, Any]] = []
    for elem in elementos_base:
        parsed = _extrair_bbox(elem)
        if parsed is None:
            continue
        x, y, w, h, origem, rotulo = parsed
        saida.append(
            {
                "x": x,
                "y": y,
                "width": w,
                "height": h,
                "origem": origem,
                "rotulo": rotulo,
            }
        )

    for reg in regioes_visuais:
        parsed = _extrair_bbox(reg)
        if parsed is None:
            continue
        x, y, w, h, origem, rotulo = parsed
        cand = {
            "x": x,
            "y": y,
            "width": w,
            "height": h,
            "origem": origem or "opencv",
            "rotulo": rotulo or "icone_sem_rotulo",
        }
        if any(calcular_iou(cand, existente) >= iou_limiar for existente in saida):
            continue
        saida.append(cand)
    return saida


# --------------------------------------------------------------------------- #
# Detecção visual via OpenCV
# --------------------------------------------------------------------------- #

def detectar_regioes_visuais_opencv(
    imagem: ImageLike,
    min_area: int = 196,
    max_area: int = 40000,
    *,
    iou_limiar: float = 0.55,
) -> list[dict[str, Any]]:
    """Detecta ícones, botões e alvos visuais não rotulados via OpenCV.

    Usa detecção de bordas (Canny) + fechamento morfológico + contornos
    externos para localizar botões de barras de ferramentas (ex.: pincel,
    borracha, paleta de cores, botões SVG sem ``aria-label``).
    """
    cv2, np = _import_cv2()
    pil_img = _carregar_imagem(imagem)
    largura, altura = pil_img.size

    rgb = np.array(pil_img)
    cinza = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)

    # Suavização leve para evitar micro-ruído de compressão sem apagar traços de ícones.
    suave = cv2.GaussianBlur(cinza, (3, 3), 0)
    bordas = cv2.Canny(suave, 40, 140)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    fechadas = cv2.morphologyEx(bordas, cv2.MORPH_CLOSE, kernel, iterations=1)

    encontrados = cv2.findContours(fechadas, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contornos = encontrados[0] if len(encontrados) == 2 else encontrados[1]

    candidatos: list[dict[str, Any]] = []
    area_tela = max(1, largura * altura)
    for contorno in contornos:
        x, y, w, h = cv2.boundingRect(contorno)
        area_box = int(w) * int(h)
        if w < 10 or h < 10:
            continue
        if area_box < min_area or area_box > max_area:
            continue
        # Ignora contornos que englobam quase a tela/painel inteiro.
        if area_box > area_tela * 0.65:
            continue
        proporcao = w / max(1, h)
        if proporcao < 0.12 or proporcao > 8.0:
            continue
        candidatos.append(
            {
                "x": int(x),
                "y": int(y),
                "width": int(w),
                "height": int(h),
                "origem": "opencv",
                "rotulo": "icone_sem_rotulo",
                "tipo": "icone",
            }
        )

    # Ordena em ordem de leitura visual (cima->baixo, esquerda->direita) e remove sobreposição.
    candidatos.sort(key=lambda c: (c["y"] // 12, c["x"], -(c["width"] * c["height"])))
    return _deduplicar_por_iou(candidatos, iou_limiar=iou_limiar)


# --------------------------------------------------------------------------- #
# Grade para <canvas> (A1..H8)
# --------------------------------------------------------------------------- #

def _indice_coluna_letra(idx: int) -> str:
    """Converte índice 0-based em letra de coluna estilo planilha (A, B, ..., Z, AA)."""
    resultado = ""
    n = idx + 1
    while n > 0:
        n, resto = divmod(n - 1, 26)
        resultado = chr(ord("A") + resto) + resultado
    return resultado


def calcular_grade_canvas(
    bbox_canvas: Mapping[str, Any] | Sequence[int | float],
    subdivisoes: tuple[int, int] = (8, 8),
) -> dict[str, Any]:
    """Gera grade rotulada (``A1..H8``) sobre a região de um ``<canvas>``.

    Retorna ``{"bbox": ..., "colunas": cols, "linhas": rows, "celulas": {codigo: BBox}}``.
    """
    parsed = _extrair_bbox(bbox_canvas)
    if parsed is None:
        raise VisionSoMError(f"bbox_canvas inválido: {bbox_canvas!r}")
    bx, by, bw, bh, _, _ = parsed

    cols = max(1, int(subdivisoes[0]))
    rows = max(1, int(subdivisoes[1]))

    celulas: dict[str, BBox] = {}
    for col_idx in range(cols):
        letra = _indice_coluna_letra(col_idx)
        x0 = bx + round(col_idx * bw / cols)
        x1 = bx + round((col_idx + 1) * bw / cols)
        cw = max(1, x1 - x0)
        for row_idx in range(rows):
            y0 = by + round(row_idx * bh / rows)
            y1 = by + round((row_idx + 1) * bh / rows)
            ch = max(1, y1 - y0)
            codigo = f"{letra}{row_idx + 1}"
            celulas[codigo] = {
                "x": int(x0),
                "y": int(y0),
                "width": int(cw),
                "height": int(ch),
                "cx": int(x0 + cw // 2),
                "cy": int(y0 + ch // 2),
                "origem": "canvas_grade",
                "rotulo": codigo,
            }

    return {
        "bbox": {"x": bx, "y": by, "width": bw, "height": bh},
        "colunas": cols,
        "linhas": rows,
        "celulas": celulas,
    }


def desenhar_grade_canvas(
    imagem: ImageLike,
    bbox_canvas: Mapping[str, Any] | Sequence[int | float],
    subdivisoes: tuple[int, int] = (8, 8),
    *,
    escala_desenho: float = 1.0,
    cor: tuple[int, int, int] = (37, 99, 235),
    rotulos: bool = True,
):
    """Desenha uma grade sutil ``A1..H8`` sobre a área do canvas em uma cópia da imagem."""
    _, ImageDraw, ImageFont = _import_pil()
    img = _carregar_imagem(imagem).copy()
    draw = ImageDraw.Draw(img)
    fonte = ImageFont.load_default()

    grade = calcular_grade_canvas(bbox_canvas, subdivisoes=subdivisoes)
    bx = int(round(grade["bbox"]["x"] * escala_desenho))
    by = int(round(grade["bbox"]["y"] * escala_desenho))
    bw = max(1, int(round(grade["bbox"]["width"] * escala_desenho)))
    bh = max(1, int(round(grade["bbox"]["height"] * escala_desenho)))
    cols = grade["colunas"]
    rows = grade["linhas"]

    draw.rectangle([bx, by, bx + bw, by + bh], outline=cor, width=2)
    for c in range(1, cols):
        lx = bx + round(c * bw / cols)
        draw.line([(lx, by), (lx, by + bh)], fill=cor, width=1)
    for r in range(1, rows):
        ly = by + round(r * bh / rows)
        draw.line([(bx, ly), (bx + bw, ly)], fill=cor, width=1)

    if rotulos:
        for codigo, cel in grade["celulas"].items():
            tx = int(round(cel["x"] * escala_desenho)) + 3
            ty = int(round(cel["y"] * escala_desenho)) + 2
            draw.text((tx, ty), codigo, fill=cor, font=fonte)

    return img


# --------------------------------------------------------------------------- #
# Anotação Set-of-Marks (SoM)
# --------------------------------------------------------------------------- #

def anotar_som(
    imagem: ImageLike,
    elementos: Sequence[Mapping[str, Any] | Sequence[int | float]],
    *,
    escala_xy: float = 1.0,
    max_lado: int = 1280,
    formato: str = "JPEG",
    qualidade: int = 85,
    bbox_canvas: Mapping[str, Any] | Sequence[int | float] | None = None,
    subdivisoes_grade: tuple[int, int] = (8, 8),
) -> tuple[bytes, dict[int, BBox]]:
    """Anota elementos interativos com caixas numeradas ``[1]``, ``[2]``, ``[3]``.

    Args:
        imagem: Screenshot original (PIL.Image, bytes ou Path).
        elementos: Lista de candidatos (DOM, UIA ou OpenCV).
        escala_xy: Fator entre coordenadas dos elementos e pixels da imagem original.
        max_lado: Redimensiona proporcionalmente a imagem anotada para economizar tokens.
        formato: ``"JPEG"`` ou ``"WEBP"``.
        qualidade: Qualidade da compressão (1-95).
        bbox_canvas: Opcional; desenha grade ``A1..H8`` sobre a área do canvas.

    Returns:
        ``(imagem_bytes, mapa_id_para_bbox)`` com ``cx, cy`` garantidos dentro de cada box.
    """
    Image, ImageDraw, ImageFont = _import_pil()
    img = _carregar_imagem(imagem)
    orig_w, orig_h = img.size

    fator_resize = 1.0
    if max_lado > 0 and max(orig_w, orig_h) > max_lado:
        fator_resize = max_lado / float(max(orig_w, orig_h))
        novo_w = max(1, int(round(orig_w * fator_resize)))
        novo_h = max(1, int(round(orig_h * fator_resize)))
        resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)
        img = img.resize((novo_w, novo_h), resample=resample)
    else:
        img = img.copy()

    escala_desenho = float(escala_xy) * fator_resize
    if bbox_canvas is not None:
        img = desenhar_grade_canvas(
            img,
            bbox_canvas,
            subdivisoes=subdivisoes_grade,
            escala_desenho=escala_desenho,
        )

    draw = ImageDraw.Draw(img)
    fonte = ImageFont.load_default()
    out_w, out_h = img.size

    mapa: dict[int, BBox] = {}
    idx = 0

    for item in elementos:
        parsed = _extrair_bbox(item)
        if parsed is None:
            continue
        x, y, w, h, origem, rotulo = parsed
        idx += 1

        cx = int(x + w // 2)
        cy = int(y + h // 2)
        cx = max(x, min(x + w, cx))
        cy = max(y, min(y + h, cy))

        mapa[idx] = {
            "x": int(x),
            "y": int(y),
            "width": int(w),
            "height": int(h),
            "cx": int(cx),
            "cy": int(cy),
            "origem": origem,
            "rotulo": rotulo,
        }

        # Coordenadas na imagem comprimida para desenho visual
        dx0 = max(0, min(out_w - 1, int(round(x * escala_desenho))))
        dy0 = max(0, min(out_h - 1, int(round(y * escala_desenho))))
        dx1 = max(dx0 + 1, min(out_w - 1, int(round((x + w) * escala_desenho))))
        dy1 = max(dy0 + 1, min(out_h - 1, int(round((y + h) * escala_desenho))))

        cor = _CORES_SOM[(idx - 1) % len(_CORES_SOM)]
        draw.rectangle([dx0, dy0, dx1, dy1], outline=cor, width=2)

        tag = f"[{idx}]"
        try:
            tb = draw.textbbox((0, 0), tag, font=fonte)
            tw, th = max(14, tb[2] - tb[0] + 6), max(12, tb[3] - tb[1] + 4)
        except Exception:  # pragma: no cover - Pillow antigo
            tw, th = 8 * len(tag) + 6, 14

        # Posiciona a tag na borda superior (ou acima da caixa) para nunca tapar o centro (cx, cy).
        tag_y0 = dy0 - th - 1 if dy0 >= th + 2 else dy0
        tag_x0 = max(0, min(out_w - tw - 1, dx0))
        tag_x1 = min(out_w - 1, tag_x0 + tw)
        tag_y1 = min(out_h - 1, tag_y0 + th)

        draw.rectangle([tag_x0, tag_y0, tag_x1, tag_y1], fill=cor)
        draw.text((tag_x0 + 3, tag_y0 + 1), tag, fill=(255, 255, 255), font=fonte)

    fmt = formato.upper().strip()
    if fmt not in {"JPEG", "WEBP", "PNG"}:
        fmt = "JPEG"

    buf = io.BytesIO()
    save_kwargs: dict[str, Any] = {}
    if fmt in {"JPEG", "WEBP"}:
        save_kwargs["quality"] = max(20, min(95, int(qualidade)))
    if fmt == "JPEG":
        save_kwargs["optimize"] = True
    img.save(buf, format=fmt, **save_kwargs)
    return buf.getvalue(), mapa


# --------------------------------------------------------------------------- #
# Verificação visual pós-ação (diff perceptual)
# --------------------------------------------------------------------------- #

def diff_perceptual(
    img_antes: ImageLike,
    img_depois: ImageLike,
    regiao: Mapping[str, Any] | Sequence[int | float] | None = None,
    *,
    limiar_pixel: int = 12,
) -> float:
    """Calcula a fração de mudança visual entre duas imagens (``0.0`` a ``1.0``).

    Usado na verificação pós-ação (Fase 2/3) para confirmar se um traço em
    ``<canvas>``, clique ou abertura de janela realmente alterou a região alvo.
    """
    Image, _, _ = _import_pil()
    antes = _carregar_imagem(img_antes)
    depois = _carregar_imagem(img_depois)

    if depois.size != antes.size:
        resample = getattr(getattr(Image, "Resampling", Image), "BILINEAR", Image.BICUBIC)
        depois = depois.resize(antes.size, resample=resample)

    if regiao is not None:
        parsed = _extrair_bbox(regiao)
        if parsed is not None:
            rx, ry, rw, rh, _, _ = parsed
            w, h = antes.size
            x0 = max(0, min(w - 1, rx))
            y0 = max(0, min(h - 1, ry))
            x1 = max(x0 + 1, min(w, rx + rw))
            y1 = max(y0 + 1, min(h, ry + rh))
            antes = antes.crop((x0, y0, x1, y1))
            depois = depois.crop((x0, y0, x1, y1))

    g1 = antes.convert("L")
    g2 = depois.convert("L")

    try:
        import numpy as np

        arr1 = np.asarray(g1, dtype=np.int16)
        arr2 = np.asarray(g2, dtype=np.int16)
        delta = np.abs(arr1 - arr2)
        total = int(delta.size)
        if total == 0:
            return 0.0
        alterados = int(np.count_nonzero(delta >= limiar_pixel))
        return float(max(0.0, min(1.0, alterados / total)))
    except ImportError:  # pragma: no cover - fallback puro com Pillow
        from PIL import ImageChops

        diff = ImageChops.difference(g1, g2)
        dados = list(diff.getdata())
        if not dados:
            return 0.0
        alterados = sum(1 for px in dados if px >= limiar_pixel)
        return float(max(0.0, min(1.0, alterados / len(dados))))


# Aliases públicos estruturados para reuso em scene_understanding.py
extrair_bbox = _extrair_bbox
deduplicar_por_iou = _deduplicar_por_iou

