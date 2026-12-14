"""Geração de documentos Word (.docx).

Substitui o uso inseguro de ``pyautogui``/Office por manipulação direta do
formato — determinístico, rápido e sem depender de janela aberta.
"""

from __future__ import annotations

import re
from pathlib import Path

from ..config import Config
from ..logging_setup import get_logger
from ..security import assert_within, safe_filename

log = get_logger("task.docx")

# "1. texto" / "2) texto" -> item de lista numerada (evita casar com anos: "2024 foi...")
_NUMERADO = re.compile(r"^\d{1,2}[.)]\s+\S")


def criar_documento_docx(
    caminho_saida: str | Path,
    titulo: str,
    paragrafos: list[str],
    config: Config,
    *,
    subtitulo: str = "",
) -> Path:
    """Cria um ``.docx`` com título, subtítulo opcional e parágrafos.

    O caminho de saída é confinado às raízes permitidas (pasta de projetos,
    logs, fila e relatórios). Levanta ``PathNotAllowed`` se cair fora.
    """
    try:
        from docx import Document
        from docx.shared import Pt
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "Dependência ausente: python-docx. Rode: pip install -r requirements.txt"
        ) from exc

    raizes = [config.projects_dir, config.logs_dir, config.queue_dir, config.reports_dir]
    destino = Path(caminho_saida)
    if not destino.is_absolute():
        destino = config.logs_dir / safe_filename(destino.name)
    destino = assert_within(destino, raizes)

    destino.parent.mkdir(parents=True, exist_ok=True)

    doc = Document()

    # Estilo base legível (a fonte padrão do template é pequena demais)
    estilo = doc.styles["Normal"]
    estilo.font.name = "Calibri"
    estilo.font.size = Pt(11)

    doc.add_heading(titulo or "Documento Gerado Automaticamente", level=1)
    if subtitulo:
        doc.add_heading(subtitulo, level=2)

    for paragrafo in paragrafos:
        texto = (paragrafo or "").strip()
        if not texto:
            continue
        # "- item" -> bullet; "1. item" -> lista numerada; resto -> parágrafo.
        if texto.startswith(("- ", "• ")):
            doc.add_paragraph(texto[2:].strip(), style="List Bullet")
        elif _NUMERADO.match(texto):
            doc.add_paragraph(texto, style="List Number")
        else:
            doc.add_paragraph(texto)

    doc.save(str(destino))
    log.info("Documento criado: %s (%d parágrafos)", destino, len(paragrafos))
    return destino.resolve()
