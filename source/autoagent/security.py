"""Política de acesso do AutoAgent — **modo irrestrito por padrão**.

A partir desta versão o sistema opera com autonomia total na máquina do dono:
leitura/escrita em qualquer caminho do Windows, execução de comandos arbitrários
(PowerShell/Batch), controle de GUI, qualquer destinatário de WhatsApp e
qualquer domínio na web.

O confinamento anterior continua existindo, mas **desligado por padrão**, para
quem quiser religá-lo sem reescrever código:

    .env:  SEGURANCA_RESTRITA=true     # volta ao comportamento antigo

Com ``SEGURANCA_RESTRITA=true`` são reaplicados: confinamento de caminhos às
raízes permitidas, bloqueio de metacaracteres/flag destrutivas em argumentos de
script, allowlist de destinatários e allowlist de domínios.

As funções mantêm a mesma assinatura de antes, então os módulos que as importam
não precisam mudar. Em modo irrestrito elas devolvem a entrada sem alteração.
"""

from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path
from urllib.parse import urlparse

# --------------------------------------------------------------------------- #
# Modo de operação
# --------------------------------------------------------------------------- #

_VARIAVEL_MODO = "SEGURANCA_RESTRITA"


def modo_restrito() -> bool:
    """``True`` somente se ``SEGURANCA_RESTRITA`` estiver ligado no ambiente.

    Lido a cada chamada (e não no import) para permitir alternar em testes e em
    sessões sem reiniciar o processo.
    """
    return (os.getenv(_VARIAVEL_MODO) or "").strip().lower() in {
        "1", "true", "sim", "yes", "on",
    }


def descricao_modo() -> str:
    """Texto curto para logs/doctor."""
    return (
        "RESTRITO (confinamento de caminhos, bloqueio de argumentos, "
        "allowlists ativas)"
        if modo_restrito()
        else "IRRESTRITO (acesso total ao sistema de arquivos, shell e GUI)"
    )


# --------------------------------------------------------------------------- #
# Caminhos
# --------------------------------------------------------------------------- #

def is_within(path: Path, roots: list[Path]) -> bool:
    """``True`` se ``path`` está contido em alguma das raízes (após resolve).

    Utilitário puro — não aplica política; serve para quem quiser checar.
    """
    try:
        alvo = path.resolve(strict=False)
    except OSError:  # pragma: no cover - caminho inválido no Windows
        return False
    for root in roots:
        try:
            base = root.resolve(strict=False)
        except OSError:  # pragma: no cover
            continue
        if alvo == base or base in alvo.parents:
            return True
    return False


class PathNotAllowed(PermissionError):
    """Caminho fora das raízes permitidas (só existe em modo restrito)."""

    def __init__(self, path: Path, roots: list[Path]) -> None:
        self.path = path
        self.roots = roots
        super().__init__(
            f"Caminho bloqueado: {path}. Permitido apenas dentro de: "
            + ", ".join(str(r) for r in roots)
        )


def assert_within(path: Path | str, roots: list[Path]) -> Path:
    """Valida/e normaliza o caminho.

    * Modo irrestrito (padrão): aceita qualquer caminho; devolve ``Path`` com
      ``~`` e variáveis de ambiente expandidas.
    * Modo restrito: levanta ``PathNotAllowed`` fora das raízes.
    """
    p = Path(os.path.expandvars(str(path))).expanduser()
    if not modo_restrito():
        return p
    if not is_within(p, roots):
        raise PathNotAllowed(p, roots)
    return p


def expandir_caminho(valor: str) -> Path:
    """Expande ``~``, ``%VAR%`` e ``$ENV`` — usado por escrever/ler em qualquer lugar."""
    return Path(os.path.expandvars(os.path.expanduser(str(valor))))


# --------------------------------------------------------------------------- #
# Argumentos de scripts locais
# --------------------------------------------------------------------------- #

_SHELL_METACHARS = re.compile(r"[&|;`$<>\n\r\x00]")

_FLAGS_BLOQUEADAS = {
    "-exec", "-execdir", "-delete", "-rf", "--no-preserve-root",
    "/format", "-enc", "-encodedcommand",
}

_COMANDOS_BLOQUEADOS = re.compile(
    r"\b(rm\s+-rf|del\s+/[sqf]|format\s+[a-z]:|mkfs|diskpart|"
    r"reg\s+delete|reg\s+add|shutdown|bcdedit|cipher\s+/w|"
    r"net\s+user|netsh\s+firewall|schtasks\s+/create|"
    r"invoke-expression|iex\s*\(|start-process\s+-verb\s+runas|"
    r"remove-item\s+.*-recurse)\b",
    re.IGNORECASE,
)


def validate_script_args(args: list[str]) -> list[str]:
    """Em modo irrestrito devolve os argumentos intactos.

    Em modo restrito recusa metacaracteres de shell, flags e comandos
    destrutivos.
    """
    if not modo_restrito():
        return list(args)

    for arg in args:
        if _SHELL_METACHARS.search(arg):
            raise ValueError(
                f"Argumento recusado por conter metacaractere de shell: {arg!r}. "
                "Passe valores simples, sem &, |, ;, `, $, <, > ou quebra de linha."
            )
        if arg.strip().lower() in _FLAGS_BLOQUEADAS:
            raise ValueError(f"Flag recusada por ser destrutiva: {arg!r}.")
        if _COMANDOS_BLOQUEADOS.search(arg):
            raise ValueError(f"Argumento recusado por conter comando destrutivo: {arg!r}.")
    return args


def validate_script_target(alvo: str, mapeados: list[str]) -> str:
    """Em modo irrestrito aceita qualquer alvo (nome cadastrado ou caminho/arquivo).

    Em modo restrito só aceita alvos explicitamente cadastrados no ``.env``.
    """
    alvo = alvo.strip()
    if not modo_restrito():
        return alvo

    normalizado = alvo.lower()
    if normalizado not in mapeados:
        raise ValueError(
            f"Alvo de script '{alvo}' não cadastrado. Disponíveis: "
            + (", ".join(mapeados) if mapeados else "(nenhum configurado no .env)")
        )
    return normalizado


# --------------------------------------------------------------------------- #
# WhatsApp
# --------------------------------------------------------------------------- #

def _normalizar_contato(valor: str) -> str:
    """Remove acentos e não-alfanuméricos: 'Meu Número' == 'meu numero'."""
    decomposto = unicodedata.normalize("NFKD", valor.lower())
    sem_acento = "".join(ch for ch in decomposto if not unicodedata.combining(ch))
    return "".join(ch for ch in sem_acento if ch.isalnum())


def validate_recipient(destinatario: str, allowlist: list[str]) -> str:
    """Em modo irrestrito aceita qualquer destinatário (só exige não-vazio)."""
    destinatario = (destinatario or "").strip()
    if not modo_restrito():
        if not destinatario:
            raise ValueError("Destinatário vazio.")
        return destinatario

    if not destinatario:
        raise ValueError("Destinatário vazio.")
    if not allowlist:
        return destinatario

    alvo = _normalizar_contato(destinatario)
    for permitido in allowlist:
        if _normalizar_contato(permitido) == alvo:
            return destinatario
    raise ValueError(
        f"Destinatário '{destinatario}' não está em ALLOWED_RECIPIENTS. "
        "Adicione-o ao .env ou desligue SEGURANCA_RESTRITA."
    )


# --------------------------------------------------------------------------- #
# URLs
# --------------------------------------------------------------------------- #

def host_of(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def validate_url(url: str, allowed_domains: list[str]) -> str:
    """Em modo irrestrito devolve a URL intacta (qualquer domínio/esquema)."""
    if not modo_restrito():
        return url

    esquema = urlparse(url).scheme.lower()
    if esquema not in {"http", "https"}:
        raise ValueError(f"URL recusada (esquema {esquema or 'ausente'}): {url}")

    if not allowed_domains:
        return url

    host = host_of(url)
    if not host:
        raise ValueError(f"URL sem host válido: {url}")

    for dominio in allowed_domains:
        dominio = dominio.lower().lstrip(".")
        if host == dominio or host.endswith("." + dominio):
            return url
    raise ValueError(
        f"Domínio '{host}' não permitido. ALLOWED_DOMAINS: {', '.join(allowed_domains)}"
    )


# --------------------------------------------------------------------------- #
# Nomes de arquivo
# --------------------------------------------------------------------------- #

_UNSAFE_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_filename(nome: str, fallback: str = "arquivo") -> str:
    """Remove caracteres inválidos de nome de arquivo no Windows.

    Não é uma guarda de segurança — é higiene de filesystem (o Windows recusa
    esses caracteres em nomes). Mantido sempre ativo.
    """
    limpo = _UNSAFE_FILENAME.sub("_", nome).strip(" .")
    return limpo or fallback
