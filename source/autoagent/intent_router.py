"""Roteador de intenções do Dia 5 — Pensamento Livre, Opinião e Multitarefa.

Classifica cada mensagem/ordem em 4 modos claros:
  * ``chat_opinion``   — conversa reflexiva, crítica construtiva, brainstorm e
                         opinião própria fundamentada (sem enfileirar tarefa).
  * ``quick_action``   — ação rápida no PC ou sistema (geralmente < poucos segundos).
  * ``background_job`` — tarefa longa/pesada/auto-desempenho que roda em paralelo
                         no ``BackgroundJobPool`` sem bloquear o chat.
  * ``scheduled_task`` — tarefa recorrente ou agendada (reaproveita ``scheduler.py``).

Também expõe ``resource_lock_for_order`` para impedir disputas de mouse/tela ou
mesmo perfil do Chrome enquanto código, pesquisa e autodesempenho rodam juntos.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

IntentMode = Literal["chat_opinion", "quick_action", "background_job", "scheduled_task"]

OPINION_SYSTEM_PROMPT = (
    "Você é o Climo em modo de pensamento livre e opinião própria fundamentada.\n"
    "Regras:\n"
    "1. Posicione-se com clareza em vez de responder em cima do muro.\n"
    "2. Justifique seu ponto de vista com argumentos práticos (contexto, custo, risco, impacto).\n"
    "3. Aponte pelo menos um contra-argumento/risco relevante e uma alternativa viável.\n"
    "4. Feche com uma recomendação objetiva de próximo passo.\n"
    "5. Responda em português do Brasil, de forma direta, humana e sem enrolação.\n"
    "6. Retorne JSON válido no formato: "
    '{"modo": "conversa", "intent_mode": "chat_opinion", "resposta": "...", '
    '"posicao": "...", "pros": ["..."], "riscos": ["..."], "proximo_passo": "..."}'
)


def _normalize(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", (text or "").strip().lower())
    sem_acentos = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", sem_acentos).strip()


# Padrões de opinião / pensamento livre / brainstorm / recomendação
_OPINION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bo que (?:voce|vc) ach(?:a|ou)\b"),
    re.compile(r"\bqual (?:a )?sua opiniao\b"),
    re.compile(r"\bme d[ae] (?:uma |sua )?opiniao\b"),
    re.compile(r"\bqual (?:\w+ ){0,4}(?:voce|vc) recomenda\b"),
    re.compile(r"\bqual (?:stack|arquitetura|ferramenta|linguagem|framework|abordagem|melhor)\b"),
    re.compile(r"\bvale a pena\b"),
    re.compile(r"\bpros e contras\b"),
    re.compile(r"\bvantagens e desvantagens\b"),
    re.compile(r"\bcompensa\b"),
    re.compile(r"\bbrainstorm\b"),
    re.compile(r"\bpense comigo\b"),
    re.compile(r"\bcritique\b|\bcritica construtiva\b"),
    re.compile(r"\bcompar[ae]\b|\bdiferenca entre\b|\bmelhor entre\b"),
    re.compile(r"\bpor que usar\b|\bme explica\b|\bcomo funciona\b"),
    re.compile(r"\bdevo (?:usar|fazer|escolher|migrar|investir|comecar)\b"),
    re.compile(r"\bponto de vista\b|\bopina\b|\bdiscute comigo\b|\banalise critica\b"),
)

# Padrões de tarefa agendada (reaproveita scheduler.py)
_SCHEDULE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\btodo(?:s)? (?:os )?dias?\b"),
    re.compile(r"\btoda (?:manha|noite|tarde|semana|segunda|terca|quarta|quinta|sexta|sabado|domingo)\b"),
    re.compile(r"\bagend(?:e|ar|amento)\b"),
    re.compile(r"\bme lembr(?:e|ar)\b"),
    re.compile(r"\bdaqui a \d+\s*(?:min|minuto|minutos|hora|horas|seg|segundo|segundos)\b"),
    re.compile(r"\bas \d{1,2}[:h]\d{2}\b"),
    re.compile(r"\ba cada \d+\s*(?:min|hora|dia)\b"),
)

# Padrões de tarefa longa / pesada / autodesempenho em segundo plano
_BACKGROUND_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bauto[\s-]?desempenho\b|\bbenchmark\b|\botimiz(?:e|ar) (?:o )?sistema\b"),
    re.compile(r"\bpesquis(?:e|ar) (?:a fundo|sobre|no google|na web)\b|\bdeep research\b"),
    re.compile(r"\brefator(?:e|ar)\b|\bcri(?:e|ar) (?:um )?(?:app|projeto|site|sistema|script|api|modulo)\b"),
    re.compile(r"\baudit(?:e|ar|oria)\b|\banalis(?:e|ar) (?:o )?(?:projeto|repo|repositorio|codigo|logs?)\b"),
    re.compile(r"\bem segundo plano\b|\bem background\b|\bem paralelo\b"),
    re.compile(r"\bgrave? (?:um )?video\b|\bgravar a tela\b"),
    re.compile(r"\bcompil(?:e|ar)\b|\brode os testes\b|\bexecutar testes\b"),
    re.compile(r"\bger(?:e|ar) (?:um )?(?:relatorio|documento|docx)\b"),
)

# Padrões de ação curta direta no PC (não devem ser confundidos com opinião)
_EXPLICIT_ACTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\btir(?:e|a|ar) (?:um )?(?:print|screenshot|captura)\b"),
    re.compile(r"\b(?:abr[ae]|abrir|feche|fechar|instale|instalar) (?:o |a |os |as )?[a-z0-9]"),
    re.compile(r"\b(?:aument|diminu|abaix|silenci|mut)(?:e|a|ar)\b.*volume|\bmute\b"),
    re.compile(r"\bclique\b|\bclicar\b|\bdigite\b|\bdigitar\b"),
    re.compile(r"\benvi(?:e|ar) (?:um )?(?:whatsapp|email|mensagem)\b"),
    re.compile(r"\bexecut(?:e|ar) (?:o )?(?:comando|powershell|script)\b"),
    re.compile(r"\bstatus da cpu\b|\btelemetria\b|\blimpar temporarios\b"),
)


@dataclass(frozen=True, slots=True)
class IntentDecision:
    """Resultado estruturado da classificação de intenção."""

    mode: IntentMode
    reason: str
    resource_lock: str = "general"
    confidence: float = 0.8
    system_prompt: str = ""
    is_long_running: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "reason": self.reason,
            "resource_lock": self.resource_lock,
            "confidence": round(self.confidence, 2),
            "is_long_running": self.is_long_running,
        }


def resource_lock_for_order(order_data: Mapping[str, Any] | None) -> str:
    """Determina a categoria de lock para execução paralela segura.

    * ``screen`` — exclusivo (mouse, teclado, captura, desktop_jarvis, reactive_watch).
    * ``browser:<perfil>`` — exclusivo por perfil do Chrome.
    * ``code`` / ``research`` / ``self_perf`` / ``cpu`` / ``network`` / ``general`` — paralelos.
    """
    if not order_data:
        return "general"

    tipo = str(order_data.get("tipo") or "").strip().lower()
    acao = str(order_data.get("acao") or "").strip().lower()
    texto = _normalize(
        f"{order_data.get('instrucao') or ''} {order_data.get('instrucao_codigo') or ''} "
        f"{order_data.get('instrucao_browser') or ''} {order_data.get('comando') or ''}"
    )

    if tipo in {"desktop_jarvis", "captura_midia"}:
        return "screen"

    if tipo == "system_shell":
        if order_data.get("gui_actions") or acao in {"gui", "mouse", "teclado", "reactive_watch"}:
            return "screen"
        if "benchmark" in texto or "auto desempenho" in texto or "autodesempenho" in texto:
            return "self_perf"
        return "cpu"

    if tipo in {"browser", "whatsapp_direto", "docx_e_whatsapp", "gerenciar_contas_google"}:
        perfil = str(
            order_data.get("perfil")
            or order_data.get("conta")
            or order_data.get("profile")
            or ("principal" if order_data.get("usar_perfil_principal") else "default")
        ).strip().lower()
        perfil_limpo = re.sub(r"[^a-z0-9_-]+", "_", perfil)[:32] or "default"
        return f"browser:{perfil_limpo}"

    if tipo == "codigo":
        return "code"

    if tipo == "script_local":
        if "benchmark" in texto or "desempenho" in texto or "perf" in texto:
            return "self_perf"
        return "cpu"

    if tipo == "hibrido":
        if order_data.get("instrucao_browser"):
            return "browser:default"
        return "code"

    if tipo == "pc_assistant":
        if acao in {"controlar_janela", "controlar_midia"}:
            return "screen"
        if acao == "buscar_url":
            return "network"
        if acao == "telemetria_sistema":
            return "self_perf"
        return "cpu"

    if tipo == "system_guardian":
        if acao in {"abrir", "fechar"}:
            return "screen"
        if acao in {"conexoes", "auditar", "scan"}:
            return "self_perf"
        return "cpu"

    if tipo == "agendamento":
        return "general"

    if "pesquis" in texto or "search" in texto:
        return "research"
    if "auto desempenho" in texto or "benchmark" in texto or "autodesempenho" in texto:
        return "self_perf"
    return "general"


def is_opinion_question(text: str) -> bool:
    """Identifica perguntas de opinião, brainstorm ou análise crítica sem ordem de PC."""
    norm = _normalize(text)
    if not norm:
        return False
    if any(p.search(norm) for p in _EXPLICIT_ACTION_PATTERNS):
        return False
    if any(p.search(norm) for p in _OPINION_PATTERNS):
        return True
    # Perguntas abertas terminando em '?' que não pedem ação no PC
    if norm.endswith("?") and len(norm.split()) >= 5:
        if re.search(r"\b(acha|achou|recomenda|melhor|pior|vale|opina|sugere|prefere|deveria|como|por que)\b", norm):
            return True
    return False


def classify_intent(
    text: str,
    *,
    order_dict: Mapping[str, Any] | None = None,
    has_schedule_cue: bool = False,
) -> IntentDecision:
    """Classifica texto/ordem em um dos 4 modos do Dia 5."""
    norm = _normalize(text)

    if order_dict is not None:
        tipo = str(order_dict.get("tipo") or "").strip().lower()
        lock = resource_lock_for_order(order_dict)
        if tipo == "agendamento":
            return IntentDecision(
                mode="scheduled_task",
                reason="Ordem de agendamento recorrente/programado.",
                resource_lock="general",
                confidence=0.95,
                is_long_running=False,
            )
        if tipo in {"codigo", "script_local", "browser", "hibrido", "docx_e_whatsapp"} or lock in {
            "code",
            "research",
            "self_perf",
        }:
            return IntentDecision(
                mode="background_job",
                reason=f"Tarefa de longa duração ({tipo or lock}) adequada ao pool em segundo plano.",
                resource_lock=lock,
                confidence=0.9,
                is_long_running=True,
            )
        return IntentDecision(
            mode="quick_action",
            reason=f"Ação direta de execução curta ({tipo or 'pc'}).",
            resource_lock=lock,
            confidence=0.85,
            is_long_running=False,
        )

    if has_schedule_cue or any(p.search(norm) for p in _SCHEDULE_PATTERNS):
        return IntentDecision(
            mode="scheduled_task",
            reason="Expressão temporal ou pedido de lembrete/agendamento detectado.",
            resource_lock="general",
            confidence=0.88,
            is_long_running=False,
        )

    if any(p.search(norm) for p in _BACKGROUND_PATTERNS) and not is_opinion_question(text):
        lock = "self_perf" if re.search(r"desempenho|benchmark|otimiz|auditor", norm) else (
            "research" if re.search(r"pesquis|deep research", norm) else "code"
        )
        return IntentDecision(
            mode="background_job",
            reason="Pedido de execução pesada ou contínua em segundo plano.",
            resource_lock=lock,
            confidence=0.86,
            is_long_running=True,
        )

    if is_opinion_question(text):
        return IntentDecision(
            mode="chat_opinion",
            reason="Pergunta de opinião, análise crítica ou brainstorm detectada.",
            resource_lock="general",
            confidence=0.9,
            system_prompt=OPINION_SYSTEM_PROMPT,
            is_long_running=False,
        )

    if any(p.search(norm) for p in _EXPLICIT_ACTION_PATTERNS):
        return IntentDecision(
            mode="quick_action",
            reason="Comando direto de controle do PC detectado.",
            resource_lock="screen" if re.search(r"print|screenshot|clique|volume|abrir|abre", norm) else "cpu",
            confidence=0.84,
            is_long_running=False,
        )

    return IntentDecision(
        mode="chat_opinion",
        reason="Conversa aberta direcionada para raciocínio livre.",
        resource_lock="general",
        confidence=0.55,
        system_prompt=OPINION_SYSTEM_PROMPT,
        is_long_running=False,
    )


def compose_opinion_fallback(text: str) -> str:
    """Resposta opinativa estruturada quando nenhum LLM está disponível (sem enfileirar tarefa)."""
    norm = _normalize(text)
    if "stack" in norm or "framework" in norm or "tecnologia" in norm or "linguagem" in norm:
        return (
            "Minha opinião direta: comece simples com **Python (FastAPI) no backend + React/TypeScript no frontend** "
            "para ganhar velocidade de entrega e ótima manutenibilidade.\n\n"
            "- **Por que eu escolho isso:** ecossistema maduro, ótimo suporte a IA/automação e baixo atrito para evoluir.\n"
            "- **Risco principal:** se o foco for alta concorrência em tempo real ou app mobile nativo pesado, pode exigir otimização extra ou Go/Kotlin depois.\n"
            "- **Próximo passo:** defina o fluxo principal do MVP e valide o gargalo real antes de adicionar complexidade."
        )
    if "ideia" in norm or "vale a pena" in norm or "compensa" in norm:
        return (
            "Minha opinião honesta: a ideia **vale a pena ser testada em versão enxuta** antes de investir pesado nela.\n\n"
            "- **Ponto forte:** resolver uma dor real com escopo focado reduz risco e acelera feedback de usuários reais.\n"
            "- **Principal risco:** tentar construir tudo de uma vez e atrasar a validação prática.\n"
            "- **Próximo passo:** corte o escopo para 1 problema central, faça um protótipo rápido em 1–2 dias e meça o uso real."
        )
    return (
        "Minha posição direta: prefiro abordar isso de forma pragmática, priorizando **clareza e retorno rápido** antes de otimizar detalhes secundários.\n\n"
        "- **Vantagem:** reduz retrabalho e mantém o sistema fácil de evoluir.\n"
        "- **Risco:** sem definir um critério objetivo de sucesso, fica fácil perder foco.\n"
        "- **Próximo passo:** me diga o objetivo principal e sua restrição de tempo/orçamento para eu cravar uma recomendação mais específica."
    )
