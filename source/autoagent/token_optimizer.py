"""Otimizador de tokens: bypass determinístico, roteamento local, compressão e telemetria.

Intercepta cada ordem **antes** de qualquer chamada de LLM e decide o caminho mais
barato que resolve a tarefa:

1. **Zero-Token** — se a tarefa é determinística (shell, print, winget, WhatsApp
   direto, abrir URL sem interação...), executa em Python puro e não chama API.
2. **Roteamento local** — tarefa de interpretação leve + Ollama ativo ⇒ modelo
   local (`gemma4-local`/`deepseek-local`), deixando a nuvem para raciocínio
   pesado e geração de código.
3. **Compressão de contexto** — o estado de tela/DOM é podado antes de ir ao
   modelo (elementos interativos numerados, texto colapsado), reduzindo o prompt.
4. **Telemetria** — cada chamada registra tokens estimados por tarefa, e o
   relatório mostra gasto vs. economia.

A telemetria é *thread-local* porque cada ordem roda no worker do watcher; assim
duas tarefas nunca misturam contagem.
"""

from __future__ import annotations

import re
import threading
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from .config import Config
from .logging_setup import get_logger

log = get_logger("token_optimizer")

# Estimativa padrão: ~4 caracteres por token (bom para PT-BR + código).
CHARS_POR_TOKEN = 4

# Economia estimada quando evitamos uma execução de agente por completo.
ECONOMIA_BYPASS_ESTIMADA = 1500


# --------------------------------------------------------------------------- #
# Telemetria
# --------------------------------------------------------------------------- #

@dataclass
class Telemetria:
    """Contadores de uma execução (uma ordem)."""

    chamadas: int = 0
    chamadas_locais: int = 0
    tokens_prompt: int = 0
    tokens_resposta: int = 0
    tokens_economizados: int = 0
    tokens_cache: int = 0  # parte do prompt que a API cobrou como cache hit
    usos_reais: int = 0    # quantas chamadas trouxeram usage real (não estimativa)
    modelos: Counter = field(default_factory=Counter)
    motivos: list[str] = field(default_factory=list)

    @property
    def tokens_totais(self) -> int:
        return self.tokens_prompt + self.tokens_resposta

    def resumo(self) -> dict[str, Any]:
        return {
            "chamadas_llm": self.chamadas,
            "chamadas_locais": self.chamadas_locais,
            "chamadas_nuvem": self.chamadas - self.chamadas_locais,
            "tokens_prompt": self.tokens_prompt,
            "tokens_resposta": self.tokens_resposta,
            "tokens_totais": self.tokens_totais,
            "tokens_cache": self.tokens_cache,
            "usos_reais": self.usos_reais,
            "tokens_economizados": self.tokens_economizados,
            "economia_percentual": round(
                100 * self.tokens_economizados / (self.tokens_totais + self.tokens_economizados), 1
            )
            if (self.tokens_totais + self.tokens_economizados)
            else 0.0,
            "modelos": dict(self.modelos),
            "motivos": list(self.motivos),
        }


_local = threading.local()


def obter_telemetria() -> Telemetria:
    """Telemetria da thread atual (criada sob demanda)."""
    tel = getattr(_local, "telemetria", None)
    if tel is None:
        tel = Telemetria()
        _local.telemetria = tel
    return tel


def zerar_telemetria() -> Telemetria:
    """Começa uma nova contagem (chamado no início de cada ordem)."""
    tel = Telemetria()
    _local.telemetria = tel
    return tel


def estimar_tokens(texto: str) -> int:
    if not texto:
        return 0
    return max(1, len(texto) // CHARS_POR_TOKEN)


def _ler_uso(uso: Any) -> tuple[int | None, int | None, int]:
    """Extrai (prompt_tokens, completion_tokens, cache_hit) do ``usage`` da API.

    Aceita objeto do SDK ou dict, e cobre os dois formatos de cache:
    ``prompt_cache_hit_tokens`` (DeepSeek) e ``prompt_tokens_details.cached_tokens``
    (OpenAI/outros).
    """
    if uso is None:
        return None, None, 0

    def campo(obj: Any, nome: str) -> Any:
        if isinstance(obj, dict):
            return obj.get(nome)
        return getattr(obj, nome, None)

    prompt = campo(uso, "prompt_tokens")
    if prompt is None:
        return None, None, 0

    resposta = campo(uso, "completion_tokens") or 0
    cache = campo(uso, "prompt_cache_hit_tokens")
    if cache is None:
        detalhes = campo(uso, "prompt_tokens_details")
        if detalhes is not None:
            cache = campo(detalhes, "cached_tokens")

    try:
        return int(prompt), int(resposta), int(cache or 0)
    except (TypeError, ValueError):
        return None, None, 0


TOKENS_POR_IMAGEM_ESTIMATIVA = 258


def _extrair_texto_e_imagens(mensagens: list[dict[str, Any]] | str) -> tuple[str, int]:
    """Extrai texto visível e contagem de imagens sem serializar base64 bruto."""
    if isinstance(mensagens, str):
        return mensagens, 0

    textos: list[str] = []
    qtd_imagens = 0
    for m in mensagens:
        content = m.get("content", "")
        if isinstance(content, str):
            textos.append(content)
        elif isinstance(content, (list, tuple)):
            for parte in content:
                if isinstance(parte, str):
                    textos.append(parte)
                elif isinstance(parte, dict):
                    tipo = str(parte.get("type") or "").lower()
                    if tipo in {"image", "image_url"}:
                        qtd_imagens += 1
                    elif "text" in parte:
                        textos.append(str(parte.get("text") or ""))
                elif hasattr(parte, "type"):
                    if getattr(parte, "type", "") == "image":
                        qtd_imagens += 1
                    else:
                        textos.append(str(getattr(parte, "text", "") or ""))
        elif content is not None:
            textos.append(str(content))
    return "\n".join(textos), qtd_imagens


def registrar_chamada(
    mensagens: list[dict[str, Any]] | str,
    resposta: str,
    modelo: str,
    local: bool = False,
    uso: Any = None,
) -> None:
    """Chamado pelo cliente LLM após cada resposta bem-sucedida.

    ``uso`` é o objeto ``usage`` da API. Quando existe, os números são EXATOS
    (inclusive ``prompt_cache_hit_tokens``, que o cache de prefixo da DeepSeek
    devolve); sem ele, cai na estimativa por caracteres (+ estimativa fixa por
    imagem em prompts multimodais).
    """
    prompt, qtd_imagens = _extrair_texto_e_imagens(mensagens)
    tokens_prompt_estimados = estimar_tokens(prompt) + qtd_imagens * TOKENS_POR_IMAGEM_ESTIMATIVA

    tel = obter_telemetria()
    tel.chamadas += 1
    tel.modelos[modelo] += 1

    prompt_real, resposta_real, cache = _ler_uso(uso)
    if prompt_real is None:
        tel.tokens_prompt += tokens_prompt_estimados
        tel.tokens_resposta += estimar_tokens(resposta)
    else:
        tel.usos_reais += 1
        tel.tokens_prompt += prompt_real
        tel.tokens_resposta += resposta_real or 0
        tel.tokens_cache += cache

    if local:
        tel.chamadas_locais += 1
        # Se fosse na nuvem, o mesmo prompt custaria o mesmo tanto:
        tel.tokens_economizados += tokens_prompt_estimados + estimar_tokens(resposta)
        if "roteado para modelo local" not in tel.motivos:
            tel.motivos.append("roteado para modelo local")


def registrar_economia(tokens: int, motivo: str) -> None:
    tel = obter_telemetria()
    tel.tokens_economizados += max(0, int(tokens))
    if motivo not in tel.motivos:
        tel.motivos.append(motivo)


def registrar_etapa_multimodelo(
    etapa: str,
    modelo: str,
    tokens_usados: int,
    tokens_economizados: int = 0,
) -> None:
    """Consolida gasto e economia de uma etapa multi-modelo na telemetria atual."""
    tel = obter_telemetria()
    if tokens_usados > 0:
        tel.chamadas += 1
        tel.tokens_prompt += int(tokens_usados)
        if "local" in (modelo or "").lower():
            tel.chamadas_locais += 1
        tel.modelos[modelo] += 1
    if tokens_economizados > 0:
        tel.tokens_economizados += int(tokens_economizados)
    tag = f"etapa:{etapa}->{modelo}"
    if tag not in tel.motivos:
        tel.motivos.append(tag)


def formato_telemetria(resumo: dict[str, Any] | None = None) -> str:
    """Linha legível para relatório."""
    dados = resumo or obter_telemetria().resumo()
    if not dados.get("chamadas_llm") and not dados.get("tokens_economizados"):
        return "sem chamadas de LLM (0 tokens)"
    return (
        f"{dados['chamadas_llm']} chamada(s) — {dados['tokens_totais']} tokens gastos, "
        f"{dados['tokens_economizados']} economizados "
        f"({dados['economia_percentual']}% de economia)"
    )


# --------------------------------------------------------------------------- #
# Compressão de contexto
# --------------------------------------------------------------------------- #

_RE_ESPACOS = re.compile(r"[ \t\u00a0]+")
_RE_LINHAS_VAZIAS = re.compile(r"\n{2,}")
_RE_LIXO = re.compile(r"^[\W_]+$")


def compactar_texto(texto: str, max_chars: int = 1200) -> str:
    """Colapsa espaços, remove ruído e corta o excesso.

    Linhas repetidas são preservadas (tabelas e listas podem ter propósitos
    repetidos legítimos); só a repetição imediatamente consecutiva é colapsada.
    """
    if not texto:
        return ""

    linhas: list[str] = []
    anterior = ""
    for bruta in texto.splitlines():
        linha = _RE_ESPACOS.sub(" ", bruta).strip()
        if not linha or _RE_LIXO.match(linha):
            continue
        if linha == anterior:
            continue
        anterior = linha
        linhas.append(linha)

    resultado = _RE_LINHAS_VAZIAS.sub("\n", "\n".join(linhas))
    if len(resultado) > max_chars:
        resultado = resultado[:max_chars].rstrip() + "\n[... truncado]"
    return resultado


def compactar_elementos(
    itens: list[dict[str, Any]],
    max_itens: int = 45,
    *,
    rotulo: str = "Elemento",
    preservar_indice: bool = False,
) -> tuple[str, int]:
    """Numera e deduplica controles/elementos para o prompt.

    Retorna ``(texto_numerado, total_considerado)``. O formato
    ``[1] Botão: Entrar`` é o que o modelo lê — quanto menos ruído, menos token
    e menos erro de índice.

    ``preservar_indice=True`` mantém o índice original do item (campo
    ``indice``/``i``) em vez de renumerar. É obrigatório quando o modelo precisa
    devolver esse número para o código clicar — renumerar quebraria o vínculo
    com o DOM.

    Controles repetidos (dois botões "Excluir", por exemplo) são preservados:
    removê-los silenciosamente deixaria um índice inacessível ao modelo.
    """
    linhas: list[str] = []
    considerados = 0

    for item in itens:
        if considerados >= max_itens:
            break
        # Aceita tanto dicts de UIA quanto de DOM.
        tipo = str(item.get("tipo") or item.get("tag") or item.get("control_type") or rotulo)
        texto = str(
            item.get("rotulo")
            or item.get("nome")
            or item.get("texto")
            or item.get("value")
            or ""
        ).strip()
        texto = _RE_ESPACOS.sub(" ", texto)[:110]
        if not texto:
            continue

        considerados += 1
        numero = considerados
        if preservar_indice:
            original = item.get("indice", item.get("i"))
            if isinstance(original, int):
                numero = original

        extras = []
        for campo, prefixo in (("href", "href"), ("desabilitado", "off")):
            valor = item.get(campo)
            if valor:
                extras.append(f"{prefixo}:{valor}")
        sufixo = f" ({', '.join(extras)})" if extras else ""
        linhas.append(f"[{numero}] {tipo.capitalize()}: {texto}{sufixo}")

    return "\n".join(linhas), considerados


def reducao_estimada(texto_original: str, texto_compactado: str) -> float:
    """Percentual de redução (para log/telemetria)."""
    if not texto_original:
        return 0.0
    return round(100 * (1 - len(texto_compactado) / len(texto_original)), 1)


# --------------------------------------------------------------------------- #
# Planejamento
# --------------------------------------------------------------------------- #

# Tipos que nunca chamam LLM por si só.
TIPOS_ZERO_TOKEN = {
    "system_shell",
    "script_local",
    "whatsapp_direto",
    "docx_e_whatsapp",
    "captura_midia",
    "gerenciar_contas_google",
    "system_guardian",
    "pc_assistant",
    "agendamento",
}

# Tipos que chamam LLM e, portanto, podem ser otimizados.
TIPOS_LLM = {"browser", "desktop_jarvis", "hibrido"}

_VERBO_DIRETO = re.compile(
    r"^\s*(abr[ae]ir?|abr[ae]|visite|visitar|acesse|acessar|ir para|navegue at[ée]|v[áa] para)\b",
    re.IGNORECASE,
)
_VERBOS_INTERACAO = re.compile(
    r"\b(clique|clicar|preencha|preencher|digite|digitar|extraia|extrair|resuma|resumir|"
    r"compare|comparar|baixe|baixar|envie|enviar|login|fa[çc]a|entre|selecione|selecionar|"
    r"marque|role|scroll|colete|coletar|liste|listar|pesquise|busque|pre[çc]o|compre)\b",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://[^\s\"'<>)\]]+", re.IGNORECASE)

_PALAVRAS_PESADAS = re.compile(
    r"\b(arquitetura|refator|implemente|implementar|m[úu]ltiplos arquivos|projeto completo|"
    r"teste unit[áa]rio|migre|migrar|analise|auditoria de c[óo]digo|crie um sistema)\b",
    re.IGNORECASE,
)

_PALAVRAS_COMPLEXAS_GUI = re.compile(
    r"\b(desenh\w*|pincel|canvas|anex\w*|envie\s+(?:uma\s+)?(?:imagem|foto|arquivo)|"
    r"mand[ea]\s+.{0,25}(?:imagem|foto|arquivo)|google\s+chat|conversa|arrast\w*|drag|"
    r"multi\w*|passo|etapa|depois|em\s+seguida|configure|crie|compare|login|autentic\w*|"
    r"bloque\w*|desbloque\w*)\b",
    re.IGNORECASE,
)

_VERBOS_ACAO_MULTI = re.compile(
    r"\b(abr[aei]\w*|acess\w*|naveg\w*|cliqu\w*|preench\w*|digit\w*|escrev\w*|"
    r"desenh\w*|envi\w*|mand\w*|anex\w*|pesquis\w*|busqu\w*|selecion\w*|arrast\w*|"
    r"feche|fechar|toque|tocar|reproduz\w*)\b",
    re.IGNORECASE,
)

_CONECTORES_MULTI = re.compile(r"\b(?:e|depois|ent[ãa]o|em\s+seguida)\b|[;,]", re.IGNORECASE)


@dataclass(slots=True)
class Plano:
    """Decisão de execução para uma ordem."""

    zero_token: bool = False
    motivo: str = ""
    modelo: str = ""
    forcou_local: bool = False
    url_direta: str = ""
    max_texto: int = 3000
    max_itens: int = 90
    modo_economia: bool = False

    def descrever(self) -> str:
        partes = [f"modelo={self.modelo or '(nenhum)'}"]
        if self.zero_token:
            partes.append("ZERO-TOKEN")
        if self.forcou_local:
            partes.append("LOCAL")
        if self.modo_economia:
            partes.append("ECONOMIA")
        if self.motivo:
            partes.append(self.motivo)
        return " | ".join(partes)


def _tarefa_leve(instrucao: str) -> bool:
    """Heurística: interpretação leve vs. raciocínio pesado ou GUI multi-etapa."""
    texto = (instrucao or "").strip()
    if not texto:
        return False
    if len(texto) > 320:
        return False
    if _PALAVRAS_PESADAS.search(texto) or _PALAVRAS_COMPLEXAS_GUI.search(texto):
        return False
    if _CONECTORES_MULTI.search(texto) and len(_VERBOS_ACAO_MULTI.findall(texto)) >= 2:
        return False
    return True


def url_direta(instrucao: str) -> str:
    """URL isolada quando a ordem é só 'abrir tal site' (sem interação)."""
    if not instrucao:
        return ""
    urls = _URL_RE.findall(instrucao)
    if len(urls) != 1:
        return ""
    if not _VERBO_DIRETO.search(instrucao):
        return ""
    if _VERBOS_INTERACAO.search(instrucao):
        return ""
    if len(instrucao) > 220:
        return ""
    return urls[0].rstrip(".,;")


def planejar(ordem, config: Config, llm=None) -> Plano:
    """Decide o caminho mais econômico para a ordem.

    É uma função **pura**: não altera a telemetria. Quem sabe se a economia
    realmente aconteceu é o executor — antes, ``planejar`` era chamado duas
    vezes (no plano e dentro do bypass) e a economia era contada em dobro.
    """
    modo = bool(getattr(ordem, "modo_economia", False)) or bool(config.token_economy_modo)
    plano = Plano(modo_economia=modo, modelo=getattr(ordem, "modelo", "") or "deepseek-api")

    if not modo:
        return plano

    # Compressão agressiva quando economia está ligada.
    plano.max_texto = 1200
    plano.max_itens = 45

    tipo = getattr(ordem, "tipo", "")

    if tipo in TIPOS_ZERO_TOKEN:
        plano.zero_token = True
        plano.motivo = "tarefa determinística (não precisa de IA)"
        return plano

    if tipo == "codigo":
        from .tasks.code import resolver_backend_codigo

        backend = resolver_backend_codigo(
            getattr(ordem, "backend_codigo", "auto"),
            plano.modelo,
            config,
        )
        if backend == "dsh":
            plano.zero_token = True
            plano.motivo = "motor de código externo (dsh) — sem consumo desta API"
        elif llm is not None and plano.modelo == "auto":
            plano.modelo = llm.select_route("coder")
            plano.motivo = "motor nativo de código Multi-LLM"
        return plano

    # desktop_jarvis com apenas ações explícitas: Python puro, sem LLM.
    if tipo == "desktop_jarvis" and getattr(ordem, "gui_actions", None) and not getattr(ordem, "instrucao", ""):
        plano.zero_token = True
        plano.motivo = "gui_actions explícitas (sem decisão de IA)"
        return plano

    if tipo == "browser":
        url = url_direta(getattr(ordem, "instrucao", ""))
        if url:
            plano.zero_token = True
            plano.url_direta = url
            plano.motivo = "abertura de URL direta, sem interação"
            return plano

    # Roteamento local para tarefas leves.
    instrucao = getattr(ordem, "instrucao", "") or getattr(ordem, "instrucao_codigo", "")
    if llm is not None and _tarefa_leve(instrucao) and plano.modelo.startswith("deepseek-") and plano.modelo != "deepseek-local":
        if llm.ollama_available():
            plano.modelo = "gemma4-local"
            plano.forcou_local = True
            plano.motivo = "tarefa leve roteada para modelo local"
            log.info("Economia: '%s' roteada para gemma4-local", tipo)
        else:
            plano.motivo = "Ollama offline: mantido na nuvem"

    return plano


# --------------------------------------------------------------------------- #
# Execução do bypass
# --------------------------------------------------------------------------- #

def executar_bypass(ordem, config: Config, plano: Plano | None = None) -> tuple[str, list[str]] | None:
    """Executa o caso zero-token de abrir URL. ``None`` = não é bypass.

    Recebe o ``plano`` já calculado para não replanejar (e não duplicar
    telemetria). Os demais tipos determinísticos continuam pelo despacho normal
    do executor, que já não chama LLM — aqui só tratamos o caso que
    **substituiria** uma execução de agente.
    """
    plano = plano or planejar(ordem, config)
    if not plano.zero_token or not plano.url_direta:
        return None

    if getattr(ordem, "dry_run", False):
        return (
            f"[DRY-RUN][ZERO-TOKEN] Abriria {plano.url_direta} sem chamar LLM.\n"
            f"Motivo: {plano.motivo}",
            [],
        )

    try:
        from playwright.sync_api import sync_playwright

        from .security import validate_url
        from .tasks.chrome import abrir_contexto, pagina_de_trabalho

        url = validate_url(plano.url_direta, config.allowed_domains)
        with sync_playwright() as p:
            contexto = abrir_contexto(
                p,
                config,
                usar_perfil_principal=bool(getattr(ordem, "usar_perfil_principal", False)),
                headless=config.browser_headless,
            )
            try:
                page = pagina_de_trabalho(contexto)
                page.set_default_timeout(30_000)
                page.goto(url, wait_until="domcontentloaded", timeout=60_000)
                page.wait_for_timeout(800)
                titulo = page.title()
                texto = compactar_texto(page.locator("body").inner_text(timeout=5000), 800)
            finally:
                contexto.close()
    except Exception as exc:  # noqa: BLE001 - cai para o modo normal
        log.warning("Bypass de URL falhou (%s); seguindo com o agente.", exc)
        return None

    log.info("Zero-token: %s aberta sem chamada de LLM", url)
    return (
        f"[ZERO-TOKEN] Página aberta sem uso de IA.\nURL: {page.url}\nTítulo: {titulo}\n\n{texto}",
        [],
    )


# --------------------------------------------------------------------------- #
# Relatório
# --------------------------------------------------------------------------- #

def bloco_relatorio(resumo: dict[str, Any] | None = None) -> str:
    """Seção markdown de telemetria para o ``relatorio_<id>.md``."""
    dados = resumo or obter_telemetria().resumo()
    linhas = [
        "## Consumo de Tokens",
        "",
        f"- **Chamadas de LLM:** {dados.get('chamadas_llm', 0)} "
        f"(nuvem: {dados.get('chamadas_nuvem', 0)}, local: {dados.get('chamadas_locais', 0)})",
        f"- **Tokens gastos:** {dados.get('tokens_totais', 0)} "
        f"(prompt: {dados.get('tokens_prompt', 0)}, resposta: {dados.get('tokens_resposta', 0)})",
        f"- **Tokens economizados:** {dados.get('tokens_economizados', 0)} "
        f"({dados.get('economia_percentual', 0)}%)",
    ]
    modelos = dados.get("modelos") or {}
    if modelos:
        linhas.append("- **Modelos:** " + ", ".join(f"`{m}` x{n}" for m, n in modelos.items()))
    cache = dados.get("tokens_cache") or 0
    if cache:
        linhas.append(
            f"- **Prompt em cache:** {cache} tokens reaproveitados "
            f"({round(100 * cache / max(1, dados.get('tokens_prompt', 1)), 1)}% do prompt)"
        )
    if dados.get("usos_reais"):
        linhas.append(f"- **Medição:** {dados['usos_reais']} chamada(s) com usage real da API")
    motivos = dados.get("motivos") or []
    if motivos:
        linhas.append("- **Otimizações:** " + "; ".join(motivos))
    linhas.append("")
    return "\n".join(linhas)
