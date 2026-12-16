"""Desenvolvimento de software e publicação no GitHub (Camada 4 — Code Engine).

O "motor de código" real desta máquina é o **DeepSeek Harness** (``dsh``). O
documento original supunha um ``main.py --prompt`` que não existe; aqui usamos
a interface oficial não interativa:

    dsh headless --approval-policy never --permission-mode workspace-write -

O prompt vai por **stdin** (``-``) para não depender de escaping de aspas no
Windows, e o processo roda com ``cwd`` na pasta do projeto.

A publicação no GitHub é feita por nós (``git`` + ``gh``), não delegada ao
modelo — assim o resultado é verificável e auditável.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from ..config import Config
from ..logging_setup import get_logger
from ..security import assert_within, modo_restrito

log = get_logger("task.code")


class CodeEngineError(RuntimeError):
    """Falha ao acionar o motor de código."""

    status = "ERRO"


class CodeEngineTimeout(CodeEngineError):
    """O motor de código excedeu o prazo configurado."""

    status = "TIMEOUT"

    def __init__(self, mensagem: str, *, saida: str = "") -> None:
        super().__init__(mensagem)
        self.saida = saida


def destino_do_projeto(pasta_projeto: str, config: Config) -> Path:
    """Resolve a pasta de trabalho do projeto.

    * Caminho absoluto (``C:\\qualquer\\lugar``, ``\\\\servidor\\share``) é usado
      como veio — autonomia total sobre o filesystem.
    * Nome simples (``MeuApp``) vira ``<PROJECTS_DIR>\\MeuApp``.
    """
    bruto = os.path.expandvars((pasta_projeto or "").strip())
    candidato = Path(bruto).expanduser()
    if candidato.is_absolute() or bruto.startswith("\\\\"):
        return assert_within(candidato, [config.projects_dir])
    return assert_within(config.projects_dir / candidato, [config.projects_dir])


def resolver_backend_codigo(
    backend_codigo: str,
    modelo: str,
    config: Config,
) -> str:
    """Decide o motor efetivo (``native`` ou ``dsh``).

    - ``"native"``: sempre usa ``native_coder.py``.
    - ``"dsh"``: exige o binário externo ``dsh``.
    - ``"auto"``: usa ``dsh`` apenas se explicitamente preferido (``PREFER_DSH=true``)
      e disponível **e** o modelo escolhido for DeepSeek CLI; caso contrário, usa ``native``.
    """
    modo = (backend_codigo or "auto").strip().lower()
    if modo == "native":
        return "native"
    if modo == "dsh":
        return "dsh"

    mod_norm = (modelo or "").strip().lower()
    eh_nao_dsh = mod_norm in {
        "gemini-pro",
        "gemini-flash",
        "deepseek-local",
        "gemma4-local",
        "vision-local",
        "vision-cloud",
    }
    if eh_nao_dsh:
        return "native"

    dsh_ok = bool(getattr(config, "dsh_available", False))
    prefer_dsh = bool(getattr(config, "prefer_dsh", False))
    if dsh_ok and prefer_dsh:
        return "dsh"
    return "native"


# --------------------------------------------------------------------------- #
# Prompt
# --------------------------------------------------------------------------- #

def _montar_prompt(
    instrucao: str,
    config: Config,
    *,
    usar_rea: bool,
    publicar_git: bool,
    nome_repo: str,
) -> str:
    partes = [instrucao.strip()]

    if modo_restrito():
        partes.append(
            "[MODO RESTRITO]\n"
            "Você está limitado à pasta do projeto informada e às ferramentas "
            "permitidas pelo workspace. Não altere arquivos fora dela, não instale "
            "programas globalmente, não manipule o Registro do Windows nem tarefas "
            "agendadas. Faça o que for necessário dentro do projeto e relate."
        )
    else:
        partes.append(
            "[AUTONOMIA TOTAL]\n"
            "Você opera com permissão irrestrita nesta máquina Windows (usuário atual).\n"
            "- Crie, edite, mova e apague arquivos em QUALQUER pasta: a pasta de trabalho, "
            "C:\\, Documentos, Área de Trabalho, AppData, unidades adicionais, etc. "
            "Use caminhos absolutos quando o pedido indicar outro local.\n"
            "- Instale dependências locais ou globais (pip, npm, winget, choco) e rode "
            "builds, testes e servidores.\n"
            "- Inicie serviços e processos em segundo plano quando fizer sentido "
            "(Start-Process, jobs, pythonw, nssm), e verifique se subiram.\n"
            "- Pode manipular o Registro do Windows, variáveis de ambiente e Tarefas "
            "Agendadas (schtasks / Register-ScheduledTask), sempre registrando o que fez.\n"
            "- Pode ler e operar outros repositórios e projetos locais da máquina.\n"
            "- Não peça confirmação: execute e depois relate."
        )

    if usar_rea:
        if config.rea_path and Path(config.rea_path).exists():
            partes.append(
                "[INSTRUÇÃO OBRIGATÓRIA - REA]\n"
                f"Antes de implementar, use a ferramenta REA em '{config.rea_path}' para "
                "inspecionar e extrair a estrutura, endpoints e fluxo de dados do alvo. "
                "Documente o que encontrou em NOTAS_REA.md e use isso como base do código."
            )
        else:
            partes.append(
                "[AVISO - REA]\n"
                "A tarefa pediu uso do REA, mas CAMINHO_REA não está configurado ou o "
                "caminho não existe. Prossiga com inspeção HTTP manual (curl/requests) e "
                "registre em NOTAS_REA.md que o REA não estava disponível."
            )

    partes.append(
        "[REQUISITOS DE ENTREGA]\n"
        "- Inclua README.md explicando como rodar, e requirements.txt se for Python.\n"
        "- Rode um teste rápido (execução de help/import/dry-run) e corrija erros antes de terminar.\n"
        "- No final, responda com: arquivos criados, como executar, e o que foi validado."
    )

    if publicar_git:
        partes.append(
            "[SOBRE GIT]\n"
            "Você pode commitar se quiser, mas a publicação no GitHub (gh repo create / push) "
            f"será feita automaticamente pelo orquestrador com o repositório '{nome_repo}'. "
            "Não é necessário criar o repositório remoto."
        )

    return "\n\n".join(partes)


# --------------------------------------------------------------------------- #
# Processo
# --------------------------------------------------------------------------- #

def _kill_tree(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            text=True,
            check=False,
        )
    else:  # pragma: no cover
        import signal

        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except OSError:
            pass


_RE_ENV_SEGREDO = re.compile(
    r"(API[_-]?KEY|TOKEN|SECRET|PASSWORD|PASSWD|COOKIE|AUTHORIZATION|CREDENTIAL)",
    re.IGNORECASE,
)


def _env_para_dsh(config: Config) -> dict[str, str]:
    """Passa ao DSH só o ambiente necessário, sem outras credenciais da máquina."""
    env: dict[str, str] = {}
    for chave, valor in os.environ.items():
        if _RE_ENV_SEGREDO.search(chave):
            continue
        env[chave] = valor
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("DSH_SESSION_ID", None)  # cada tarefa é uma sessão nova
    # O DSH precisa da chave do provedor para funcionar; as demais ficam fora.
    if config.deepseek_api_key:
        env["DEEPSEEK_API_KEY"] = config.deepseek_api_key
    return env


def _permission_mode_efetivo(config: Config) -> str:
    modo = config.dsh_permission_mode
    if modo_restrito() and modo == "danger-full-access":
        log.warning(
            "SEGURANCA_RESTRITA=true: forçando DSH_PERMISSION_MODE=workspace-write "
            "(configurado: danger-full-access)."
        )
        return "workspace-write"
    return modo


def _executar_dsh(prompt: str, cwd: Path, config: Config, timeout_s: int) -> tuple[int, str, str, bool]:
    """Roda ``dsh headless`` e devolve (exit, stdout, stderr, timeout)."""
    bruto = (config.dsh_cmd or "").strip()
    dsh = Path(bruto) if bruto else None
    if dsh is None or not dsh.exists() or not dsh.is_file():
        raise CodeEngineError(
            "DSH_CMD não configurado ou caminho inexistente: "
            f"{config.dsh_cmd or '(vazio)'}.\n"
            "No Windows o caminho típico é:\n"
            r"  C:\Users\<voce>\AppData\Local\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd"
        )

    permissao = _permission_mode_efetivo(config)
    args = [
        "cmd",
        "/c",
        str(dsh),
        "headless",
        "--approval-policy",
        "never",
        "--permission-mode",
        permissao,
        "-",
    ]

    env = _env_para_dsh(config)

    log.info("Code: executando dsh (cwd=%s, timeout=%ss)", cwd, timeout_s)
    inicio = time.time()

    creationflags = 0
    if os.name == "nt":
        creationflags = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]

    proc = subprocess.Popen(  # noqa: S603 - binário fixo, prompt via stdin
        args,
        cwd=str(cwd),
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creationflags,
    )

    try:
        stdout, stderr = proc.communicate(prompt, timeout=timeout_s)
        estourou = False
    except subprocess.TimeoutExpired:
        _kill_tree(proc.pid)
        try:
            stdout, stderr = proc.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
            for fluxo in (proc.stdout, proc.stderr):
                try:
                    fluxo.close()
                except Exception:  # noqa: BLE001
                    pass
            stdout, stderr = "", ""
        estourou = True
        stderr = (stderr or "") + f"\n[Climo] Timeout de {timeout_s}s: processo encerrado."

    duracao = round(time.time() - inicio, 1)
    log.info("Code: dsh terminou em %ss (exit=%s)", duracao, proc.returncode)
    return proc.returncode or 0, stdout or "", stderr or "", estourou


# --------------------------------------------------------------------------- #
# GitHub
# --------------------------------------------------------------------------- #

def _run(cmd: list[str], cwd: Path, timeout: int = 180) -> tuple[int, str]:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    saida = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
    return proc.returncode, saida.strip()


_GITIGNORE_SEGURO = [
    "# Segredos e estado local (adicionado pelo Climo)",
    ".env",
    ".env.*",
    "!.env.example",
    "*.pem",
    "*.key",
    "*.pfx",
    "*.p12",
    "id_rsa*",
    "id_ed25519*",
    "credentials*.json",
    "token*.json",
    "cookies*.json",
    "ChromeProfile/",
    "venv/",
    ".venv/",
    "__pycache__/",
    "*.pyc",
    "node_modules/",
]

_RE_NOME_SECRETO = re.compile(
    r"(^|/)(\.env($|\.)|id_rsa|id_ed25519|credentials?\.json|tokens?\.json|cookies?\.json|"
    r".*\.(pem|key|pfx|p12))$",
    re.IGNORECASE,
)

_PADROES_SEGREDO = (
    ("chave privada", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    (
        "token GitHub",
        re.compile(r"\b(?:ghp_|github_pat_|gho_|ghu_|ghs_)[A-Za-z0-9_]{20,}"),
    ),
    ("chave AWS", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("chave API", re.compile(r"\b(?:sk-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{30,})")),
    (
        "credencial em variável",
        re.compile(
            r"(?i)(?:DEEPSEEK_API_KEY|OPENAI_API_KEY|ANTHROPIC_API_KEY|GITHUB_TOKEN|"
            r"AWS_SECRET_ACCESS_KEY)\s*=\s*['\"]?[A-Za-z0-9_\-\/+=]{16,}"
        ),
    ),
)


_GITIGNORE_PYTHON_EXTRAS = [
    ".pytest_cache/",
    "*.egg-info/",
    "build/",
    "dist/",
]

_GITIGNORE_NODE_EXTRAS = [
    ".next/",
    "coverage/",
    "*.tsbuildinfo",
    "dist/",
]


def _detectar_stack_projeto(projeto: Path) -> set[str]:
    stacks: set[str] = set()
    if (projeto / "package.json").exists() or any(projeto.glob("*.js")) or any(projeto.glob("*.ts")):
        stacks.add("node")
    if (
        (projeto / "requirements.txt").exists()
        or (projeto / "pyproject.toml").exists()
        or any(projeto.glob("*.py"))
    ):
        stacks.add("python")
    return stacks


def _garantir_gitignore(projeto: Path) -> None:
    """Inclui padrões de segredo e stack (Python/Node) no .gitignore sem duplicar."""
    destino = projeto / ".gitignore"
    existentes = destino.read_text(encoding="utf-8", errors="replace").splitlines() if destino.exists() else []
    normalizados = {linha.strip() for linha in existentes}
    candidatos = list(_GITIGNORE_SEGURO)
    stacks = _detectar_stack_projeto(projeto)
    if "python" in stacks:
        candidatos.extend(_GITIGNORE_PYTHON_EXTRAS)
    if "node" in stacks:
        candidatos.extend(_GITIGNORE_NODE_EXTRAS)

    adicionar: list[str] = []
    for linha in candidatos:
        chave = linha.strip()
        if chave not in normalizados:
            normalizados.add(chave)
            adicionar.append(linha)
    if not adicionar:
        return
    conteudo = "\n".join([*existentes, *adicionar]).rstrip() + "\n"
    destino.write_text(conteudo, encoding="utf-8")


def _varrer_segredos_staged(projeto: Path) -> list[str]:
    """Aborta a publicação se houver nomes ou conteúdo com cara de segredo em staged/tracked."""
    arquivos_cand: set[str] = set()
    for cmd in (
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
        ["git", "ls-files"],
    ):
        codigo, saida = _run(cmd, projeto, timeout=60)
        if codigo == 0 and saida:
            for linha in saida.splitlines():
                nome = linha.strip()
                if nome:
                    arquivos_cand.add(nome)

    achados: list[str] = []
    for nome in sorted(arquivos_cand):
        if nome.split("/")[-1].lower() == ".env.example":
            continue
        if _RE_NOME_SECRETO.search(nome):
            achados.append(f"{nome} (nome de arquivo sensível)")
            continue
        caminho = projeto / nome
        try:
            if not caminho.is_file() or caminho.stat().st_size > 2_000_000:
                continue
            conteudo = caminho.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for rotulo, padrao in _PADROES_SEGREDO:
            if padrao.search(conteudo):
                achados.append(f"{nome} ({rotulo})")
                break
    return achados


def publicar_no_github(
    projeto: Path,
    nome_repo: str,
    config: Config,
    *,
    publico: bool = False,
    modo_git: str = "auto",
    branch_pr: str = "",
    pr_titulo: str = "",
    pr_corpo: str = "",
) -> str:
    """``git init``/branch + scan de segredos + commit + ``gh`` (repo create / push / PR).

    ``modo_git``: ``"auto"`` | ``"criar_repo"`` | ``"commit_e_push"`` | ``"pr"``.
    Retorna o log das operações; levanta ``CodeEngineError`` no primeiro erro.
    """
    if not getattr(config, "allow_git_push", True):
        raise CodeEngineError("Publicação bloqueada: ALLOW_GIT_PUSH=false no .env.")

    modo = (modo_git or "auto").strip().lower()
    if modo not in {"auto", "criar_repo", "commit_e_push", "pr"}:
        raise CodeEngineError(f"modo_git inválido: {modo!r}.")

    if shutil.which("git") is None:
        raise CodeEngineError(
            "Git não encontrado no PATH. Instale antes de publicar:\n"
            "  winget install --id Git.Git -e --source winget\n"
            "Depois feche e abra o terminal/serviço para atualizar o PATH."
        )

    log.info("Git (%s): publicando %s como %s", modo, projeto, nome_repo)
    operacoes: list[str] = []

    def passo(cmd: list[str], descricao: str) -> str:
        codigo, saida = _run(cmd, projeto)
        operacoes.append(f"$ {' '.join(cmd)}\n[{codigo}] {saida or '(sem saída)'}")
        if codigo != 0:
            raise CodeEngineError(f"Falha em '{descricao}' (código {codigo}):\n{saida}")
        return saida

    _garantir_gitignore(projeto)
    if not (projeto / ".git").exists():
        passo(["git", "init", "-b", "main"], "git init")

    passo(["git", "status", "--short"], "git status")

    branch_alvo = ""
    if modo == "pr":
        bruto_branch = (branch_pr or f"climo/{re.sub(r'[^A-Za-z0-9._-]+', '-', nome_repo or projeto.name).strip('-') or 'entrega'}").strip()
        branch_alvo = re.sub(r"[^A-Za-z0-9._/-]+", "-", bruto_branch).strip("-/") or "climo/entrega"
        passo(["git", "checkout", "-B", branch_alvo], "git checkout branch PR")

    passo(["git", "add", "-A"], "git add")
    segredos = _varrer_segredos_staged(projeto)
    if segredos:
        raise CodeEngineError(
            "Publicação bloqueada: possível segredo nos arquivos preparados:\n- "
            + "\n- ".join(segredos)
            + "\nRemova os arquivos/credenciais e tente novamente."
        )

    codigo, _ = _run(["git", "diff", "--cached", "--quiet"], projeto)
    if codigo == 0:
        operacoes.append("(nada novo para commitar)")
    else:
        passo(["git", "commit", "-m", "feat: entrega inicial gerada pelo Climo"], "git commit")

    # gh instalado e autenticado?
    codigo, saida = _run(["gh", "--version"], projeto, timeout=30)
    if codigo != 0:
        raise CodeEngineError(
            "GitHub CLI (gh) não encontrado. Instale e autentique:\n"
            "  winget install --id GitHub.cli\n"
            "  gh auth login\n"
            "O repositório local já está commitado e pronto para publicar depois.\n\n"
            + "\n".join(operacoes)
        )

    codigo, saida = _run(["gh", "auth", "status"], projeto, timeout=30)
    if codigo != 0:
        raise CodeEngineError(
            "gh não está autenticado. Rode 'gh auth login' e tente novamente.\n\n" + saida
        )

    visibilidade = "--public" if publico else "--private"
    codigo, remoto = _run(["git", "remote", "get-url", "origin"], projeto, timeout=30)
    remoto_existe = codigo == 0
    if remoto_existe:
        remoto = remoto.strip()
        if "github.com" not in remoto.lower():
            raise CodeEngineError(
                f"O remoto 'origin' não aponta para o GitHub: {remoto}. "
                "Remova/ajuste o remoto antes de publicar."
            )
        nome_remoto = remoto.rstrip("/").split("/")[-1].removesuffix(".git")
        if nome_repo and nome_remoto.lower() != nome_repo.lower():
            raise CodeEngineError(
                f"O remoto 'origin' aponta para '{nome_remoto}', diferente de "
                f"nome_repo='{nome_repo}'. Ajuste o remoto ou o nome do repositório."
            )

    if modo == "commit_e_push":
        if not remoto_existe:
            raise CodeEngineError("modo_git='commit_e_push' exige um remoto 'origin' já configurado.")
        passo(["git", "push", "-u", "origin", "HEAD"], "git push")
    elif modo == "pr":
        if not remoto_existe:
            raise CodeEngineError("modo_git='pr' exige um remoto 'origin' já configurado para abrir Pull Request.")
        passo(["git", "push", "-u", "origin", branch_alvo], "git push branch")
        titulo_pr = pr_titulo or f"feat: {nome_repo or projeto.name} (Climo)"
        corpo_pr = pr_corpo or "Alterações implementadas e verificadas automaticamente pelo Climo."
        passo(
            ["gh", "pr", "create", "--head", branch_alvo, "--title", titulo_pr, "--body", corpo_pr],
            "gh pr create",
        )
    elif remoto_existe:
        passo(["git", "push", "-u", "origin", "HEAD"], "git push")
    else:
        passo(
            ["gh", "repo", "create", nome_repo, visibilidade, "--source=.", "--remote=origin", "--push"],
            "gh repo create",
        )

    return "\n\n".join(operacoes)


# --------------------------------------------------------------------------- #
# Entrada principal
# --------------------------------------------------------------------------- #

def rodar_harness_desenvolvimento(
    instrucao: str,
    config: Config,
    *,
    modelo: str = "deepseek-api",
    pasta_projeto: str,
    usar_rea: bool = False,
    publicar_git: bool = False,
    nome_repo: str = "",
    timeout_s: int | None = None,
    dry_run: bool = False,
    llm: Any = None,
    backend_codigo: str = "auto",
    modo_git: str = "auto",
    branch_pr: str = "",
    max_code_steps: int = 0,
    publico: bool = False,
    deadline: float | None = None,
) -> str:
    """Executa uma tarefa de desenvolvimento via Motor Nativo Multi-LLM ou ``dsh``."""
    destino = destino_do_projeto(pasta_projeto, config)
    backend_efetivo = resolver_backend_codigo(backend_codigo, modelo, config)

    if dry_run:
        return (
            "[DRY-RUN] Tarefa de código não executada.\n"
            f"Projeto: {destino}\n"
            f"Backend: {backend_efetivo} (solicitado={backend_codigo})\n"
            f"Modelo: {modelo}\n"
            f"Usar REA: {usar_rea}\n"
            f"Publicar no GitHub: {publicar_git} ({nome_repo or pasta_projeto}, modo_git={modo_git})\n"
            f"DSH: {config.dsh_cmd or '(não configurado)'}\n"
            f"Permissão: {_permission_mode_efetivo(config)}\n\n"
            f"Prompt que seria enviado:\n{instrucao[:2000]}"
        )

    destino.mkdir(parents=True, exist_ok=True)
    prompt = _montar_prompt(
        instrucao, config, usar_rea=usar_rea, publicar_git=publicar_git, nome_repo=nome_repo
    )
    timeout = timeout_s or config.dsh_timeout_s
    prazo = deadline if deadline is not None else (time.monotonic() + timeout if timeout else None)

    if backend_efetivo == "native":
        from .native_coder import (
            NativeCoderError,
            NativeCoderTimeout,
            formatar_relatorio_nativo,
            rodar_codigo_nativo,
        )

        steps = max_code_steps or getattr(config, "max_code_steps", 20) or 20
        try:
            res_nativo = rodar_codigo_nativo(
                prompt,
                destino,
                config,
                llm=llm,
                modelo=modelo,
                max_code_steps=steps,
                deadline=prazo,
            )
        except NativeCoderTimeout as exc:
            raise CodeEngineTimeout(str(exc), saida=exc.saida) from exc
        except NativeCoderError as exc:
            raise CodeEngineError(str(exc)) from exc

        partes = [formatar_relatorio_nativo(res_nativo, destino)]
    else:
        codigo, stdout, stderr, estourou = _executar_dsh(prompt, destino, config, timeout)

        partes = [
            f"PROJETO: {destino}",
            f"MOTOR: dsh | DSH EXIT CODE: {codigo}" + (" (TIMEOUT)" if estourou else ""),
        ]
        if stdout.strip():
            partes.append("RESPOSTA DO AGENTE:\n" + stdout.strip())
        if stderr.strip():
            partes.append("DIAGNÓSTICO (stderr):\n" + stderr.strip()[-4000:])

        arquivos = sorted(
            str(p.relative_to(destino)) for p in destino.rglob("*") if p.is_file() and ".git" not in p.parts
        )
        partes.append(f"ARQUIVOS NO PROJETO ({len(arquivos)}):\n" + "\n".join(arquivos[:80]))

        if estourou:
            raise CodeEngineTimeout(
                f"O motor de código excedeu o prazo de {timeout}s.",
                saida="\n\n".join(partes),
            )

        if codigo != 0 and not arquivos:
            raise CodeEngineError(
                "O agente de código falhou sem produzir arquivos.\n\n" + "\n\n".join(partes)
            )

    if publicar_git:
        try:
            log_git = publicar_no_github(
                destino,
                nome_repo or pasta_projeto,
                config,
                publico=publico,
                modo_git=modo_git,
                branch_pr=branch_pr,
            )
            partes.append("PUBLICAÇÃO GITHUB:\n" + log_git)
        except CodeEngineError as exc:
            partes.append("PUBLICAÇÃO GITHUB FALHOU:\n" + str(exc))

    return "\n\n".join(partes)
