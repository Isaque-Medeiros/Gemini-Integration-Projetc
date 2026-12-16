"""Compatibilidade com o documento de arquitetura original.

O documento referenciava ``models_config.get_llm()`` devolvendo um
``ChatOpenAI`` do LangChain (usado pelo ``browser-use``). Nesta implementação o
roteador vive em ``autoagent/llm.py`` e não depende de LangChain, mas este
módulo mantém a interface antiga para quem já tem código chamando ``get_llm``.

Se o LangChain estiver instalado, ``get_langchain_llm`` devolve um ``ChatOpenAI``
equivalente (útil para plugar em ``browser-use``). Caso contrário, levanta um
erro explicando como instalar.
"""

from __future__ import annotations

from typing import Any

from autoagent.config import get_config
from autoagent.llm import LLMClient, LLMError, get_client

__all__ = ["get_llm", "get_langchain_llm", "modelos_disponiveis"]


def get_llm(modelo_escolhido: str = "deepseek-api") -> LLMClient:
    """Devolve o cliente unificado para a chave de modelo pedida.

    Chaves aceitas: ``auto``, ``deepseek-api``, ``deepseek-reasoner``,
    ``deepseek-local``, ``gemma4-local``, ``gemini-flash``, ``gemini-pro``,
    ``vision-local``, ``vision-cloud``.
    """
    cliente = get_client(get_config())
    cliente.route(modelo_escolhido)  # valida a chave, levanta LLMError se inválida
    return cliente


def get_langchain_llm(modelo_escolhido: str = "deepseek-api") -> Any:
    """Adaptador opcional para LangChain (necessário só para ``browser-use``)."""
    try:
        from langchain_openai import ChatOpenAI
    except ImportError as exc:  # pragma: no cover
        raise LLMError(
            "LangChain não instalado. Só é necessário para usar browser-use:\n"
            "  pip install langchain-openai browser-use"
        ) from exc

    config = get_config()
    rota = get_client(config).route(modelo_escolhido)
    return ChatOpenAI(
        model=rota.model,
        api_key=rota.api_key,
        base_url=rota.base_url,
        temperature=rota.temperature,
        max_retries=config.llm_max_retries,
    )


def modelos_disponiveis() -> dict[str, str]:
    """Mapa chave -> modelo concreto, para documentação/telas de ajuda."""
    config = get_config()
    return {
        "auto": "Seleção automática por capacidade (planner/vision/coder/fast_text)",
        "deepseek-api": f"{config.model_deepseek_api} (nuvem, rápido e preciso)",
        "deepseek-reasoner": f"{config.model_deepseek_reasoner} (nuvem, raciocínio profundo)",
        "deepseek-local": f"{config.model_deepseek_local} (Ollama, offline)",
        "gemma4-local": f"{config.model_gemma_local} (Ollama, leve)",
        "gemini-flash": f"{config.model_gemini_fast} (Gemini, multimodal rápido)",
        "gemini-pro": f"{config.model_gemini_reasoning} (Gemini, multimodal e raciocínio)",
        "vision-local": f"{config.model_vision_local} (Ollama VLM local)",
        "vision-cloud": f"{config.model_vision_cloud} (OpenAI/OpenRouter VLM na nuvem)",
    }
