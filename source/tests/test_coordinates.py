from __future__ import annotations

from autoagent.coordinates import MonitorInfo, ScreenGeometry, ensure_dpi_awareness


def test_ensure_dpi_awareness_idempotente():
    modo1 = ensure_dpi_awareness()
    modo2 = ensure_dpi_awareness()
    assert isinstance(modo1, str) and modo1
    assert modo1 == modo2


def test_multimonitor_monitor_esquerda_negativo_e_escala_150():
    # monitors[0] = virtual desktop inteiro (-1920..2560 = 4480px)
    # monitors[1] = primário (0,0,2560,1440) @150%
    # monitors[2] = secundário à esquerda (-1920,0,1920,1080) @100%
    mss_monitors = [
        {"left": -1920, "top": 0, "width": 4480, "height": 1440},
        {"left": 0, "top": 0, "width": 2560, "height": 1440},
        {"left": -1920, "top": 0, "width": 1920, "height": 1080},
    ]
    geom = ScreenGeometry.from_mss(mss_monitors, scales={1: 1.5, 2: 1.0})

    vb = geom.virtual_bounds()
    assert isinstance(vb, MonitorInfo)
    assert vb.left == -1920
    assert vb.top == 0
    assert vb.width == 4480
    assert vb.height == 1440

    m_esq = geom.monitor_for_point(-500, 300)
    m_dir = geom.monitor_for_point(100, 200)
    assert m_esq.index == 2 and m_esq.left == -1920
    assert m_dir.index == 1 and m_dir.scale == 1.5

    m_win = geom.monitor_for_window((-1800, 50, 900, 700))
    assert m_win.index == 2

    # Clamp preserva X negativo válido no monitor secundário e bloqueia fora do virtual
    assert geom.clamp_to_screen(-2500, 500) == (-1920, 500)
    assert geom.clamp_to_screen(-100, 200) == (-100, 200)
    assert geom.clamp_to_screen(0, 0) == (0, 0)
    assert geom.clamp_to_screen(9999, 9999) == (2559, 1439)

    # Conversão de coordenada local com escala 150% (imagem 1.5x menor que a região real)
    sx, sy = geom.to_screen_xy(
        100,
        200,
        region=geom.monitor_info(2),
        scale_from_image=1.5,
    )
    assert (sx, sy) == (-1770, 300)

    # Conversão de janela no monitor secundário preserva X negativo sem zerar em max(0, x)
    reg = geom.window_region((-1800, 40, 800, 600))
    assert reg == {"left": -1800, "top": 40, "width": 800, "height": 600}
