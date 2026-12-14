"""Compatibilidade com o documento de arquitetura original.

O documento chamava de "skills rápidas" os atalhos determinísticos (gerar .docx
e enviar no WhatsApp sem passar por um LLM). Nesta implementação eles vivem em
``autoagent/tasks/``; este módulo expõe os mesmos nomes de função para não
quebrar scripts antigos.
"""

from __future__ import annotations

from pathlib import Path

from autoagent.config import get_config
from autoagent.tasks import criar_documento_docx as _criar_documento_docx
from autoagent.tasks import enviar_whatsapp_direto as _enviar_whatsapp_direto

__all__ = ["criar_documento_docx", "enviar_whatsapp_direto"]


def criar_documento_docx(caminho_saida: str, titulo: str, paragrafos: list[str]) -> str:
    """Gera um .docx formatado e devolve o caminho absoluto."""
    destino = _criar_documento_docx(caminho_saida, titulo, paragrafos, get_config())
    return str(destino)


def enviar_whatsapp_direto(
    telefone_ou_nome: str,
    mensagem: str,
    caminho_anexo: str | None = None,
) -> str:
    """Envia mensagem/anexo pelo WhatsApp Web usando o perfil persistente."""
    return _enviar_whatsapp_direto(
        destinatario=telefone_ou_nome,
        mensagem=mensagem,
        config=get_config(),
        caminho_anexo=Path(caminho_anexo) if caminho_anexo else None,
    )
