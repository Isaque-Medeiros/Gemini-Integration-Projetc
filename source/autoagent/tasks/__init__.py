"""Engines de execução (Camada 4).

Cada módulo expõe uma função ``executar_*`` que recebe a ordem já validada e a
configuração, faz o trabalho e devolve um texto de saída/artefatos. Erros são
levantados como exceções — o ``executor`` central transforma em relatório.
"""

from .docx_task import criar_documento_docx
from .whatsapp import enviar_whatsapp_direto, verificar_sessao_whatsapp
from .browser import rodar_browser_autonomo
from .code import rodar_harness_desenvolvimento, publicar_no_github, resolver_backend_codigo
from .native_coder import rodar_codigo_nativo
from .script_local import rodar_script_local
from .system_shell import ACOES_SUPORTADAS, rodar_system_shell
from .pc_assistant import executar_pc_assistant

__all__ = [
    "criar_documento_docx",
    "enviar_whatsapp_direto",
    "verificar_sessao_whatsapp",
    "rodar_browser_autonomo",
    "rodar_harness_desenvolvimento",
    "rodar_codigo_nativo",
    "resolver_backend_codigo",
    "publicar_no_github",
    "rodar_script_local",
    "rodar_system_shell",
    "executar_pc_assistant",
    "ACOES_SUPORTADAS",
]
