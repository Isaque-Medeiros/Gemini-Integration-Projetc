"""Inventário das funções do Climo (varredura completa de tipos e ações).

Serve a três propósitos:
1. ``python cli.py funcoes`` mostra tudo que o sistema sabe fazer, sem ler código;
2. documenta o contrato de cada tipo de tarefa num único lugar;
3. o teste ``tests/test_cobertura_total.py`` compara este inventário com o código
   real, garantindo que nenhuma ação fique órfã (documentada mas não implementada,
   ou implementada mas invisível para o modelo).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .schemas import (
    ACOES_AGENDAMENTO,
    ACOES_CONTAS,
    ACOES_GUARDIAN,
    ACOES_MIDIA,
    ACOES_PC_ASSISTANT,
    TIPOS,
)


@dataclass(frozen=True)
class Funcao:
    """Um tipo de tarefa: o que é, campos obrigatórios e ações aceitas."""

    tipo: str
    resumo: str
    campos: tuple[str, ...] = ()
    acoes: tuple[str, ...] = ()
    modelos: str = "nuvem ou local"


# Ações do modo visual (desktop_jarvis). Toda ação aqui precisa existir em
# DesktopJarvis.executar — o teste de cobertura compara as duas listas.
ACOES_DESKTOP: tuple[str, ...] = (
    "click_text",       # clica num controle pelo nome (UIA, com fallback OCR)
    "click_xy",         # clica em coordenada
    "double_click_xy",  # duplo clique em coordenada
    "right_click_xy",   # clique direito em coordenada
    "hover_xy",         # passa o mouse em coordenada
    "type",             # digita/cola num campo (acha pelo rótulo) e opcionalmente envia
    "hotkey",           # atalho (ctrl+s, alt+f4...)
    "press",            # uma tecla (enter, esc, tab...)
    "scroll",           # rolagem
    "drag",             # arrasta de x1,y1 para x2,y2
    "draw_path",        # desenha sequência contínua de pontos
    "mover",            # move o mouse sem clicar
    "fullscreen",       # F11
    "navigate",         # abre URL no navegador em foco
    "focus_window",     # traz uma janela para frente
    "open_app",         # abre um aplicativo instalado
    "close_app",        # encerra um processo
    "create_folder",    # cria pasta na Área de Trabalho (ou caminho absoluto)
    "clicar_primeiro_video",  # primeiro resultado de vídeo (YouTube)
    "wait",             # espera curta
    "ocr",              # lê o texto da tela (janela em foco)
    "screenshot",       # salva print e devolve o texto do OCR
    "lock_workstation",   # ativa o bloqueio Screen Shield / Windows
    "unlock_workstation", # desbloqueia o Screen Shield
    "objetivo_concluido",     # marca o objetivo do checklist como feito
    "done",             # encerra a tarefa com a resposta final
)

# Ações do modo DOM (browser/Playwright).
ACOES_BROWSER: tuple[str, ...] = (
    "goto",
    "click",
    "type",
    "press",
    "scroll",
    "extract",
    "wait",
    "finish",
)

FUNCOES: tuple[Funcao, ...] = (
    Funcao(
        "browser",
        "Navegação autônoma por DOM (Playwright) com observação→decisão→ação",
        ("instrucao",),
        ACOES_BROWSER,
    ),
    Funcao(
        "desktop_jarvis",
        "Opera o Windows de verdade (mouse/teclado/UIA) com checklist de objetivos",
        ("instrucao",),
        ACOES_DESKTOP,
    ),
    Funcao(
        "system_shell",
        "PowerShell livre, comandos e ações de GUI por script",
        ("comando",),
    ),
    Funcao("codigo", "Gera/executa código a partir de uma instrução", ("instrucao",)),
    Funcao("script_local", "Executa um script/programa local já existente", ("alvo",)),
    Funcao(
        "captura_midia",
        "Print e/ou vídeo da tela, com entrega opcional no WhatsApp",
        ("acao", "duracao_s", "janela", "destinatario"),
        ACOES_MIDIA,
    ),
    Funcao(
        "gerenciar_contas_google",
        "Perfis do Chrome, credenciais no keyring e ponte de 2FA",
        ("acao", "perfil", "conta"),
        ACOES_CONTAS,
    ),
    Funcao(
        "system_guardian",
        "Apps, processos, conexões, Defender e auditoria do sistema",
        ("acao",),
        ACOES_GUARDIAN,
    ),
    Funcao(
        "whatsapp_direto",
        "Envia mensagem/arquivo no WhatsApp Web",
        ("destinatario", "mensagem", "anexo"),
    ),
    Funcao(
        "docx_e_whatsapp",
        "Gera documento Word e envia no WhatsApp",
        ("destinatario", "titulo_doc", "paragrafos"),
    ),
    Funcao(
        "hibrido",
        "Encadeia código + browser + WhatsApp numa ordem",
        ("instrucao_codigo", "instrucao_browser"),
    ),
    Funcao(
        "pc_assistant",
        "Arquivos, ZIP, PDF/DOCX/XLSX, clipboard, janelas Win32, mídia/volume, telemetria, tema, OCR e HTTP",
        ("acao", "caminho", "parametros"),
        ACOES_PC_ASSISTANT,
        modelos="zero-token",
    ),
    Funcao(
        "agendamento",
        "Agenda lembretes e automações recorrentes (once, interval, daily)",
        ("acao", "trigger_type", "delay_s", "interval_s", "daily_time", "ordem_agendada"),
        ACOES_AGENDAMENTO,
        modelos="zero-token",
    ),
)


def por_tipo(tipo: str) -> Funcao | None:
    alvo = (tipo or "").strip().lower()
    for funcao in FUNCOES:
        if funcao.tipo == alvo:
            return funcao
    return None


def inventario() -> dict[str, object]:
    """Resumo pronto para relatório/tela."""
    return {
        "tipos": len(FUNCOES),
        "acoes_desktop": len(ACOES_DESKTOP),
        "acoes_browser": len(ACOES_BROWSER),
        "acoes_por_tipo": {f.tipo: list(f.acoes) for f in FUNCOES if f.acoes},
        "tipos_registrados": list(TIPOS),
        "divergencias": [f.tipo for f in FUNCOES if f.tipo not in TIPOS],
        "faltando": [t for t in TIPOS if por_tipo(t) is None],
    }


def formatar() -> str:
    """Tabela legível para o console."""
    linhas = [
        "=" * 78,
        " CLIMO - FUNCOES DISPONIVEIS",
        "=" * 78,
        f" {len(FUNCOES)} tipos de tarefa | {len(ACOES_DESKTOP)} acoes desktop | "
        f"{len(ACOES_BROWSER)} acoes browser",
        "",
        " TIPOS DE TAREFA",
        " " + "-" * 76,
    ]
    for funcao in FUNCOES:
        linhas.append(f" {funcao.tipo:<24} {funcao.resumo}")
        if funcao.campos:
            linhas.append(f" {'':<24} campos: {', '.join(funcao.campos)}")
        if funcao.acoes:
            linhas.append(f" {'':<24} acoes:  {', '.join(funcao.acoes)}")

    linhas += ["", " ACOES DO MODO VISUAL (desktop_jarvis)", " " + "-" * 76]
    for acao in ACOES_DESKTOP:
        linhas.append(f" - {acao}")
    linhas += ["", " ACOES DO MODO NAVEGADOR (browser)", " " + "-" * 76]
    for acao in ACOES_BROWSER:
        linhas.append(f" - {acao}")
    linhas.append("")
    return "\n".join(linhas)


__all__ = ["ACOES_BROWSER", "ACOES_DESKTOP", "FUNCOES", "Funcao", "formatar", "inventario", "por_tipo"]
