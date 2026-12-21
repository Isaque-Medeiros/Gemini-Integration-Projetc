"""Vínculo seguro de repositórios GitHub por usuário (Dia 7).

* Lê o token OAuth do GitHub exclusivamente no servidor via ``AuthService``
  (cofre ``keyring``) — nenhum token jamais sai para o frontend.
* Valida estritamente ``owner``, ``repo`` e ``default_branch`` contra path
  traversal e injeção.
* Persiste os vínculos em ``<state_dir>/linked_repos.json`` isolados por
  ``user_id``.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from autoagent.auth_service import AuthError, AuthService

OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9\-]{0,38})$")
REPO_RE = re.compile(r"^[A-Za-z0-9._\-]{1,100}$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9._/\-]{1,120}$")


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def validate_owner_repo(owner: str, repo: str) -> tuple[str, str]:
    clean_owner = (owner or "").strip()
    clean_repo = (repo or "").strip()
    if not clean_owner or not OWNER_RE.match(clean_owner) or ".." in clean_owner:
        raise AuthError(400, "Nome do dono/organização GitHub inválido.")
    if (
        not clean_repo
        or clean_repo in {".", ".."}
        or ".." in clean_repo
        or not REPO_RE.match(clean_repo)
    ):
        raise AuthError(400, "Nome do repositório GitHub inválido.")
    return clean_owner, clean_repo


def validate_branch(branch: str) -> str:
    clean = (branch or "main").strip() or "main"
    if (
        ".." in clean
        or clean.startswith("/")
        or clean.endswith("/")
        or "//" in clean
        or not BRANCH_RE.match(clean)
    ):
        raise AuthError(400, "Nome de branch inválido.")
    return clean


class RepoLinkerService:
    """Lista repositórios remotos do GitHub e gerencia vínculos por usuário."""

    def __init__(
        self,
        state_dir: Path,
        auth_service: AuthService,
        *,
        http_get: Callable[[str, dict[str, str]], Any] | None = None,
    ) -> None:
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.auth = auth_service
        self._path = self.state_dir / "linked_repos.json"
        self._lock = threading.RLock()
        self._http_get = http_get

    def _load(self) -> list[dict[str, Any]]:
        if not self._path.is_file():
            return []
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [item for item in data if isinstance(item, dict) and item.get("id")]
        except (OSError, json.JSONDecodeError):
            pass
        return []

    def _save(self, items: list[dict[str, Any]]) -> None:
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self._path)
        try:
            os.chmod(self._path, 0o600)
        except OSError:
            pass

    def _github_get(self, url: str, token: str) -> Any:
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "Climo-Control/3.3",
        }
        if self._http_get is not None:
            return self._http_get(url, headers)
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                raise AuthError(401, "Autorização do GitHub expirada. Reconecte sua conta GitHub.") from exc
            raise AuthError(502, f"Erro ao consultar API do GitHub ({exc.code}).") from exc
        except Exception as exc:  # noqa: BLE001
            raise AuthError(502, f"Não foi possível conectar ao GitHub: {exc}") from exc

    def list_remote_repos(self, user_id: str, *, query: str = "", page: int = 1) -> dict[str, Any]:
        token = self.auth.get_provider_token("github", user_id)
        if not token:
            return {
                "connected": False,
                "repos": [],
                "message": "Conecte sua conta GitHub em Contas & Repos para listar seus repositórios.",
            }
        safe_page = max(1, min(10, int(page or 1)))
        url = f"https://api.github.com/user/repos?sort=updated&per_page=50&page={safe_page}"
        raw = self._github_get(url, token)
        if not isinstance(raw, list):
            raise AuthError(502, "Resposta inesperada da API de repositórios do GitHub.")

        q = (query or "").strip().lower()
        linked_full = {f"{r['owner']}/{r['repo']}".lower() for r in self.list_linked_repos(user_id)}
        out: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            full_name = str(item.get("full_name") or "")
            if "/" not in full_name:
                continue
            owner, repo = full_name.split("/", 1)
            desc = str(item.get("description") or "")
            if q and q not in full_name.lower() and q not in desc.lower():
                continue
            out.append(
                {
                    "owner": owner,
                    "repo": repo,
                    "full_name": full_name,
                    "description": desc[:200],
                    "default_branch": str(item.get("default_branch") or "main"),
                    "private": bool(item.get("private")),
                    "language": str(item.get("language") or ""),
                    "html_url": str(item.get("html_url") or f"https://github.com/{owner}/{repo}"),
                    "updated_at": str(item.get("updated_at") or ""),
                    "linked": full_name.lower() in linked_full,
                }
            )
        return {"connected": True, "repos": out}

    def list_linked_repos(self, user_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return [r for r in self._load() if r.get("user_id") == user_id]

    def link_repo(self, user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        owner, repo = validate_owner_repo(str(payload.get("owner") or ""), str(payload.get("repo") or ""))
        branch = validate_branch(str(payload.get("default_branch") or "main"))
        auto_pr = bool(payload.get("auto_pr", False))
        description = str(payload.get("description") or "")[:200]
        private = bool(payload.get("private", False))
        full_name = f"{owner}/{repo}"

        with self._lock:
            items = self._load()
            existing = next(
                (r for r in items if r.get("user_id") == user_id and r.get("full_name", "").lower() == full_name.lower()),
                None,
            )
            now_iso = _iso_now()
            if existing is not None:
                existing["default_branch"] = branch
                existing["auto_pr"] = auto_pr
                existing["description"] = description or existing.get("description", "")
                existing["updated_at"] = now_iso
                self._save(items)
                return existing

            record = {
                "id": f"repo_{secrets.token_hex(6)}",
                "user_id": user_id,
                "owner": owner,
                "repo": repo,
                "full_name": full_name,
                "default_branch": branch,
                "auto_pr": auto_pr,
                "private": private,
                "description": description,
                "html_url": f"https://github.com/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo)}",
                "linked_at": now_iso,
                "updated_at": now_iso,
            }
            items.append(record)
            self._save(items)
            return record

    def update_linked_repo(self, user_id: str, link_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        clean_id = (link_id or "").strip()
        with self._lock:
            items = self._load()
            target = next((r for r in items if r.get("id") == clean_id and r.get("user_id") == user_id), None)
            if target is None:
                raise AuthError(404, "Repositório vinculado não encontrado.")
            if "default_branch" in patch:
                target["default_branch"] = validate_branch(str(patch.get("default_branch") or "main"))
            if "auto_pr" in patch:
                target["auto_pr"] = bool(patch.get("auto_pr"))
            target["updated_at"] = _iso_now()
            self._save(items)
            return target

    def unlink_repo(self, user_id: str, link_id: str) -> bool:
        clean_id = (link_id or "").strip()
        with self._lock:
            items = self._load()
            kept = [r for r in items if not (r.get("id") == clean_id and r.get("user_id") == user_id)]
            if len(kept) == len(items):
                return False
            self._save(kept)
            return True
