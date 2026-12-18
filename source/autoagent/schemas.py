"""Schema e validação das ordens (JSON) vindas da nuvem.

O contrato é o mesmo documentado em ``README.md`` (seção "Protocolo de
Comunicação"). A validação é feita à mão — sem pydantic — porque as mensagens
de erro precisam voltar para o usuário dentro do relatório de falha e precisam
ser autoexplicativas ("campo X é obrigatório para tipo Y").

Fluxo típico::

    ordem, erros = Order.parse(data)
    if erros:
        ...  # relatar
    else:
        executar(ordem)
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

# --------------------------------------------------------------------------- #
# Constantes do protocolo
# --------------------------------------------------------------------------- #

TIPOS: tuple[str, ...] = (
    "browser",
    "codigo",
    "script_local",
    "whatsapp_direto",
    "docx_e_whatsapp",
    "hibrido",
    "system_shell",
    "desktop_jarvis",
    "captura_midia",
    "gerenciar_contas_google",
    "system_guardian",
    "pc_assistant",
    "agendamento",
)

SHELLS: tuple[str, ...] = ("powershell", "pwsh", "cmd")

ACOES_MIDIA: tuple[str, ...] = ("print", "video", "ambos")
ACOES_CONTAS: tuple[str, ...] = (
    "listar", "abrir", "login", "guardar_senha", "remover_senha", "verificar_2fa",
)
ACOES_GUARDIAN: tuple[str, ...] = (
    "listar_apps", "abrir", "fechar", "instalar", "desinstalar", "processos",
    "travados", "conexoes", "scan", "status_defender", "assinatura", "auditar",
)
ACOES_PC_ASSISTANT: tuple[str, ...] = (
    "buscar_arquivos",
    "organizar_pasta",
    "renomear_em_lote",
    "encontrar_duplicados",
    "compactar_zip",
    "extrair_zip",
    "ler_documento",
    "criar_documento",
    "converter_documento",
    "ler_clipboard",
    "escrever_clipboard",
    "copiar_arquivo_clipboard",
    "controlar_janela",
    "controlar_midia",
    "alternar_tema",
    "notificar_toast",
    "telemetria_sistema",
    "limpar_temporarios",
    "processar_imagem",
    "ocr_arquivo",
    "buscar_url",
)
ACOES_AGENDAMENTO: tuple[str, ...] = ("criar", "listar", "remover", "pausar", "retomar")
TIPOS_SCAN: tuple[str, ...] = ("rapida", "completa", "arquivo")
BACKENDS_CODIGO: tuple[str, ...] = ("auto", "native", "dsh")
MODOS_GIT: tuple[str, ...] = ("auto", "criar_repo", "commit_e_push", "pr")

MODELOS: tuple[str, ...] = (
    "auto",
    "deepseek-api",
    "deepseek-reasoner",
    "deepseek-local",
    "gemma4-local",
    "gemini-flash",
    "gemini-pro",
    "vision-local",
    "vision-cloud",
)

MODELO_PADRAO = "deepseek-api"

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")


class OrderValidationError(ValueError):
    """Erros de validação agregados, com um item por problema encontrado."""

    def __init__(self, erros: list[str]) -> None:
        self.erros = erros
        super().__init__("; ".join(erros))


# --------------------------------------------------------------------------- #
# Ordem
# --------------------------------------------------------------------------- #

@dataclass(slots=True)
class Order:
    """Uma ordem de execução já validada."""

    id: str
    tipo: str
    modelo: str = MODELO_PADRAO
    instrucao: str = ""
    prioridade: int = 0
    timeout_s: int | None = None
    dry_run: bool = False
    criado_em: str = ""

    # campos específicos (None quando não se aplicam ao tipo)
    pasta_projeto: str = ""
    usar_rea: bool = False
    publicar_git: bool = False
    nome_repo: str = ""
    alvo: str = ""
    args: list[str] = field(default_factory=list)
    destinatario: str = ""
    mensagem: str = ""
    anexo: str = ""
    titulo_doc: str = ""
    paragrafos: list[str] = field(default_factory=list)
    caminho_doc: str = ""
    instrucao_codigo: str = ""
    instrucao_browser: str = ""
    allowed_domains: list[str] = field(default_factory=list)

    # --- system_shell (controle total do SO e da GUI) ---
    comando: str = ""
    comandos: list[str] = field(default_factory=list)
    gui_actions: list[dict[str, Any]] = field(default_factory=list)
    cwd: str = ""
    shell: str = "powershell"
    usar_perfil_principal: bool = False

    # --- JARVIS: economia, mídia, contas e sistema ---
    modo_economia: bool = False
    gravar_video: bool = False
    duracao_s: int = 0
    janela: str = ""
    acao: str = ""
    conta: str = ""
    senha: str = ""
    app: str = ""
    pid: int = 0
    caminho: str = ""
    scan_type: str = ""
    top: int = 0
    ordenar: str = ""
    fonte: str = ""
    max_steps: int = 0
    salvar_passos: bool = False
    notificar_whatsapp: bool = True
    enviar_whatsapp: bool = False
    incluir_winget: bool = False
    silencioso: bool = True
    modo_bloqueio: str = "windows"
    backend_codigo: str = "auto"
    modo_git: str = "auto"
    branch_pr: str = ""
    comando_servidor: str = ""
    porta_servidor: int = 0

    # --- PC Assistant & Agendamento ---
    parametros: dict[str, Any] = field(default_factory=dict)
    delay_s: int = 0
    interval_s: int = 0
    daily_time: str = ""
    schedule_id: str = ""
    trigger_type: str = ""
    ordem_agendada: dict[str, Any] = field(default_factory=dict)

    _raw: dict[str, Any] = field(default_factory=dict, repr=False)

    # -- construção ---------------------------------------------------------

    @classmethod
    def parse(cls, data: Any) -> Order:
        """Valida o dicionário e devolve a ordem ou levanta ``OrderValidationError``."""
        erros: list[str] = []

        if not isinstance(data, Mapping):
            raise OrderValidationError(
                [f"O JSON da ordem deve ser um objeto; recebi {type(data).__name__}."]
            )

        raw: dict[str, Any] = dict(data)

        oid = str(raw.get("id") or "").strip()
        if not oid:
            erros.append("Campo 'id' é obrigatório.")
        elif not _ID_RE.match(oid):
            erros.append(
                "Campo 'id' inválido: use 1-80 caracteres de [A-Za-z0-9_.-], "
                f"começando por letra ou número (recebi {oid!r})."
            )

        tipo = str(raw.get("tipo") or "").strip().lower()
        if not tipo:
            erros.append("Campo 'tipo' é obrigatório.")
        elif tipo not in TIPOS:
            erros.append(f"Campo 'tipo' inválido: {tipo!r}. Use um de: {', '.join(TIPOS)}.")

        modelo = str(raw.get("modelo") or MODELO_PADRAO).strip().lower()
        if modelo not in MODELOS:
            erros.append(
                f"Campo 'modelo' inválido: {modelo!r}. Use um de: {', '.join(MODELOS)}."
            )

        prioridade = _as_int(raw.get("prioridade"), 0)
        timeout_s = _as_opt_int(raw.get("timeout_s"))
        if timeout_s is not None and timeout_s <= 0:
            erros.append("Campo 'timeout_s' deve ser positivo.")
        dry_run = _as_bool(raw.get("dry_run"), False)

        # Campos comuns obrigatórios por tipo
        def need(campo: str) -> str:
            valor = str(raw.get(campo) or "").strip()
            if not valor:
                erros.append(f"Campo '{campo}' é obrigatório para tipo '{tipo}'.")
            return valor

        paragrafos: list[str] = []
        instrucao = str(raw.get("instrucao") or "").strip()
        pasta_projeto = str(raw.get("pasta_projeto") or "").strip()
        usar_rea = _as_bool(raw.get("usar_rea"), False)
        publicar_git = _as_bool(raw.get("publicar_git"), False)
        nome_repo = str(raw.get("nome_repo") or "").strip()
        alvo = str(raw.get("alvo") or "").strip()
        destinatario = str(raw.get("destinatario") or "").strip()
        mensagem = str(raw.get("mensagem") or "")
        anexo = str(raw.get("anexo") or "").strip()
        titulo_doc = str(raw.get("titulo_doc") or "").strip()
        caminho_doc = str(raw.get("caminho_doc") or "").strip()
        instrucao_codigo = str(raw.get("instrucao_codigo") or "").strip()
        instrucao_browser = str(raw.get("instrucao_browser") or "").strip()

        # --- system_shell ---
        comando_bruto = raw.get("comando")
        comandos: list[str] = []
        comando = ""
        if isinstance(comando_bruto, (list, tuple)):
            for i, c in enumerate(comando_bruto):
                if not isinstance(c, (str, int, float)):
                    erros.append(f"'comando[{i}]' deve ser string.")
                elif str(c).strip():
                    comandos.append(str(c).rstrip())
            comando = "\n".join(comandos)
        elif comando_bruto is not None:
            comando = str(comando_bruto).rstrip()
            if comando.strip():
                comandos = [comando]

        gui_actions: list[dict[str, Any]] = []
        gui_bruto = raw.get("gui_actions")
        if gui_bruto is not None:
            if not isinstance(gui_bruto, (list, tuple)):
                erros.append("Campo 'gui_actions' deve ser uma lista de objetos.")
            else:
                for i, acao in enumerate(gui_bruto):
                    if not isinstance(acao, Mapping):
                        erros.append(f"'gui_actions[{i}]' deve ser um objeto JSON.")
                        continue
                    nome_acao = str(acao.get("acao") or "").strip()
                    if not nome_acao:
                        erros.append(f"'gui_actions[{i}]' sem o campo 'acao'.")
                        continue
                    gui_actions.append(dict(acao))

        cwd = str(raw.get("cwd") or "").strip()
        shell = str(raw.get("shell") or "powershell").strip().lower()
        if shell not in SHELLS:
            erros.append(f"Campo 'shell' inválido: {shell!r}. Use um de: {', '.join(SHELLS)}.")

        usar_perfil_principal = _as_bool(raw.get("usar_perfil_principal"), False)

        # --- JARVIS / mídia / contas / sistema ---
        modo_economia = _as_bool(raw.get("modo_economia"), False)
        gravar_video = _as_bool(raw.get("gravar_video"), False)
        duracao_s = _as_int(raw.get("duracao_s"), 0)
        if duracao_s < 0:
            erros.append("Campo 'duracao_s' não pode ser negativo.")
        if duracao_s > 900:
            erros.append("Campo 'duracao_s' limitado a 900 segundos.")
        janela = str(raw.get("janela") or "").strip()
        acao = str(raw.get("acao") or "").strip().lower()
        conta = str(raw.get("conta") or "").strip()
        senha = str(raw.get("senha") or "")
        app = str(raw.get("app") or "").strip()
        pid = _as_int(raw.get("pid"), 0)
        caminho = str(raw.get("caminho") or "").strip()
        scan_type = str(raw.get("scan_type") or "").strip().lower()
        top = _as_int(raw.get("top"), 0)
        ordenar = str(raw.get("ordenar") or "").strip().lower()
        fonte = str(raw.get("fonte") or "").strip().lower()
        max_steps = _as_int(raw.get("max_steps"), 0)
        salvar_passos = _as_bool(raw.get("salvar_passos"), False)
        notificar_whatsapp = _as_bool(raw.get("notificar_whatsapp"), True)
        enviar_whatsapp = _as_bool(raw.get("enviar_whatsapp"), False)
        incluir_winget = _as_bool(raw.get("incluir_winget"), False)
        silencioso = _as_bool(raw.get("silencioso"), True)
        modo_bloqueio = str(raw.get("modo_bloqueio") or "windows").strip().lower()
        if modo_bloqueio not in {"windows", "logico"}:
            erros.append(f"Campo 'modo_bloqueio' inválido: {modo_bloqueio!r}. Use 'windows' ou 'logico'.")
        backend_codigo = str(raw.get("backend_codigo") or "auto").strip().lower()
        if backend_codigo not in BACKENDS_CODIGO:
            erros.append(
                f"Campo 'backend_codigo' inválido: {backend_codigo!r}. Use: {', '.join(BACKENDS_CODIGO)}."
            )
        modo_git = str(raw.get("modo_git") or "auto").strip().lower()
        if modo_git not in MODOS_GIT:
            erros.append(f"Campo 'modo_git' inválido: {modo_git!r}. Use: {', '.join(MODOS_GIT)}.")
        branch_pr = str(raw.get("branch_pr") or "").strip()
        comando_servidor = str(raw.get("comando_servidor") or "").strip()
        porta_servidor = _as_int(raw.get("porta_servidor"), 0)
        if porta_servidor < 0 or porta_servidor > 65535:
            erros.append("Campo 'porta_servidor' deve estar entre 0 e 65535.")

        # Alias "tarefa" para desktop_jarvis
        if not instrucao and raw.get("tarefa"):
            instrucao = str(raw.get("tarefa") or "").strip()

        if tipo == "browser" and not instrucao:
            erros.append("Campo 'instrucao' é obrigatório para tipo 'browser'.")
        elif tipo == "codigo":
            if not instrucao:
                erros.append("Campo 'instrucao' é obrigatório para tipo 'codigo'.")
            pasta_projeto = pasta_projeto or "projeto_sem_nome"
            if publicar_git and not nome_repo:
                nome_repo = pasta_projeto
        elif tipo == "script_local":
            alvo = need("alvo")
        elif tipo == "whatsapp_direto":
            destinatario = need("destinatario")
            if not mensagem.strip() and not anexo:
                erros.append(
                    "Tipo 'whatsapp_direto' exige 'mensagem' ou 'anexo'."
                )
        elif tipo == "docx_e_whatsapp":
            destinatario = need("destinatario")
            if not titulo_doc:
                erros.append("Campo 'titulo_doc' é obrigatório para tipo 'docx_e_whatsapp'.")
            paragrafos_bruto = raw.get("paragrafos")
            if paragrafos_bruto is None:
                erros.append("Campo 'paragrafos' é obrigatório para tipo 'docx_e_whatsapp'.")
            elif not isinstance(paragrafos_bruto, (list, tuple)):
                erros.append("Campo 'paragrafos' deve ser uma lista de strings.")
            else:
                for i, p in enumerate(paragrafos_bruto):
                    if not isinstance(p, str):
                        erros.append(f"'paragrafos[{i}]' deve ser string.")
                    elif p.strip():
                        paragrafos.append(p.rstrip())
        elif tipo == "hibrido":
            if not instrucao_codigo:
                erros.append("Campo 'instrucao_codigo' é obrigatório para tipo 'hibrido'.")
            if not instrucao_browser:
                erros.append("Campo 'instrucao_browser' é obrigatório para tipo 'hibrido'.")
            pasta_projeto = pasta_projeto or "projeto_sem_nome"
        elif tipo == "system_shell":
            if not comando.strip() and not gui_actions:
                erros.append(
                    "Tipo 'system_shell' exige 'comando' (string ou lista) e/ou 'gui_actions'."
                )
        elif tipo == "desktop_jarvis":
            if not instrucao and not gui_actions:
                erros.append(
                    "Tipo 'desktop_jarvis' exige 'instrucao' (objetivo) e/ou 'gui_actions'."
                )
        elif tipo == "captura_midia":
            acao = acao or "print"
            if acao not in ACOES_MIDIA:
                erros.append(f"Campo 'acao' inválido para 'captura_midia': {acao!r}. Use: {', '.join(ACOES_MIDIA)}.")
            if acao in {"video", "ambos"} and duracao_s <= 0:
                duracao_s = 10
            if enviar_whatsapp and not destinatario:
                erros.append("'enviar_whatsapp': true exige o campo 'destinatario'.")
        elif tipo == "gerenciar_contas_google":
            acao = acao or "listar"
            if acao not in ACOES_CONTAS:
                erros.append(f"Campo 'acao' inválido para 'gerenciar_contas_google': {acao!r}. Use: {', '.join(ACOES_CONTAS)}.")
            if acao in {"abrir", "login"} and not conta:
                erros.append(f"Tipo 'gerenciar_contas_google' com acao='{acao}' exige 'conta'.")
            if acao == "guardar_senha" and (not conta or not senha):
                erros.append("Ação 'guardar_senha' exige 'conta' (e-mail) e 'senha'.")
        elif tipo == "system_guardian":
            acao = acao or "auditar"
            if acao not in ACOES_GUARDIAN:
                erros.append(f"Campo 'acao' inválido para 'system_guardian': {acao!r}. Use: {', '.join(ACOES_GUARDIAN)}.")
            if acao in {"abrir", "instalar", "desinstalar"} and not app:
                erros.append(f"Ação '{acao}' exige o campo 'app'.")
            if acao == "fechar" and not (app or pid):
                erros.append("Ação 'fechar' exige 'app' (nome) ou 'pid'.")
            if acao == "assinatura" and not caminho:
                erros.append("Ação 'assinatura' exige o campo 'caminho'.")
            if acao == "scan":
                scan_type = scan_type or "rapida"
                if scan_type not in TIPOS_SCAN:
                    erros.append(f"Campo 'scan_type' inválido: {scan_type!r}. Use: {', '.join(TIPOS_SCAN)}.")
                if scan_type == "arquivo" and not caminho:
                    erros.append("scan_type='arquivo' exige o campo 'caminho'.")
        elif tipo == "pc_assistant":
            acao = acao or "telemetria_sistema"
            if acao not in ACOES_PC_ASSISTANT:
                erros.append(
                    f"Campo 'acao' inválido para 'pc_assistant': {acao!r}. Use: {', '.join(ACOES_PC_ASSISTANT)}."
                )
        elif tipo == "agendamento":
            acao = acao or "listar"
            if acao not in ACOES_AGENDAMENTO:
                erros.append(
                    f"Campo 'acao' inválido para 'agendamento': {acao!r}. Use: {', '.join(ACOES_AGENDAMENTO)}."
                )

        parametros_bruto = raw.get("parametros")
        parametros: dict[str, Any] = {}
        if parametros_bruto is not None:
            if not isinstance(parametros_bruto, Mapping):
                erros.append("Campo 'parametros' deve ser um objeto JSON.")
            else:
                parametros = dict(parametros_bruto)

        delay_s = max(0, _as_int(raw.get("delay_s"), 0))
        interval_s = max(0, _as_int(raw.get("interval_s"), 0))
        daily_time = str(raw.get("daily_time") or "").strip()
        schedule_id = str(raw.get("schedule_id") or "").strip()
        trigger_type = str(raw.get("trigger_type") or "").strip().lower()
        ordem_ag_bruto = raw.get("ordem_agendada")
        ordem_agendada: dict[str, Any] = {}
        if ordem_ag_bruto is not None:
            if not isinstance(ordem_ag_bruto, Mapping):
                erros.append("Campo 'ordem_agendada' deve ser um objeto JSON.")
            else:
                ordem_agendada = dict(ordem_ag_bruto)

        args_bruto = raw.get("args")
        args: list[str] = []
        if args_bruto is not None:
            if not isinstance(args_bruto, (list, tuple)):
                erros.append("Campo 'args' deve ser uma lista de strings.")
            else:
                for i, a in enumerate(args_bruto):
                    if not isinstance(a, (str, int, float)):
                        erros.append(f"'args[{i}]' deve ser string/número.")
                    else:
                        args.append(str(a))

        dominios_bruto = raw.get("allowed_domains")
        allowed_domains: list[str] = []
        if dominios_bruto is not None:
            if not isinstance(dominios_bruto, (list, tuple)):
                erros.append("Campo 'allowed_domains' deve ser uma lista de domínios.")
            else:
                allowed_domains = [str(d).strip().lower() for d in dominios_bruto if str(d).strip()]

        if erros:
            raise OrderValidationError(erros)

        return cls(
            id=oid,
            tipo=tipo,
            modelo=modelo,
            instrucao=instrucao,
            prioridade=prioridade,
            timeout_s=timeout_s,
            dry_run=dry_run,
            criado_em=str(raw.get("criado_em") or ""),
            pasta_projeto=_normalizar_pasta(pasta_projeto),
            usar_rea=usar_rea,
            publicar_git=publicar_git,
            nome_repo=_safe_repo(nome_repo),
            alvo=alvo,
            args=args,
            destinatario=destinatario,
            mensagem=mensagem,
            anexo=anexo,
            titulo_doc=titulo_doc,
            paragrafos=paragrafos,
            caminho_doc=caminho_doc,
            instrucao_codigo=instrucao_codigo,
            instrucao_browser=instrucao_browser,
            allowed_domains=allowed_domains,
            comando=comando,
            comandos=comandos,
            gui_actions=gui_actions,
            cwd=cwd,
            shell=shell,
            usar_perfil_principal=usar_perfil_principal,
            modo_economia=modo_economia,
            gravar_video=gravar_video,
            duracao_s=duracao_s,
            janela=janela,
            acao=acao,
            conta=conta,
            senha=senha,
            app=app,
            pid=pid,
            caminho=caminho,
            scan_type=scan_type,
            top=top,
            ordenar=ordenar,
            fonte=fonte,
            max_steps=max_steps,
            salvar_passos=salvar_passos,
            notificar_whatsapp=notificar_whatsapp,
            enviar_whatsapp=enviar_whatsapp,
            incluir_winget=incluir_winget,
            silencioso=silencioso,
            modo_bloqueio=modo_bloqueio,
            backend_codigo=backend_codigo,
            modo_git=modo_git,
            branch_pr=branch_pr,
            comando_servidor=comando_servidor,
            porta_servidor=porta_servidor,
            parametros=parametros,
            delay_s=delay_s,
            interval_s=interval_s,
            daily_time=daily_time,
            schedule_id=schedule_id,
            trigger_type=trigger_type,
            ordem_agendada=ordem_agendada,
            _raw=raw,
        )

    # -- assinatura ---------------------------------------------------------

    @staticmethod
    def canonical_bytes(payload: Mapping[str, Any]) -> bytes:
        """JSON canônico (sem o campo de assinatura) para HMAC."""
        limpo = {k: v for k, v in payload.items() if k != "assinatura"}
        return json.dumps(limpo, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")

    def signature(self, secret: str) -> str:
        return hmac.new(secret.encode("utf-8"), self.canonical_bytes(self._raw), hashlib.sha256).hexdigest()

    def verify(self, secret: str) -> bool:
        recebida = str(self._raw.get("assinatura") or "").strip().lower()
        if not recebida or not secret:
            return False
        return hmac.compare_digest(recebida, self.signature(secret))

    # -- helpers ------------------------------------------------------------

    @property
    def resumo(self) -> str:
        """Linha curta para logs."""
        extra = self.pasta_projeto or self.alvo or self.destinatario or ""
        if not extra and self.comando:
            extra = self.comando.strip().splitlines()[0][:60]
        if not extra and self.gui_actions:
            extra = f"{len(self.gui_actions)} ação(ões) de GUI"
        return f"[{self.id}] tipo={self.tipo} modelo={self.modelo}" + (f" alvo={extra}" if extra else "")

    @property
    def timeout_efetivo(self) -> int | None:
        return self.timeout_s

    def to_safe_dict(self) -> dict[str, Any]:
        """Versão redigida para relatório (sem assinatura nem segredos)."""
        from .security import redact_sensitive

        dados = redact_sensitive(dict(self._raw))
        dados.pop("assinatura", None)
        return dados


# --------------------------------------------------------------------------- #
# Conversores tolerantes
# --------------------------------------------------------------------------- #

def _as_bool(valor: Any, default: bool) -> bool:
    if valor is None:
        return default
    if isinstance(valor, bool):
        return valor
    if isinstance(valor, (int, float)):
        return bool(valor)
    texto = str(valor).strip().lower()
    if texto in {"1", "true", "sim", "yes", "on"}:
        return True
    if texto in {"0", "false", "nao", "não", "no", "off"}:
        return False
    return default


def _as_int(valor: Any, default: int) -> int:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return default


def _as_opt_int(valor: Any) -> int | None:
    if valor is None or valor == "":
        return None
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


def _safe_folder(nome: str) -> str:
    """Impede path traversal em nomes de pasta de projeto."""
    nome = nome.strip().replace("\\", "/")
    nome = nome.split("/")[-1]
    nome = re.sub(r'[<>:"|?*\x00-\x1f]', "", nome).strip(" .")
    if nome in {"", ".", ".."}:
        return "projeto_sem_nome"
    return nome[:80]


def _normalizar_pasta(nome: str) -> str:
    """Caminho absoluto passa intacto (autonomia total); nome simples é sanitizado.

    Um nome simples continua sendo resolvido para ``<PROJECTS_DIR>\\<nome>`` pelo
    motor de código; um caminho absoluto (``C:\\qualquer\\lugar``) é usado como
    veio, permitindo gerar projetos em qualquer pasta do disco.
    """
    if not nome:
        return ""
    expandido = os.path.expandvars(os.path.expanduser(nome.strip()))
    if Path(expandido).is_absolute() or expandido.startswith("\\\\"):
        return expandido
    return _safe_folder(expandido)


def _safe_repo(nome: str) -> str:
    nome = nome.strip()
    nome = re.sub(r"[^A-Za-z0-9_.-]", "-", nome).strip("-.")
    return nome[:100]


def utc_now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
