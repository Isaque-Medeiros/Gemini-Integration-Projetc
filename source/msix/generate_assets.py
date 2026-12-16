"""Gera todos os assets PNG exigidos pela Microsoft Store em ``source/msix/Assets/``.

Funciona sem dependências externas (usa apenas ``zlib`` + ``struct`` da biblioteca
padrão) renderizando o emblema oficial do Climo (fundo azul ``#0A5CFF`` com arco
branco "C" antialiasizado e ponto central) nas escalas 100/125/150/200/400.
"""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

ASSETS_DIR = Path(__file__).resolve().parent / "Assets"

# Especificação de assets Store: (nome_base, largura_base, altura_base)
STORE_SPECS: list[tuple[str, int, int]] = [
    ("Square44x44Logo", 44, 44),
    ("Square150x150Logo", 150, 150),
    ("Wide310x150Logo", 310, 150),
    ("Square310x310Logo", 310, 310),
    ("StoreLogo", 50, 50),
]

SCALES: tuple[int, ...] = (100, 125, 150, 200, 400)


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", crc)


def _encode_rgba_png(width: int, height: int, rgba_rows: list[bytes]) -> bytes:
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack("!IIBBBBB", width, height, 8, 6, 0, 0, 0)
    raw = b"".join(b"\x00" + row for row in rgba_rows)
    idat = zlib.compress(raw, level=9)
    return sig + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def _render_climo_tile(width: int, height: int) -> bytes:
    """Desenha tile oficial Climo (#0A5CFF + emblema branco centralizado)."""
    bg_r, bg_g, bg_b = 10, 92, 255  # #0A5CFF
    bg_row = bytes([bg_r, bg_g, bg_b, 255]) * width

    cx = (width - 1) / 2.0
    cy = (height - 1) / 2.0
    unit = min(width, height)
    r_outer = unit * 0.30
    r_inner = unit * 0.18
    r_dot = unit * 0.055

    y_min = max(0, int(math.floor(cy - r_outer - 2)))
    y_max = min(height - 1, int(math.ceil(cy + r_outer + 2)))
    x_min = max(0, int(math.floor(cx - r_outer - 2)))
    x_max = min(width - 1, int(math.ceil(cx + r_outer + 2)))

    rows: list[bytes] = []
    for y in range(height):
        if y < y_min or y > y_max:
            rows.append(bg_row)
            continue
        row = bytearray(bg_row)
        dy = y - cy
        for x in range(x_min, x_max + 1):
            dx = x - cx
            dist = math.hypot(dx, dy)
            alpha = 0.0

            # Arco "C" aberto à direita (-42° a +42°)
            if r_inner - 1.0 <= dist <= r_outer + 1.0:
                ang = abs(math.degrees(math.atan2(dy, dx)))
                if ang >= 42.0:
                    edge_in = min(1.0, max(0.0, dist - (r_inner - 0.5)))
                    edge_out = min(1.0, max(0.0, (r_outer + 0.5) - dist))
                    alpha = max(alpha, min(edge_in, edge_out))

            # Ponto central do núcleo Climo
            if dist <= r_dot + 0.8:
                alpha = max(alpha, min(1.0, max(0.0, (r_dot + 0.6) - dist)))

            if alpha > 0.0:
                inv = 1.0 - alpha
                idx = x * 4
                row[idx] = int(round(bg_r * inv + 255 * alpha))
                row[idx + 1] = int(round(bg_g * inv + 255 * alpha))
                row[idx + 2] = int(round(bg_b * inv + 255 * alpha))
                row[idx + 3] = 255
        rows.append(bytes(row))

    return _encode_rgba_png(width, height, rows)


def generate_all(output_dir: Path | None = None) -> list[Path]:
    dest = output_dir or ASSETS_DIR
    dest.mkdir(parents=True, exist_ok=True)
    generated: list[Path] = []
    for base_name, bw, bh in STORE_SPECS:
        # Arquivo padrão sem sufixo (escala 100) + todas as escalas Store
        base_png = _render_climo_tile(bw, bh)
        p_default = dest / f"{base_name}.png"
        p_default.write_bytes(base_png)
        generated.append(p_default)

        for scale in SCALES:
            sw = int(round(bw * scale / 100.0))
            sh = int(round(bh * scale / 100.0))
            png_data = base_png if scale == 100 else _render_climo_tile(sw, sh)
            p_scaled = dest / f"{base_name}.scale-{scale}.png"
            p_scaled.write_bytes(png_data)
            generated.append(p_scaled)
    return generated


if __name__ == "__main__":
    files = generate_all()
    print(f"Gerados {len(files)} assets MSIX em {ASSETS_DIR}")
