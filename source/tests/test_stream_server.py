from __future__ import annotations

import base64
import http.client
import json
import os
import socket
import struct
import threading
from pathlib import Path

import pytest

from autoagent.coordinates import MonitorInfo, ScreenGeometry
from autoagent.stream_server import ScreenStreamer, StreamError
from control_server import ControlPlaneService, create_fallback_server
from tests.helpers import make_config


def _req(
    port: int,
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: dict | None = None,
) -> tuple[int, dict[str, str], bytes]:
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
    resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
    conn.close()
    return resp.status, resp_hdrs, data


def _ws_connect(port: int, path_with_query: str, token: str = "") -> tuple[socket.socket, str, bytearray]:
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
    lines = [
        f"GET {path_with_query} HTTP/1.1",
        f"Host: 127.0.0.1:{port}",
        "Upgrade: websocket",
        "Connection: Upgrade",
        f"Sec-WebSocket-Key: {ws_key}",
        "Sec-WebSocket-Version: 13",
    ]
    if token:
        lines.append(f"Authorization: Bearer {token}")
    sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))

    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
    hdr_bytes, leftover = buf.split(b"\r\n\r\n", 1) if b"\r\n\r\n" in buf else (buf, b"")
    return sock, hdr_bytes.decode("latin-1", errors="replace"), bytearray(leftover)


def _ws_recv_exact(sock: socket.socket, buf: bytearray, n: int) -> bytes:
    while len(buf) < n:
        chunk = sock.recv(4096)
        if not chunk:
            raise EOFError("WS frame truncado")
        buf.extend(chunk)
    out = bytes(buf[:n])
    del buf[:n]
    return out


def _ws_read_frame_raw(sock: socket.socket, buf: bytearray) -> tuple[int, bytes]:
    hdr = _ws_recv_exact(sock, buf, 2)
    opcode = hdr[0] & 0x0F
    length = hdr[1] & 0x7F
    if length == 126:
        length = struct.unpack("!H", _ws_recv_exact(sock, buf, 2))[0]
    elif length == 127:
        length = struct.unpack("!Q", _ws_recv_exact(sock, buf, 8))[0]
    payload = _ws_recv_exact(sock, buf, length)
    return opcode, payload


def _multi_monitor_geometry() -> ScreenGeometry:
    return ScreenGeometry(
        [
            MonitorInfo(index=1, left=0, top=0, width=1920, height=1080, scale=1.0, is_primary=True),
            MonitorInfo(index=2, left=-1280, top=0, width=1280, height=720, scale=1.0, is_primary=False),
        ]
    )


def test_streamer_captura_e_pula_frames_duplicados(tmp_path: Path):
    cfg = make_config(tmp_path, inbox_token="tok-stream-1")
    frames = [
        (b"\x10\x20\x30" * 64, 8, 8),
        (b"\x10\x20\x30" * 64, 8, 8),  # idêntico ao primeiro (delta zero)
        (b"\x99\x88\x77" * 64, 8, 8),  # frame alterado
    ]
    idx = {"i": 0}

    def fake_capture(_rect):
        val = frames[min(idx["i"], len(frames) - 1)]
        idx["i"] += 1
        return val

    def fake_encode(raw, *, width, height, scale, quality, fmt):
        return b"JPEG:" + bytes(raw[:12]), width, height

    streamer = ScreenStreamer(
        cfg,
        capture_fn=fake_capture,
        encode_fn=fake_encode,
        geometry_provider=_multi_monitor_geometry,
    )

    b1, m1 = streamer.capture_frame_if_changed(force=True)
    assert b1 is not None and m1["skipped"] is False and m1["frames_sent"] == 1

    b2, m2 = streamer.capture_frame_if_changed()
    assert b2 is None and m2["skipped"] is True and m2["frames_skipped"] == 1 and m2["frames_sent"] == 1

    b3, m3 = streamer.capture_frame_if_changed()
    assert b3 is not None and m3["skipped"] is False and m3["frames_sent"] == 2 and m3["frames_captured"] == 3


def test_mapeamento_proporcional_multimonitor_e_trava_controle_remoto(tmp_path: Path):
    cfg = make_config(tmp_path, inbox_token="tok-stream-2", seguranca_restrita=False)
    executados: list[tuple[str, int, int]] = []

    def fake_executor(action, payload, geom, monitor_index):
        sx, sy = streamer.map_remote_xy(
            nx=payload.get("nx"),
            ny=payload.get("ny"),
            monitor_index=monitor_index,
        )
        executados.append((action, sx, sy))
        return {"ok": True, "action": action, "x": sx, "y": sy}

    streamer = ScreenStreamer(
        cfg,
        capture_fn=lambda _r: (b"\x01\x02\x03" * 16, 4, 4),
        encode_fn=lambda r, **kw: (b"ENC", kw["width"], kw["height"]),
        geometry_provider=_multi_monitor_geometry,
        input_executor=fake_executor,
    )

    # Por padrão o controle remoto vem desligado
    with pytest.raises(StreamError):
        streamer.handle_remote_input({"action": "click", "nx": 0.5, "ny": 0.5})

    # Mapeamento proporcional no monitor secundário à esquerda (left=-1280, width=1280)
    cx, cy = streamer.map_remote_xy(nx=0.5, ny=0.5, monitor_index=2)
    assert -645 <= cx <= -635
    assert 355 <= cy <= 365

    # Ao habilitar explicitamente, o comando passa para o executor
    streamer.configure(remote_control_enabled=True, monitor_index=2)
    res = streamer.handle_remote_input({"action": "click", "nx": 0.5, "ny": 0.5})
    assert res["ok"] is True
    assert executados[0][0] == "click"

    # Em modo SEGURANCA_RESTRITA=true, controle remoto é bloqueado mesmo com toggle ativo
    cfg.seguranca_restrita = True
    with pytest.raises(StreamError):
        streamer.handle_remote_input({"action": "click", "nx": 0.2, "ny": 0.2})


def test_ws_stream_auth_e_frame_binario_e_endpoints_http(tmp_path: Path):
    cfg = make_config(tmp_path, inbox_token="tok-ws-stream-99")
    streamer = ScreenStreamer(
        cfg,
        capture_fn=lambda _r: (b"\xaa\xbb\xcc" * 64, 8, 8),
        encode_fn=lambda r, **kw: (b"\xff\xd8\xff\xe0FAKEJPEG", kw["width"], kw["height"]),
        geometry_provider=_multi_monitor_geometry,
        input_executor=lambda action, payload, geom, mon: {"ok": True, "action": action},
    )
    svc = ControlPlaneService(cfg, auto_dispatch=False, streamer=streamer)
    srv, _ = create_fallback_server(cfg, service=svc, host="127.0.0.1", port=0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    port = srv.server_address[1]

    try:
        # 1. Rejeita conexão WebSocket sem token
        sock_bad, hdr_bad, _ = _ws_connect(port, "/ws/stream")
        sock_bad.close()
        assert "401" in hdr_bad

        # 2. Rejeita HTTP /api/stream/status sem token
        st_unauth, _h0, _d0 = _req(port, "GET", "/api/stream/status")
        assert st_unauth == 401

        # 3. Conexão WebSocket autenticada recebe stream_hello, frame_meta e frame binário
        sock, hdr_ok, buf = _ws_connect(port, f"/ws/stream?token={cfg.inbox_token}")
        try:
            assert "101 Switching Protocols" in hdr_ok
            op1, p1 = _ws_read_frame_raw(sock, buf)
            assert op1 == 1
            hello = json.loads(p1.decode("utf-8"))
            assert hello["type"] == "stream_hello"
            assert len(hello["status"]["monitors"]) == 3  # 0 (Todos) + 2 monitores

            op2, p2 = _ws_read_frame_raw(sock, buf)
            assert op2 == 1
            meta = json.loads(p2.decode("utf-8"))
            assert meta["type"] == "frame_meta"

            op3, p3 = _ws_read_frame_raw(sock, buf)
            assert op3 == 2  # frame binário
            assert p3.startswith(b"\xff\xd8\xff\xe0FAKEJPEG")
        finally:
            sock.close()

        # 4. Config & input remoto via REST
        st_cfg, _hc, d_cfg = _req(
            port,
            "POST",
            "/api/stream/config",
            token=cfg.inbox_token,
            body={"fps": 15, "scale": 0.5, "remote_control_enabled": True},
        )
        assert st_cfg == 200
        cfg_resp = json.loads(d_cfg.decode("utf-8"))
        assert cfg_resp["fps"] == 15 and cfg_resp["remote_control_enabled"] is True

        st_in, _hi, d_in = _req(
            port,
            "POST",
            "/api/stream/input",
            token=cfg.inbox_token,
            body={"action": "click", "nx": 0.5, "ny": 0.5},
        )
        assert st_in == 200 and json.loads(d_in.decode("utf-8"))["ok"] is True
    finally:
        svc.stop_worker()
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)
