"""Administração e defesa do Windows: apps, processos, rede e antivírus.

Tarefa ``system_guardian``. Cobre o que o documento chama de "Camada 4 —
Local Script Engine", mas com auditoria:

* **Apps** — listar (Menu Iniciar, Registro, ``winget``), abrir pelo nome
  amigável, instalar/desinstalar via ``winget`` (silencioso), fechar por nome/PID.
* **Processos** — top CPU/RAM, processos não responsivos (o clássico "travado"),
  conexões remotas ativas com o processo dono.
* **Segurança** — varredura com o motor nativo do Windows Defender
  (``MpCmdRun.exe``), status do antivírus e assinatura digital de executáveis
  (``Get-AuthenticodeSignature``), com relatório técnico em ``REPORTS_DIR``.

Nada aqui chama LLM: são operações determinísticas (e portanto `zero-token`).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import Config
from .logging_setup import get_logger

log = get_logger("system_guardian")

PREFIXO_PS = (
    "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
    "$OutputEncoding=[System.Text.Encoding]::UTF8;"
    "$ProgressPreference='SilentlyContinue';"
)

# Portas remotas consideradas "normais" para tráfego de saída.
PORTAS_COMUNS = {80, 443, 53, 123, 993, 995, 587, 465, 5222, 5223, 8443, 3478, 19302}

CRIAR_SEM_JANELA = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class GuardianError(RuntimeError):
    """Falha em uma operação de administração do sistema."""


class GuardianTimeout(GuardianError):
    """Uma operação do guardião excedeu o tempo limite."""

    status = "TIMEOUT"


# --------------------------------------------------------------------------- #
# Execução auxiliar
# --------------------------------------------------------------------------- #

def _rodar(cmd: list[str], timeout: int = 120) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=CRIAR_SEM_JANELA,
            check=False,
        )
        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
    except FileNotFoundError as exc:
        raise GuardianError(f"Comando não encontrado: {cmd[0]} ({exc})") from exc
    except subprocess.TimeoutExpired as exc:
        raise GuardianTimeout(f"Timeout de {timeout}s em: {' '.join(cmd[:3])}...") from exc


def _ps(script: str, timeout: int = 120) -> tuple[int, str, str]:
    return _rodar(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-Command", PREFIXO_PS + script],
        timeout=timeout,
    )


def _ps_json(script: str, timeout: int = 120) -> Any:
    codigo, saida, erro = _ps(script, timeout=timeout)
    if codigo != 0 and not saida:
        raise GuardianError(f"PowerShell falhou: {erro or codigo}")
    texto = saida.strip()
    if not texto:
        return []
    try:
        return json.loads(texto)
    except json.JSONDecodeError:
        # ConvertTo-Json às vezes devolve objeto único sem array
        try:
            return json.loads(f"[{texto}]")
        except json.JSONDecodeError as exc:
            raise GuardianError(f"Saída não-JSON do PowerShell: {texto[:200]}") from exc


# --------------------------------------------------------------------------- #
# Aplicativos
# --------------------------------------------------------------------------- #

def listar_apps_iniciar(timeout: int = 60) -> list[dict[str, str]]:
    """Apps com entrada no Menu Iniciar (``Get-StartApps``) — inclui UWP e Win32."""
    dados = _ps_json(
        "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress", timeout=timeout
    )
    itens = dados if isinstance(dados, list) else [dados]
    return [
        {"nome": str(i.get("Name", "")).strip(), "appid": str(i.get("AppID", "")).strip()}
        for i in itens
        if str(i.get("Name", "")).strip()
    ]


_CHAVES_DESINSTALACAO = (
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
    r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
)


def listar_apps_registro() -> list[dict[str, str]]:
    """Programas instalados segundo o Registro (DisplayName/Version/Publisher)."""
    try:
        import winreg
    except ImportError:  # pragma: no cover
        return []

    encontrados: list[dict[str, str]] = []
    for raiz in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for caminho in _CHAVES_DESINSTALACAO:
            try:
                chave = winreg.OpenKey(raiz, caminho)
            except OSError:
                continue
            with chave:
                total = winreg.QueryInfoKey(chave)[0]
                for i in range(total):
                    try:
                        nome_sub = winreg.EnumKey(chave, i)
                        with winreg.OpenKey(chave, nome_sub) as sub:
                            def ler(campo: str) -> str:
                                try:
                                    return str(winreg.QueryValueEx(sub, campo)[0]).strip()
                                except OSError:
                                    return ""

                            nome = ler("DisplayName")
                            if not nome:
                                continue
                            encontrados.append(
                                {
                                    "nome": nome,
                                    "versao": ler("DisplayVersion"),
                                    "fabricante": ler("Publisher"),
                                    "desinstalar": ler("UninstallString"),
                                }
                            )
                    except OSError:
                        continue
    return encontrados


def listar_apps_winget(timeout: int = 180) -> list[dict[str, str]]:
    """Pacotes conhecidos pelo winget (pode demorar: consulta fontes)."""
    if not shutil.which("winget"):
        return []
    codigo, saida, _ = _rodar(
        ["winget", "list", "--accept-source-agreements", "--disable-interactivity"],
        timeout=timeout,
    )
    if codigo != 0 or not saida:
        return []

    apps: list[dict[str, str]] = []
    linhas = saida.splitlines()
    # Cabeçalho + separador vêm antes dos dados
    inicio = 0
    for i, linha in enumerate(linhas):
        if set(linha.strip()) <= {"-", " "} and linha.strip():
            inicio = i + 1
            break
    for linha in linhas[inicio:]:
        partes = [p.strip() for p in linha.split("  ") if p.strip()]
        if len(partes) >= 2:
            apps.append(
                {
                    "nome": partes[0],
                    "id": partes[1],
                    "versao": partes[2] if len(partes) > 2 else "",
                }
            )
    return apps


def _apps_iniciar_cache(timeout: int = 60, ttl_s: float = 300.0) -> list[dict[str, str]]:
    """``Get-StartApps`` custa ~1 s; o aparelho não muda a cada clique.

    Cache com TTL de 5 min: a primeira chamada paga, as seguintes são grátis.
    """
    global _CACHE_APPS
    agora = time.monotonic()
    quando, dados = _CACHE_APPS
    if dados and (agora - quando) < ttl_s:
        return dados
    dados = listar_apps_iniciar(timeout=timeout)
    _CACHE_APPS = (agora, dados)
    return dados


def invalidar_cache_apps() -> None:
    global _CACHE_APPS
    _CACHE_APPS = (0.0, [])


_CACHE_APPS: tuple[float, list[dict[str, str]]] = (0.0, [])


def abrir_app(nome: str) -> str:
    """Abre um app pelo nome amigável (Menu Iniciar → Registro → PATH)."""
    nome = (nome or "").strip()
    if not nome:
        raise GuardianError("Informe o nome ou o caminho do aplicativo.")

    # 1) Caminho explícito de arquivo
    candidato = Path(os.path.expandvars(nome)).expanduser()
    if candidato.is_file():
        subprocess.Popen([str(candidato)], creationflags=CRIAR_SEM_JANELA)
        return f"Aplicativo aberto: {candidato}"

    # 2) Menu Iniciar (melhor casamento por nome)
    try:
        apps = _apps_iniciar_cache()
    except GuardianError:
        apps = []

    alvo = _melhor_casamento(nome, apps)
    if alvo:
        subprocess.Popen(
            ["explorer.exe", f"shell:AppsFolder\\{alvo['appid']}"],
            creationflags=CRIAR_SEM_JANELA,
        )
        return f"Aplicativo aberto: {alvo['nome']} (AppID {alvo['appid']})"

    # 3) App Paths do Registro
    caminho = _buscar_app_paths(nome)
    if caminho:
        subprocess.Popen([caminho], creationflags=CRIAR_SEM_JANELA)
        return f"Aplicativo aberto pelo Registro: {caminho}"

    # 4) PATH
    exe = shutil.which(nome) or shutil.which(f"{nome}.exe")
    if exe:
        subprocess.Popen([exe], creationflags=CRIAR_SEM_JANELA)
        return f"Aplicativo aberto pelo PATH: {exe}"

    raise GuardianError(
        f"Não encontrei '{nome}'. Tente o nome exato do Menu Iniciar, o caminho do "
        "executável ou instale com a ação 'instalar'."
    )


def _melhor_casamento(nome: str, apps: list[dict[str, str]]) -> dict[str, str] | None:
    alvo = nome.lower()
    exatos = [a for a in apps if a["nome"].lower() == alvo]
    if exatos:
        return exatos[0]
    parciais = [a for a in apps if alvo in a["nome"].lower()]
    if parciais:
        # Prefere o nome mais curto: "Chrome" antes de "Chrome Remote Desktop".
        return min(parciais, key=lambda a: len(a["nome"]))
    return None


def _buscar_app_paths(nome: str) -> str:
    try:
        import winreg
    except ImportError:  # pragma: no cover
        return ""

    chave_base = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
    for raiz in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for exe in (nome, f"{nome}.exe"):
            try:
                with winreg.OpenKey(raiz, f"{chave_base}\\{exe}") as sub:
                    caminho = str(winreg.QueryValueEx(sub, "")[0]).strip()
                    if caminho and Path(caminho).exists():
                        return caminho
            except OSError:
                continue
    return ""


def fechar_processo(nome: str = "", pid: int | None = None, forcar: bool = True) -> str:
    """Encerra por nome (todos os PIDs) ou por PID específico."""
    try:
        import psutil
    except ImportError as exc:  # pragma: no cover
        raise GuardianError("psutil não instalado.") from exc

    encerrados: list[str] = []
    falhas: list[str] = []

    if pid:
        alvos = [psutil.Process(int(pid))]
    elif nome:
        base = nome.lower().removesuffix(".exe")
        alvos = []
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                if (proc.info["name"] or "").lower().removesuffix(".exe") == base:
                    alvos.append(proc)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    else:
        raise GuardianError("Informe 'nome' ou 'pid' para fechar.")

    if not alvos:
        raise GuardianError(f"Nenhum processo encontrado para {nome or pid}.")

    for proc in alvos:
        try:
            rotulo = f"{proc.name()} (pid {proc.pid})"
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except psutil.TimeoutExpired:
                if not forcar:
                    falhas.append(f"{rotulo}: não encerrou em 5s")
                    continue
                proc.kill()
                proc.wait(timeout=5)
            encerrados.append(rotulo)
        except (psutil.NoSuchProcess, psutil.AccessDenied) as exc:
            falhas.append(f"pid {proc.pid}: {type(exc).__name__}")
        except Exception as exc:  # noqa: BLE001
            falhas.append(f"pid {getattr(proc, 'pid', '?')}: {exc}")

    partes = []
    if encerrados:
        partes.append("Encerrado(s): " + ", ".join(encerrados))
    if falhas:
        partes.append("Falha(s): " + ", ".join(falhas))
    if not encerrados and falhas:
        raise GuardianError("; ".join(partes))
    return "\n".join(partes)


def instalar(winget_id: str, silencioso: bool = True, timeout: int = 1200) -> str:
    """Instala via winget em modo silencioso."""
    if not shutil.which("winget"):
        raise GuardianError(
            "winget não encontrado. Instale o App Installer pela Microsoft Store."
        )
    cmd = ["winget", "install", "--id", winget_id, "--accept-package-agreements",
           "--accept-source-agreements", "--disable-interactivity"]
    if silencioso:
        cmd += ["--silent"]
    codigo, saida, erro = _rodar(cmd, timeout=timeout)
    if codigo != 0:
        raise GuardianError(f"winget install falhou (código {codigo}):\n{saida}\n{erro}")
    return f"Instalação concluída: {winget_id}\n{saida[-1500:]}"


def desinstalar(winget_id: str, silencioso: bool = True, timeout: int = 900) -> str:
    if not shutil.which("winget"):
        raise GuardianError("winget não encontrado.")
    cmd = ["winget", "uninstall", "--id", winget_id,
           "--accept-source-agreements", "--disable-interactivity"]
    if silencioso:
        cmd += ["--silent"]
    codigo, saida, erro = _rodar(cmd, timeout=timeout)
    if codigo != 0:
        raise GuardianError(f"winget uninstall falhou (código {codigo}):\n{saida}\n{erro}")
    return f"Desinstalação concluída: {winget_id}\n{saida[-1000:]}"


# --------------------------------------------------------------------------- #
# Processos e rede
# --------------------------------------------------------------------------- #

@dataclass(slots=True)
class ProcessoInfo:
    pid: int
    nome: str
    cpu: float
    ram_mb: float
    status: str


def listar_processos(top: int = 15, ordenar: str = "cpu") -> list[ProcessoInfo]:
    """Top processos por CPU ou RAM (medição instantânea com psutil)."""
    try:
        import psutil
    except ImportError as exc:  # pragma: no cover
        raise GuardianError("psutil não instalado.") from exc

    amostras: list[ProcessoInfo] = []
    for proc in psutil.process_iter(["pid", "name", "status"]):
        try:
            cpu = proc.cpu_percent(interval=None)
            ram = proc.memory_info().rss / (1024 * 1024)
            amostras.append(
                ProcessoInfo(
                    pid=proc.info["pid"],
                    nome=(proc.info["name"] or "?"),
                    cpu=round(cpu, 1),
                    ram_mb=round(ram, 1),
                    status=str(proc.info["status"] or ""),
                )
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    chave = (lambda p: p.ram_mb) if ordenar == "ram" else (lambda p: p.cpu)
    return sorted(amostras, key=chave, reverse=True)[: max(1, top)]


def processos_travados() -> list[dict[str, Any]]:
    """Processos marcados como 'Não Respondendo' pelo Windows (``Responding``)."""
    dados = _ps_json(
        "Get-Process | Where-Object { $_.Responding -eq $false } "
        "| Select-Object Id,ProcessName,MainWindowTitle | ConvertTo-Json -Compress",
        timeout=90,
    )
    itens = dados if isinstance(dados, list) else ([dados] if dados else [])
    return [
        {
            "pid": int(i.get("Id", 0)),
            "nome": str(i.get("ProcessName", "")),
            "janela": str(i.get("MainWindowTitle", "")),
        }
        for i in itens
        if i
    ]


def conexoes_remotas(limite: int = 30) -> list[dict[str, Any]]:
    """Conexões TCP estabelecidas, com processo dono e classificação de risco."""
    try:
        import psutil
    except ImportError as exc:  # pragma: no cover
        raise GuardianError("psutil não instalado.") from exc

    resultados: list[dict[str, Any]] = []
    try:
        conexoes = psutil.net_connections(kind="inet")
    except (psutil.AccessDenied, PermissionError):  # pragma: no cover
        conexoes = []

    for conn in conexoes:
        if conn.status != psutil.CONN_ESTABLISHED or not conn.raddr:
            continue
        ip, porta = conn.raddr[0], conn.raddr[1]
        nome = "?"
        try:
            if conn.pid:
                nome = psutil.Process(conn.pid).name()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

        resultados.append(
            {
                "pid": conn.pid,
                "processo": nome,
                "remoto": f"{ip}:{porta}",
                "porta_remota": porta,
                "suspeita": porta not in PORTAS_COMUNS,
            }
        )

    resultados.sort(key=lambda r: (not r["suspeita"], r["processo"]))
    return resultados[: max(1, limite)]


# --------------------------------------------------------------------------- #
# Windows Defender
# --------------------------------------------------------------------------- #

def localizar_mpcmdrun() -> Path | None:
    """Acha o ``MpCmdRun.exe`` na instalação atual (o caminho muda por versão)."""
    candidatos = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "Windows Defender" / "MpCmdRun.exe",
        Path(os.environ.get("ProgramData", r"C:\ProgramData"))
        / "Microsoft" / "Windows Defender" / "Platform",
    ]
    for candidato in candidatos:
        if candidato.is_file():
            return candidato

    plataforma = candidatos[1]
    if plataforma.is_dir():
        versoes = sorted(
            (p for p in plataforma.iterdir() if p.is_dir()),
            key=lambda p: p.name,
            reverse=True,
        )
        for versao in versoes:
            exe = versao / "MpCmdRun.exe"
            if exe.is_file():
                return exe

    achado = shutil.which("MpCmdRun.exe")
    return Path(achado) if achado else None


_TIPOS_SCAN = {"rapida": 1, "completa": 2, "arquivo": 3}


def scan_defender(tipo: str = "rapida", caminho: str = "", timeout: int = 3600) -> dict[str, Any]:
    """Varredura com o motor nativo do Defender.

    ``rapida`` (ScanType 1), ``completa`` (2) ou ``arquivo`` (3, exige caminho).
    """
    exe = localizar_mpcmdrun()
    if exe is None:
        raise GuardianError(
            "MpCmdRun.exe não encontrado — o Windows Defender pode estar desativado "
            "ou substituído por outro antivírus."
        )

    chave = (tipo or "rapida").strip().lower()
    if chave not in _TIPOS_SCAN:
        raise GuardianError(f"Tipo de varredura inválido: {tipo!r}. Use rapida, completa ou arquivo.")
    numero = _TIPOS_SCAN[chave]

    cmd = [str(exe), "-Scan", "-ScanType", str(numero)]
    if chave == "arquivo":
        if not caminho:
            raise GuardianError("Varredura de arquivo exige 'caminho'.")
        alvo = Path(os.path.expandvars(caminho)).expanduser()
        if not alvo.exists():
            raise GuardianError(f"Caminho não encontrado: {alvo}")
        cmd += ["-File", str(alvo)]

    inicio = time.time()
    codigo, saida, erro = _rodar(cmd, timeout=timeout)
    duracao = round(time.time() - inicio, 1)
    texto = f"{saida}\n{erro}".strip()
    limpo = any(m in texto.lower() for m in ("no threats", "nenhuma amea", "found no"))

    return {
        "tipo": chave,
        "scan_type": numero,
        "caminho": str(caminho or ""),
        "exit_code": codigo,
        "duracao_s": duracao,
        "saida": texto[-3000:],
        "ameacas_encontradas": not limpo and codigo != 0,
        "ok": codigo == 0,
    }


def status_defender() -> dict[str, Any]:
    """Status resumido do antivírus (rápido, sem varredura)."""
    try:
        dados = _ps_json(
            "Get-MpComputerStatus | Select-Object AMServiceEnabled,RealTimeProtectionEnabled,"
            "AntivirusEnabled,AntispywareEnabled,AntivirusSignatureVersion,"
            "AntivirusSignatureLastUpdated,QuickScanEndTime | ConvertTo-Json -Compress",
            timeout=120,
        )
    except GuardianError as exc:
        return {"disponivel": False, "erro": str(exc)}

    if isinstance(dados, list):
        dados = dados[0] if dados else {}
    return {"disponivel": True, **(dados or {})}


def verificar_assinatura(caminho: str) -> dict[str, Any]:
    """Assinatura Authenticode de um executável (quem assinou, se é válida)."""
    alvo = Path(os.path.expandvars(caminho or "")).expanduser()
    if not alvo.exists():
        raise GuardianError(f"Arquivo não encontrado: {alvo}")

    seguro = str(alvo).replace("'", "''")
    # Status é enum: sem o cast o ConvertTo-Json o serializa como número (0 = Valid).
    dados = _ps_json(
        "Get-AuthenticodeSignature -FilePath '" + seguro + "' "
        "| Select-Object "
        "@{n='Status';e={[string]$_.Status}},"
        "@{n='StatusMessage';e={[string]$_.StatusMessage}},"
        "@{n='Signatario';e={[string]$_.SignerCertificate.Subject}},"
        "@{n='Emissor';e={[string]$_.SignerCertificate.Issuer}},"
        "@{n='ValidoAte';e={ if ($_.SignerCertificate) { $_.SignerCertificate.NotAfter.ToString('yyyy-MM-dd') } else { '' } }} "
        "| ConvertTo-Json -Compress",
        timeout=120,
    )
    if isinstance(dados, list):
        dados = dados[0] if dados else {}
    dados = dados or {}
    return {
        "arquivo": str(alvo),
        "status": dados.get("Status", ""),
        "mensagem": dados.get("StatusMessage", ""),
        "signatario": dados.get("Signatario", ""),
        "emissor": dados.get("Emissor", ""),
        "valido_ate": dados.get("ValidoAte", ""),
        "assinado": dados.get("Status") == "Valid",
    }


# --------------------------------------------------------------------------- #
# Auditoria
# --------------------------------------------------------------------------- #

def auditar(config: Config, *, incluir_winget: bool = False) -> str:
    """Relatório técnico de saúde e segurança da máquina (markdown)."""
    linhas = ["# Auditoria do Sistema — Climo Guardian", ""]
    linhas.append(f"_Gerada em {time.strftime('%d/%m/%Y %H:%M:%S')}_")
    linhas.append("")

    # Defender
    status = status_defender()
    linhas.append("## Windows Defender")
    linhas.append("")
    if status.get("disponivel"):
        ligado = "sim" if status.get("RealTimeProtectionEnabled") else "NÃO"
        linhas.append(f"- Proteção em tempo real: **{ligado}**")
        linhas.append(f"- Antivírus ativo: {status.get('AntivirusEnabled')}")
        linhas.append(f"- Assinaturas: {status.get('AntivirusSignatureVersion', '?')}")
        linhas.append(f"- Última atualização: {status.get('AntivirusSignatureLastUpdated', '?')}")
    else:
        linhas.append(f"- Indisponível: {status.get('erro', 'motivo desconhecido')}")
    linhas.append("")

    # Processos
    linhas += ["## Top processos (CPU)", "", "| PID | Processo | CPU % | RAM MB |", "|---|---|---|---|"]
    try:
        for proc in listar_processos(top=10):
            linhas.append(f"| {proc.pid} | {proc.nome} | {proc.cpu} | {proc.ram_mb} |")
    except GuardianError as exc:
        linhas.append(f"| — | (falha: {exc}) | — | — |")
    linhas.append("")

    # Travados
    linhas += ["## Processos não responsivos", ""]
    try:
        travados = processos_travados()
        if travados:
            linhas += [f"- `{t['nome']}` (pid {t['pid']}) — janela: {t['janela'] or '(sem título)'}" for t in travados]
        else:
            linhas.append("- Nenhum.")
    except GuardianError as exc:
        linhas.append(f"- Falha ao verificar: {exc}")
    linhas.append("")

    # Rede
    linhas += ["## Conexões remotas ativas", "", "| Processo | Destino | Porta suspeita |", "|---|---|---|"]
    try:
        conexoes = conexoes_remotas(limite=15)
        if conexoes:
            for c in conexoes:
                marca = "⚠️ sim" if c["suspeita"] else "não"
                linhas.append(f"| {c['processo']} | {c['remoto']} | {marca} |")
        else:
            linhas.append("| — | (nenhuma) | — |")
    except GuardianError as exc:
        linhas.append(f"| — | (falha: {exc}) | — |")
    linhas.append("")

    if incluir_winget:
        linhas += ["## Apps gerenciáveis pelo winget", ""]
        try:
            apps = listar_apps_winget()
            linhas.append(f"- {len(apps)} pacote(s) listados.")
        except GuardianError as exc:
            linhas.append(f"- Falha: {exc}")
        linhas.append("")

    return "\n".join(linhas)


# --------------------------------------------------------------------------- #
# Despacho da tarefa
# --------------------------------------------------------------------------- #

ACOES = (
    "listar_apps", "abrir", "fechar", "instalar", "desinstalar",
    "processos", "travados", "conexoes", "scan", "status_defender",
    "assinatura", "auditar",
)


def executar_system_guardian(
    ordem, config: Config, *, timeout_s: int | None = None
) -> tuple[str, list[str]]:
    """Despacha a ordem ``system_guardian`` conforme ``acao``."""
    acao = (getattr(ordem, "acao", "") or "auditar").strip().lower()
    app = getattr(ordem, "app", "") or ""
    caminho = getattr(ordem, "caminho", "") or ""
    artefatos: list[str] = []

    if acao not in ACOES:
        raise GuardianError(f"Ação inválida: {acao!r}. Use: {', '.join(ACOES)}")

    if getattr(ordem, "dry_run", False):
        detalhe = {
            "app": app, "pid": getattr(ordem, "pid", None), "caminho": caminho,
            "scan_type": getattr(ordem, "scan_type", "rapida"),
        }
        return (
            f"[DRY-RUN] system_guardian: acao={acao} {detalhe}\nNada foi executado.",
            [],
        )

    if acao == "listar_apps":
        fonte = (getattr(ordem, "fonte", "") or "iniciar").lower()
        if fonte == "registro":
            apps = listar_apps_registro()
            linhas = [f"{a['nome']} — {a['versao']}" for a in apps[:150]]
            return f"{len(apps)} programa(s) no Registro:\n" + "\n".join(linhas), artefatos
        if fonte == "winget":
            apps = listar_apps_winget()
            linhas = [f"{a['id']} — {a['nome']} {a['versao']}" for a in apps[:150]]
            return f"{len(apps)} pacote(s) no winget:\n" + "\n".join(linhas), artefatos
        apps = listar_apps_iniciar()
        linhas = [f"{a['nome']}  [{a['appid']}]" for a in apps[:200]]
        return f"{len(apps)} app(s) no Menu Iniciar:\n" + "\n".join(linhas), artefatos

    if acao == "abrir":
        return abrir_app(app), artefatos

    if acao == "fechar":
        return fechar_processo(nome=app, pid=getattr(ordem, "pid", None)), artefatos

    if acao == "instalar":
        if not app:
            raise GuardianError("Informe 'app' com o ID do winget (ex.: 7zip.7zip).")
        limite = min(1200, timeout_s) if timeout_s else 1200
        return instalar(
            app, silencioso=bool(getattr(ordem, "silencioso", True)), timeout=max(1, limite)
        ), artefatos

    if acao == "desinstalar":
        if not app:
            raise GuardianError("Informe 'app' com o ID do winget.")
        limite = min(900, timeout_s) if timeout_s else 900
        return desinstalar(
            app, silencioso=bool(getattr(ordem, "silencioso", True)), timeout=max(1, limite)
        ), artefatos

    if acao == "processos":
        ordenar = (getattr(ordem, "ordenar", "") or "cpu").lower()
        procs = listar_processos(top=int(getattr(ordem, "top", 15) or 15), ordenar=ordenar)
        linhas = ["PID    CPU%   RAM(MB)  PROCESSO"]
        linhas += [f"{p.pid:<6} {p.cpu:>5}  {p.ram_mb:>8}  {p.nome}" for p in procs]
        return "\n".join(linhas), artefatos

    if acao == "travados":
        travados = processos_travados()
        if not travados:
            return "Nenhum processo não responsivo.", artefatos
        return "\n".join(
            f"{t['nome']} (pid {t['pid']}) — {t['janela'] or '(sem janela)'}" for t in travados
        ), artefatos

    if acao == "conexoes":
        conexoes = conexoes_remotas(limite=int(getattr(ordem, "top", 30) or 30))
        suspeitas = [c for c in conexoes if c["suspeita"]]
        linhas = [f"{'⚠️' if c['suspeita'] else '  '} {c['processo']} -> {c['remoto']} (pid {c['pid']})" for c in conexoes]
        resumo = f"{len(conexoes)} conexão(ões) ativa(s), {len(suspeitas)} fora de portas comuns."
        return resumo + "\n" + "\n".join(linhas), artefatos

    if acao == "scan":
        limite = int(getattr(ordem, "timeout_s", None) or 3600)
        if timeout_s:
            limite = min(limite, max(1, timeout_s))
        resultado = scan_defender(
            tipo=getattr(ordem, "scan_type", "") or "rapida",
            caminho=caminho,
            timeout=limite,
        )
        texto = (
            f"Varredura: {resultado['tipo']} (ScanType {resultado['scan_type']})\n"
            f"Duração: {resultado['duracao_s']}s\nExit: {resultado['exit_code']}\n"
            f"Ameaças: {'SIM' if resultado['ameacas_encontradas'] else 'nenhuma'}\n\n"
            f"{resultado['saida']}"
        )
        return texto, artefatos

    if acao == "status_defender":
        status = status_defender()
        return json.dumps(status, ensure_ascii=False, indent=2), artefatos

    if acao == "assinatura":
        if not caminho:
            raise GuardianError("Informe 'caminho' do executável a verificar.")
        dados = verificar_assinatura(caminho)
        texto = (
            f"Arquivo: {dados['arquivo']}\nStatus: {dados['status']}\n"
            f"Assinado: {'sim' if dados['assinado'] else 'NÃO'}\n"
            f"Signatário: {dados['signatario'] or '(nenhum)'}\n"
            f"Válido até: {dados['valido_ate'] or '(n/a)'}"
        )
        return texto, artefatos

    # auditar
    relatorio = auditar(config, incluir_winget=bool(getattr(ordem, "incluir_winget", False)))
    destino = config.reports_dir / f"auditoria_{ordem.id}.md"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(relatorio, encoding="utf-8")
    artefatos.append(str(destino.resolve()))
    return relatorio, artefatos
