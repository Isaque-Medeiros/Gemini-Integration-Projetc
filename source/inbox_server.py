"""Inbox HTTP opcional — envie ordens do celular sem depender do Google Drive.

O documento original assume que o Gemini grava um arquivo na pasta sincronizada
do Drive. Na prática o chat do Gemini não escreve arquivos em pastas
arbitrárias, então este servidor é o caminho alternativo:

  1. ``python inbox_server.py`` na máquina (bind local por padrão).
  2. No celular, abra ``http://<ip-da-maquina>:8787`` (mesma rede Wi-Fi) ou
     exponha por um túnel (Tailscale, Cloudflare Tunnel) se quiser de fora.
  3. Cole o JSON da ordem, informe o token e envie.

Segurança: POST exige ``INBOX_TOKEN``; o corpo é limitado a 256 KB; a ordem
passa pela mesma validação de schema da fila; não sobrescreve ordem pendente
com o mesmo id.
"""

from __future__ import annotations

import hmac
import json
import os
import sys
from html import escape as html_escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from autoagent.config import get_config
from autoagent.logging_setup import setup_logging
from autoagent.schemas import Order, OrderValidationError
from autoagent.security import safe_filename

MAX_CORPO = 256 * 1024

PAGINA_INICIAL = """<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Climo — Enviar ordem</title>
<style>
 *{box-sizing:border-box}
 body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;margin:0;padding:24px;
   background:#eef4ff;color:#0b1b33;line-height:1.5}
 main{max-width:640px;margin:0 auto;background:#fff;border:1px solid #e4eaf3;
   border-radius:20px;padding:24px;box-shadow:0 18px 50px -28px rgba(11,27,51,.35)}
 .brand{display:flex;align-items:center;gap:10px;margin-bottom:6px}
 .brand img{width:34px;height:34px}
 h1{font-size:1.3rem;margin:0}
 p.sub{margin:0 0 20px;color:#5a6b85;font-size:.88rem}
 label{display:block;margin:14px 0 6px;font-size:.82rem;font-weight:600;color:#35435c}
 textarea,input{width:100%;background:#f7faff;color:#0b1b33;border:1px solid #d3dded;
   border-radius:10px;padding:11px 12px;font-size:.92rem}
 textarea{height:300px;font-family:ui-monospace,Consolas,monospace;resize:vertical}
 textarea:focus,input:focus{outline:3px solid rgba(10,92,255,.25);outline-offset:1px;border-color:#0a5cff}
 button{margin-top:16px;width:100%;padding:13px;font-size:.95rem;border:0;border-radius:999px;
   background:#0a5cff;color:#fff;font-weight:700;cursor:pointer}
 button:hover{background:#0047e0}
 </style></head><body>
<main>
  <div class="brand"><img src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Crect x='2' y='2' width='60' height='60' rx='17' fill='%230a5cff'/%3E%3Cpath d='M46.1 26.9A15 15 0 1 0 46.1 37.1' fill='none' stroke='white' stroke-width='6.8' stroke-linecap='round'/%3E%3C/svg%3E" alt=""></div>
  <h1>Enviar ordem para o Climo</h1>
  <p class="sub">O arquivo JSON entra na fila local e o agente executa no seu Windows.</p>
  <form method="POST" action="/ordem">
    <label for="token">Token do inbox</label>
    <input id="token" name="token" type="password" autocomplete="off" required>
    <label for="json">JSON da ordem</label>
    <textarea id="json" name="json" placeholder='{"id":"tarefa_01","tipo":"browser","modelo":"deepseek-api","instrucao":"..."}' required></textarea>
    <button type="submit">Enviar para a fila</button>
  </form>
</main></body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "Climo/1.0"
    timeout = 30
    config = None  # injetado em main()

    # -- utilidades ---------------------------------------------------------

    def _responder(self, codigo: int, corpo: str, tipo: str = "application/json; charset=utf-8") -> None:
        dados = corpo.encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(dados)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Robots-Tag", "noindex")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
            "form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
        )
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

    def _token_do_cabecalho(self) -> str:
        valor = (self.headers.get("Authorization") or "").strip()
        if valor.lower().startswith("bearer "):
            return valor[7:].strip()
        return ""

    # -- rotas --------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802
        caminho = urlsplit(self.path).path
        if caminho in {"/", "/index.html"}:
            self._responder(200, PAGINA_INICIAL, "text/html; charset=utf-8")
            return
        if caminho == "/health":
            # Não expõe caminho local/segredo: só confirma que o serviço responde.
            self._json(200, {"status": "ok", "servico": "climo-inbox"})
            return
        self._json(404, {"erro": "rota não encontrada"})

    def do_POST(self) -> None:  # noqa: N802
        if urlsplit(self.path).path != "/ordem":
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

        token = token.strip() or self._token_do_cabecalho()
        if not self._token_ok(token):
            self._json(401, {"erro": "token ausente ou inválido"})
            return

        try:
            ordem = Order.parse(payload)
        except OrderValidationError as exc:
            self._json(422, {"erro": "ordem inválida", "problemas": exc.erros})
            return

        try:
            self.config.ensure_dirs()
            destino = self.config.queue_dir / f"{safe_filename(ordem.id)}.json"
            conteudo = json.dumps(payload, ensure_ascii=False, indent=2)
            # Criação exclusiva: nunca sobrescreve uma ordem pendente com o
            # mesmo id (o watcher pode estar lendo o arquivo original).
            try:
                fd = os.open(destino, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                self._json(409, {"erro": "já existe uma ordem pendente com este id", "id": ordem.id})
                return
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(conteudo)
            except Exception:
                destino.unlink(missing_ok=True)
                raise
        except OSError as exc:
            self._json(500, {"erro": "não foi possível enfileirar a ordem", "detalhe": str(exc)})
            return

        if "text/html" in (self.headers.get("Accept") or ""):
            self._responder(
                200,
                "<!doctype html><html lang='pt-BR'><meta charset='utf-8'>"
                "<meta name='viewport' content='width=device-width, initial-scale=1'>"
                "<title>Ordem enfileirada</title><body style='font-family:system-ui;background:#eef4ff;color:#0b1b33;padding:24px'>"
                "<main style='max-width:640px;margin:0 auto;background:#fff;border:1px solid #e4eaf3;border-radius:20px;padding:24px'>"
                "<h2>Ordem enfileirada</h2>"
                f"<p><b>{html_escape(ordem.id)}</b> — tipo <b>{html_escape(ordem.tipo)}</b></p>"
                f"<p>{html_escape(str(destino))}</p><p><a href='/'>enviar outra</a></p>"
                "</main></body></html>",
                "text/html; charset=utf-8",
            )
        else:
            self._json(200, {"ok": True, "id": ordem.id, "arquivo": str(destino)})


class ServidorInbox(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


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
    try:
        servidor = ServidorInbox((config.inbox_host, config.inbox_port), Handler)
    except OSError as exc:
        print(f"[ERRO] Não consegui abrir {config.inbox_host}:{config.inbox_port}: {exc}")
        return 1
    host, porta = servidor.server_address[0], servidor.server_address[1]

    print("=" * 62)
    print(" CLIMO INBOX — envio de ordens pelo navegador do celular")
    print(f" Escutando em http://{host}:{porta}")
    print(f" Fila: {config.queue_dir}")
    if host in {"127.0.0.1", "localhost", "::1"}:
        print(" Dica: para acessar do celular na mesma rede, use INBOX_HOST=0.0.0.0")
    else:
        print(" [AVISO] O inbox está exposto na rede e usa HTTP sem TLS.")
        print("         Use só atrás de um túnel autenticado (Tailscale/Cloudflare)")
        print("         e com INBOX_TOKEN longo. Nunca exponha direto na internet.")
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
