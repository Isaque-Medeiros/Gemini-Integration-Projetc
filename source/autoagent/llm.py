"""Roteador de LLMs e cliente de chat unificado.

Implementa a Camada 3 do documento: escolhe o "cérebro" (API DeepSeek na nuvem
ou modelos locais via Ollama) e expõe uma única função ``chat()`` para o resto
do sistema.

Decisões de projeto:
  * Cliente HTTP mínimo (SDK ``openai``), sem LangChain — menos dependências,
    menos breaking changes, e Ollama já fala o protocolo OpenAI.
  * ``chat()`` sempre devolve texto (``str``); quem chama decide o parsing.
  * Falha de modelo local com Ollama desligado degrada para a nuvem quando
    ``PREFER_LOCAL_WHEN_OFFLINE=true``, em vez de derrubar a tarefa.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Literal

from .config import Config
from .logging_setup import get_logger

log = get_logger("llm")

Provider = Literal["deepseek-cloud", "ollama"]


class LLMError(RuntimeError):
    """Falha definitiva ao falar com um modelo."""


class LLMTimeout(LLMError):
    """A chamada ao modelo excedeu o prazo da tarefa."""

    status = "TIMEOUT"


@dataclass(slots=True)
class Route:
    """Destino concreto de uma chamada de modelo."""

    chave: str
    provider: Provider
    base_url: str
    api_key: str
    model: str
    temperature: float


# --------------------------------------------------------------------------- #
# Cliente
# --------------------------------------------------------------------------- #

class LLMClient:
    """Fachada para os modelos configurados no ``.env``."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self._clients: dict[str, Any] = {}
        self._ollama_ok: bool | None = None
        self._ollama_checked_at = 0.0

    # -- rotas --------------------------------------------------------------

    def route(self, chave: str) -> Route:
        chave = (chave or self.config.default_model).strip().lower()
        cfg = self.config

        if chave == "deepseek-api":
            return Route(chave, "deepseek-cloud", cfg.deepseek_base_url, cfg.deepseek_api_key, cfg.model_deepseek_api, 0.1)
        if chave == "deepseek-reasoner":
            return Route(chave, "deepseek-cloud", cfg.deepseek_base_url, cfg.deepseek_api_key, cfg.model_deepseek_reasoner, 0.1)
        if chave == "deepseek-local":
            return Route(chave, "ollama", cfg.ollama_base_url, "ollama", cfg.model_deepseek_local, 0.1)
        if chave == "gemma4-local":
            return Route(chave, "ollama", cfg.ollama_base_url, "ollama", cfg.model_gemma_local, 0.2)

        raise LLMError(
            f"Modelo desconhecido: {chave!r}. Use deepseek-api, deepseek-reasoner, "
            "deepseek-local ou gemma4-local."
        )

    # -- saúde --------------------------------------------------------------

    def ollama_available(self, ttl_s: float = 30.0) -> bool:
        """Verifica ``/api/tags`` do Ollama, com cache curto."""
        agora = time.monotonic()
        if self._ollama_ok is not None and (agora - self._ollama_checked_at) < ttl_s:
            return self._ollama_ok

        # base_url aponta para .../v1 ; a API nativa fica na raiz
        base = self.config.ollama_base_url.rstrip("/")
        if base.endswith("/v1"):
            base = base[:-3]
        try:
            with urllib.request.urlopen(f"{base}/api/tags", timeout=3) as resp:
                self._ollama_ok = resp.status == 200
        except (urllib.error.URLError, urllib.error.HTTPError, OSError, TimeoutError):
            self._ollama_ok = False
        self._ollama_checked_at = agora
        return self._ollama_ok

    def cloud_configured(self) -> bool:
        return bool(self.config.deepseek_api_key)

    def describe(self) -> dict[str, Any]:
        return {
            "deepseek_api": "configurada" if self.cloud_configured() else "SEM CHAVE",
            "ollama": "online" if self.ollama_available(ttl_s=0) else "offline",
            "modelos_locais": {
                "deepseek-local": self.config.model_deepseek_local,
                "gemma4-local": self.config.model_gemma_local,
            },
        }

    # -- execução -----------------------------------------------------------

    def _client_for(self, route: Route) -> Any:
        """Cria (e memoiza) o cliente ``openai`` de uma rota."""
        cache_key = f"{route.provider}|{route.base_url}"
        if cache_key in self._clients:
            return self._clients[cache_key]

        try:
            from openai import OpenAI
        except ImportError as exc:  # pragma: no cover
            raise LLMError(
                "Dependência ausente: openai. Rode: pip install -r requirements.txt"
            ) from exc

        if not route.api_key:
            raise LLMError(
                f"DEEPSEEK_API_KEY não configurada no .env — necessária para o modelo "
                f"'{route.chave}'."
            )

        client = OpenAI(
            api_key=route.api_key,
            base_url=route.base_url,
            timeout=self.config.llm_timeout_s,
            max_retries=0,  # controlamos retry aqui para logar cada tentativa
        )
        self._clients[cache_key] = client
        return client

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        chave: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_json: bool = False,
        deadline: float | None = None,
    ) -> str:
        """Envia uma conversa e devolve o texto da resposta.

        ``response_json=True`` pede ``response_format=json_object`` (suportado
        pela API DeepSeek e pelo Ollama); se o provedor recusar, tenta de novo
        sem o parâmetro.
        """
        route = self.route(chave or self.config.default_model)

        if route.provider == "ollama" and not self.ollama_available():
            if self.config.prefer_local_when_offline and self.cloud_configured():
                log.warning(
                    "Ollama offline; degradando '%s' para 'deepseek-api'.", route.chave
                )
                route = self.route("deepseek-api")
            else:
                raise LLMError(
                    "Ollama não está respondendo em "
                    f"{self.config.ollama_base_url}. Inicie o Ollama ou use um modelo da nuvem."
                )

        client = self._client_for(route)
        kwargs: dict[str, Any] = {
            "model": route.model,
            "messages": messages,
            "temperature": route.temperature if temperature is None else temperature,
        }
        if max_tokens:
            kwargs["max_tokens"] = max_tokens
        if response_json:
            kwargs["response_format"] = {"type": "json_object"}

        ultimo_erro: Exception | None = None
        tentativas = max(1, self.config.llm_max_retries)
        for tentativa in range(1, tentativas + 1):
            if deadline is not None and time.monotonic() >= deadline:
                raise LLMTimeout("Prazo da tarefa esgotado antes da chamada ao modelo.")
            try:
                cliente = client
                if deadline is not None:
                    restante = max(1.0, min(float(self.config.llm_timeout_s), deadline - time.monotonic()))
                    try:
                        cliente = client.with_options(timeout=restante)
                    except AttributeError:  # SDK antigo sem with_options
                        cliente = client
                resposta = cliente.chat.completions.create(**kwargs)
                conteúdo = (resposta.choices[0].message.content or "").strip()
                if not conteúdo:
                    raise LLMError("Resposta vazia do modelo.")
                log.debug(
                    "LLM ok | modelo=%s | tentativa=%d | chars=%d",
                    route.chave, tentativa, len(conteúdo),
                )
                # Telemetria de consumo (não deve quebrar a chamada em hipótese alguma).
                try:
                    from .token_optimizer import registrar_chamada

                    registrar_chamada(
                        messages,
                        conteúdo,
                        route.chave,
                        route.provider == "ollama",
                        uso=getattr(resposta, "usage", None),
                    )
                except Exception:  # noqa: BLE001
                    pass
                return conteúdo
            except Exception as exc:  # SDK levanta várias subclasses
                ultimo_erro = exc
                texto = str(exc)
                # response_format não suportado -> tenta sem
                if response_json and "response_format" in texto and "response_format" in kwargs:
                    kwargs.pop("response_format", None)
                    log.warning("Provedor recusou response_format; repetindo como texto.")
                    continue
                # erros não recuperáveis
                if any(m in texto.lower() for m in ("invalid api key", "authentication", "401", "insufficient balance")):
                    break
                if deadline is not None and time.monotonic() >= deadline:
                    raise LLMTimeout("Prazo da tarefa esgotado durante a chamada ao modelo.") from exc
                if tentativa < tentativas:
                    espera = min(2 ** tentativa, 10)
                    if deadline is not None:
                        espera = min(espera, max(0.0, deadline - time.monotonic()))
                    log.warning(
                        "Falha no LLM (%s/%s) modelo=%s: %s — retry em %ss",
                        tentativa, tentativas, route.chave, texto[:200], espera,
                    )
                    time.sleep(espera)

        # Sincronia nuvem -> local: se a nuvem falhou de vez, o Ollama mantém a
        # tarefa viva em vez de derrubar tudo. Só uma tentativa, com aviso claro.
        if route.provider != "ollama" and self.config.llm_fallback_local and self.ollama_available():
            log.warning(
                "Nuvem falhou em '%s' (%s); degradando para 'deepseek-local'.",
                route.chave,
                str(ultimo_erro)[:160],
            )
            try:
                resposta = self.chat(
                    messages,
                    chave="deepseek-local",
                    temperature=temperature,
                    max_tokens=max_tokens,
                    response_json=response_json,
                    deadline=deadline,
                )
                try:
                    from .token_optimizer import obter_telemetria

                    motivos = obter_telemetria().motivos
                    if "fallback nuvem -> local" not in motivos:
                        motivos.append("fallback nuvem -> local")
                except Exception:  # noqa: BLE001
                    pass
                return resposta
            except LLMError:
                log.error("Fallback local também falhou.")

        raise LLMError(f"Falha ao chamar '{route.chave}' ({route.model}): {ultimo_erro}")

    # -- conveniências ------------------------------------------------------

    def complete(
        self,
        instrucao: str,
        *,
        sistema: str = "",
        chave: str | None = None,
        max_tokens: int | None = None,
        deadline: float | None = None,
    ) -> str:
        mensagens: list[dict[str, str]] = []
        if sistema:
            mensagens.append({"role": "system", "content": sistema})
        mensagens.append({"role": "user", "content": instrucao})
        return self.chat(mensagens, chave=chave, max_tokens=max_tokens, deadline=deadline)

    def complete_json(
        self,
        instrucao: str,
        *,
        sistema: str = "",
        chave: str | None = None,
        max_tokens: int | None = None,
        deadline: float | None = None,
    ) -> Any:
        """Pede JSON e faz o parse tolerante (código cercado, texto ao redor)."""
        texto = self.complete(
            instrucao, sistema=sistema, chave=chave, max_tokens=max_tokens, deadline=deadline
        )
        return extract_json(texto)


# --------------------------------------------------------------------------- #
# Parsing tolerante de JSON
# --------------------------------------------------------------------------- #

_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.DOTALL)


def extract_json(texto: str) -> Any:
    """Extrai o primeiro objeto/array JSON de um texto de modelo.

    Aceita resposta pura, cercada por ```json ... ``` ou com preâmbulo
    conversacional. Levanta ``LLMError`` se nada for encontrado.
    """
    texto = (texto or "").strip()
    if not texto:
        raise LLMError("Resposta vazia ao tentar extrair JSON.")

    candidatos: list[str] = [texto]
    for match in _FENCE_RE.finditer(texto):
        candidatos.append(match.group(1).strip())

    for candidato in candidatos:
        try:
            return json.loads(candidato)
        except json.JSONDecodeError:
            pass
        # primeiros '{' ou '[' até o fechamento correspondente
        for abre, fecha in (("{", "}"), ("[", "]")):
            inicio = candidato.find(abre)
            fim = candidato.rfind(fecha)
            if inicio != -1 and fim > inicio:
                trecho = candidato[inicio : fim + 1]
                try:
                    return json.loads(trecho)
                except json.JSONDecodeError:
                    continue

    raise LLMError(f"Não foi possível interpretar JSON na resposta: {texto[:300]!r}")


_cached_client: LLMClient | None = None


def get_client(config: Config | None = None, refresh: bool = False) -> LLMClient:
    """Cliente LLM memoizado por processo."""
    global _cached_client
    if _cached_client is None or refresh:
        if config is None:
            from .config import get_config

            config = get_config()
        _cached_client = LLMClient(config)
    return _cached_client
