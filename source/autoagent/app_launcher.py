"""Índice local rápido de aplicativos para abertura em < 150 ms.

Reúne aliases em PT-BR, atalhos ``.lnk`` (Área de Trabalho e Menu Iniciar),
executáveis do ``PATH`` e ``App Paths`` do Registro do Windows em um cache
leve com TTL. Valida alvos contra injeção de comandos antes de executar.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .logging_setup import get_logger

log = get_logger("app_launcher")

CRIAR_SEM_JANELA = 0x08000000 if os.name == "nt" else 0

_CARACTERES_PROIBIDOS_RE = re.compile(r"[;&|`$<>\"'\r\n\x00]")
_EXTENSOES_PERMITIDAS = {".exe", ".lnk", ".bat", ".cmd", ".msc", ".appref-ms"}
_MODOS_URI_PERMITIDOS = ("ms-settings:", "ms-windows-store:", "calculator:")

# Aliases em PT-BR / EN → executável, URI ou comando seguro.
PT_BR_APP_ALIASES: dict[str, tuple[str, ...]] = {
    "bloco de notas": ("notepad.exe", "notepad"),
    "notepad": ("notepad.exe", "notepad"),
    "calculadora": ("calc.exe", "calc"),
    "calc": ("calc.exe", "calc"),
    "explorador": ("explorer.exe", "explorer"),
    "explorador de arquivos": ("explorer.exe", "explorer"),
    "arquivos": ("explorer.exe", "explorer"),
    "explorer": ("explorer.exe", "explorer"),
    "paint": ("mspaint.exe", "mspaint"),
    "desenho": ("mspaint.exe", "mspaint"),
    "terminal": ("wt.exe", "powershell.exe", "cmd.exe"),
    "prompt": ("cmd.exe", "cmd"),
    "cmd": ("cmd.exe", "cmd"),
    "powershell": ("powershell.exe", "pwsh.exe"),
    "gerenciador de tarefas": ("taskmgr.exe", "taskmgr"),
    "task manager": ("taskmgr.exe", "taskmgr"),
    "configuracoes": ("ms-settings:",),
    "settings": ("ms-settings:",),
    "navegador": ("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe"),
    "browser": ("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe"),
    "chrome": ("chrome.exe", "chrome"),
    "google chrome": ("chrome.exe", "chrome"),
    "edge": ("msedge.exe", "msedge"),
    "microsoft edge": ("msedge.exe", "msedge"),
    "firefox": ("firefox.exe", "firefox"),
    "brave": ("brave.exe", "brave"),
    "vscode": ("code.exe", "code"),
    "vs code": ("code.exe", "code"),
    "visual studio code": ("code.exe", "code"),
    "code": ("code.exe", "code"),
    "word": ("winword.exe", "winword"),
    "excel": ("excel.exe", "excel"),
    "powerpoint": ("powerpnt.exe", "powerpnt"),
    "outlook": ("outlook.exe", "outlook"),
    "spotify": ("spotify.exe", "spotify"),
    "discord": ("discord.exe", "discord"),
    "steam": ("steam.exe", "steam"),
    "telegram": ("telegram.exe", "telegram"),
    "whatsapp": ("whatsapp.exe", "whatsapp"),
    "obs": ("obs64.exe", "obs.exe"),
    "vlc": ("vlc.exe", "vlc"),
    "ferramenta de captura": ("snippingtool.exe", "snippingtool"),
    "captura": ("snippingtool.exe", "snippingtool"),
    "painel de controle": ("control.exe", "control"),
}


class AppLauncherError(RuntimeError):
    """Erro ao validar, localizar ou abrir um aplicativo."""


@dataclass(frozen=True)
class AppEntry:
    name: str
    target: str
    source: str  # "alias" | "shortcut" | "registry" | "path" | "explicit" | "uri"
    aliases: tuple[str, ...] = field(default_factory=tuple)


def _normalizar(texto: str) -> str:
    nfkd = unicodedata.normalize("NFKD", (texto or "").strip().lower())
    sem_acentos = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", sem_acentos)


def validar_alvo_app(alvo: str) -> str:
    """Valida nome/caminho/URI de app contra injeção de comandos e traversal."""
    limpo = (alvo or "").strip()
    if not limpo:
        raise AppLauncherError("Nome ou caminho do aplicativo vazio.")
    if len(limpo) > 260:
        raise AppLauncherError("Alvo de aplicativo excede o tamanho permitido.")
    if _CARACTERES_PROIBIDOS_RE.search(limpo):
        raise AppLauncherError(f"Caracteres inválidos ou potencialmente perigosos em: {limpo!r}")
    if ".." in Path(limpo).parts:
        raise AppLauncherError(f"Caminho relativo com '..' não permitido: {limpo!r}")
    return limpo


def _diretorios_atalhos_padrao() -> list[Path]:
    dirs: list[Path] = []
    if os.name == "nt":
        for env in ("APPDATA", "PROGRAMDATA", "USERPROFILE", "PUBLIC"):
            base = os.environ.get(env)
            if not base:
                continue
            p = Path(base)
            if env in {"APPDATA", "PROGRAMDATA"}:
                dirs.append(p / "Microsoft" / "Windows" / "Start Menu" / "Programs")
            else:
                dirs.append(p / "Desktop")
    return [d for d in dirs if d.is_dir()]


def _ler_registry_app_paths() -> dict[str, str]:
    """Lê ``App Paths`` do Registro do Windows; retorna {} fora do Windows."""
    if os.name != "nt":
        return {}
    try:
        import winreg
    except ImportError:
        return {}
    encontrados: dict[str, str] = {}
    chave_base = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
    for raiz in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(raiz, chave_base) as root_key:
                idx = 0
                while True:
                    try:
                        subnome = winreg.EnumKey(root_key, idx)
                    except OSError:
                        break
                    idx += 1
                    try:
                        with winreg.OpenKey(root_key, subnome) as sub:
                            valor = str(winreg.QueryValueEx(sub, "")[0]).strip().strip('"')
                    except OSError:
                        continue
                    if valor:
                        encontrados.setdefault(subnome.lower(), valor)
        except OSError:
            continue
    return encontrados


class AppLauncherIndex:
    """Índice em memória com TTL para abertura instantânea de aplicativos."""

    def __init__(
        self,
        *,
        ttl_s: float = 120.0,
        shortcut_dirs: Iterable[Path] | None = None,
        registry_provider: Callable[[], Mapping[str, str]] | None = None,
        which_fn: Callable[[str], str | None] | None = None,
        popen_fn: Callable[..., Any] | None = None,
        startfile_fn: Callable[[str], Any] | None = None,
        aliases: Mapping[str, Sequence[str]] | None = None,
    ) -> None:
        self.ttl_s = max(1.0, float(ttl_s))
        self._shortcut_dirs = list(shortcut_dirs) if shortcut_dirs is not None else None
        self._registry_provider = registry_provider or _ler_registry_app_paths
        self._which_fn = which_fn or shutil.which
        self._popen_fn = popen_fn or subprocess.Popen
        self._startfile_fn = startfile_fn or getattr(os, "startfile", None)
        self._aliases: dict[str, tuple[str, ...]] = {
            _normalizar(k): tuple(v) for k, v in (aliases or PT_BR_APP_ALIASES).items()
        }

        self._lock = threading.RLock()
        self._built_at = 0.0
        self._entries: dict[str, AppEntry] = {}

    def invalidar(self) -> None:
        with self._lock:
            self._built_at = 0.0
            self._entries.clear()

    def build_index(self, *, force: bool = False) -> int:
        with self._lock:
            if not force and self._entries and (time.monotonic() - self._built_at) < self.ttl_s:
                return len(self._entries)

            entries: dict[str, AppEntry] = {}

            # 1) Atalhos .lnk
            dirs = self._shortcut_dirs if self._shortcut_dirs is not None else _diretorios_atalhos_padrao()
            for base in dirs:
                if not base.is_dir():
                    continue
                try:
                    for lnk in base.rglob("*.lnk"):
                        chave = _normalizar(lnk.stem)
                        if chave and chave not in entries:
                            entries[chave] = AppEntry(
                                name=lnk.stem,
                                target=str(lnk),
                                source="shortcut",
                                aliases=(chave,),
                            )
                except OSError as exc:
                    log.debug("Falha lendo atalhos em %s: %s", base, exc)

            # 2) App Paths do Registro
            try:
                reg_map = self._registry_provider() or {}
            except Exception as exc:  # noqa: BLE001
                log.debug("Falha lendo App Paths: %s", exc)
                reg_map = {}

            for exe_name, path_val in reg_map.items():
                stem = _normalizar(Path(exe_name).stem)
                if stem and path_val:
                    entries.setdefault(
                        stem,
                        AppEntry(
                            name=Path(exe_name).stem,
                            target=str(path_val),
                            source="registry",
                            aliases=(stem, _normalizar(exe_name)),
                        ),
                    )
                    entries.setdefault(
                        _normalizar(exe_name),
                        AppEntry(
                            name=exe_name,
                            target=str(path_val),
                            source="registry",
                            aliases=(stem, _normalizar(exe_name)),
                        ),
                    )

            # 3) Aliases PT-BR/EN resolvidos contra Registro/PATH/URI
            for alias_key, candidatos in self._aliases.items():
                for cand in candidatos:
                    if cand.startswith(_MODOS_URI_PERMITIDOS):
                        entries.setdefault(
                            alias_key,
                            AppEntry(name=alias_key, target=cand, source="uri", aliases=(alias_key,)),
                        )
                        break
                    cand_norm = _normalizar(cand)
                    cand_stem = _normalizar(Path(cand).stem)
                    if cand_norm in entries:
                        entries.setdefault(
                            alias_key,
                            AppEntry(
                                name=entries[cand_norm].name,
                                target=entries[cand_norm].target,
                                source="alias",
                                aliases=(alias_key,),
                            ),
                        )
                        break
                    if cand_stem in entries:
                        entries.setdefault(
                            alias_key,
                            AppEntry(
                                name=entries[cand_stem].name,
                                target=entries[cand_stem].target,
                                source="alias",
                                aliases=(alias_key,),
                            ),
                        )
                        break
                    hit = self._which_fn(cand)
                    if hit:
                        entries.setdefault(
                            alias_key,
                            AppEntry(name=Path(cand).stem, target=str(hit), source="path", aliases=(alias_key,)),
                        )
                        break

            self._entries = entries
            self._built_at = time.monotonic()
            return len(self._entries)

    def buscar(self, query: str) -> AppEntry | None:
        bruto = validar_alvo_app(query)
        chave = _normalizar(bruto)

        # Caminho explícito de arquivo
        candidato = Path(os.path.expandvars(bruto)).expanduser()
        if candidato.is_file():
            ext = candidato.suffix.lower()
            if ext and ext not in _EXTENSOES_PERMITIDAS:
                raise AppLauncherError(f"Extensão de arquivo não permitida: {ext!r}")
            return AppEntry(name=candidato.stem, target=str(candidato), source="explicit")

        # URI de sistema explicitamente permitida
        if chave.startswith(_MODOS_URI_PERMITIDOS):
            return AppEntry(name=chave, target=chave, source="uri")

        self.build_index()
        with self._lock:
            if chave in self._entries:
                return self._entries[chave]

            # Match direto por alias PT-BR mesmo se o binário estiver só no PATH sem extensão
            if chave in self._aliases:
                for cand in self._aliases[chave]:
                    if cand.startswith(_MODOS_URI_PERMITIDOS):
                        return AppEntry(name=chave, target=cand, source="uri")
                    hit = self._which_fn(cand)
                    if hit:
                        return AppEntry(name=Path(cand).stem, target=str(hit), source="path")

            # Fallback por substring mais curta
            parciais = [entry for k, entry in self._entries.items() if chave in k]
            if parciais:
                return min(parciais, key=lambda e: len(e.name))

        # Último recurso: PATH direto
        for tent in (bruto, f"{bruto}.exe"):
            hit = self._which_fn(tent)
            if hit:
                return AppEntry(name=Path(hit).stem, target=str(hit), source="path")
        return None

    def abrir(self, query: str, *, dry_run: bool = False) -> dict[str, Any]:
        """Localiza e abre um aplicativo, devolvendo metadados incluindo ``elapsed_ms``."""
        t0 = time.perf_counter()
        entry = self.buscar(query)
        if entry is None:
            raise AppLauncherError(
                f"Aplicativo não encontrado no índice rápido: {query!r}. "
                "Tente o nome do atalho, alias em PT-BR ou caminho completo."
            )

        alvo = validar_alvo_app(entry.target)
        if not dry_run:
            self._executar_alvo(entry, alvo)

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return {
            "ok": True,
            "name": entry.name,
            "target": alvo,
            "source": entry.source,
            "dry_run": dry_run,
            "elapsed_ms": round(elapsed_ms, 2),
        }

    def _executar_alvo(self, entry: AppEntry, alvo: str) -> None:
        if entry.source == "uri":
            if self._startfile_fn is not None:
                self._startfile_fn(alvo)
                return
            self._popen_fn(["explorer.exe", alvo], creationflags=CRIAR_SEM_JANELA)
            return
        if alvo.lower().endswith(".lnk") and self._startfile_fn is not None:
            self._startfile_fn(alvo)
            return
        kwargs: dict[str, Any] = {}
        if os.name == "nt":
            kwargs["creationflags"] = CRIAR_SEM_JANELA
        self._popen_fn([alvo], **kwargs)


_DEFAULT_LAUNCHER = AppLauncherIndex()


def get_app_launcher() -> AppLauncherIndex:
    return _DEFAULT_LAUNCHER


def launch_app_fast(query: str, *, dry_run: bool = False) -> dict[str, Any]:
    """Atalho de módulo para abertura rápida via ``AppLauncherIndex``."""
    return _DEFAULT_LAUNCHER.abrir(query, dry_run=dry_run)
