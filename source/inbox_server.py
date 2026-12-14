"""Inbox HTTP opcional — envie ordens do celular sem depender do Google Drive.

O documento original assume que o Gemini grava um arquivo na pasta sincronizada
do Drive. Na prática o chat do Gemini não escreve arquivos em pastas
arbitrárias, então este servidor é o caminho alternativo:

  1. ``python inbox_server.py`` na máquina (bind local por padrão).
  2. No celular, abra ``http://<ip-da-maquina>:8787`` (mesma rede Wi-Fi) ou
     exponha por um túnel (Tailscale, Cloudflare Tunnel) se quiser de fora.
  3. Cole o JSON da ordem, informe o token e envie.

Segurança: POST exige ``INBOX_TOKEN``; o corpo é limitado a 256 KB; a ordem
passa pela mesma validação de schema da fila.
"""

from __future__ import annotations

import hmac
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from autoagent.config import get_config
from autoagent.logging_setup import setup_logging
from autoagent.schemas import Order, OrderValidationError
from autoagent.security import safe_filename

MAX_CORPO = 256 * 1024

PAGINA_INICIAL = """<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AutoAgent — Enviar ordem</title>
<style>
 body{font-family:system-ui,-apple-system,sans-serif;margin:0;padding:20px;background:#0f1115;color:#e6e6e6}
 h1{font-size:1.2rem;margin:0 0 12px}
 label{display:block;margin:14px 0 6px;font-size:.85rem;color:#9aa4b2}
 textarea,input{width:100%;box-sizing:border-box;background:#171a21;color:#e6e6e6;
   border:1px solid #2a2f3a;border-radius:8px;padding:10px;font-size:.9rem}
 textarea{height:320px;font-family:ui-monospace,Consolas,monospace}
 button{margin-top:16px;width:100%;padding:14px;font-size:1rem;border:0;border-radius:8px;
   background:#2563eb;color:#fff;font-weight:600}
</style></head><body>
<h1>AutoAgent — enviar ordem</h1>
<form method="POST" action="/ordem">
  <label>Token</label>
  <input name="token" type="password" autocomplete="current-password">
  <label>JSON da ordem</label>
  <textarea name="json" placeholder='{"id":"tarefa_01","tipo":"browser","modelo":"deepseek-api","instrucao":"..."}'></textarea>
  <button type="submit">Enviar para a fila</button>
</form>
</body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "AutoAgent/1.0"
    config = None  # injetado em main()

    # -- utilidades ---------------------------------------------------------

    def _responder(self, codigo: int, corpo: str, tipo: str = "application/json; charset=utf-8") -> None:
        dados = corpo.encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(dados)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(dados)

    def _json(self, codigo: int, payload: dict) -> None:
        self._responder(codigo, json.dumps(payload, ensure_ascii=False, indent=2))

    def log_message(self, formato: str, *args) -> None:  # noqa: A003
        print(f"[inbox] {self.address_string()} - {formato % args}")

    def _token_ok(self, token: str) -> bool:
        esperado = self.config.inbox_token
        if not esperado:
            return False
        return hmac.compare_digest(token.strip(), esperado)

    # -- rotas --------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802
        if self.path in {"/", "/index.html"}:
            self._responder(200, PAGINA_INICIAL, "text/html; charset=utf-8")
            return
        if self.path == "/health":
            self._json(200, {"status": "ok", "fila": str(self.config.queue_dir)})
            return
        self._json(404, {"erro": "rota não encontrada"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/ordem":
            self._json(404, {"erro": "rota não encontrada"})
            return

        try:
            tamanho = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            tamanho = 0
        if tamanho <= 0:
            self._json(400, {"erro": "corpo vazio"})
            return
        if tamanho > MAX_CORPO:
            self._json(413, {"erro": f"corpo maior que {MAX_CORPO} bytes"})
            return

        bruto = self.rfile.read(tamanho).decode("utf-8", errors="replace")
        tipo_conteudo = (self.headers.get("Content-Type") or "").lower()
        token = ""

        if "application/json" in tipo_conteudo:
            try:
                payload = json.loads(bruto)
            except json.JSONDecodeError as exc:
                self._json(400, {"erro": f"JSON inválido: {exc}"})
                return
            if not isinstance(payload, dict):
                self._json(400, {"erro": "o corpo deve ser um objeto JSON"})
                return
            token = str(payload.pop("token", "") or "")
        else:
            campos = parse_qs(bruto, keep_blank_values=True)
            token = (campos.get("token") or [""])[0]
            try:
                payload = json.loads((campos.get("json") or ["{}"])[0])
            except json.JSONDecodeError as exc:
                self._json(400, {"erro": f"JSON inválido: {exc}"})
                return

        if not self._token_ok(token):
            self._json(401, {"erro": "token ausente ou inválido"})
            return

        try:
            ordem = Order.parse(payload)
        except OrderValidationError as exc:
            self._json(422, {"erro": "ordem inválida", "problemas": exc.erros})
            return

        self.config.ensure_dirs()
        destino = self.config.queue_dir / f"{safe_filename(ordem.id)}.json"
        # Publica atomicamente: o watcher nunca pode ler um JSON pela metade.
        temporario = destino.with_name(f"~{destino.stem}.tmp")
        temporario.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temporario.replace(destino)

        if "text/html" in (self.headers.get("Accept") or ""):
            self._responder(
                200,
                f"<html><meta charset='utf-8'><body style='font-family:system-ui;padding:24px'>"
                f"<h2>Ordem enfileirada</h2><p><b>{ordem.id}</b> — tipo <b>{ordem.tipo}</b></p>"
                f"<p>{destino}</p><p><a href='/'>enviar outra</a></p></body></html>",
                "text/html; charset=utf-8",
            )
        else:
            self._json(200, {"ok": True, "id": ordem.id, "arquivo": str(destino)})


def main(argv: list[str] | None = None) -> int:
    config = get_config()
    setup_logging(config.logs_dir)

    if not config.inbox_token:
        print(
            "[ERRO] Defina INBOX_TOKEN no .env (string longa e aleatória) antes de "
            "subir o inbox.\n"
            "       Gere uma com: python -c \"import secrets;print(secrets.token_urlsafe(32))\""
        )
        return 2

    Handler.config = config
    servidor = ThreadingHTTPServer((config.inbox_host, config.inbox_port), Handler)
    host, porta = servidor.server_address[0], servidor.server_address[1]

    print("=" * 62)
    print(" AUTOAGENT INBOX — envio de ordens pelo navegador do celular")
    print(f" Escutando em http://{host}:{porta}")
    print(f" Fila: {config.queue_dir}")
    if host in {"127.0.0.1", "localhost"}:
        print(" Dica: para acessar do celular na mesma rede, use INBOX_HOST=0.0.0.0")
    print("=" * 62)

    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\n[inbox] encerrando...")
    finally:
        servidor.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
