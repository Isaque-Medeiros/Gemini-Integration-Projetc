"""Execução de scripts e programas locais.

Modo irrestrito (padrão): ``alvo`` pode ser
  * um nome cadastrado no ``.env`` (``bot_links``),
  * um caminho de arquivo (``C:\\scripts\\bot.py``), ou
  * um programa do PATH (``notepad.exe``).

O tipo do arquivo decide o interpretador:
``.py`` → python do venv | ``.ps1`` → PowerShell | ``.bat``/``.cmd`` → cmd |
``.exe`` → direto.

Modo restrito (``SEGURANCA_RESTRITA=true``): só aceita alvos cadastrados.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from ..config import Config
from ..logging_setup import get_logger
from ..security import expandir_caminho, validate_script_args, validate_script_target

log = get_logger("task.script")

# Alvos nomeados -> (atributo de configuração, variável do .env)
ALVOS: dict[str, tuple[str, str]] = {
    "bot_links": ("bot_links_path", "CAMINHO_BOT_LINKS"),
}


def alvos_disponiveis(config: Config) -> list[str]:
    """Alvos cadastrados e com caminho existente no disco."""
    disponiveis = []
    for nome, (atributo, _env) in ALVOS.items():
        caminho = getattr(config, atributo, "")
        if caminho and Path(caminho).exists():
            disponiveis.append(nome)
    return disponiveis


def _comando_para(script: Path, args: list[str]) -> list[str]:
    """Monta o comando conforme a extensão do alvo."""
    sufixo = script.suffix.lower()

    if sufixo == ".py":
        return [str(Path(sys.executable)), str(script), *args]
    if sufixo == ".ps1":
        return [
            "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(script), *args,
        ]
    if sufixo in {".bat", ".cmd"}:
        return ["cmd.exe", "/d", "/s", "/c", str(script), *args]
    return [str(script), *args]


def _iniciar(alvo_nome: str, script: Path, args: list[str], config: Config, modelo: str) -> str:
    """Inicia o processo em console próprio e devolve o resumo."""
    env = os.environ.copy()
    if modelo:
        env["LLM_PROVIDER"] = modelo
        env["ACTIVE_MODEL"] = modelo

    comando = _comando_para(script, args)
    creationflags = subprocess.CREATE_NEW_CONSOLE if os.name == "nt" else 0  # type: ignore[attr-defined]

    try:
        proc = subprocess.Popen(
            comando,
            cwd=str(script.parent),
            env=env,
            creationflags=creationflags,
            close_fds=os.name != "nt",
        )
    except OSError as exc:
        raise RuntimeError(f"Falha ao iniciar '{alvo_nome}' ({comando[0]}): {exc}") from exc

    # Dá um instante para o processo falhar cedo (import quebrado, etc.).
    time.sleep(1.5)
    codigo = proc.poll()
    if codigo not in (None, 0):
        raise RuntimeError(
            f"O alvo '{alvo_nome}' encerrou imediatamente com código {codigo}. "
            f"Rode manualmente para ver o erro: {' '.join(comando)}"
        )

    log.info("Script '%s' iniciado (pid=%s) com modelo=%s", alvo_nome, proc.pid, modelo or "padrão")
    return (
        f"Alvo '{alvo_nome}' iniciado em nova janela (pid={proc.pid}) "
        f"usando modelo '{modelo or 'padrao'}'.\n"
        f"Comando: {' '.join(comando)}"
    )


def rodar_script_local(
    alvo: str, config: Config, args_extras: list[str] | None = None, *, modelo: str = ""
) -> str:
    """Inicia um script/programa local.

    Em modo irrestrito aceita nome cadastrado, caminho de arquivo ou executável
    do PATH. Em modo restrito, só nomes cadastrados no ``.env``.
    """
    args = validate_script_args(list(args_extras or []))
    alvo = validate_script_target(alvo, list(ALVOS.keys()))

    # 1) alvo nomeado no .env
    cadastrado = ALVOS.get(alvo.lower())
    if cadastrado is not None:
        atributo, variavel_env = cadastrado
        caminho_str = getattr(config, atributo, "")
        if not caminho_str:
            raise ValueError(
                f"Alvo '{alvo}' não configurado. Defina {variavel_env} no .env com o "
                "caminho completo do script."
            )
        script = Path(caminho_str)
        if not script.exists():
            raise FileNotFoundError(f"Script de '{alvo}' não encontrado: {script}")
        return _iniciar(alvo, script, args, config, modelo)

    # 2) caminho de arquivo existente
    candidato = expandir_caminho(alvo)
    if candidato.is_file():
        return _iniciar(alvo, candidato, args, config, modelo)

    # 3) programa no PATH
    no_path = shutil.which(alvo) or shutil.which(f"{alvo}.exe")
    if no_path:
        return _iniciar(alvo, Path(no_path), args, config, modelo)

    raise ValueError(
        f"Alvo '{alvo}' não cadastrado e não é um arquivo existente nem um programa "
        f"do PATH. Cadastrados: {', '.join(ALVOS) or '(nenhum)'}."
    )
