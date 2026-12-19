"""Motor Nativo de Código Autônomo Multi-LLM (Camada 4 — Fase 4).

Executa o ciclo completo de engenharia de software em Python puro usando
``LLMClient`` (DeepSeek Reasoner/API, Gemini Pro/Flash ou Ollama local), sem
depender do binário externo ``dsh``:

    list_files -> read_file -> write_file / patch_file -> run_project_command -> finish_project

Todas as operações de arquivo e comando são estritamente confinadas a
``pasta_projeto`` com validação contra path traversal e command injection.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import Config
from ..llm import LLMClient, LLMError, LLMTimeout, get_client
from ..logging_setup import get_logger
from ..security import is_within, modo_restrito
from ..token_optimizer import obter_telemetria

log = get_logger("task.native_coder")


class NativeCoderError(RuntimeError):
    """Falha controlada no motor nativo de código."""

    status = "ERRO"


class NativeCoderTimeout(NativeCoderError):
    """O motor nativo excedeu o prazo configurado."""

    status = "TIMEOUT"

    def __init__(self, mensagem: str, *, saida: str = "") -> None:
        super().__init__(mensagem)
        self.saida = saida


# --------------------------------------------------------------------------- #
# Segurança de filesystem e execução de comandos do projeto
# --------------------------------------------------------------------------- #

_IGNORAR_DIRS = frozenset(
    {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
)

_METACHARS_COMANDO = re.compile(r"[;&|`$><\n\r\x00]")

_EXECUTAVEIS_PERMITIDOS = frozenset(
    {
        "python",
        "python3",
        "py",
        "pytest",
        "ruff",
        "mypy",
        "flake8",
        "black",
        "pip",
        "pip3",
        "uv",
        "npm",
        "npx",
        "node",
        "tsc",
        "eslint",
        "vitest",
        "jest",
        "pnpm",
        "yarn",
        "go",
        "cargo",
        "dotnet",
    }
)

_COMANDOS_PERIGOSOS = re.compile(
    r"(?:^|\s)(?:rm\s+-rf|del\s+/[sqf]|rmdir\s+/s|format\s+|mkfs|shutdown|reboot|"
    r"reg\s+(?:add|delete)|schtasks|powershell|pwsh|cmd(?:\.exe)?\s+/c|"
    r"invoke-expression|iex\b|curl\b|wget\b)",
    re.IGNORECASE,
)

_FLAGS_PROIBIDAS = frozenset({"-enc", "-encodedcommand", "--no-preserve-root", "-rf", "/s", "/q"})


def _resolver_caminho_projeto(projeto: Path, rel_path: str) -> Path:
    """Resolve ``rel_path`` garantindo confinamento estrito dentro de ``projeto``."""
    raiz = projeto.resolve(strict=False)
    bruto = (rel_path or "").strip().replace("\\", "/")
    if not bruto or bruto in {".", "./"}:
        return raiz

    candidato = Path(bruto)
    if candidato.is_absolute():
        raise NativeCoderError(
            f"Caminho absoluto fora do contrato de ferramenta bloqueado: {rel_path!r}. Use caminho relativo ao projeto."
        )
    if "\x00" in bruto or ".." in Path(bruto).parts:
        raise NativeCoderError(f"Path traversal bloqueado em {rel_path!r}: não saia da pasta do projeto.")

    alvo = (raiz / candidato).resolve(strict=False)
    if not is_within(alvo, [raiz]):
        raise NativeCoderError(f"Caminho fora do projeto bloqueado: {rel_path!r} -> {alvo}")
    return alvo


def _validar_comando_projeto(comando: str, projeto: Path) -> list[str]:
    """Valida e tokeniza comando de build/teste/lint sem shell injection."""
    texto = (comando or "").strip()
    if not texto:
        raise NativeCoderError("Comando vazio em run_project_command.")
    if _METACHARS_COMANDO.search(texto):
        raise NativeCoderError(
            f"Comando recusado por conter metacaracteres de shell (&, |, ;, $, `, >, <): {texto!r}"
        )
    if _COMANDOS_PERIGOSOS.search(texto):
        raise NativeCoderError(f"Comando recusado por política de segurança: {texto!r}")

    try:
        tokens = shlex.split(texto, posix=(os.name != "nt"))
    except ValueError as exc:
        raise NativeCoderError(f"Sintaxe inválida no comando {texto!r}: {exc}") from exc

    if not tokens:
        raise NativeCoderError("Comando vazio após análise.")

    exe_bruto = tokens[0].strip("\"'")
    exe_nome = Path(exe_bruto).name.lower()
    if exe_nome.endswith(".exe") or exe_nome.endswith(".cmd") or exe_nome.endswith(".bat"):
        exe_base = exe_nome.rsplit(".", 1)[0]
    else:
        exe_base = exe_nome

    if exe_base not in _EXECUTAVEIS_PERMITIDOS:
        raise NativeCoderError(
            f"Executável '{exe_bruto}' não permitido em run_project_command. "
            f"Permitidos: {', '.join(sorted(_EXECUTAVEIS_PERMITIDOS))}."
        )

    for arg in tokens[1:]:
        arg_limpo = arg.strip("\"'")
        if arg_limpo.lower() in _FLAGS_PROIBIDAS:
            raise NativeCoderError(f"Flag bloqueada no comando do projeto: {arg!r}")
        if ".." in Path(arg_limpo.replace("\\", "/")).parts:
            raise NativeCoderError(f"Path traversal bloqueado no argumento do comando: {arg!r}")
        if Path(arg_limpo).is_absolute() and not is_within(Path(arg_limpo), [projeto.resolve(strict=False)]):
            raise NativeCoderError(f"Caminho absoluto fora do projeto bloqueado no comando: {arg!r}")

    # Garante execução no mesmo interpretador Python do ambiente
    if exe_base in {"python", "python3", "py"}:
        tokens[0] = sys.executable
    elif exe_base == "pytest":
        tokens = [sys.executable, "-m", "pytest", *tokens[1:]]
    elif exe_base == "ruff":
        tokens = [sys.executable, "-m", "ruff", *tokens[1:]]

    return tokens


def _kill_tree(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
    else:  # pragma: no cover
        import signal

        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except OSError:
            pass


# --------------------------------------------------------------------------- #
# Execução segura de ferramentas e checagem automática
# --------------------------------------------------------------------------- #

def _projeto_tem_testes_ou_build(projeto: Path) -> bool:
    """Detecta se o projeto já possui suíte de testes ou manifesto de build."""
    if (projeto / "package.json").exists() or (projeto / "pyproject.toml").exists():
        return True
    if any(projeto.rglob("test_*.py")) or any(projeto.rglob("*_test.py")):
        return True
    if (projeto / "tests").is_dir():
        return True
    return False


def _checagem_sintatica_automatica(projeto: Path) -> tuple[bool, str]:
    """Executa ``py_compile`` / ``node --check`` nos arquivos fonte quando aplicável."""
    py_files = [
        p for p in sorted(projeto.rglob("*.py"))
        if not any(part in _IGNORAR_DIRS for part in p.relative_to(projeto).parts)
    ]
    js_files = [
        p for p in sorted(projeto.rglob("*.js"))
        if not any(part in _IGNORAR_DIRS for part in p.relative_to(projeto).parts)
    ]

    detalhes: list[str] = []
    if py_files:
        cmd = [sys.executable, "-m", "py_compile", *[str(p) for p in py_files[:60]]]
        proc = subprocess.run(
            cmd,
            cwd=str(projeto),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            return False, f"py_compile falhou:\n{err[:2000]}"
        detalhes.append(f"py_compile OK ({len(py_files)} arquivo(s))")

    if js_files:
        import shutil

        if shutil.which("node"):
            for js in js_files[:30]:
                proc = subprocess.run(
                    ["node", "--check", str(js)],
                    cwd=str(projeto),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=30,
                    check=False,
                )
                if proc.returncode != 0:
                    err = (proc.stderr or proc.stdout or "").strip()
                    return False, f"node --check falhou em {js.name}:\n{err[:1500]}"
            detalhes.append(f"node --check OK ({len(js_files)} arquivo(s))")

    if not detalhes:
        return True, "nenhum arquivo .py/.js para compilação sintática"
    return True, "; ".join(detalhes)


@dataclass(slots=True)
class ResultadoCodigoNativo:
    """Resultado completo do ciclo de engenharia do motor nativo."""

    sucesso: bool
    modelo: str
    iteracoes: int
    sumario: str
    arquivos_alterados: list[str] = field(default_factory=list)
    comandos_executados: list[dict[str, Any]] = field(default_factory=list)
    tokens: dict[str, Any] = field(default_factory=dict)


class NativeCoderAgent:
    """Agente de engenharia em Python puro com loop Observe -> Act -> Verify."""

    def __init__(self, projeto: Path, config: Config, llm: LLMClient | None = None) -> None:
        self.projeto = projeto.resolve(strict=False)
        self.config = config
        self.llm = llm or get_client(config)
        self.arquivos_alterados: list[str] = []
        self.comandos_executados: list[dict[str, Any]] = []
        self._verificado_apos_ultima_edicao = False
        self._verificacoes_aprovadas = 0

    # -- Ferramentas expostas ao LLM ---------------------------------------

    def list_files(self, subpath: str = "") -> str:
        alvo = _resolver_caminho_projeto(self.projeto, subpath)
        if not alvo.exists():
            return f"(pasta inexistente: {subpath or '.'})"
        if alvo.is_file():
            return str(alvo.relative_to(self.projeto)).replace("\\", "/")

        itens: list[str] = []
        for p in sorted(alvo.rglob("*")):
            rel = p.relative_to(self.projeto)
            if any(part in _IGNORAR_DIRS for part in rel.parts):
                continue
            if p.is_file():
                itens.append(str(rel).replace("\\", "/"))
            if len(itens) >= 200:
                itens.append("... (truncado em 200 arquivos)")
                break
        return "\n".join(itens) if itens else "(pasta vazia)"

    def read_file(self, path: str, start_line: int = 1, end_line: int = 250) -> str:
        alvo = _resolver_caminho_projeto(self.projeto, path)
        if not alvo.exists() or not alvo.is_file():
            raise NativeCoderError(f"Arquivo não encontrado para leitura: {path}")
        linhas = alvo.read_text(encoding="utf-8", errors="replace").splitlines()
        ini = max(1, int(start_line or 1))
        fim = max(ini, min(len(linhas), int(end_line or (ini + 249))))
        recorte = [f"{idx}: {linhas[idx - 1]}" for idx in range(ini, fim + 1)]
        if fim < len(linhas):
            recorte.append(f"... ({len(linhas) - fim} linha(s) restante(s))")
        return "\n".join(recorte) if recorte else "(arquivo vazio)"

    def write_file(self, path: str, content: str) -> str:
        alvo = _resolver_caminho_projeto(self.projeto, path)
        alvo.parent.mkdir(parents=True, exist_ok=True)
        texto = content if isinstance(content, str) else str(content or "")
        alvo.write_text(texto, encoding="utf-8")
        rel = str(alvo.relative_to(self.projeto)).replace("\\", "/")
        if rel not in self.arquivos_alterados:
            self.arquivos_alterados.append(rel)
        self._verificado_apos_ultima_edicao = False
        return f"Arquivo gravado: {rel} ({len(texto)} chars)"

    def patch_file(self, path: str, old_text: str, new_text: str) -> str:
        alvo = _resolver_caminho_projeto(self.projeto, path)
        if not alvo.exists() or not alvo.is_file():
            raise NativeCoderError(f"Arquivo não encontrado para patch: {path}")
        if not old_text:
            raise NativeCoderError("'old_text' obrigatório em patch_file.")
        conteudo = alvo.read_text(encoding="utf-8", errors="replace")
        ocorrencias = conteudo.count(old_text)
        if ocorrencias == 0:
            raise NativeCoderError(
                f"Trecho 'old_text' não encontrado em {path}. Leia o arquivo com read_file antes de corrigir."
            )
        if ocorrencias > 1:
            raise NativeCoderError(
                f"Trecho 'old_text' aparece {ocorrencias} vezes em {path}; forneça mais contexto."
            )
        atualizado = conteudo.replace(old_text, new_text, 1)
        alvo.write_text(atualizado, encoding="utf-8")
        rel = str(alvo.relative_to(self.projeto)).replace("\\", "/")
        if rel not in self.arquivos_alterados:
            self.arquivos_alterados.append(rel)
        self._verificado_apos_ultima_edicao = False
        return f"Patch aplicado em {rel}."

    def run_project_command(self, command: str, *, timeout_s: int = 120) -> dict[str, Any]:
        args = _validar_comando_projeto(command, self.projeto)
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() in {"PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "TEMP", "TMP", "VIRTUAL_ENV", "NODE_ENV"}
        }
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONDONTWRITEBYTECODE"] = "1"

        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        inicio = time.monotonic()
        proc = subprocess.Popen(  # noqa: S603 - executável e args validados por _validar_comando_projeto
            args,
            cwd=str(self.projeto),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
        )
        estourou = False
        try:
            stdout, stderr = proc.communicate(timeout=max(5, int(timeout_s)))
        except subprocess.TimeoutExpired:
            estourou = True
            _kill_tree(proc.pid)
            try:
                stdout, stderr = proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                stdout, stderr = "", ""

        duracao = round(time.monotonic() - inicio, 2)
        codigo = -1 if estourou else int(proc.returncode or 0)
        registro = {
            "command": command,
            "exit_code": codigo,
            "duracao_s": duracao,
            "timeout": estourou,
            "stdout": (stdout or "")[-4000:],
            "stderr": (stderr or "")[-2000:],
        }
        self.comandos_executados.append(registro)
        if codigo == 0 and not estourou:
            self._verificado_apos_ultima_edicao = True
            self._verificacoes_aprovadas += 1
        else:
            self._verificado_apos_ultima_edicao = False
        return registro

    def finish_project(self, summary: str) -> tuple[bool, str]:
        """Aceita conclusão apenas após verificação real quando aplicável."""
        tem_suite = _projeto_tem_testes_ou_build(self.projeto)
        if tem_suite and not self._verificado_apos_ultima_edicao:
            return (
                False,
                "CONCLUSÃO BLOQUEADA: existem arquivos de teste/build ou edições ainda não "
                "verificadas. Execute 'run_project_command' (ex.: 'pytest' ou 'npm test') e "
                "garanta exit_code=0 antes de chamar finish_project.",
            )

        if not self._verificado_apos_ultima_edicao:
            ok_sintaxe, diag = _checagem_sintatica_automatica(self.projeto)
            if not ok_sintaxe:
                return (
                    False,
                    f"CONCLUSÃO BLOQUEADA na checagem sintática automática: {diag}",
                )
            self._verificado_apos_ultima_edicao = True
            self._verificacoes_aprovadas += 1
            return True, f"{summary.strip()} [checagem automática: {diag}]".strip()

        return True, (summary or "Projeto implementado e verificado.").strip()

    # -- Loop autônomo Multi-LLM -------------------------------------------

    def _candidatos_modelo(self, preferred_model: str) -> list[str]:
        pref = (preferred_model or "").strip().lower()
        ordem: list[str] = []
        primario = self.llm.select_route("coder", preferred_model=pref)
        if primario:
            ordem.append(primario)
        for cand in ("deepseek-reasoner", "deepseek-api", "gemini-pro", "gemini-flash", "deepseek-local"):
            if cand not in ordem:
                try:
                    rota = self.llm.route(cand)
                    if rota.provider == "ollama":
                        if self.llm.ollama_available():
                            ordem.append(cand)
                    elif rota.api_key:
                        ordem.append(cand)
                except Exception:  # noqa: BLE001
                    continue
        return ordem or [primario or "deepseek-api"]

    def _chamar_llm_com_fallback(
        self,
        prompt: str,
        *,
        sistema: str,
        modelos: Sequence[str],
        deadline: float | None,
    ) -> tuple[dict[str, Any], str]:
        ultimo_erro: Exception | None = None
        for idx, chave in enumerate(modelos):
            if deadline is not None and time.monotonic() >= deadline:
                raise NativeCoderTimeout("Prazo esgotado durante decisão do motor nativo de código.")
            try:
                dados = self.llm.complete_json(
                    prompt,
                    sistema=sistema,
                    chave=chave,
                    max_tokens=8192,
                    deadline=deadline,
                )
                if isinstance(dados, dict):
                    return dados, chave
            except LLMTimeout as exc:
                raise NativeCoderTimeout(str(exc)) from exc
            except LLMError as exc:
                ultimo_erro = exc
                log.warning("Modelo %s falhou no native_coder (%s); tentando fallback %d/%d.", chave, exc, idx + 1, len(modelos))
                continue
            except Exception as exc:  # noqa: BLE001
                ultimo_erro = exc
                continue
        raise NativeCoderError(f"Todos os modelos falharam no native_coder: {ultimo_erro}")

    def rodar(
        self,
        instrucao: str,
        *,
        modelo: str = "auto",
        max_code_steps: int = 20,
        deadline: float | None = None,
    ) -> ResultadoCodigoNativo:
        self.projeto.mkdir(parents=True, exist_ok=True)
        modelos = self._candidatos_modelo(modelo)
        modelo_usado = modelos[0]
        limite = max(2, min(50, int(max_code_steps or 20)))

        sistema = _SISTEMA_CODER_RESTRITO if modo_restrito() else _SISTEMA_CODER

        historico: list[str] = []
        arquivos_iniciais = self.list_files()
        sumario_final = ""
        concluiu = False

        for passo in range(1, limite + 1):
            if deadline is not None and time.monotonic() >= deadline:
                raise NativeCoderTimeout(
                    f"Prazo esgotado após {passo - 1} iteração(ões) no motor nativo de código."
                )

            prompt = (
                f"OBJETIVO DE ENGENHARIA:\n{instrucao.strip()}\n\n"
                f"ARQUIVOS INICIAIS DO PROJETO:\n{arquivos_iniciais}\n\n"
                f"HISTÓRICO DE FERRAMENTAS (passo {passo}/{limite}):\n"
                + ("\n\n".join(historico[-6:]) if historico else "(nenhuma ação executada ainda)")
            )

            decisao, modelo_usado = self._chamar_llm_com_fallback(
                prompt, sistema=sistema, modelos=modelos, deadline=deadline
            )
            tool = str(decisao.get("tool") or decisao.get("acao") or "").strip().lower()
            args = decisao.get("args") if isinstance(decisao.get("args"), Mapping) else decisao

            log.info("native_coder passo %d/%d [%s]: tool=%s", passo, limite, modelo_usado, tool)

            try:
                if tool == "list_files":
                    sub = str(args.get("subpath") or "")
                    obs = self.list_files(sub)
                    historico.append(f"[{passo}] list_files({sub!r}):\n{obs[:2000]}")
                elif tool == "read_file":
                    p = str(args.get("path") or "")
                    obs = self.read_file(
                        p,
                        start_line=int(args.get("start_line") or 1),
                        end_line=int(args.get("end_line") or 250),
                    )
                    historico.append(f"[{passo}] read_file({p!r}):\n{obs[:3000]}")
                elif tool == "write_file":
                    p = str(args.get("path") or "")
                    c = str(args.get("content") if args.get("content") is not None else "")
                    obs = self.write_file(p, c)
                    historico.append(f"[{passo}] write_file({p!r}) -> {obs}")
                elif tool == "patch_file":
                    p = str(args.get("path") or "")
                    obs = self.patch_file(
                        p,
                        str(args.get("old_text") or ""),
                        str(args.get("new_text") if args.get("new_text") is not None else ""),
                    )
                    historico.append(f"[{passo}] patch_file({p!r}) -> {obs}")
                elif tool == "run_project_command":
                    cmd = str(args.get("command") or "")
                    res_cmd = self.run_project_command(cmd, timeout_s=int(args.get("timeout_s") or 120))
                    saida_comb = (res_cmd["stdout"] + "\n" + res_cmd["stderr"]).strip()
                    historico.append(
                        f"[{passo}] run_project_command({cmd!r}) exit={res_cmd['exit_code']} ({res_cmd['duracao_s']}s):\n"
                        + (saida_comb[-2500:] or "(sem saída)")
                    )
                elif tool == "finish_project":
                    resumo = str(args.get("summary") or decisao.get("summary") or "Concluído.")
                    ok, msg_fim = self.finish_project(resumo)
                    if ok:
                        sumario_final = msg_fim
                        concluiu = True
                        historico.append(f"[{passo}] finish_project ACEITO: {msg_fim}")
                        break
                    historico.append(f"[{passo}] finish_project RECUSADO: {msg_fim}")
                else:
                    historico.append(
                        f"[{passo}] ERRO: ferramenta desconhecida {tool!r}. "
                        "Use: list_files, read_file, write_file, patch_file, run_project_command ou finish_project."
                    )
            except NativeCoderError as exc:
                historico.append(f"[{passo}] ERRO DE FERRAMENTA ({tool}): {exc}")

        if not concluiu:
            raise NativeCoderError(
                f"Motor nativo atingiu o limite de {limite} passo(s) sem concluir a verificação final.\n"
                + ("\n".join(historico[-3:]))
            )

        return ResultadoCodigoNativo(
            sucesso=True,
            modelo=modelo_usado,
            iteracoes=len(historico),
            sumario=sumario_final,
            arquivos_alterados=list(self.arquivos_alterados),
            comandos_executados=list(self.comandos_executados),
            tokens=obter_telemetria().resumo(),
        )


_SISTEMA_CODER = """Você é um Engenheiro de Software Sênior autônomo trabalhando dentro da pasta do projeto.

Responda APENAS com um objeto JSON válido escolhendo EXATAMENTE UMA ferramenta por passo:
{
  "thought": "breve raciocínio técnico",
  "tool": "list_files | read_file | write_file | patch_file | run_project_command | finish_project",
  "args": { ... }
}

Assinaturas de args:
- list_files: {"subpath": ""}
- read_file: {"path": "arquivo.py", "start_line": 1, "end_line": 250}
- write_file: {"path": "arquivo.py", "content": "..."}
- patch_file: {"path": "arquivo.py", "old_text": "...", "new_text": "..."}
- run_project_command: {"command": "pytest -q"}
- finish_project: {"summary": "resumo do que foi criado e testado"}

Regras críticas:
1. Sempre use caminhos relativos dentro do projeto (nunca '..' nem caminhos absolutos externos).
2. Antes de chamar finish_project, rode os testes/build reais (pytest, npm test, npm run build, python -m py_compile) com run_project_command e confirme exit_code=0.
3. Se um teste falhar, leia o traceback, leia o arquivo relevante com read_file e corrija com patch_file ou write_file antes de testar novamente.
"""

_SISTEMA_CODER_RESTRITO = (
    _SISTEMA_CODER
    + "\n[MODO RESTRITO]\nOperações estritamente confinadas ao diretório do projeto; apenas comandos de build/test/lint locais são permitidos."
)


def rodar_codigo_nativo(
    instrucao: str,
    projeto: Path,
    config: Config,
    llm: LLMClient | None = None,
    *,
    modelo: str = "auto",
    max_code_steps: int = 20,
    deadline: float | None = None,
) -> ResultadoCodigoNativo:
    """Ponto de entrada funcional para o motor nativo Multi-LLM."""
    agente = NativeCoderAgent(projeto, config, llm=llm)
    return agente.rodar(
        instrucao,
        modelo=modelo,
        max_code_steps=max_code_steps,
        deadline=deadline,
    )


def formatar_relatorio_nativo(resultado: ResultadoCodigoNativo, destino: Path) -> str:
    """Formata saída textual rica compatível com o relatório do ``Executor``."""
    partes = [
        f"PROJETO: {destino}",
        f"MOTOR: native_coder ({resultado.modelo}) | ITERAÇÕES: {resultado.iteracoes}",
        "RESPOSTA DO AGENTE:\n" + resultado.sumario,
    ]
    if resultado.arquivos_alterados:
        partes.append(
            f"ARQUIVOS ALTERADOS ({len(resultado.arquivos_alterados)}):\n"
            + "\n".join(resultado.arquivos_alterados[:80])
        )
    if resultado.comandos_executados:
        linhas_cmd = [
            f"- `{c['command']}` -> exit={c['exit_code']} ({c['duracao_s']}s)"
            for c in resultado.comandos_executados
        ]
        partes.append("VERIFICAÇÕES EXECUTADAS:\n" + "\n".join(linhas_cmd))

    arquivos = sorted(
        str(p.relative_to(destino)).replace("\\", "/")
        for p in destino.rglob("*")
        if p.is_file() and ".git" not in p.parts
    )
    partes.append(f"ARQUIVOS NO PROJETO ({len(arquivos)}):\n" + "\n".join(arquivos[:80]))
    return "\n\n".join(partes)
