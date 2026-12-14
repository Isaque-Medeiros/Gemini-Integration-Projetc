"""Gera a marca Climo (C + faisca) em SVG, PNG e ICO."""
from __future__ import annotations

import io
import math
import struct
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
INSTALLER = ROOT / "source" / "installer"
SCALE = 32  # desenha em 2048 e reduz


def gradient(size: int) -> Image.Image:
    c0 = (10, 92, 255)
    c1 = (37, 150, 255)
    c2 = (73, 214, 255)
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    t = (xx + yy) / (2 * (size - 1))
    mid = 0.52
    stops = t[..., None]
    low = np.array(c0, dtype=np.float32)[None, None, :]
    midc = np.array(c1, dtype=np.float32)[None, None, :]
    high = np.array(c2, dtype=np.float32)[None, None, :]
    first = low + (midc - low) * np.clip(stops / mid, 0, 1)
    second = midc + (high - midc) * np.clip((stops - mid) / (1 - mid), 0, 1)
    arr = np.where(stops < mid, first, second).astype(np.uint8)
    return Image.fromarray(arr, "RGB").convert("RGBA")


def tile_mask(size: int, inset: int, radius: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(mask)
    d.rounded_rectangle([inset, inset, size - inset, size - inset], radius=radius, fill=255)
    return mask


def star_points(cx: float, cy: float, outer: float, inner: float) -> list[tuple[float, float]]:
    pts = []
    for i in range(8):
        angle = -math.pi / 2 + i * math.pi / 4
        r = outer if i % 2 == 0 else inner
        pts.append((cx + math.cos(angle) * r, cy + math.sin(angle) * r))
    return pts


def draw_icon() -> Image.Image:
    size = 64 * SCALE
    grad = gradient(size)
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    mask = tile_mask(size, 2 * SCALE, 17 * SCALE)
    img.paste(grad, (0, 0), mask)

    # highlight
    highlight = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    hd = ImageDraw.Draw(highlight)
    hd.ellipse([-14 * SCALE, -24 * SCALE, 46 * SCALE, 38 * SCALE], fill=(255, 255, 255, 50))
    highlight = highlight.filter(ImageFilter.GaussianBlur(9 * SCALE))
    img = Image.alpha_composite(img, Image.composite(highlight, Image.new("RGBA", (size, size), (0, 0, 0, 0)), mask))

    # inner rim
    rim = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rim)
    rd.rounded_rectangle([3 * SCALE, 3 * SCALE, 61 * SCALE, 61 * SCALE], radius=16 * SCALE, outline=(255, 255, 255, 70), width=SCALE)
    img = Image.alpha_composite(img, rim)

    # letter C (open arc, gap on the right)
    cx = cy = 32 * SCALE
    rx = ry = 15 * SCALE
    stroke = round(6.8 * SCALE)
    box = [cx - rx, cy - ry, cx + rx, cy + ry]
    arc = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ad = ImageDraw.Draw(arc)
    ad.arc(box, start=20, end=340, fill=(255, 255, 255, 255), width=stroke)
    # round caps at arc ends
    r = stroke / 2
    for deg in (20, 340):
        a = math.radians(deg)
        ex = cx + rx * math.cos(a)
        ey = cy + ry * math.sin(a)
        ad.ellipse([ex - r, ey - r, ex + r, ey + r], fill=(255, 255, 255, 255))
    img = Image.alpha_composite(img, arc)

    # spark at top-right
    spark = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    sd = ImageDraw.Draw(spark)
    s_center = (round(50.5 * SCALE), round(14.5 * SCALE))
    sd.polygon([(round(x), round(y)) for x, y in star_points(*s_center, 4.4 * SCALE, 1.25 * SCALE)], fill=(216, 250, 255, 235))
    spark = spark.filter(ImageFilter.GaussianBlur(1.4 * SCALE))
    img = Image.alpha_composite(img, spark)
    sd2 = ImageDraw.Draw(img)
    sd2.polygon([(round(x), round(y)) for x, y in star_points(*s_center, 3.9 * SCALE, 1.1 * SCALE)], fill=(255, 255, 255, 255))

    return img


def bmp_icon_bytes(img: Image.Image) -> bytes:
    width, height = img.size
    px = img.load()
    rows = []
    masks = []
    for y in range(height - 1, -1, -1):
        row = bytearray()
        mask = bytearray(((width + 31) // 32) * 4)
        for x in range(width):
            r, g, b, a = px[x, y]
            row.extend((b, g, r, a))
            if a == 0:
                mask[x // 8] |= 1 << (7 - (x % 8))
        rows.append(bytes(row))
        masks.append(bytes(mask))
    xor = b"".join(rows)
    and_mask = b"".join(masks)
    header = struct.pack("<IIIHHIIIIII", 40, width, height * 2, 1, 32, 0, len(xor) + len(and_mask), 0, 0, 0, 0)
    return header + xor + and_mask


def save_ico(master: Image.Image, path: Path, sizes: list[int]) -> None:
    blobs = []
    for size in sizes:
        img = master.resize((size, size), Image.Resampling.LANCZOS).convert("RGBA")
        if size >= 256:
            buf = io.BytesIO()
            img.save(buf, format="PNG", optimize=True)
            blob = buf.getvalue()
        else:
            blob = bmp_icon_bytes(img)
        blobs.append((size, blob))
    offset = 6 + 16 * len(blobs)
    directory = bytearray()
    for size, blob in blobs:
        dimension = 0 if size >= 256 else size
        directory.extend(struct.pack("<BBBBHHII", dimension, dimension, 0, 0, 1, 32, len(blob), offset))
        offset += len(blob)
    payload = b"".join(b for _, b in blobs)
    path.write_bytes(struct.pack("<HHH", 0, 1, len(blobs)) + bytes(directory) + payload)


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    INSTALLER.mkdir(parents=True, exist_ok=True)
    icon = draw_icon()

    icon.resize((512, 512), Image.Resampling.LANCZOS).save(ASSETS / "icon-512.png", optimize=True)
    save_ico(icon.resize((256, 256), Image.Resampling.LANCZOS), ASSETS / "favicon.ico", [16, 24, 32, 48])
    save_ico(icon.resize((256, 256), Image.Resampling.LANCZOS), INSTALLER / "Climo.ico", [16, 24, 32, 48, 64, 128, 256])
    icon.resize((256, 256), Image.Resampling.LANCZOS).save(INSTALLER / "Climo-logo.png", optimize=True)

    # full-bleed apple icon
    apple = gradient(180 * SCALE // 16 * 16)
    aa = draw_icon()  # reuse icon on gradient not needed; just square gradient with C
    # simpler: crop icon onto full square gradient
    full = Image.new("RGBA", (180, 180), (0, 0, 0, 0))
    fg = gradient(180)
    full = Image.alpha_composite(full, fg)
    full = Image.alpha_composite(full, icon.resize((180, 180), Image.Resampling.LANCZOS))
    full.save(ASSETS / "apple-touch-icon.png", optimize=True)

    svg = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" role="img" aria-label="Climo">
  <defs>
    <linearGradient id="tile" x1="8" y1="4" x2="56" y2="60" gradientUnits="userSpaceOnUse">
      <stop offset="0" stop-color="#0A5CFF"/>
      <stop offset=".52" stop-color="#2596FF"/>
      <stop offset="1" stop-color="#49D6FF"/>
    </linearGradient>
    <radialGradient id="shine" cx="0" cy="0" r="1" gradientUnits="userSpaceOnUse" gradientTransform="translate(10 4) rotate(45) scale(48)">
      <stop stop-color="#FFF" stop-opacity=".35"/>
      <stop offset="1" stop-color="#FFF" stop-opacity="0"/>
    </radialGradient>
    <clipPath id="c"><rect x="2" y="2" width="60" height="60" rx="17"/></clipPath>
  </defs>
  <rect x="2" y="2" width="60" height="60" rx="17" fill="url(#tile)"/>
  <rect x="2" y="2" width="60" height="60" rx="17" fill="url(#shine)" clip-path="url(#c)"/>
  <rect x="2.75" y="2.75" width="58.5" height="58.5" rx="16.25" fill="none" stroke="#FFF" stroke-opacity=".28" stroke-width="1.5"/>
  <path d="M46.1 26.9 A 15 15 0 1 0 46.1 37.1" fill="none" stroke="#FFF" stroke-width="6.8" stroke-linecap="round"/>
  <path d="M50.5 8.9c.5 3.2 1.7 4.4 4.9 4.9-3.2.5-4.4 1.7-4.9 4.9-.5-3.2-1.7-4.4-4.9-4.9 3.2-.5 4.4-1.7 4.9-4.9Z" fill="#FFF"/>
</svg>'''
    (ASSETS / "logo-mark.svg").write_text(svg, encoding="utf-8")
    (ASSETS / "favicon.svg").write_text(svg, encoding="utf-8")
    print("CLIMO_BRAND_OK")


if __name__ == "__main__":
    main()
