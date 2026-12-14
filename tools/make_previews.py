"""Gera as imagens de apoio do site Climo (previews + Open Graph)."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
RESEARCH = ROOT / "research"
FONT_FIGTREE = ROOT / "tools" / "_fonts" / "Figtree-Variable.ttf"
FONT_PJS = ROOT / "tools" / "_fonts" / "PlusJakartaSans-Variable.ttf"
ICON = ASSETS / "icon-512.png"
INSTALLER_SHOT = RESEARCH / "climo-installer.png"

INK = (11, 27, 51)
MUTED = (90, 107, 133)
SOFT = (102, 117, 140)
LINE = (228, 234, 243)
BRAND500 = (10, 92, 255)
BRAND600 = (0, 71, 224)
BRAND50 = (238, 244, 255)
BRAND100 = (220, 232, 255)
SKY = (217, 236, 255)
WHITE = (255, 255, 255)
GREEN = (20, 184, 121)
GREEN50 = (233, 251, 243)


def figtree(size: int, weight: int = 400) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(FONT_FIGTREE), size)
    font.set_variation_by_axes([weight])
    return font


def pjs(size: int, weight: int = 600) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(FONT_PJS), size)
    font.set_variation_by_axes([weight])
    return font


def background(width: int, height: int) -> Image.Image:
    top = np.array((247, 250, 255), dtype=np.float32)
    bottom = np.array((233, 242, 255), dtype=np.float32)
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    t = (yy / max(1, height - 1))[..., None]
    arr = (top + (bottom - top) * t).astype(np.uint8)
    image = Image.fromarray(arr, "RGB").convert("RGBA")

    def glow(cx, cy, radius, color, alpha, blur):
        layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        d.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=(*color, alpha))
        layer = layer.filter(ImageFilter.GaussianBlur(blur))
        image.alpha_composite(layer)

    glow(width * 0.8, -height * 0.1, width * 0.5, (10, 92, 255), 60, 130)
    glow(width * 0.05, height * 1.0, width * 0.4, (56, 189, 248), 40, 120)

    grid = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grid)
    for x in range(0, width + 1, 60):
        gd.line([(x, 0), (x, height)], fill=(10, 92, 255, 10), width=1)
    for y in range(0, height + 1, 60):
        gd.line([(0, y), (width, y)], fill=(10, 92, 255, 10), width=1)
    image.alpha_composite(grid)
    return image


def brand(canvas: Image.Image, draw: ImageDraw.ImageDraw, x: int, y: int, icon_size: int = 44, text_size: int = 26) -> None:
    icon = Image.open(ICON).convert("RGBA").resize((icon_size, icon_size), Image.Resampling.LANCZOS)
    canvas.alpha_composite(icon, (x, y))
    word = pjs(text_size, 800)
    tx = x + icon_size + 13
    ty = y + icon_size / 2
    draw.text((tx, ty), "Climo", font=word, fill=INK, anchor="lm")
    w = draw.textlength("Climo", font=word)
    draw.text((tx + w, ty), ".", font=word, fill=BRAND500, anchor="lm")


def chip(draw, x, y, text, *, fill=(255, 255, 255, 255), border=(220, 232, 255), color=BRAND600, font=None, padx=12, pady=7):
    font = font or figtree(13, 600)
    w = int(draw.textlength(text, font=font) + padx * 2)
    h = font.size + pady * 2
    draw.rounded_rectangle([x, y, x + w, y + h], radius=999, fill=fill, outline=border, width=1)
    draw.text((x + w / 2, y + h / 2), text, font=font, fill=color, anchor="mm")
    return w, h


def card(draw, x, y, w, h, radius=20, fill=(255, 255, 255, 255), outline=(228, 234, 243), width=1):
    draw.rounded_rectangle([x, y, x + w, y + h], radius=radius, fill=fill, outline=outline, width=width)


def paragraph(draw, text, x, y, font, color, max_width, line_height):
    lines = []
    for para in text.split("\n"):
        current = ""
        for word in para.split():
            probe = (current + " " + word).strip()
            if draw.textlength(probe, font=font) <= max_width or not current:
                current = probe
            else:
                lines.append(current)
                current = word
        lines.append(current)
    for line in lines:
        draw.text((x, y), line, font=font, fill=color, anchor="la")
        y += line_height
    return y


def save_webp(image, path, quality=90):
    image.convert("RGB").save(path, format="WEBP", quality=quality, method=6)


def rounded_paste_with_shadow(canvas, img, x, y, radius=18):
    w, h = img.size
    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle([x + 16, y + 26, x + w + 16, y + h + 26], radius=radius, fill=(11, 27, 51, 70))
    canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(24)))
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w, h], radius=radius, fill=255)
    canvas.paste(img, (x, y), mask)


# --------------------------------------------------------------------------- #
def build_installer_preview():
    W, H = 1200, 750
    canvas = background(W, H)
    draw = ImageDraw.Draw(canvas)
    brand(canvas, draw, 56, 48)

    chip(draw, 1010, 52, "TELA REAL", fill=(255, 255, 255, 255), border=(220, 232, 255), color=BRAND600, font=figtree(13, 600))

    shot = Image.open(INSTALLER_SHOT).convert("RGBA")
    sh = 600
    sw = round(shot.width * sh / shot.height)
    shot = shot.resize((sw, sh), Image.Resampling.LANCZOS)
    sx = round((W - sw) / 2)
    sy = 108
    rounded_paste_with_shadow(canvas, shot, sx, sy, radius=18)

    draw.text((56, 700), "Instalador 3.2.0", font=pjs(24, 700), fill=INK, anchor="la")
    draw.text((56, 726), "Tema claro, fornecedor e CNPJ no rodapé", font=figtree(17, 400), fill=MUTED, anchor="la")
    save_webp(canvas, ASSETS / "preview-installer.webp")


# --------------------------------------------------------------------------- #
def build_flow_preview():
    W, H = 1200, 750
    canvas = background(W, H)
    draw = ImageDraw.Draw(canvas)
    brand(canvas, draw, 56, 48)
    chip(draw, 1018, 52, "FLUXO ILUSTRATIVO", fill=(255, 255, 255, 255), border=(220, 232, 255), color=BRAND600, font=figtree(13, 600))

    draw.text((56, 132), "Do pedido ao relatório.", font=pjs(52, 800), fill=INK, anchor="la")
    draw.text((56, 196), "O Climo decide o caminho e devolve evidências.", font=figtree(22, 400), fill=MUTED, anchor="la")

    card_w = 356
    gap = 30
    x0 = 56
    top = 250
    card_h = 430
    positions = [x0, x0 + card_w + gap, x0 + (card_w + gap) * 2]
    steps = [
        ("1", "Descreva", "Você escreve em português ou envia um .json pela fila.", [("ordem.json", BRAND500)]),
        ("2", "Decide", "Escolhe o caminho mais barato: determinístico, navegador, desktop ou modelo.", [("roteador", BRAND500)]),
        ("3", "Executa", "Opera aplicativos, shell e arquivos com verificação pós-ação.", [("UIA + OCR", BRAND500)]),
    ]
    for idx, (x, (num, title, desc, tags)) in enumerate(zip(positions, steps)):
        card(draw, x, top, card_w, card_h)
        draw.ellipse([x + 26, top + 26, x + 66, top + 66], fill=BRAND500)
        draw.text((x + 46, top + 46), num, font=pjs(24, 800), fill=WHITE, anchor="mm")
        draw.text((x + 26, top + 96), title, font=pjs(30, 700), fill=INK, anchor="la")
        paragraph(draw, desc, x + 26, top + 136, figtree(18, 400), MUTED, card_w - 52, 28)
        ty = top + 210
        for tag, color in tags:
            draw.rounded_rectangle([x + 26, ty, x + 26 + 150, ty + 34], radius=17, fill=BRAND50, outline=BRAND100, width=1)
            draw.text((x + 101, ty + 17), tag, font=figtree(14, 600), fill=color, anchor="mm")
            ty += 46
        if idx < 2:
            ax = x + card_w + gap // 2
            draw.ellipse([ax - 16, top + 200, ax + 16, top + 232], fill=WHITE, outline=BRAND100, width=1)
            draw.text((ax, top + 216), "→", font=pjs(20, 700), fill=BRAND500, anchor="mm")

    draw.text((56, 716), "ordem .json  →  execução local  →  relatório .md", font=figtree(15, 500), fill=SOFT, anchor="la")
    save_webp(canvas, ASSETS / "preview-flow.webp")


# --------------------------------------------------------------------------- #
def build_report_preview():
    W, H = 1200, 750
    canvas = background(W, H)
    draw = ImageDraw.Draw(canvas)
    brand(canvas, draw, 56, 48)
    chip(draw, 1000, 52, "SAÍDA ILUSTRATIVA", fill=(255, 255, 255, 255), border=(220, 232, 255), color=BRAND600, font=figtree(13, 600))

    dx, dy, dw, dh = 130, 120, 940, 580
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle([dx + 14, dy + 22, dx + dw + 14, dy + dh + 22], radius=22, fill=(11, 27, 51, 60))
    canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(26)))
    card(draw, dx, dy, dw, dh, radius=22)

    for i, c in enumerate(((10, 92, 255), (56, 189, 248), (20, 184, 121))):
        draw.ellipse([dx + 28 + i * 16, dy + 26, dx + 38 + i * 16, dy + 36], fill=c)
    draw.text((dx + 92, dy + 19), "relatorio_triagem_downloads.md", font=figtree(16, 500), fill=SOFT, anchor="la")
    chip(draw, dx + dw - 130, dy + 18, "SUCESSO", fill=GREEN50, border=(20, 184, 121), color=GREEN, font=figtree(13, 700), padx=12, pady=6)
    draw.line([(dx, dy + 56), (dx + dw, dy + 56)], fill=LINE, width=1)

    draw.text((dx + 42, dy + 88), "RELATÓRIO DE EXECUÇÃO", font=figtree(13, 700), fill=BRAND600, anchor="la")
    draw.text((dx + 42, dy + 112), "triagem_downloads", font=pjs(36, 800), fill=INK, anchor="la")

    meta = [
        ("Status", "SUCESSO", GREEN),
        ("Tipo", "desktop_jarvis", INK),
        ("Modelo", "deepseek-api", INK),
        ("Duração", "12,4 s", INK),
        ("Artefatos", "2 arquivos", INK),
        ("Tentativa", "1", INK),
    ]
    mx, my = dx + 42, dy + 178
    for i, (label, value, color) in enumerate(meta):
        col = i % 3
        row = i // 3
        x = mx + col * 280
        y = my + row * 62
        draw.text((x, y), label.upper(), font=figtree(11, 700), fill=SOFT, anchor="la")
        draw.text((x, y + 19), value, font=figtree(18, 600), fill=color, anchor="la")

    draw.line([(dx + 42, dy + 318), (dx + dw - 42, dy + 318)], fill=LINE, width=1)
    draw.text((dx + 42, dy + 340), "Resumo", font=pjs(22, 700), fill=INK, anchor="la")
    paragraph(draw, "Os arquivos da pasta Downloads foram classificados em 6 pastas por tipo. O relatório e um print da execução foram salvos.", dx + 42, dy + 372, figtree(17, 400), MUTED, dw - 84, 26)

    draw.text((dx + 42, dy + 458), "Artefatos", font=pjs(22, 700), fill=INK, anchor="la")
    chips = ["relatorio_triagem_downloads.md", "print_downloads.png"]
    cx = dx + 42
    for label in chips:
        w, _ = chip(draw, cx, dy + 492, label, fill=WHITE, border=BRAND100, color=INK, font=figtree(14, 500), padx=12, pady=7)
        cx += w + 10

    draw.text((dx + 42, dy + dh - 24), "Gerado por Climo · 14/12/2026 10:42:00", font=figtree(13, 400), fill=SOFT, anchor="la")
    save_webp(canvas, ASSETS / "preview-report.webp")


# --------------------------------------------------------------------------- #
def build_og():
    W, H = 1200, 630
    canvas = background(W, H)
    draw = ImageDraw.Draw(canvas)
    brand(canvas, draw, 52, 44)

    draw.text((52, 146), "Seu PC executa", font=pjs(58, 800), fill=INK, anchor="la")
    draw.text((52, 208), "o que você", font=pjs(58, 800), fill=INK, anchor="la")
    draw.text((52, 270), "descreve.", font=pjs(58, 800), fill=BRAND500, anchor="la")

    paragraph(draw, "Auto Agent para Windows: navegador, controle visual, arquivos e relatórios.", 54, 366, figtree(20, 400), MUTED, 560, 29)

    chip(draw, 54, 496, "Windows 10/11", fill=WHITE, border=BRAND100, color=INK, font=figtree(14, 500), padx=12, pady=7)
    chip(draw, 210, 496, "Python 3.11+", fill=WHITE, border=BRAND100, color=INK, font=figtree(14, 500), padx=12, pady=7)
    chip(draw, 352, 496, "Sem administrador", fill=WHITE, border=BRAND100, color=INK, font=figtree(14, 500), padx=12, pady=7)
    draw.text((54, 566), "Climo 3.2.0  ·  Isaque de Medeiros Pinto", font=figtree(14, 500), fill=SOFT, anchor="la")

    # mini console
    wx, wy, ww, wh = 690, 100, 458, 480
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle([wx + 14, wy + 22, wx + ww + 14, wy + wh + 22], radius=20, fill=(11, 27, 51, 55))
    canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(24)))
    card(draw, wx, wy, ww, wh, radius=20)

    for i, c in enumerate(((255, 179, 184), (255, 217, 160), (159, 230, 200))):
        draw.ellipse([wx + 20 + i * 14, wy + 20, wx + 29 + i * 14, wy + 29], fill=c)
    draw.text((wx + 72, wy + 13), "Climo", font=pjs(15, 700), fill=INK, anchor="la")
    draw.ellipse([wx + ww - 108, wy + 20, wx + ww - 102, wy + 26], fill=GREEN)
    draw.text((wx + ww - 92, wy + 15), "AO VIVO", font=figtree(10, 700), fill=GREEN, anchor="la")
    draw.line([(wx, wy + 42), (wx + ww, wy + 42)], fill=LINE, width=1)

    chip(draw, wx + 18, wy + 56, "Ordem recebida", fill=BRAND50, border=BRAND100, color=BRAND600, font=figtree(12, 600), padx=10, pady=5)
    draw.rounded_rectangle([wx + 18, wy + 94, wx + ww - 18, wy + 180], radius=12, fill=BRAND50, outline=BRAND100, width=1)
    draw.text((wx + 32, wy + 106), "VOCÊ", font=figtree(10, 700), fill=BRAND600, anchor="la")
    draw.text((wx + 32, wy + 128), "Organize a pasta Downloads", font=figtree(16, 400), fill=INK, anchor="la")
    draw.text((wx + 32, wy + 150), "por tipo de arquivo.", font=figtree(16, 400), fill=INK, anchor="la")

    draw.rounded_rectangle([wx + 18, wy + 194, wx + ww - 18, wy + 442], radius=12, fill=WHITE, outline=LINE, width=1)
    draw.text((wx + 32, wy + 208), "Agente em execução", font=figtree(12, 700), fill=INK, anchor="la")
    rows = ["Entender a ordem", "Abrir o Explorador", "Classificar os arquivos", "Salvar o relatório"]
    sy = wy + 240
    for i, label in enumerate(rows):
        done = i < 2
        if done:
            draw.ellipse([wx + 33, sy, wx + 47, sy + 14], fill=GREEN50, outline=GREEN, width=1)
            draw.line([(wx + 37, sy + 7), (wx + 39, sy + 9), (wx + 43, sy + 4)], fill=GREEN, width=1)
            color = INK
        else:
            draw.ellipse([wx + 34, sy + 1, wx + 46, sy + 13], outline=BRAND100, width=1)
            color = MUTED
        draw.text((wx + 58, sy + 7), label, font=figtree(14, 400), fill=color, anchor="lm")
        sy += 36

    draw.rounded_rectangle([wx + 32, wy + 412, wx + ww - 32, wy + 418], radius=3, fill=BRAND100)
    draw.rounded_rectangle([wx + 32, wy + 412, wx + 212, wy + 418], radius=3, fill=BRAND500)
    draw.text((wx + 18, wy + 440), "deepseek-api  ·  fallback local", font=figtree(11, 400), fill=SOFT, anchor="la")

    canvas.convert("RGB").save(ASSETS / "og-image.png", format="PNG", optimize=True)


def main():
    ASSETS.mkdir(parents=True, exist_ok=True)
    build_installer_preview()
    build_flow_preview()
    build_report_preview()
    build_og()
    print("PREVIEWS_OK")


if __name__ == "__main__":
    main()
