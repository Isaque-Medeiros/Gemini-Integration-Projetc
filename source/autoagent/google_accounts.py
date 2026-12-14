"""Multi-contas do Google: perfis do Chrome, credenciais no Cofre do Windows e ponte 2FA.

Tarefa ``gerenciar_contas_google``.

O ponto central: o Chrome guarda um perfil por conta em
``%LOCALAPPDATA%\\Google\\Chrome\\User Data\\Profile N`` e descreve cada um no
arquivo ``Local State``. Em vez de refazer login, abrimos o Chrome **no perfil
certo** (``--profile-directory=Profile N``) reaproveitando a sessão já existente.

Quando aparece um desafio de duas etapas, o fluxo é:

1. print da tela + OCR/DOM para extrair o número/instrução;
2. ``Relatorios\\alerta_2fa_<id>.md`` (e WhatsApp, se configurado);
3. *polling* de até 120 s até o login concluir, retomando sozinho.

Senhas (quando armazenadas) vão para o **Cofre de Credenciais do Windows** via
``keyring``. O caminho recomendado é ``python cli.py credencial`` (digitação sem
eco). Aceitar senha em JSON de ordem exige ``ALLOW_ORDER_PASSWORDS=true`` e,
mesmo assim, o campo é removido do arquivo em processamento e redigido no
arquivamento.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import Config
from .logging_setup import get_logger

log = get_logger("google_accounts")

SERVICO_KEYRING = "AutoAgent/Google"
URL_CONTA = "https://myaccount.google.com/"
URL_LOGIN = "https://accounts.google.com/signin"

# Textos que indicam desafio de verificação (pt-BR + en).
_PADROES_2FA = (
    r"verifique se [eé] voc[êe]",
    r"verifique seu telefone",
    r"toque no n[úu]mero",
    r"tap (the )?number",
    r"verifica[çc][ãa]o em duas etapas",
    r"2-step verification",
    r"insira o c[óo]digo",
    r"digite o c[óo]digo",
    r"enter the code",
    r"get a verification code",
    r"confirme que [eé] voc[êe]",
    r"esta conta foi protegida",
)
_RE_2FA = re.compile("|".join(_PADROES_2FA), re.IGNORECASE)

_RE_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_RE_NUMERO_DESAFIO = re.compile(r"(?:n[úu]mero|number)\s*[:\-]?\s*(\d{1,2})\b", re.IGNORECASE)
_RE_CODIGO_6 = re.compile(r"\b(\d{6})\b")


class GoogleAccountsError(RuntimeError):
    """Falha ao operar perfis/contas do Google."""


# --------------------------------------------------------------------------- #
# Perfis
# --------------------------------------------------------------------------- #

def caminho_local_state(config: Config) -> Path:
    return Path(config.chrome_user_data) / "Local State"


def ler_local_state(config: Config) -> dict[str, Any]:
    """Lê o ``Local State`` (metadados dos perfis do Chrome)."""
    caminho = caminho_local_state(config)
    if not caminho.is_file():
        raise GoogleAccountsError(
            f"'Local State' do Chrome não encontrado em {caminho}. "
            "Ajuste CHROME_USER_DATA no .env."
        )
    try:
        return json.loads(caminho.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GoogleAccountsError(f"Não foi possível ler o Local State: {exc}") from exc


def listar_perfis(config: Config) -> list[dict[str, Any]]:
    """Lista os perfis do Chrome com e-mail/nome associados."""
    estado = ler_local_state(config)
    cache = ((estado.get("profile") or {}).get("info_cache") or {})
    ultimo = str(((estado.get("profile") or {}).get("last_used")) or "")

    perfis: list[dict[str, Any]] = []
    base = Path(config.chrome_user_data)

    for diretorio, info in cache.items():
        info = info or {}
        perfis.append(
            {
                "perfil": diretorio,
                "nome": str(info.get("name") or info.get("shortcut_name") or diretorio),
                "email": str(info.get("user_name") or ""),
                "nome_conta": str(info.get("gaia_name") or ""),
                "gaia_id": str(info.get("gaia_id") or ""),
                "padrao": diretorio == ultimo,
                "existe": (base / diretorio).is_dir(),
            }
        )

    # Ordena: perfis existentes primeiro, depois os mais "padrão".
    perfis.sort(key=lambda p: (not p["existe"], not p["padrao"], p["perfil"]))
    return perfis


def resolver_perfil(config: Config, conta: str) -> dict[str, Any]:
    """Encontra o perfil por e-mail, nome ou diretório (``Profile 1``)."""
    conta = (conta or "").strip().lower()
    if not conta:
        raise GoogleAccountsError("Informe 'conta' (e-mail, nome do perfil ou 'Profile N').")

    perfis = listar_perfis(config)
    if not perfis:
        raise GoogleAccountsError(
            "Nenhum perfil encontrado no Chrome. Abra o Chrome normal e faça login "
            "em pelo menos uma conta."
        )

    for perfil in perfis:
        if conta == perfil["perfil"].lower() or conta == perfil["email"].lower():
            return perfil
    parciais = [
        perfil
        for perfil in perfis
        if conta in perfil["email"].lower()
        or conta in perfil["nome"].lower()
        or conta in perfil["nome_conta"].lower()
    ]
    if len(parciais) == 1:
        return parciais[0]
    if len(parciais) > 1:
        candidatos = ", ".join(
            f"{p['perfil']} ({p['email'] or p['nome']})" for p in parciais[:8]
        )
        raise GoogleAccountsError(
            f"Conta '{conta}' é ambígua e corresponde a vários perfis: {candidatos}. "
            "Informe o e-mail completo ou o diretório do perfil (ex.: Profile 1)."
        )

    disponiveis = ", ".join(
        f"{p['perfil']} ({p['email'] or 'sem conta'})" for p in perfis[:8]
    )
    raise GoogleAccountsError(f"Conta '{conta}' não encontrada. Perfis: {disponiveis}")


# --------------------------------------------------------------------------- #
# Cofre de credenciais (Windows Credential Manager)
# --------------------------------------------------------------------------- #

def guardar_credencial(conta: str, senha: str) -> str:
    """Grava a senha no Cofre do Windows (nunca em arquivo)."""
    if not conta or not senha:
        raise GoogleAccountsError("Conta e senha são obrigatórias.")
    try:
        import keyring
    except ImportError as exc:  # pragma: no cover
        raise GoogleAccountsError("keyring não instalado (pip install keyring).") from exc

    try:
        keyring.set_password(SERVICO_KEYRING, conta.strip().lower(), senha)
    except Exception as exc:  # noqa: BLE001
        raise GoogleAccountsError(f"Falha ao gravar no Cofre do Windows: {exc}") from exc
    return f"Credencial de {conta} gravada no Cofre de Credenciais do Windows."


def obter_credencial(conta: str) -> str | None:
    try:
        import keyring
    except ImportError:  # pragma: no cover
        return None
    try:
        return keyring.get_password(SERVICO_KEYRING, conta.strip().lower())
    except Exception:  # noqa: BLE001
        return None


def remover_credencial(conta: str) -> str:
    try:
        import keyring
    except ImportError as exc:  # pragma: no cover
        raise GoogleAccountsError("keyring não instalado.") from exc
    try:
        keyring.delete_password(SERVICO_KEYRING, conta.strip().lower())
    except Exception as exc:  # noqa: BLE001
        raise GoogleAccountsError(f"Falha ao remover credencial: {exc}") from exc
    return f"Credencial de {conta} removida."


# --------------------------------------------------------------------------- #
# Detecção de estado / 2FA
# --------------------------------------------------------------------------- #

def _esta_logado(page) -> bool:
    """Sessão autenticada no Google (URL + marcadores de UI)."""
    url = (page.url or "").lower()
    if "accounts.google.com" in url and any(p in url for p in ("signin", "challenge", "v2")):
        return False
    if "myaccount.google.com" in url or "accounts.google.com/signin/v2" not in url:
        seletor = (
            'a[aria-label*="Conta do Google"], a[aria-label*="Google Account"], '
            'img[aria-label*="perfil" i], a[href*="SignOutOptions"]'
        )
        try:
            if page.locator(seletor).count() > 0:
                return True
        except Exception:  # noqa: BLE001
            pass
    return False


def _texto_tela(page, limite: int = 4000) -> str:
    try:
        return (page.locator("body").inner_text(timeout=4000) or "")[:limite]
    except Exception:  # noqa: BLE001
        return ""


def emails_na_tela(texto: str) -> list[str]:
    """E-mails visíveis (para saber quais contas estão na sessão)."""
    return sorted({m.group(0).lower() for m in _RE_EMAIL.finditer(texto or "")})


def detectar_2fa(page) -> dict[str, Any] | None:
    """Retorna detalhes do desafio de 2FA, ou ``None`` se não houver."""
    texto = _texto_tela(page)
    url = (page.url or "").lower()

    indicios = bool(_RE_2FA.search(texto))
    if not indicios:
        try:
            # Campos típicos de desafio
            if page.locator(
                "#idvAnyPhonePin, input[type='tel'], [data-challengeid], "
                "form[action*='challenge'], #totpPin"
            ).count() > 0:
                indicios = True
        except Exception:  # noqa: BLE001
            pass

    if not indicios:
        return None

    numero = ""
    codigo = ""
    match_numero = _RE_NUMERO_DESAFIO.search(texto)
    if match_numero:
        numero = match_numero.group(1)
    else:
        match_codigo = _RE_CODIGO_6.search(texto)
        if match_codigo:
            codigo = match_codigo.group(1)

    # Instrução: primeira linha que casa com o padrão
    instrucao = ""
    for linha in texto.splitlines():
        if _RE_2FA.search(linha):
            instrucao = linha.strip()[:220]
            break

    return {
        "url": page.url,
        "instrucao": instrucao or "Verificação em duas etapas solicitada.",
        "numero": numero,
        "codigo": codigo,
        "emails": emails_na_tela(texto),
    }


def salvar_alerta_2fa(
    config: Config,
    ordem_id: str,
    info: dict[str, Any],
    print_path: Path | None,
) -> Path:
    """Escreve o alerta urgente que o usuário/Gemini lê no Drive."""
    destino = config.reports_dir / f"alerta_2fa_{ordem_id}.md"
    destino.parent.mkdir(parents=True, exist_ok=True)

    acao = (
        f"Toque no número **{info['numero']}** no seu celular"
        if info.get("numero")
        else (
            f"Digite o código **{info['codigo']}** exibido no autenticador"
            if info.get("codigo")
            else "Aprove a solicitação no seu celular/dispositivo"
        )
    )

    linhas = [
        f"# 🔐 Ação necessária no celular — 2FA ({ordem_id})",
        "",
        f"**Quando:** {time.strftime('%d/%m/%Y %H:%M:%S')}",
        f"**Página:** {info.get('url', '')}",
        "",
        "## O que o Google está pedindo",
        "",
        f"> {info.get('instrucao', '')}",
        "",
        "## O que fazer",
        "",
        f"1. {acao}.",
        "2. Não feche nada — o sistema está aguardando a aprovação.",
        "3. Assim que você aprovar, a tarefa continua automaticamente.",
        "",
    ]
    if info.get("numero"):
        linhas += [f"**Número a tocar: `{info['numero']}`**", ""]
    if print_path:
        linhas += ["## Evidência", "", f"- Print: `{print_path}`", ""]
    linhas += ["---", "_Gerado automaticamente pelo Climo._", ""]

    destino.write_text("\n".join(linhas), encoding="utf-8")
    log.warning("Alerta 2FA gravado em %s", destino)
    return destino.resolve()


def notificar_2fa_whatsapp(config: Config, ordem_id: str, info: dict[str, Any]) -> str:
    """Envia o aviso no WhatsApp (usa o perfil dedicado, sem conflitar com o login)."""
    destino = (config.alerta_2fa_telefone or "").strip()
    if not destino:
        return "WhatsApp não configurado (ALERTA_2FA_TELEFONE vazio)."

    if info.get("numero"):
        acao = f"toque no número {info['numero']}"
    elif info.get("codigo"):
        acao = f"use o código {info['codigo']}"
    else:
        acao = "aprove a solicitação"
    mensagem = (
        f"🔐 Climo: ação necessária no celular para o login Google "
        f"(tarefa {ordem_id}). Por favor, {acao} no seu dispositivo. "
        f"Estou aguardando a aprovação para continuar."
    )

    try:
        from .tasks.whatsapp import enviar_whatsapp_direto

        return enviar_whatsapp_direto(
            destinatario=destino,
            mensagem=mensagem,
            config=config,
            usar_perfil_principal=False,  # perfil dedicado: não conflita com o login
            timeout_s=90,
        )
    except Exception as exc:  # noqa: BLE001 - alerta nunca deve quebrar a tarefa
        log.warning("Não foi possível notificar no WhatsApp: %s", exc)
        return f"WhatsApp não notificado: {exc}"


def aguardar_aprovacao(page, timeout_s: int = 120, intervalo_s: float = 4.0) -> dict[str, Any]:
    """Fica em polling até o login concluir (ou estourar o tempo)."""
    inicio = time.time()
    while time.time() - inicio < timeout_s:
        if _esta_logado(page):
            return {
                "status": "aprovado",
                "aguardou_s": round(time.time() - inicio, 1),
                "url": page.url,
            }
        try:
            page.wait_for_timeout(int(intervalo_s * 1000))
        except Exception:  # noqa: BLE001
            time.sleep(intervalo_s)

    return {
        "status": "timeout",
        "aguardou_s": round(time.time() - inicio, 1),
        "url": getattr(page, "url", ""),
    }


# --------------------------------------------------------------------------- #
# Operações com o navegador
# --------------------------------------------------------------------------- #

def _abrir_perfil_chrome(config: Config, perfil: dict[str, Any], url: str):
    """Contexto Playwright já no perfil pedido (encerra o Chrome antes)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover
        raise GoogleAccountsError("Playwright não instalado.") from exc

    from .tasks.chrome import ChromeError, abrir_contexto, pagina_de_trabalho

    gerenciador = sync_playwright().start()
    try:
        contexto = abrir_contexto(
            gerenciador,
            config,
            usar_perfil_principal=True,
            headless=False,
            args_extra=[f"--profile-directory={perfil['perfil']}"],
            viewport={"width": 1366, "height": 900},
        )
    except ChromeError as exc:
        gerenciador.stop()
        raise GoogleAccountsError(str(exc)) from exc

    page = pagina_de_trabalho(contexto)
    page.set_default_timeout(20_000)
    if url:
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_timeout(1200)
    return gerenciador, contexto, page


def abrir_conta(
    config: Config,
    conta: str,
    *,
    url: str = URL_CONTA,
    ordem_id: str = "manual",
    verificar: bool = True,
) -> tuple[str, list[str]]:
    """Abre o Chrome no perfil da conta e informa se a sessão está ativa."""
    perfil = resolver_perfil(config, conta)
    artefatos: list[str] = []

    gerenciador, contexto, page = _abrir_perfil_chrome(config, perfil, url)
    try:
        logado = _esta_logado(page)
        texto = _texto_tela(page)
        emails = emails_na_tela(texto)

        linhas = [
            f"Perfil aberto: {perfil['perfil']} ({perfil['nome']})",
            f"Conta no perfil: {perfil['email'] or '(sem conta associada)'}",
            f"URL: {page.url}",
            f"Sessão autenticada: {'SIM' if logado else 'NÃO'}",
        ]
        if emails:
            linhas.append("E-mails visíveis na página: " + ", ".join(emails))

        desafio = detectar_2fa(page) if verificar else None
        if desafio:
            linhas.append("⚠️ Desafio 2FA detectado: " + desafio["instrucao"])
        elif not logado:
            linhas.append(
                "Dica: faça login manualmente nesta janela ou use a ação 'login' "
                "com credenciais no Cofre (keyring)."
            )
        return "\n".join(linhas), artefatos
    finally:
        try:
            contexto.close()
        finally:
            gerenciador.stop()


def _preencher_login(page, email: str, senha: str | None) -> dict[str, Any]:
    """Tenta avançar o formulário do Google (frágil por natureza; reporta o que houve)."""
    etapas: list[str] = []

    campo_email = page.locator("input[type='email']").first
    if campo_email.count() > 0:
        campo_email.click()
        campo_email.fill(email)
        etapas.append("e-mail preenchido")
        for seletor in ("#identifierNext", "button:has-text('Avançar')", "button:has-text('Next')"):
            try:
                if page.locator(seletor).first.count() > 0:
                    page.locator(seletor).first.click()
                    break
            except Exception:  # noqa: BLE001
                continue
        page.wait_for_timeout(3000)

    if senha:
        campo_senha = page.locator("input[type='password']").first
        try:
            campo_senha.wait_for(state="visible", timeout=15_000)
            campo_senha.click()
            campo_senha.fill(senha)
            etapas.append("senha preenchida")
            for seletor in ("#passwordNext", "button:has-text('Avançar')", "button:has-text('Next')"):
                try:
                    if page.locator(seletor).first.count() > 0:
                        page.locator(seletor).first.click()
                        break
                except Exception:  # noqa: BLE001
                    continue
            page.wait_for_timeout(4000)
        except Exception:  # noqa: BLE001
            etapas.append("campo de senha não apareceu (2FA direto ou bloqueio)")
    else:
        etapas.append("sem senha armazenada: aguardando intervenção")

    return {"etapas": etapas, "url": page.url}


def login_conta(
    config: Config,
    conta: str,
    *,
    ordem_id: str = "manual",
    timeout_2fa: int = 120,
    notificar: bool = True,
) -> tuple[str, list[str]]:
    """Login assistido com credencial do Cofre e ponte de 2FA."""
    perfil = resolver_perfil(config, conta)
    emails = {perfil["email"].lower()} if perfil["email"] else set()

    senha = obter_credencial(perfil["email"] or conta)
    if senha is None:
        log.warning("Sem credencial no Cofre para %s", conta)

    artefatos: list[str] = []
    gerenciador, contexto, page = _abrir_perfil_chrome(config, perfil, URL_LOGIN)
    try:
        linhas = [f"Perfil: {perfil['perfil']} ({perfil['nome']})", f"Conta: {perfil['email'] or conta}"]

        if _esta_logado(page):
            linhas.append("Já autenticado — nenhum login necessário.")
            return "\n".join(linhas), artefatos

        email_para_usar = perfil["email"] or (conta if "@" in conta else "")
        if not email_para_usar:
            raise GoogleAccountsError(
                "Não sei qual e-mail usar: o perfil não tem conta associada. "
                "Informe 'conta' com o e-mail completo."
            )

        resultado = _preencher_login(page, email_para_usar, senha)
        linhas.append("Etapas: " + "; ".join(resultado["etapas"]))

        desafio = detectar_2fa(page)
        if desafio:
            from .media_capture import capturar_print

            print_path = None
            try:
                print_path = capturar_print(config, f"2fa_{ordem_id}")
                artefatos.append(str(print_path))
            except Exception as exc:  # noqa: BLE001
                log.warning("Print do 2FA falhou: %s", exc)

            alerta = salvar_alerta_2fa(config, ordem_id, desafio, print_path)
            artefatos.append(str(alerta))

            aviso = ""
            if notificar:
                aviso = notificar_2fa_whatsapp(config, ordem_id, desafio)
                linhas.append(f"Notificação: {aviso}")

            espera = aguardar_aprovacao(page, timeout_s=timeout_2fa)
            linhas.append(
                f"2FA: {espera['status']} após {espera['aguardou_s']}s"
                + (f" (número para tocar: {desafio['numero']})" if desafio.get("numero") else "")
            )
            if espera["status"] != "aprovado":
                linhas.append(f"Alerta gravado em: {alerta}")
                return "\n".join(linhas), artefatos
            linhas.append("Login concluído após aprovação no celular.")
        else:
            linhas.append(f"Sessão autenticada após login: {'SIM' if _esta_logado(page) else 'NÃO'}")

        texto = _texto_tela(page)
        contas = emails_na_tela(texto)
        if contas:
            linhas.append("Contas visíveis: " + ", ".join(contas))
        return "\n".join(linhas), artefatos
    finally:
        try:
            contexto.close()
        finally:
            gerenciador.stop()


# --------------------------------------------------------------------------- #
# Despacho
# --------------------------------------------------------------------------- #

ACOES = ("listar", "abrir", "login", "guardar_senha", "remover_senha", "verificar_2fa")


def executar_gerenciar_contas(ordem, config: Config) -> tuple[str, list[str]]:
    """Despacha a ordem ``gerenciar_contas_google``."""
    acao = (getattr(ordem, "acao", "") or "listar").strip().lower()
    conta = getattr(ordem, "conta", "") or ""
    if acao not in ACOES:
        raise GoogleAccountsError(f"Ação inválida: {acao!r}. Use: {', '.join(ACOES)}")

    if getattr(ordem, "dry_run", False):
        return (
            f"[DRY-RUN] gerenciar_contas_google: acao={acao}, conta={conta or '(todas)'}. "
            "Nada foi aberto.",
            [],
        )

    if acao == "listar":
        perfis = listar_perfis(config)
        linhas = [f"{len(perfis)} perfil(is) no Chrome:"]
        for p in perfis:
            marca = " (padrão)" if p["padrao"] else ""
            existe = "" if p["existe"] else " [pasta ausente]"
            linhas.append(f"- {p['perfil']}: {p['email'] or '(sem conta)'} — {p['nome']}{marca}{existe}")
        return "\n".join(linhas), []

    if acao == "guardar_senha":
        if not conta:
            raise GoogleAccountsError("Informe 'conta' (e-mail) e 'senha'.")
        if not getattr(config, "permitir_senha_em_ordem", False):
            raise GoogleAccountsError(
                "Senha em ordem JSON está desabilitada por segurança. Use no PC:\n"
                "  python cli.py credencial <seu-email>\n"
                "A senha é digitada sem eco e vai direto para o Cofre do Windows. "
                "Se realmente precisar aceitar senha em ordem, defina "
                "ALLOW_ORDER_PASSWORDS=true no .env (não recomendado)."
            )
        senha = getattr(ordem, "senha", "") or ""
        if not senha:
            raise GoogleAccountsError("Informe 'senha' na ordem ou use 'cli.py credencial'.")
        return guardar_credencial(conta, senha), []

    if acao == "remover_senha":
        return remover_credencial(conta), []

    if acao == "abrir":
        return abrir_conta(
            config, conta, url=getattr(ordem, "url", "") or URL_CONTA, ordem_id=ordem.id
        )

    if acao == "login":
        return login_conta(
            config,
            conta,
            ordem_id=ordem.id,
            timeout_2fa=int(getattr(ordem, "timeout_s", None) or 120),
            notificar=bool(getattr(ordem, "notificar_whatsapp", True)),
        )

    # verificar_2fa — inspeção rápida sem login
    perfil = resolver_perfil(config, conta)
    gerenciador, contexto, page = _abrir_perfil_chrome(config, perfil, getattr(ordem, "url", "") or URL_CONTA)
    try:
        desafio = detectar_2fa(page)
        if not desafio:
            return f"Nenhum desafio 2FA na página atual ({page.url}).", []
        from .media_capture import capturar_print

        print_path = capturar_print(config, f"2fa_{ordem.id}")
        return f"Desafio 2FA: {desafio['instrucao']}\nPrint: {print_path}", [str(print_path)]
    finally:
        try:
            contexto.close()
        finally:
            gerenciador.stop()
