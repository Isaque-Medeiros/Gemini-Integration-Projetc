from __future__ import annotations

import base64
import http.client
import json
import threading
from pathlib import Path

from autoagent.voice import VoiceService, validar_risco_voz
from control_server import ControlPlaneService, create_fallback_server
from tests.helpers import make_config


def _req(
    port: int,
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: dict | None = None,
) -> tuple[int, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    hdrs: dict[str, str] = {}
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    raw_body = None
    if body is not None:
        hdrs["Content-Type"] = "application/json"
        raw_body = json.dumps(body).encode("utf-8")
    conn.request(method, path, body=raw_body, headers=hdrs)
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    return resp.status, data


def test_validar_risco_voz_bloqueia_alto_risco_e_libera_com_confirmacao():
    seguro = validar_risco_voz("Abra https://example.com e tire um print")
    assert seguro.risk_level == "safe"
    assert seguro.requires_confirmation is False
    assert seguro.safe_to_auto_execute is True

    critico = validar_risco_voz("Execute no PowerShell Remove-Item C:\\temp\\dados -Recurse")
    assert critico.risk_level == "critical"
    assert critico.requires_confirmation is True
    assert critico.safe_to_auto_execute is False

    exclusao = validar_risco_voz("Apague todos os arquivos da pasta Documentos")
    assert exclusao.risk_level == "high"
    assert exclusao.requires_confirmation is True

    compra = validar_risco_voz("Faça um PIX de 200 reais agora")
    assert compra.risk_level == "high"
    assert compra.requires_confirmation is True

    git_push = validar_risco_voz("Rode git push na branch main")
    assert git_push.risk_level == "high"
    assert git_push.requires_confirmation is True

    autorizado_frase = validar_risco_voz("Apague os arquivos temporários, eu autorizo")
    assert autorizado_frase.confirmed_by_phrase is True
    assert autorizado_frase.requires_confirmation is False
    assert autorizado_frase.safe_to_auto_execute is True


def test_voice_service_stt_e_tts_com_motores_injetados(tmp_path: Path):
    cfg = make_config(tmp_path, inbox_token="tok-voice-1")
    voice = VoiceService(
        cfg,
        stt_fn=lambda audio, mime, lang: "git push para origin main",
        tts_fn=lambda text, v: b"FAKE-MP3-" + text.encode("utf-8"),
    )

    b64 = base64.b64encode(b"WEBM-FAKE-AUDIO").decode("ascii")
    res_stt = voice.transcribe_base64(f"data:audio/webm;base64,{b64}")
    assert res_stt["ok"] is True
    assert res_stt["backend"] == "custom"
    assert res_stt["text"] == "git push para origin main"
    assert res_stt["safety"]["requires_confirmation"] is True

    res_tts = voice.synthesize_speech("Tarefa concluída com sucesso.")
    assert res_tts["ok"] is True
    assert res_tts["fallback_browser_tts"] is False
    assert base64.b64decode(res_tts["audio_base64"]).startswith(b"FAKE-MP3-")


def test_endpoints_voz_http_trava_e_despacha_tarefa(tmp_path: Path):
    cfg = make_config(tmp_path, inbox_token="tok-voice-http")
    voice = VoiceService(
        cfg,
        stt_fn=lambda audio, mime, lang: "Abra https://example.com e leia o título",
    )
    svc = ControlPlaneService(cfg, auto_dispatch=False, voice=voice)
    srv, _ = create_fallback_server(cfg, service=svc, host="127.0.0.1", port=0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    port = srv.server_address[1]

    try:
        # Sem token -> 401
        st0, _ = _req(port, "GET", "/api/voice/status")
        assert st0 == 401

        # Comando de alto risco via /api/voice/command exige confirmação antes de enfileirar
        st_risk, d_risk = _req(
            port,
            "POST",
            "/api/voice/command",
            token=cfg.inbox_token,
            body={"text": "Apague os arquivos da pasta projetos", "executar_agora": False},
        )
        assert st_risk == 200
        risk_json = json.loads(d_risk.decode("utf-8"))
        assert risk_json["requires_confirmation"] is True
        assert risk_json["dispatched"] is False

        # Transcrição de áudio seguro com auto_execute cria tarefa na fila
        b64 = base64.b64encode(b"FAKE-AUDIO-BYTES").decode("ascii")
        st_tr, d_tr = _req(
            port,
            "POST",
            "/api/voice/transcribe",
            token=cfg.inbox_token,
            body={"audio_base64": b64, "auto_execute": True, "executar_agora": False},
        )
        assert st_tr == 200
        tr_json = json.loads(d_tr.decode("utf-8"))
        assert tr_json["dispatched"] is True
        task_id = tr_json["chat"]["task_id"]
        assert (cfg.queue_dir / f"{task_id}.json").is_file()

        # TTS devolve fallback_browser_tts quando edge-tts não está instalado no ambiente
        st_tts, d_tts = _req(
            port,
            "POST",
            "/api/voice/tts",
            token=cfg.inbox_token,
            body={"text": "Ordem recebida."},
        )
        assert st_tts == 200
        assert json.loads(d_tts.decode("utf-8"))["ok"] is True
    finally:
        svc.stop_worker()
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)
