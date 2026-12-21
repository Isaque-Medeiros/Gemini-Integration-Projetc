"""Testes unitários do Dia 2 (ScreenScene, SceneGraphBuilder e IntentVisualGrounder)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from autoagent.scene_understanding import (
    IntentVisualGrounder,
    SceneGraphBuilder,
    estimate_tokens,
    redact_text_secrets,
)
from autoagent.vision_som import calcular_iou


def test_fusion_uia_ocr_cv_without_duplicates() -> None:
    builder = SceneGraphBuilder(iou_threshold=0.55)
    uia = [
        {"x": 100, "y": 50, "width": 120, "height": 40, "role": "Button", "label": "Salvar", "color": "azul"},
        {"x": 300, "y": 50, "width": 200, "height": 36, "role": "Edit", "label": "Buscar arquivos"},
    ]
    ocr = [
        # Sobrepõe quase 100% do botão UIA "Salvar" -> não deve duplicar
        {"x": 102, "y": 52, "width": 116, "height": 36, "text": "Salvar"},
        # Novo item só visto pelo OCR
        {"x": 800, "y": 900, "width": 100, "height": 38, "text": "Cancelar"},
    ]
    cv = [
        # Sobrepõe o botão "Salvar" -> deve ser descartado por IoU
        {"x": 101, "y": 51, "width": 118, "height": 38, "origem": "opencv", "rotulo": "icone_sem_rotulo"},
        # Ícone sem rótulo em nova posição -> deve ser preservado
        {"x": 1820, "y": 15, "width": 32, "height": 32, "origem": "opencv", "rotulo": "icone_sem_rotulo"},
    ]
    scene = builder.build(
        width=1920,
        height=1080,
        uia_elements=uia,
        ocr_items=ocr,
        cv_regions=cv,
        window_title="Editor de Documentos",
        enable_cv=False,
    )
    assert scene.raw_count == 6
    assert scene.dedup_count == 4
    # Nenhum par de elementos pode ter IoU >= 0.55
    for i, a in enumerate(scene.elements):
        for b in scene.elements[i + 1 :]:
            assert calcular_iou(a.bbox, b.bbox) < 0.55
    salvar = next(el for el in scene.elements if el.label == "Salvar")
    assert salvar.source == "uia"
    assert salvar.role == "button"
    assert salvar.color_hint == "azul"


def test_grounding_pt_br_synonyms_position_and_color() -> None:
    builder = SceneGraphBuilder()
    scene = builder.build(
        width=1920,
        height=1080,
        uia_elements=[
            {"x": 1840, "y": 20, "width": 40, "height": 36, "role": "Button", "label": "X", "color": "vermelho"},
            {"x": 1500, "y": 20, "width": 280, "height": 44, "role": "alert", "label": "Aviso crítico de conexão", "color": "vermelho"},
            {"x": 860, "y": 900, "width": 140, "height": 42, "role": "Button", "label": "OK", "color": "verde"},
            {"x": 40, "y": 30, "width": 240, "height": 26, "role": "ProgressBar", "label": "Vida: 72/100"},
            {"x": 120, "y": 220, "width": 130, "height": 42, "role": "Button", "label": "Salvar", "color": "azul"},
            {"x": 120, "y": 880, "width": 130, "height": 42, "role": "Button", "label": "Salvar", "color": "cinza"},
        ],
        window_title="Meu Jogo RPG",
        enable_cv=False,
    )
    grounder = IntentVisualGrounder()

    # Sinônimo + alerta + cor ("fecha esse aviso vermelho")
    g_close = grounder.ground("fecha esse aviso vermelho no canto superior direito", scene)
    assert g_close.resolved is True
    assert g_close.element is not None
    assert g_close.element.label == "X"
    assert g_close.confidence >= 0.72
    assert g_close.used_vlm_fallback is False

    # Sinônimo ("confirmar" -> "OK") + posição ("embaixo")
    g_ok = grounder.ground("clica em confirmar embaixo", scene)
    assert g_ok.resolved is True
    assert g_ok.element is not None
    assert g_ok.element.label == "OK"

    # Leitura de HUD ("barra de vida")
    g_hp = grounder.ground("lê a barra de vida", scene)
    assert g_hp.resolved is True
    assert g_hp.element is not None
    assert g_hp.element.role == "hud_bar"
    assert scene.hud_metrics.get("hp") == "72/100"

    # Cor desambiguando dois botões "Salvar"
    g_save_blue = grounder.ground("clica no botão azul de salvar", scene)
    assert g_save_blue.resolved is True
    assert g_save_blue.element is not None
    assert g_save_blue.element.color_hint == "azul"


def test_grounding_detects_ambiguity() -> None:
    builder = SceneGraphBuilder()
    scene = builder.build(
        width=1920,
        height=1080,
        uia_elements=[
            {"x": 200, "y": 400, "width": 120, "height": 40, "role": "Button", "label": "Confirmar"},
            {"x": 500, "y": 400, "width": 120, "height": 40, "role": "Button", "label": "Confirmar"},
        ],
        enable_cv=False,
    )
    grounder = IntentVisualGrounder()
    res = grounder.ground("clica em confirmar", scene)
    assert res.resolved is False
    assert res.ambiguous is True
    assert len(res.candidates) == 2


def test_secret_redaction_and_summary_token_budget() -> None:
    raw = (
        "API sk-proj-1234567890abcdefghij "
        "AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz12345 "
        "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abc "
        "senha: SuperSecret99 token=ghp_1234567890abcdefghij12345"
    )
    red = redact_text_secrets(raw)
    assert "sk-proj-" not in red
    assert "AIzaSy" not in red
    assert "SuperSecret99" not in red
    assert "ghp_" not in red
    assert "eyJhbGci" not in red

    builder = SceneGraphBuilder()
    many_elements = [
        {
            "x": 10 + (i % 5) * 180,
            "y": 10 + (i // 5) * 55,
            "width": 150,
            "height": 40,
            "role": "Button",
            "label": f"Item {i} senha=MeuSegredo{i} sk-1234567890abcdef",
        }
        for i in range(40)
    ]
    scene = builder.build(
        width=1920,
        height=1080,
        uia_elements=many_elements,
        window_title="Painel api_key=segredo_secreto_123",
        enable_cv=False,
    )
    assert "MeuSegredo" not in scene.summary_compact
    assert "sk-1234567890abcdef" not in scene.summary_compact
    assert "segredo_secreto_123" not in scene.summary_compact
    assert estimate_tokens(scene.summary_compact) < 250


def test_cache_by_frame_hash_avoids_reprocessing() -> None:
    cv_calls = [0]

    def fake_cv(_img):
        cv_calls[0] += 1
        return [{"x": 50, "y": 50, "width": 30, "height": 30, "origem": "opencv", "rotulo": "icone"}]

    diff_val = [0.0]

    def fake_diff(_a, _b):
        return diff_val[0]

    builder = SceneGraphBuilder(cv_detector=fake_cv, diff_fn=fake_diff, diff_threshold=0.02)
    img1 = b"\x11\x22\x33" * 200
    s1 = builder.build(image=img1, width=800, height=600)
    assert s1.cached is False
    assert cv_calls[0] == 1

    # Mesmo frame_hash -> cache hit imediato
    s2 = builder.build(image=img1, width=800, height=600)
    assert s2.cached is True
    assert cv_calls[0] == 1

    # Frame diferente porém diff_perceptual baixo -> ainda cache hit
    img2 = b"\x11\x22\x34" * 200
    diff_val[0] = 0.005
    s3 = builder.build(image=img2, width=800, height=600)
    assert s3.cached is True
    assert cv_calls[0] == 1

    # Mudança visual significativa -> reprocessa OpenCV
    diff_val[0] = 0.25
    s4 = builder.build(image=b"\xFF" * 600, width=800, height=600)
    assert s4.cached is False
    assert cv_calls[0] == 2


def test_vlm_crop_fallback_and_40pct_reduction_simulation() -> None:
    vlm_calls: list[tuple[str, dict[str, int]]] = []

    def fake_vlm(instruction: str, crop_roi: dict[str, int], _scene):
        vlm_calls.append((instruction, dict(crop_roi)))
        return {"x": crop_roi["left"] + 10, "y": crop_roi["top"] + 10, "label": "alvo_vlm"}

    builder = SceneGraphBuilder()
    grounder = IntentVisualGrounder(vlm_fallback_fn=fake_vlm)

    scene = builder.build(
        width=1920,
        height=1080,
        uia_elements=[
            {"x": 100, "y": 100, "width": 120, "height": 40, "role": "Button", "label": "Salvar", "color": "azul"},
            {"x": 260, "y": 100, "width": 120, "height": 40, "role": "Button", "label": "Abrir"},
            {"x": 420, "y": 100, "width": 200, "height": 38, "role": "Edit", "label": "Pesquisar"},
            {"x": 1840, "y": 20, "width": 36, "height": 36, "role": "Button", "label": "Fechar"},
            {"x": 850, "y": 900, "width": 120, "height": 40, "role": "Button", "label": "OK"},
            {"x": 1000, "y": 900, "width": 120, "height": 40, "role": "Button", "label": "Cancelar"},
        ],
        cv_regions=[
            {"x": 1600, "y": 700, "width": 44, "height": 44, "origem": "opencv", "rotulo": "icone_sem_rotulo"},
        ],
        enable_cv=False,
    )

    instructions = [
        "clica em salvar",
        "abrir arquivo",
        "campo de pesquisa",
        "fechar janela no topo",
        "confirmar embaixo",
        "cancelar",
        "clica no ícone misterioso de filtro",  # exige VLM crop
        "clica no ícone de compartilhar sem texto",  # exige VLM crop
        "clica no selo dourado de promoção",  # exige VLM crop
        "clica no avatar no canto inferior esquerdo",  # exige VLM crop
    ]
    resolved_direct = 0
    for instr in instructions:
        res = grounder.ground(instr, scene)
        assert res.resolved is True
        if not res.used_vlm_fallback:
            resolved_direct += 1

    # Baseline sem SceneUnderstanding = 10 chamadas VLM.
    # Com SceneUnderstanding: >= 6 resolvidas direto => >= 60% redução (>= 40% exigido).
    assert len(vlm_calls) <= 6
    reduction = 1.0 - (len(vlm_calls) / len(instructions))
    assert reduction >= 0.40, f"Redução insuficiente: {reduction:.0%}"
    assert resolved_direct >= 6
    # Confirma que os crops enviados ao VLM são menores que a tela inteira quando há dica espacial
    last_roi = vlm_calls[-1][1]
    assert last_roi["width"] < 1920 or last_roi["height"] < 1080


def test_scene_type_classification() -> None:
    builder = SceneGraphBuilder()

    assert (
        builder.build(
            window_title="Google Chrome - Nova Guia",
            uia_elements=[{"x": 100, "y": 40, "width": 400, "height": 30, "label": "https://example.com"}],
            enable_cv=False,
            force_refresh=True,
        ).scene_type
        == "browser"
    )
    assert (
        builder.build(
            window_title="Windows PowerShell",
            uia_elements=[{"x": 20, "y": 20, "width": 500, "height": 30, "label": "PS C:\\Users\\dev>"}],
            enable_cv=False,
            force_refresh=True,
        ).scene_type
        == "terminal"
    )
    assert (
        builder.build(
            window_title="Paint",
            uia_elements=[
                {"x": 20, "y": 20, "width": 60, "height": 40, "label": "Pincel"},
                {"x": 90, "y": 20, "width": 60, "height": 40, "label": "Borracha"},
            ],
            enable_cv=False,
            force_refresh=True,
        ).scene_type
        == "paint_canvas"
    )
    assert (
        builder.build(
            window_title="Arena FPS",
            uia_elements=[{"x": 20, "y": 20, "width": 200, "height": 24, "role": "ProgressBar", "label": "HP 85/100"}],
            enable_cv=False,
            force_refresh=True,
        ).scene_type
        == "game"
    )
    assert (
        builder.build(
            window_title="Aplicativo",
            uia_elements=[
                {"x": 400, "y": 300, "width": 300, "height": 40, "role": "alert", "label": "Aviso: deseja sair?"},
                {"x": 420, "y": 360, "width": 100, "height": 36, "role": "Button", "label": "Confirmar"},
            ],
            enable_cv=False,
            force_refresh=True,
        ).scene_type
        == "modal"
    )
