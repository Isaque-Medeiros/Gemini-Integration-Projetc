"""Testes completos de autenticação (Dia 7): e-mail/OTP, senha, OAuth PKCE, sessões, CSRF e GitHub repos."""

from __future__ import annotations

import http.client
import json
import os
import sys
import threading
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from autoagent.auth_service import (
    OAUTH_NONCE_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    AuthError,
    AuthService,
    build_oauth_popup_html,
)
from autoagent.repo_linker import RepoLinkerService, validate_branch, validate_owner_repo
from control_server import ControlPlaneService, create_fallback_server
from tests.helpers import make_config


class _MemoryKeyring:
    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, key: str) -> str | None:
        return self.store.get((service, key))

    def set_password(self, service: str, key: str, value: str) -> None:
        if value == "":
            self.store.pop((service, key), None)
        else:
            self.store[(service, key)] = value


def _make_cfg(tmp_path: Path):
    return make_config(
        tmp_path,
        inbox_enabled=True,
        inbox_host="127.0.0.1",
        inbox_port=0,
        inbox_token="legacy-secret-token-123",
        seguranca_restrita=False,
    )


def test_email_verification_cooldown_attempts_and_expiry(tmp_path: Path) -> None:
    sent_codes: list[tuple[str, str]] = []
    now = [1_000_000.0]
    kr = _MemoryKeyring()
    auth = AuthService(
        tmp_path / "state",
        keyring_backend=kr,
        email_sender=lambda email, _name, code: sent_codes.append((email, code)),
        clock=lambda: now[0],
    )

    res = auth.register_email("User@Gmail.com", name="Isaque", password="SenhaForte123")
    assert res["ok"] is True
    assert res["email"] == "user@gmail.com"
    assert len(sent_codes) == 1
    code = sent_codes[0][1]
    assert len(code) == 6 and code.isdigit()

    # Cooldown de reenvio (60s)
    try:
        auth.resend_verification_code("user@gmail.com")
        raise AssertionError("Deveria bloquear reenvio durante cooldown")
    except AuthError as exc:
        assert exc.status_code == 429

    # Tentativa errada decrementa saldo
    try:
        auth.verify_email("user@gmail.com", "000000" if code != "000000" else "111111")
        raise AssertionError("Deveria rejeitar código incorreto")
    except AuthError as exc:
        assert exc.status_code == 400
        assert exc.extra.get("attempts_remaining") == 4

    # Código válido cria usuário verificado + sessão
    ok_login = auth.verify_email("user@gmail.com", code, device_label="Windows · Chrome")
    assert ok_login["ok"] is True
    assert ok_login["user"]["email_verified"] is True
    assert ok_login["user"]["has_password"] is True
    tok = ok_login["session_token"]
    assert tok.startswith("clm_sess_")

    # Código é de uso único
    try:
        auth.verify_email("user@gmail.com", code)
        raise AssertionError("Código não deve ser reutilizável")
    except AuthError as exc:
        assert exc.status_code == 400

    # Sessão em disco não contém token em texto puro
    raw_sessions = (tmp_path / "state" / "sessions.json").read_text(encoding="utf-8")
    assert tok not in raw_sessions

    # Login com senha funciona
    pw_ok = auth.login_with_password("user@gmail.com", "SenhaForte123")
    assert pw_ok["ok"] is True

    # Expiração após 10 min
    now[0] += 120.0
    auth.register_email("exp@gmail.com")
    exp_code = sent_codes[-1][1]
    now[0] += 601.0
    try:
        auth.verify_email("exp@gmail.com", exp_code)
        raise AssertionError("Código expirado deveria falhar")
    except AuthError as exc:
        assert exc.status_code == 400

    # Bloqueio após 5 tentativas erradas
    auth.register_email("lock@gmail.com")
    lock_code = sent_codes[-1][1]
    wrong = "999999" if lock_code != "999999" else "888888"
    for _ in range(5):
        try:
            auth.verify_email("lock@gmail.com", wrong)
        except AuthError:
            pass
    try:
        auth.verify_email("lock@gmail.com", lock_code)
        raise AssertionError("Desafio bloqueado não deveria aceitar após 5 falhas")
    except AuthError as exc:
        assert exc.status_code == 400


def test_oauth_pkce_google_and_github_and_csrf(tmp_path: Path, monkeypatch=None) -> None:
    env_backup = dict(os.environ)
    try:
        os.environ["GOOGLE_CLIENT_ID"] = "goog-id"
        os.environ["GOOGLE_CLIENT_SECRET"] = "goog-secret"
        os.environ["GITHUB_CLIENT_ID"] = "gh-id"
        os.environ["GITHUB_CLIENT_SECRET"] = "gh-secret"

        kr = _MemoryKeyring()
        captured_posts: list[tuple[str, dict[str, str]]] = []
        google_verified = [False]

        def fake_post(url: str, data: dict[str, str], _headers: dict[str, str]):
            captured_posts.append((url, data))
            if "googleapis" in url:
                return {"access_token": "tok_google_super_secret"}
            return {"access_token": "tok_github_super_secret"}

        def fake_get(url: str, _headers: dict[str, str]):
            if "openidconnect.googleapis" in url:
                return {
                    "sub": "g-123",
                    "email": "dev@gmail.com",
                    "name": "Dev Gmail",
                    "email_verified": google_verified[0],
                    "picture": "https://example.com/a.png",
                }
            if url == "https://api.github.com/user":
                return {"id": 999, "login": "devgh", "name": "Dev GH", "email": None}
            if url == "https://api.github.com/user/emails":
                return [
                    {"email": "unverified@example.com", "primary": False, "verified": False},
                    {"email": "dev@gmail.com", "primary": True, "verified": True},
                ]
            raise AssertionError(f"URL inesperada: {url}")

        auth = AuthService(
            tmp_path / "state",
            keyring_backend=kr,
            oauth_http_post=fake_post,
            oauth_http_get=fake_get,
        )

        # Google PKCE S256
        started = auth.start_oauth("google", request_origin="http://127.0.0.1:8787")
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(started["url"]).query)
        assert qs["code_challenge_method"] == ["S256"]
        assert qs["code_challenge"][0]

        # Bloqueia se cookie anti-CSRF ausente
        try:
            auth.finish_oauth(state=started["state"], code="code1", nonce_cookie="")
            raise AssertionError("Deveria rejeitar sem cookie nonce")
        except AuthError as exc:
            assert exc.status_code == 403

        # Estado é uso único mesmo após erro
        try:
            auth.finish_oauth(state=started["state"], code="code1", nonce_cookie=started["nonce"])
            raise AssertionError("Estado já consumido deveria falhar")
        except AuthError as exc:
            assert exc.status_code == 400

        # Google email_verified=False deve ser recusado (403)
        started2 = auth.start_oauth("google", request_origin="http://127.0.0.1:8787")
        try:
            auth.finish_oauth(state=started2["state"], code="code2", nonce_cookie=started2["nonce"])
            raise AssertionError("Deveria recusar Google com e-mail não verificado")
        except AuthError as exc:
            assert exc.status_code == 403

        # Google email_verified=True passa e grava token apenas no keyring
        google_verified[0] = True
        started3 = auth.start_oauth("google", request_origin="http://127.0.0.1:8787")
        ok_g = auth.finish_oauth(state=started3["state"], code="code3", nonce_cookie=started3["nonce"])
        assert ok_g["ok"] is True
        assert ok_g["user"]["providers"]["google"]["connected"] is True
        assert "tok_google_super_secret" not in json.dumps(ok_g)
        assert "tok_google_super_secret" not in (tmp_path / "state" / "users.json").read_text(encoding="utf-8")
        assert auth.get_provider_token("google", ok_g["user"]["id"]) == "tok_google_super_secret"

        # GitHub vincula na mesma conta verificada (por link_user_id) e consulta /user/emails
        started_gh = auth.start_oauth(
            "github",
            request_origin="http://127.0.0.1:8787",
            link_user_id=ok_g["user"]["id"],
        )
        ok_gh = auth.finish_oauth(state=started_gh["state"], code="ghcode", nonce_cookie=started_gh["nonce"])
        assert ok_gh["user"]["id"] == ok_g["user"]["id"]
        assert ok_gh["user"]["providers"]["github"]["connected"] is True
        assert ok_gh["user"]["providers"]["github"]["username"] == "devgh"
        assert auth.get_provider_token("github", ok_g["user"]["id"]) == "tok_github_super_secret"
        assert any("code_verifier" in post[1] for post in captured_posts)

        # Popup HTML usa postMessage com window.location.origin
        popup = build_oauth_popup_html(ok=True, provider="github")
        assert "window.location.origin" in popup
        assert "OAUTH_AUTH_SUCCESS" in popup
    finally:
        os.environ.clear()
        os.environ.update(env_backup)


def test_repo_linker_validation_and_user_isolation(tmp_path: Path) -> None:
    kr = _MemoryKeyring()
    auth = AuthService(tmp_path / "state", keyring_backend=kr)
    auth.store_provider_token("github", "usr_a", "gho_fake_token_a")

    def fake_gh_get(url: str, headers: dict[str, str]):
        assert headers["Authorization"] == "Bearer gho_fake_token_a"
        assert "/user/repos" in url
        return [
            {
                "full_name": "isaque/climo",
                "description": "Agente Climo",
                "default_branch": "main",
                "private": False,
                "language": "Python",
                "html_url": "https://github.com/isaque/climo",
                "updated_at": "2026-12-20T00:00:00Z",
            },
            {
                "full_name": "isaque/outro",
                "description": "Teste",
                "default_branch": "develop",
                "private": True,
                "language": "TypeScript",
                "html_url": "https://github.com/isaque/outro",
                "updated_at": "2026-12-19T00:00:00Z",
            },
        ]

    linker = RepoLinkerService(tmp_path / "state", auth, http_get=fake_gh_get)

    # Validação estrita contra path traversal
    for bad_owner, bad_repo in [("../etc", "passwd"), ("ok", ".."), ("bad/slash", "repo")]:
        try:
            validate_owner_repo(bad_owner, bad_repo)
            raise AssertionError(f"Deveria rejeitar {bad_owner}/{bad_repo}")
        except AuthError:
            pass
    for bad_branch in ["../main", "/main", "a//b", "main/"]:
        try:
            validate_branch(bad_branch)
            raise AssertionError(f"Deveria rejeitar branch {bad_branch}")
        except AuthError:
            pass

    listed = linker.list_remote_repos("usr_a", query="climo")
    assert listed["connected"] is True
    assert len(listed["repos"]) == 1
    assert listed["repos"][0]["full_name"] == "isaque/climo"

    linked = linker.link_repo("usr_a", {"owner": "isaque", "repo": "climo", "default_branch": "main", "auto_pr": True})
    assert linked["auto_pr"] is True

    # Isolamento: usr_b não enxerga nem remove repo de usr_a
    assert linker.list_linked_repos("usr_b") == []
    assert linker.unlink_repo("usr_b", linked["id"]) is False

    updated = linker.update_linked_repo("usr_a", linked["id"], {"default_branch": "dev", "auto_pr": False})
    assert updated["default_branch"] == "dev"
    assert updated["auto_pr"] is False
    assert linker.unlink_repo("usr_a", linked["id"]) is True


def test_http_fallback_auth_cookies_csrf_and_delete_regression(tmp_path: Path) -> None:
    env_backup = dict(os.environ)
    sent: list[tuple[str, str]] = []
    try:
        os.environ["GOOGLE_CLIENT_ID"] = "goog-id"
        os.environ["GOOGLE_CLIENT_SECRET"] = "goog-secret"
        os.environ["APP_URL"] = "https://climo.example.test"

        cfg = _make_cfg(tmp_path)
        svc = ControlPlaneService(cfg, auto_dispatch=False)
        svc.auth_service = AuthService(
            cfg.state_dir,
            keyring_backend=_MemoryKeyring(),
            email_sender=lambda email, _name, code: sent.append((email, code)),
            oauth_http_post=lambda *_a: {"access_token": "gh_or_g_tok"},
            oauth_http_get=lambda *_a: {
                "sub": "g-http-1",
                "email": "http@gmail.com",
                "name": "HTTP User",
                "email_verified": True,
            },
        )
        svc.repo_linker = RepoLinkerService(cfg.state_dir, svc.auth_service)

        srv, _ = create_fallback_server(cfg, service=svc, host="127.0.0.1", port=0)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            def req(method: str, path: str, body: dict | None = None, headers: dict[str, str] | None = None):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                hdrs = dict(headers or {})
                data = None
                if body is not None:
                    data = json.dumps(body).encode("utf-8")
                    hdrs.setdefault("Content-Type", "application/json")
                conn.request(method, path, body=data, headers=hdrs)
                resp = conn.getresponse()
                raw = resp.read().decode("utf-8", errors="replace")
                set_cookies = resp.headers.get_all("Set-Cookie") or []
                conn.close()
                return resp.status, raw, set_cookies

            # 1) Provedores públicos
            st, raw, _ = req("GET", "/api/auth/providers")
            assert st == 200
            assert json.loads(raw)["providers"]["google"]["configured"] is True

            # 2) Cadastro + verificação e-mail -> seta cookie HttpOnly; SameSite=None; Secure
            st, _, _ = req("POST", "/api/auth/register-email", {"email": "isa@gmail.com", "name": "Isa"})
            assert st == 200
            st, raw, cookies = req("POST", "/api/auth/verify-email", {"email": "isa@gmail.com", "code": sent[0][1]})
            assert st == 200
            sess_cookie_hdr = next(c for c in cookies if c.startswith(f"{SESSION_COOKIE_NAME}="))
            assert "HttpOnly" in sess_cookie_hdr
            assert "SameSite=None" in sess_cookie_hdr
            assert "Secure" in sess_cookie_hdr
            cookie_kv = sess_cookie_hdr.split(";", 1)[0]

            # 3) /api/auth/me funciona via cookie
            st, raw, _ = req("GET", "/api/auth/me", headers={"Cookie": cookie_kv})
            assert st == 200
            assert json.loads(raw)["user"]["email"] == "isa@gmail.com"

            # 4) Proteção CSRF: POST via cookie sem X-Requested-With nem Origin válido -> 403
            st, _, _ = req("POST", "/api/auth/logout", {}, headers={"Cookie": cookie_kv, "Origin": "https://evil.example"})
            assert st == 403

            # 5) Mutação com X-Requested-With: Climo funciona -> vincula repo + remove repo
            st, raw, _ = req(
                "POST",
                "/api/integrations/github/link",
                {"owner": "isaque", "repo": "climo", "default_branch": "main", "auto_pr": True},
                headers={"Cookie": cookie_kv, "X-Requested-With": "Climo"},
            )
            assert st == 200
            link_id = json.loads(raw)["repo"]["id"]

            # 6) Regressão do bug do_DELETE duplicado: DELETE em schedule, conversation E repo vinculado!
            st, raw, _ = req(
                "POST",
                "/api/schedules",
                {
                    "nome": "Teste",
                    "trigger_type": "once",
                    "delay_s": 3600,
                    "order": {"tipo": "desktop_jarvis", "instrucao": "teste"},
                },
                headers={"Cookie": cookie_kv, "X-Requested-With": "Climo"},
            )
            assert st in {200, 201}, f"schedule create failed: {st} {raw}"
            sched_id = json.loads(raw)["schedule"]["id"]

            st, _, _ = req("DELETE", f"/api/schedules/{sched_id}", headers={"Cookie": cookie_kv, "X-Requested-With": "Climo"})
            assert st == 200

            st, raw, _ = req("POST", "/api/conversations", {"title": "Aba"}, headers={"Cookie": cookie_kv, "X-Requested-With": "Climo"})
            assert st in {200, 201}, f"conv create failed: {st} {raw}"
            conv_id = json.loads(raw)["conversation"]["id"]
            st, _, _ = req("DELETE", f"/api/conversations/{conv_id}", headers={"Cookie": cookie_kv, "X-Requested-With": "Climo"})
            assert st == 200

            st, _, _ = req(
                "DELETE",
                f"/api/integrations/github/linked/{link_id}",
                headers={"Cookie": cookie_kv, "X-Requested-With": "Climo"},
            )
            assert st == 200

            # 7) OAuth start -> callback (cookies setados e state/nonce ocultos no JSON)
            st, raw, start_cookies = req("GET", "/api/auth/oauth/google/start")
            assert st == 200
            start_data = json.loads(raw)
            assert "nonce" not in start_data and "state" not in start_data
            nonce_hdr = next(c for c in start_cookies if c.startswith(f"{OAUTH_NONCE_COOKIE_NAME}="))
            state_val = urllib.parse.parse_qs(urllib.parse.urlsplit(start_data["url"]).query)["state"][0]
            st, html_raw, cb_cookies = req(
                "GET",
                f"/auth/callback?state={urllib.parse.quote(state_val)}&code=abc",
                headers={"Cookie": nonce_hdr.split(";", 1)[0]},
            )
            assert st == 200
            assert "OAUTH_AUTH_SUCCESS" in html_raw
            assert any(c.startswith(f"{SESSION_COOKIE_NAME}=") for c in cb_cookies)

            # 8) Retrocompatibilidade total com INBOX_TOKEN legado
            st, raw, _ = req("GET", "/api/auth/me", headers={"Authorization": "Bearer legacy-secret-token-123"})
            assert st == 200
            assert json.loads(raw)["auth_method"] == "legacy_token"

            # 9) Logout revoga a sessão e limpa cookie
            st, _, out_cookies = req("POST", "/api/auth/logout", {}, headers={"Cookie": cookie_kv, "X-Requested-With": "Climo"})
            assert st == 200
            assert any("Max-Age=0" in c for c in out_cookies)
            st, _, _ = req("GET", "/api/auth/me", headers={"Cookie": cookie_kv})
            assert st == 401
        finally:
            srv.shutdown()
            srv.server_close()
    finally:
        os.environ.clear()
        os.environ.update(env_backup)
