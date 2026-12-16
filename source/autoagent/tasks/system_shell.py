"""Controle total do sistema operacional e da interface gráfica.

Tipo de tarefa ``system_shell``. Duas capacidades combináveis:

1. ``comando`` — string ou lista de strings executada via
   ``powershell.exe -NoProfile -ExecutionPolicy Bypass -Command ...`` (ou ``cmd``
   / ``pwsh``). Retorna ``stdout``, ``stderr`` e ``exit_code`` completos.
2. ``gui_actions`` — lista sequencial de ações de GUI com ``pyautogui`` e
   ``pyperclip``: clicar em coordenadas ou em imagem, digitar, colar, atalhos
   (``win+r``, ``alt+tab``, ``ctrl+v``), rolar, arrastar, focar janela, abrir e
   encerrar processos.

Notas de operação (importantes na prática):

* Roda com os privilégios do usuário atual. Comandos que exigem elevação (UAC)
  vão falhar ou abrir um prompt — para isso use ``executar`` apontando para um
  atalho elevado, ou agende via ``schtasks``.
* ``pyautogui`` precisa de uma sessão interativa desbloqueada. Se o
  ``watcher.py`` rodar como serviço/sessão 0, o mouse/teclado não respondem.
* Exit code != 0 **não** gera retentativa automática: o comando já produziu
  efeitos colaterais, repetir poderia duplicá-los. O código aparece no relatório.
"""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ..config import Config
from ..logging_setup import get_logger
from ..security import expandir_caminho, modo_restrito

log = get_logger("task.system_shell")


class SystemShellError(RuntimeError):
    """Falha ao executar comando ou ação de GUI."""


class SystemShellTimeout(SystemShellError):
    """Comando ou etapa excedeu o prazo. Não deve ser repetido automaticamente."""

    status = "TIMEOUT"

    def __init__(self, mensagem: str, *, saida: str = "", artefatos: list[str] | None = None) -> None:
        super().__init__(mensagem)
        self.saida = saida
        self.artefatos = artefatos or []


class SystemShellCommandError(SystemShellError):
    """O comando rodou e terminou com código de saída diferente de zero."""

    status = "ERRO"

    def __init__(self, mensagem: str, *, saida: str = "", artefatos: list[str] | None = None) -> None:
        super().__init__(mensagem)
        self.saida = saida
        self.artefatos = artefatos or []


# --------------------------------------------------------------------------- #
# Comandos
# --------------------------------------------------------------------------- #

_SHELLS_EXE = {
    "powershell": "powershell.exe",
    "pwsh": "pwsh.exe",
    "cmd": "cmd.exe",
}

# Força UTF-8 na saída do PowerShell (sem isso, acentos viram lixo no pipe).
_PREFIXO_PS = (
    "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
    "$OutputEncoding=[System.Text.Encoding]::UTF8;"
    "$ProgressPreference='SilentlyContinue';"
)


def _montar_comando(script: str, shell: str) -> list[str]:
    shell = (shell or "powershell").lower()

    if shell == "cmd":
        return ["cmd.exe", "/d", "/s", "/c", script]

    exe = _SHELLS_EXE.get(shell)
    if exe is None:
        raise SystemShellError(f"Shell não suportado: {shell!r}. Use powershell, pwsh ou cmd.")

    if shell == "pwsh" and not _existe_no_path("pwsh.exe"):
        raise SystemShellError(
            "PowerShell 7 (pwsh.exe) não está instalado. Use shell='powershell' "
            "ou instale com: winget install --id Microsoft.PowerShell"
        )

    return [
        exe,
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        _PREFIXO_PS + script,
    ]


def _existe_no_path(nome: str) -> bool:
    import shutil

    return shutil.which(nome) is not None


def _kill_tree(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
    else:  # pragma: no cover
        import signal

        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except OSError:
            pass


def rodar_comando(
    script: str,
    *,
    shell: str = "powershell",
    cwd: str | Path | None = None,
    timeout: int = 300,
    forcar_utf8: bool = True,
) -> dict[str, Any]:
    """Executa um comando e devolve ``stdout``/``stderr``/``exit_code``.

    Levanta ``SystemShellError`` apenas quando o processo não pôde ser iniciado
    ou estourou o timeout — código de saída diferente de zero é resultado
    normal e vem no dicionário.
    """
    if not script or not script.strip():
        raise SystemShellError("Comando vazio.")

    diretorio: Path | None = None
    if cwd:
        diretorio = expandir_caminho(str(cwd))
        if not diretorio.is_dir():
            raise SystemShellError(f"Diretório de trabalho inexistente: {diretorio}")

    args = _montar_comando(script, shell)
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("COMSPEC", r"C:\Windows\System32\cmd.exe")

    inicio = time.time()
    log.info("system_shell: %s (%s, timeout=%ss)", script.splitlines()[0][:120], shell, timeout)

    try:
        proc = subprocess.Popen(
            args,
            cwd=str(diretorio) if diretorio else None,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8" if forcar_utf8 else None,
            errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except OSError as exc:
        raise SystemShellError(f"Falha ao iniciar {args[0]}: {exc}") from exc

    estourou = False
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc.pid)
        try:
            stdout, stderr = proc.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            # Descendente ainda segura os pipes: não deixa o worker preso.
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
        stderr = (stderr or "") + f"\n[Climo] Timeout de {timeout}s: processo encerrado."

    duracao = round(time.time() - inicio, 2)
    resultado = {
        "shell": shell,
        "comando": script,
        "cwd": str(diretorio) if diretorio else os.getcwd(),
        "stdout": (stdout or "").rstrip(),
        "stderr": (stderr or "").rstrip(),
        "exit_code": proc.returncode if proc.returncode is not None else -1,
        "duracao_s": duracao,
        "timeout": estourou,
    }
    log.info(
        "system_shell: exit=%s em %ss (stdout=%d chars)",
        resultado["exit_code"], duracao, len(resultado["stdout"]),
    )
    return resultado


# --------------------------------------------------------------------------- #
# GUI
# --------------------------------------------------------------------------- #

def _pyautogui(config: Config):
    """Importa e configura o pyautogui (import tardio: o sistema roda sem ele)."""
    from ..coordinates import ensure_dpi_awareness

    ensure_dpi_awareness()
    try:
        import pyautogui
    except ImportError as exc:  # pragma: no cover
        raise SystemShellError(
            "pyautogui não instalado. Rode: "
            r".\venv\Scripts\python.exe -m pip install pyautogui pyperclip"
        ) from exc
    except Exception as exc:  # noqa: BLE001 - telas inexistentes em sessão 0
        raise SystemShellError(
            "pyautogui não conseguiu acessar a área de trabalho interativa "
            f"({type(exc).__name__}: {exc}). Execute o watcher na sessão do usuário "
            "logado (não como serviço)."
        ) from exc

    pyautogui.FAILSAFE = bool(config.gui_failsafe)
    pyautogui.PAUSE = 0.05
    return pyautogui


def _ajustar_xy_tela(x: int | float, y: int | float, acao: dict[str, Any] | None = None) -> tuple[int, int]:
    """Converte região relativa (se informada) e limita às bordas virtuais."""
    try:
        from ..coordinates import get_screen_geometry

        geom = get_screen_geometry()
        regiao = (acao or {}).get("regiao")
        if regiao is not None:
            return geom.to_screen_xy(
                x,
                y,
                region=regiao,
                scale_from_image=float((acao or {}).get("escala_imagem") or 1.0),
            )
        return geom.clamp_to_screen(x, y)
    except Exception:  # noqa: BLE001 - fallback seguro em testes/headless
        return int(round(float(x))), int(round(float(y)))


def _pyperclip():
    try:
        import pyperclip

        return pyperclip
    except ImportError as exc:  # pragma: no cover
        raise SystemShellError(
            "pyperclip não instalado. Rode: pip install pyperclip pyautogui"
        ) from exc


@dataclass(slots=True)
class ResultadoAcao:
    indice: int
    acao: str
    ok: bool
    detalhe: str
    artefato: str = ""

    def linha(self) -> str:
        marca = "ok " if self.ok else "ERRO"
        texto = f"{self.indice:02d}. [{marca}] {self.acao}: {self.detalhe}"
        return texto


# -- helpers de imagem -------------------------------------------------------

def _resolver_imagem(valor: str, config: Config) -> Path:
    """Aceita caminho absoluto, relativo ao projeto ou só o nome em logs/imagens."""
    if not valor:
        raise SystemShellError("Caminho de imagem não informado.")

    candidato = expandir_caminho(valor)
    if candidato.exists():
        return candidato

    alternativas = [
        config.base_dir / valor,
        config.logs_dir / "imagens" / valor,
        config.logs_dir / valor,
    ]
    for alternativa in alternativas:
        if alternativa.exists():
            return alternativa

    raise SystemShellError(f"Imagem não encontrada: {valor}")


def _localizar_imagem(pyautogui, imagem: Path, confidence: float, timeout_s: float):
    """Espera a imagem aparecer na tela e devolve o centro (ou ``None``)."""
    fim = time.time() + max(0.1, timeout_s)
    ultimo_erro: Exception | None = None
    while time.time() < fim:
        try:
            caixa = pyautogui.locateOnScreen(str(imagem), confidence=confidence)
        except Exception as exc:  # noqa: BLE001 - opencv ausente cai no fallback abaixo
            ultimo_erro = exc
            try:
                caixa = pyautogui.locateOnScreen(str(imagem))
            except Exception as exc2:  # noqa: BLE001
                raise SystemShellError(
                    "Falha ao procurar imagem na tela. Instale o OpenCV para usar "
                    f"'confidence': pip install opencv-python-headless ({exc2})"
                ) from exc2
        if caixa is not None:
            try:
                return pyautogui.center(caixa)
            except Exception:  # noqa: BLE001
                return caixa
        time.sleep(0.5)

    if ultimo_erro is not None:
        log.debug("locateOnScreen com confidence falhou: %s", ultimo_erro)
    return None


def _focar_janela(titulo: str) -> str:
    """Ativa a janela cujo título casa (parcial) usando WScript.Shell.AppActivate."""
    titulo_escapado = titulo.replace("'", "''")
    script = (
        "$sh = New-Object -ComObject WScript.Shell; "
        f"if ($sh.AppActivate('{titulo_escapado}')) {{ 'ativada' }} else {{ 'nao_encontrada' }}"
    )
    resultado = rodar_comando(script, timeout=30)
    if "ativada" not in resultado["stdout"].lower():
        raise SystemShellError(
            f"Janela não encontrada para o título {titulo!r}. "
            "Use um trecho exato do título que aparece na barra de tarefas."
        )
    return f"janela '{titulo}' ativada"


def _screenshot(pyautogui, config: Config, ordem_id: str, indice: int, caminho: str = "") -> Path:
    if caminho:
        destino = expandir_caminho(caminho)
        destino.parent.mkdir(parents=True, exist_ok=True)
    else:
        pasta = config.logs_dir / "screenshots"
        pasta.mkdir(parents=True, exist_ok=True)
        destino = pasta / f"{ordem_id}_gui_{indice:02d}_{datetime.now():%H%M%S}.png"
    pyautogui.screenshot(str(destino))
    return destino


# -- executor de ações -------------------------------------------------------

def executar_gui_actions(
    acoes: list[dict[str, Any]],
    config: Config,
    *,
    ordem_id: str = "manual",
    dry_run: bool = False,
) -> list[ResultadoAcao]:
    """Executa as ações em sequência. Para na primeira que falhar."""
    resultados: list[ResultadoAcao] = []

    if dry_run:
        for i, acao in enumerate(acoes, start=1):
            resultados.append(
                ResultadoAcao(i, str(acao.get("acao", "?")), True, "[dry-run] não executada")
            )
        return resultados

    pyautogui = _pyautogui(config)

    for i, acao in enumerate(acoes, start=1):
        nome = str(acao.get("acao") or "").strip().lower()
        try:
            detalhe, artefato = _executar_uma(pyautogui, config, nome, acao, ordem_id, i)
            resultados.append(ResultadoAcao(i, nome, True, detalhe, artefato))
            log.info("GUI %02d %s -> %s", i, nome, detalhe)
        except Exception as exc:  # noqa: BLE001 - embrulha tudo com contexto
            mensagem = f"ação {i} ({nome!r}) falhou: {type(exc).__name__}: {exc}"
            resultados.append(ResultadoAcao(i, nome, False, str(exc)))
            log.error("GUI %s", mensagem)
            raise SystemShellError(
                mensagem
                + "\n\nAções executadas até aqui:\n"
                + "\n".join(r.linha() for r in resultados)
            ) from exc

    return resultados


def _executar_uma(
    pyautogui,
    config: Config,
    nome: str,
    acao: dict[str, Any],
    ordem_id: str,
    indice: int,
) -> tuple[str, str]:
    """Executa uma ação e devolve (detalhe, caminho_de_artefato)."""

    # -- mouse ------------------------------------------------------------
    if nome in {"click", "clicar", "double_click", "duplo_clique", "right_click"}:
        if "x" not in acao or "y" not in acao:
            raise SystemShellError("'x' e 'y' são obrigatórios para clicar por coordenada.")
        x, y = _ajustar_xy_tela(acao["x"], acao["y"], acao)
        botao = str(acao.get("botao") or ("right" if nome == "right_click" else "left"))
        cliques = 2 if nome in {"double_click", "duplo_clique"} else int(acao.get("cliques") or 1)
        intervalo = float(acao.get("intervalo") or 0.1)
        pyautogui.click(x=x, y=y, clicks=cliques, interval=intervalo, button=botao)
        return f"clicou ({x},{y}) botão={botao} cliques={cliques}", ""

    if nome in {"mover", "hover", "hover_xy"}:
        x, y = _ajustar_xy_tela(acao["x"], acao["y"], acao)
        duracao = float(acao.get("duracao") or 0.2)
        pyautogui.moveTo(x, y, duration=duracao)
        return f"moveu para ({x},{y})", ""

    if nome == "arrastar":
        x1, y1 = _ajustar_xy_tela(acao["x1"], acao["y1"], acao)
        x2, y2 = _ajustar_xy_tela(acao["x2"], acao["y2"], acao)
        duracao = float(acao.get("duracao") or 0.4)
        pyautogui.moveTo(x1, y1)
        pyautogui.dragTo(x2, y2, duration=duracao, button=str(acao.get("botao") or "left"))
        return f"arrastou ({x1},{y1}) -> ({x2},{y2})", ""

    if nome == "rolar":
        quantidade = int(acao.get("quantidade") or acao.get("cliques") or -500)
        if "x" in acao and "y" in acao:
            rx, ry = _ajustar_xy_tela(acao["x"], acao["y"], acao)
            pyautogui.moveTo(rx, ry)
        pyautogui.scroll(quantidade)
        return f"rolou {quantidade}", ""

    # -- imagens ----------------------------------------------------------
    if nome in {"click_imagem", "clicar_imagem", "esperar_imagem", "posicao_imagem"}:
        imagem = _resolver_imagem(str(acao.get("imagem") or ""), config)
        confidence = float(acao.get("confidence") or 0.85)
        timeout_s = float(acao.get("timeout_s") or acao.get("timeout") or 20)

        ponto = _localizar_imagem(pyautogui, imagem, confidence, timeout_s)
        if ponto is None:
            raise SystemShellError(
                f"Imagem '{imagem.name}' não apareceu na tela em {timeout_s:.0f}s "
                f"(confidence={confidence})."
            )

        px, py = int(ponto.x), int(ponto.y)
        if nome == "posicao_imagem":
            return f"encontrada em ({px},{py})", ""
        if nome == "esperar_imagem":
            return f"apareceu em ({px},{py})", ""

        botao = str(acao.get("botao") or "left")
        pyautogui.click(x=px, y=py, button=botao)
        return f"clicou na imagem '{imagem.name}' em ({px},{py})", ""

    # -- teclado ----------------------------------------------------------
    if nome in {"digitar", "type", "escrever"}:
        texto = str(acao.get("texto") or acao.get("text") or "")
        if not texto:
            raise SystemShellError("'texto' vazio para a ação de digitar.")
        intervalo = float(acao.get("intervalo") or 0.02)
        pyautogui.write(texto, interval=intervalo)
        return f"digitou {len(texto)} caractere(s)", ""

    if nome == "colar":
        texto = str(acao.get("texto") or "")
        if not texto:
            raise SystemShellError("'texto' vazio para a ação de colar.")
        pyperclip = _pyperclip()
        pyperclip.copy(texto)
        pyautogui.hotkey("ctrl", "v")
        return f"colou {len(texto)} caractere(s) da área de transferência", ""

    if nome in {"atalho", "hotkey"}:
        teclas = acao.get("teclas") or acao.get("keys") or []
        if isinstance(teclas, str):
            teclas = [t for t in teclas.replace("+", " ").split() if t]
        if not teclas:
            raise SystemShellError("'teclas' vazio para a ação de atalho.")
        pyautogui.hotkey(*[str(t).lower() for t in teclas])
        return f"atalho {'+'.join(str(t) for t in teclas)}", ""

    if nome in {"pressionar", "press", "tecla"}:
        tecla = str(acao.get("tecla") or acao.get("key") or "").strip()
        if not tecla:
            raise SystemShellError("'tecla' vazia para a ação de pressionar.")
        repeticoes = int(acao.get("repeticoes") or 1)
        pyautogui.press(tecla.lower(), presses=repeticoes, interval=0.08)
        return f"pressionou {tecla} x{repeticoes}", ""

    # -- tempo / tela -----------------------------------------------------
    if nome in {"esperar", "sleep", "aguardar"}:
        segundos = float(acao.get("segundos") or acao.get("timeout") or 1)
        if segundos > 600:
            raise SystemShellError("Espera máxima permitida por ação: 600s.")
        time.sleep(segundos)
        return f"aguardou {segundos}s", ""

    if nome in {"screenshot", "captura"}:
        destino = _screenshot(pyautogui, config, ordem_id, indice, str(acao.get("caminho") or ""))
        return f"screenshot salvo em {destino}", str(destino)

    # -- janelas e processos ----------------------------------------------
    if nome in {"focar_janela", "focar", "ativar_janela"}:
        titulo = str(acao.get("titulo") or acao.get("janela") or "").strip()
        if not titulo:
            raise SystemShellError("'titulo' obrigatório para focar uma janela.")
        detalhe = _focar_janela(titulo)
        time.sleep(float(acao.get("espera") or 0.7))
        return detalhe, ""

    if nome in {"executar", "abrir_programa", "start"}:
        comando = str(acao.get("comando") or acao.get("programa") or "").strip()
        if not comando:
            raise SystemShellError("'comando' obrigatório para a ação de executar.")
        caminho = expandir_caminho(comando) if (os.sep in comando or "/" in comando) else None
        if caminho is not None and caminho.exists():
            subprocess.Popen([str(caminho), *[str(a) for a in acao.get("args") or []]])
        else:
            subprocess.Popen(
                ["cmd.exe", "/c", "start", "", comando],
                shell=False,
                creationflags=subprocess.CREATE_NEW_CONSOLE if os.name == "nt" else 0,
            )
        time.sleep(float(acao.get("espera") or 1.5))
        return f"iniciou {comando}", ""

    if nome in {"encerrar_processo", "matar_processo", "kill"}:
        alvo = str(acao.get("nome") or acao.get("processo") or "").strip()
        if not alvo:
            raise SystemShellError("'nome' do processo é obrigatório para encerrar.")
        if not alvo.lower().endswith(".exe"):
            alvo += ".exe"
        if any(sep in alvo for sep in ("/", "\\")):
            raise SystemShellError("'nome' deve ser apenas o nome do processo (sem caminho).")
        try:
            import psutil
        except ImportError as exc:  # pragma: no cover
            raise SystemShellError("psutil não instalado; não consigo encerrar processos.") from exc
        processos = []
        for processo in psutil.process_iter(["name"]):
            try:
                nome = (processo.info.get("name") or "").lower()
            except (psutil.Error, OSError):
                continue
            if nome == alvo.lower():
                processos.append(processo)
        if not processos:
            raise SystemShellError(f"Nenhum processo '{alvo}' em execução.")
        for processo in processos:
            try:
                processo.terminate()
            except psutil.Error:
                pass
        _, vivos = psutil.wait_procs(processos, timeout=5)
        for processo in vivos:
            try:
                processo.kill()
            except psutil.Error:
                pass
        psutil.wait_procs(vivos, timeout=3)
        return f"encerrou {alvo} ({len(processos)} processo(s))", ""

    raise SystemShellError(
        f"Ação de GUI desconhecida: {nome!r}. Suportadas: click, double_click, right_click, "
        "mover, arrastar, rolar, click_imagem, esperar_imagem, posicao_imagem, digitar, "
        "colar, atalho, pressionar, esperar, screenshot, focar_janela, executar, "
        "encerrar_processo."
    )


ACOES_SUPORTADAS = (
    "click", "double_click", "right_click", "mover", "arrastar", "rolar",
    "click_imagem", "esperar_imagem", "posicao_imagem",
    "digitar", "colar", "atalho", "pressionar",
    "esperar", "screenshot", "focar_janela", "executar", "encerrar_processo",
)


# --------------------------------------------------------------------------- #
# Entrada principal (chamada pelo executor)
# --------------------------------------------------------------------------- #

def rodar_system_shell(
    ordem,
    config: Config,
    *,
    timeout_s: int | None = None,
) -> tuple[str, list[str]]:
    """Executa ``comando`` e/ou ``gui_actions`` da ordem. Devolve (texto, artefatos)."""
    partes: list[str] = []
    artefatos: list[str] = []
    timeout = timeout_s or ordem.timeout_s or config.task_timeout_s

    if ordem.dry_run:
        blocos = ["[DRY-RUN] Nada foi executado."]
        if ordem.comando:
            blocos.append(f"Shell: {ordem.shell}\nCWD: {ordem.cwd or os.getcwd()}\n---\n{ordem.comando}")
        if ordem.gui_actions:
            blocos.append(f"Ações de GUI ({len(ordem.gui_actions)}):")
            for i, acao in enumerate(ordem.gui_actions, start=1):
                blocos.append(f"{i:02d}. {acao.get('acao')} {dict(acao)}")
        return "\n\n".join(blocos), artefatos

    if modo_restrito():
        raise SystemShellError(
            "SEGURANCA_RESTRITA=true: o tipo 'system_shell' (comandos e GUI livre) "
            "está desabilitado. Use 'script_local' com alvos cadastrados ou desligue "
            "o modo restrito conscientemente."
        )

    resultado_comando: dict[str, Any] | None = None
    if ordem.comando:
        resultado = rodar_comando(
            ordem.comando,
            shell=ordem.shell,
            cwd=ordem.cwd or None,
            timeout=timeout,
        )
        resultado_comando = resultado
        linhas = [
            "=== COMANDO ===",
            f"shell: {resultado['shell']}",
            f"cwd: {resultado['cwd']}",
            f"exit_code: {resultado['exit_code']}",
            f"duracao: {resultado['duracao_s']}s" + (" (TIMEOUT)" if resultado["timeout"] else ""),
            "",
            "--- STDOUT ---",
            resultado["stdout"] or "(vazio)",
        ]
        if resultado["stderr"]:
            linhas += ["", "--- STDERR ---", resultado["stderr"]]
        partes.append("\n".join(linhas))

        # Um comando que falhou não deve disparar ações de GUI por cima de um
        # estado inesperado. O texto completo vai no relatório.
        if resultado["timeout"]:
            raise SystemShellTimeout(
                f"Comando excedeu o timeout de {timeout}s.",
                saida="\n\n".join(partes),
                artefatos=artefatos,
            )
        if resultado["exit_code"] != 0:
            raise SystemShellCommandError(
                f"Comando terminou com código de saída {resultado['exit_code']}.",
                saida="\n\n".join(partes),
                artefatos=artefatos,
            )

    if ordem.gui_actions:
        resultados = executar_gui_actions(
            ordem.gui_actions, config, ordem_id=ordem.id, dry_run=False
        )
        artefatos += [r.artefato for r in resultados if r.artefato]
        partes.append(
            f"=== GUI ({len(resultados)} ação(ões)) ===\n"
            + "\n".join(r.linha() for r in resultados)
        )

    if not partes:
        raise SystemShellError("Nada para executar: informe 'comando' e/ou 'gui_actions'.")

    return "\n\n".join(partes), artefatos
