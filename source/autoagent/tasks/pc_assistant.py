"""Motor de Capacidades Avançadas de PC do Climo (Zero-Token / Determinístico).

Preenche todas as lacunas de automação cotidiana e produtiva no Windows sem
gastar tokens desnecessários de LLM:

1. Arquivos & Pastas: busca recursiva por nome/extensão/conteúdo/idade/tamanho,
   organização inteligente por categoria ou data (com dry_run), renomeação em lote,
   detecção de duplicados por SHA-256, compactação e extração ZIP segura (anti Zip-Slip).
2. Documentos & Planilhas: leitura de TXT, MD, CSV, JSON, DOCX (python-docx ou XML
   nativo), XLSX (openpyxl ou XML nativo) e PDF; geração e conversão entre formatos.
3. Área de Transferência: leitura, escrita e cópia de arquivos/imagens (CF_HDROP).
4. Janelas, Mídia & OS: snap/tile/maximizar/minimizar/fechar janelas, controles de
   mídia e volume Win32, tema claro/escuro do Windows e notificação Toast nativa.
5. Telemetria & Limpeza: disco por unidade, RAM, CPU, bateria, rede/IP/latência,
   itens de inicialização e limpeza segura de temporários (com dry_run).
6. Imagem & OCR de arquivo: redimensionar/converter/comprimir e OCR local por caminho.
7. Web Fetch leve: leitura de páginas/APIs/links e download seguro com guarda SSRF.
"""

from __future__ import annotations

import csv
import hashlib
import html
import ipaddress
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from ..config import Config
from ..logging_setup import get_logger
from ..schemas import ACOES_PC_ASSISTANT, Order
from ..security import assert_within, is_within, safe_filename

log = get_logger("task.pc_assistant")


class PCAssistantError(RuntimeError):
    """Erro controlado de operação no PC Assistant."""

    status = "ERRO"


# --------------------------------------------------------------------------- #
# Helpers de caminhos e parâmetros
# --------------------------------------------------------------------------- #

def _allowed_roots(config: Config) -> list[Path]:
    casa = Path(os.environ.get("USERPROFILE") or Path.home())
    return [
        config.data_dir,
        config.projects_dir,
        config.reports_dir,
        casa / "Desktop",
        casa / "Downloads",
        casa / "Documents",
        casa / "Pictures",
        casa / "Videos",
        casa / "Music",
        casa,
    ]


def _resolver_pasta_usuario(raw: str, config: Config, *, padrao: str = "Downloads") -> Path:
    casa = Path(os.environ.get("USERPROFILE") or Path.home())
    atalhos = {
        "desktop": casa / "Desktop",
        "area de trabalho": casa / "Desktop",
        "área de trabalho": casa / "Desktop",
        "downloads": casa / "Downloads",
        "download": casa / "Downloads",
        "documents": casa / "Documents",
        "documentos": casa / "Documents",
        "pictures": casa / "Pictures",
        "imagens": casa / "Pictures",
        "videos": casa / "Videos",
        "vídeos": casa / "Videos",
        "music": casa / "Music",
        "musicas": casa / "Music",
        "músicas": casa / "Music",
        "reports": config.reports_dir,
        "relatorios": config.reports_dir,
        "relatórios": config.reports_dir,
        "projects": config.projects_dir,
        "projetos": config.projects_dir,
        "home": casa,
        "usuario": casa,
        "usuário": casa,
    }
    limpo = (raw or "").strip().strip("\"'")
    if not limpo:
        alvo = atalhos.get(padrao.lower(), casa / padrao)
    elif limpo.lower() in atalhos:
        alvo = atalhos[limpo.lower()]
    else:
        p = Path(os.path.expandvars(limpo)).expanduser()
        if not p.is_absolute():
            alvo = casa / p
        else:
            alvo = p
    return assert_within(alvo, _allowed_roots(config))


def _resolver_arquivo_usuario(raw: str, config: Config) -> Path:
    limpo = (raw or "").strip().strip("\"'")
    if not limpo:
        raise PCAssistantError("Informe o caminho do arquivo em 'caminho'.")
    p = Path(os.path.expandvars(limpo)).expanduser()
    if not p.is_absolute():
        # Procura primeiro em reports_dir, projects_dir, Downloads, Desktop, Documents
        casa = Path(os.environ.get("USERPROFILE") or Path.home())
        for base in (config.reports_dir, config.projects_dir, casa / "Downloads", casa / "Desktop", casa / "Documents"):
            cand = base / p
            if cand.exists():
                p = cand
                break
        else:
            p = config.data_dir / p
    return assert_within(p, _allowed_roots(config))


def _params(ordem: Order) -> dict[str, Any]:
    raw = getattr(ordem, "_raw", None)
    base = dict(raw) if isinstance(raw, Mapping) else {}
    p = base.get("parametros")
    if isinstance(p, Mapping):
        merged = {**base, **p}
        return merged
    return base


def _fmt_bytes(n: int | float) -> str:
    val = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{val:.1f} TB"


# --------------------------------------------------------------------------- #
# 1. Arquivos & Pastas Inteligentes
# --------------------------------------------------------------------------- #

_CATEGORIAS_EXT: dict[str, set[str]] = {
    "Documentos": {".pdf", ".doc", ".docx", ".txt", ".rtf", ".odt", ".md", ".epub"},
    "Planilhas_Dados": {".xls", ".xlsx", ".csv", ".tsv", ".ods", ".json", ".xml", ".yaml", ".yml"},
    "Apresentacoes": {".ppt", ".pptx", ".odp", ".key"},
    "Imagens": {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg", ".ico", ".heic"},
    "Videos": {".mp4", ".mkv", ".avi", ".mov", ".webm", ".wmv"},
    "Audios": {".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac"},
    "Compactados": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2"},
    "Instaladores": {".exe", ".msi", ".msix", ".bat", ".cmd", ".ps1"},
    "Codigo": {".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".java", ".cs", ".go", ".rs", ".sql"},
}


def _categoria_arquivo(ext: str) -> str:
    e = ext.lower()
    for cat, exts in _CATEGORIAS_EXT.items():
        if e in exts:
            return cat
    return "Outros"


def _destino_sem_colisao(destino: Path) -> Path:
    if not destino.exists():
        return destino
    stem = destino.stem
    suf = destino.suffix
    parent = destino.parent
    for i in range(1, 1000):
        cand = parent / f"{stem} ({i}){suf}"
        if not cand.exists():
            return cand
    raise PCAssistantError(f"Muitas colisões ao mover para {destino}")


def buscar_arquivos(
    pasta: Path,
    *,
    termo: str = "",
    extensoes: Sequence[str] = (),
    conteudo: str = "",
    dias_recentes: int = 0,
    min_mb: float = 0.0,
    limite: int = 50,
    recursivo: bool = True,
) -> dict[str, Any]:
    if not pasta.exists() or not pasta.is_dir():
        raise PCAssistantError(f"Pasta não encontrada: {pasta}")

    exts = {("." + e.lower().lstrip(".")) for e in extensoes if str(e).strip()}
    termo_low = (termo or "").strip().lower()
    cont_low = (conteudo or "").strip().lower()
    cutoff = time.time() - (dias_recentes * 86400) if dias_recentes > 0 else 0.0
    min_bytes = int(max(0.0, min_mb) * 1024 * 1024)
    lim = max(1, min(300, int(limite or 50)))

    iterador = pasta.rglob("*") if recursivo else pasta.iterdir()
    encontrados: list[dict[str, Any]] = []
    ignorar_dirs = {".git", "node_modules", "__pycache__", ".venv", "venv"}

    for item in iterador:
        if any(part in ignorar_dirs for part in item.parts):
            continue
        if not item.is_file():
            continue
        if exts and item.suffix.lower() not in exts:
            continue
        if termo_low and termo_low not in item.name.lower():
            continue
        try:
            st = item.stat()
        except OSError:
            continue
        if cutoff and st.st_mtime < cutoff:
            continue
        if min_bytes and st.st_size < min_bytes:
            continue
        if cont_low:
            if st.st_size > 2 * 1024 * 1024:
                continue
            try:
                txt = item.read_text(encoding="utf-8", errors="ignore").lower()
            except OSError:
                continue
            if cont_low not in txt:
                continue

        encontrados.append(
            {
                "caminho": str(item),
                "nome": item.name,
                "tamanho_bytes": st.st_size,
                "tamanho": _fmt_bytes(st.st_size),
                "modificado_em": datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds"),
            }
        )
        if len(encontrados) >= lim:
            break

    encontrados.sort(key=lambda x: x["modificado_em"], reverse=True)
    return {"pasta": str(pasta), "total": len(encontrados), "arquivos": encontrados}


def organizar_pasta(
    pasta: Path,
    *,
    modo: str = "categoria",
    dry_run: bool = False,
) -> dict[str, Any]:
    if not pasta.exists() or not pasta.is_dir():
        raise PCAssistantError(f"Pasta não encontrada: {pasta}")

    modo_norm = (modo or "categoria").strip().lower()
    plano: list[dict[str, str]] = []
    movidos = 0
    ignorados = 0

    for item in sorted(pasta.iterdir()):
        if not item.is_file():
            continue
        if item.name.startswith(".") or item.name.lower() in {"desktop.ini", "thumbs.db"}:
            ignorados += 1
            continue

        if modo_norm in {"data", "por_data", "date"}:
            dt = datetime.fromtimestamp(item.stat().st_mtime)
            sub = f"{dt:%Y-%m}"
        else:
            sub = _categoria_arquivo(item.suffix)

        destino_dir = pasta / sub
        destino = _destino_sem_colisao(destino_dir / item.name)
        plano.append({"origem": str(item), "destino": str(destino), "categoria": sub})
        if not dry_run:
            destino_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(item), str(destino))
            movidos += 1

    return {
        "pasta": str(pasta),
        "modo": modo_norm,
        "dry_run": dry_run,
        "total_planejado": len(plano),
        "movidos": movidos,
        "ignorados": ignorados,
        "itens": plano[:80],
    }


def renomear_em_lote(
    pasta: Path,
    *,
    padrao_busca: str,
    substituir_por: str = "",
    prefixo: str = "",
    sufixo: str = "",
    dry_run: bool = False,
) -> dict[str, Any]:
    if not pasta.exists() or not pasta.is_dir():
        raise PCAssistantError(f"Pasta não encontrada: {pasta}")
    if not padrao_busca and not prefixo and not sufixo:
        raise PCAssistantError("Informe 'padrao_busca', 'prefixo' ou 'sufixo' para renomear em lote.")

    alteracoes: list[dict[str, str]] = []
    renomeados = 0
    for item in sorted(pasta.iterdir()):
        if not item.is_file():
            continue
        stem = item.stem
        ext = item.suffix
        novo_stem = stem
        if padrao_busca:
            if padrao_busca not in stem:
                continue
            novo_stem = stem.replace(padrao_busca, substituir_por)
        novo_nome = safe_filename(f"{prefixo}{novo_stem}{sufixo}", fallback=stem) + ext
        if novo_nome == item.name:
            continue
        destino = _destino_sem_colisao(pasta / novo_nome)
        alteracoes.append({"antes": item.name, "depois": destino.name})
        if not dry_run:
            item.rename(destino)
            renomeados += 1

    return {"pasta": str(pasta), "dry_run": dry_run, "total": len(alteracoes), "renomeados": renomeados, "itens": alteracoes[:80]}


def encontrar_duplicados(pasta: Path, *, min_bytes: int = 1024) -> dict[str, Any]:
    if not pasta.exists() or not pasta.is_dir():
        raise PCAssistantError(f"Pasta não encontrada: {pasta}")

    por_tamanho: dict[int, list[Path]] = defaultdict(list)
    for item in pasta.rglob("*"):
        if not item.is_file():
            continue
        try:
            sz = item.stat().st_size
        except OSError:
            continue
        if sz >= max(1, int(min_bytes)):
            por_tamanho[sz].append(item)

    grupos: list[dict[str, Any]] = []
    desperdicio = 0
    for sz, cands in por_tamanho.items():
        if len(cands) < 2:
            continue
        por_hash: dict[str, list[str]] = defaultdict(list)
        for cand in cands:
            h = hashlib.sha256()
            try:
                with cand.open("rb") as fh:
                    while True:
                        bloco = fh.read(65536)
                        if not bloco:
                            break
                        h.update(bloco)
                por_hash[h.hexdigest()].append(str(cand))
            except OSError:
                continue
        for digest, paths in por_hash.items():
            if len(paths) >= 2:
                extra = sz * (len(paths) - 1)
                desperdicio += extra
                grupos.append(
                    {
                        "sha256": digest[:16],
                        "tamanho": _fmt_bytes(sz),
                        "economizavel": _fmt_bytes(extra),
                        "arquivos": sorted(paths),
                    }
                )

    grupos.sort(key=lambda g: len(g["arquivos"]), reverse=True)
    return {
        "pasta": str(pasta),
        "grupos_duplicados": len(grupos),
        "espaco_recuperavel": _fmt_bytes(desperdicio),
        "grupos": grupos[:40],
    }


def compactar_zip(origem: Path, destino_zip: Path) -> dict[str, Any]:
    if not origem.exists():
        raise PCAssistantError(f"Origem não encontrada: {origem}")
    destino_zip.parent.mkdir(parents=True, exist_ok=True)
    arquivos = 0
    with zipfile.ZipFile(destino_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        if origem.is_file():
            zf.write(origem, arcname=origem.name)
            arquivos = 1
        else:
            for item in sorted(origem.rglob("*")):
                if item.is_file():
                    zf.write(item, arcname=item.relative_to(origem).as_posix())
                    arquivos += 1
    return {
        "arquivo_zip": str(destino_zip),
        "arquivos": arquivos,
        "tamanho": _fmt_bytes(destino_zip.stat().st_size),
    }


def extrair_zip(arquivo_zip: Path, destino_dir: Path) -> dict[str, Any]:
    if not arquivo_zip.is_file():
        raise PCAssistantError(f"Arquivo ZIP não encontrado: {arquivo_zip}")
    destino_dir.mkdir(parents=True, exist_ok=True)
    base_res = destino_dir.resolve()
    extraidos: list[str] = []

    with zipfile.ZipFile(arquivo_zip, "r") as zf:
        for info in zf.infolist():
            nome_membro = info.filename.replace("\\", "/")
            if not nome_membro or nome_membro.startswith("/") or ".." in Path(nome_membro).parts:
                raise PCAssistantError(f"Entrada ZIP insegura bloqueada (Zip-Slip): {info.filename!r}")
            alvo = (base_res / nome_membro).resolve()
            if not is_within(alvo, [base_res]):
                raise PCAssistantError(f"Entrada ZIP fora do destino bloqueada: {info.filename!r}")
            if info.is_dir():
                alvo.mkdir(parents=True, exist_ok=True)
                continue
            alvo.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, alvo.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            extraidos.append(str(alvo))

    return {"destino": str(destino_dir), "arquivos_extraidos": len(extraidos), "itens": extraidos[:50]}


# --------------------------------------------------------------------------- #
# 2. Documentos & Planilhas (TXT, MD, CSV, JSON, DOCX, XLSX, PDF)
# --------------------------------------------------------------------------- #

def _ler_docx_texto(path: Path) -> str:
    try:
        import docx  # type: ignore[import-not-found]

        doc = docx.Document(str(path))
        linhas = [p.text for p in doc.paragraphs if p.text.strip()]
        for tabela in doc.tables:
            for row in tabela.rows:
                linhas.append(" | ".join(c.text.strip() for c in row.cells))
        return "\n".join(linhas)
    except ImportError:
        pass

    with zipfile.ZipFile(path, "r") as zf:
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    paragrafos: list[str] = []
    for p in root.findall(".//w:p", ns):
        partes = [t.text for t in p.findall(".//w:t", ns) if t.text]
        if partes:
            paragrafos.append("".join(partes))
    return "\n".join(paragrafos)


def _ler_xlsx_texto(path: Path, max_linhas: int = 80) -> tuple[str, list[list[str]]]:
    linhas_dados: list[list[str]] = []
    try:
        import openpyxl  # type: ignore[import-not-found]

        wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
        ws = wb.active
        for idx, row in enumerate(ws.iter_rows(values_only=True)):
            if idx >= max_linhas:
                break
            linhas_dados.append(["" if c is None else str(c) for c in row])
        wb.close()
        texto = "\n".join(" | ".join(r) for r in linhas_dados)
        return texto, linhas_dados
    except ImportError:
        pass

    with zipfile.ZipFile(path, "r") as zf:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sroot = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sroot:
                shared.append("".join(si.itertext()))
        sheets = sorted(n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
        if not sheets:
            return "", []
        wroot = ET.fromstring(zf.read(sheets[0]))
        for row_el in wroot.iter():
            if not row_el.tag.endswith("}row") and row_el.tag != "row":
                continue
            vals: list[str] = []
            for cell in row_el:
                ctype = cell.attrib.get("t", "")
                val_txt = ""
                for ch in cell:
                    if ch.tag.endswith("}v") or ch.tag == "v":
                        val_txt = ch.text or ""
                        break
                    if ch.tag.endswith("}is") or ch.tag == "is":
                        val_txt = "".join(ch.itertext())
                        break
                if ctype == "s" and val_txt.isdigit() and int(val_txt) < len(shared):
                    val_txt = shared[int(val_txt)]
                vals.append(val_txt)
            if vals:
                linhas_dados.append(vals)
            if len(linhas_dados) >= max_linhas:
                break
    return "\n".join(" | ".join(r) for r in linhas_dados), linhas_dados


def _ler_pdf_texto(path: Path) -> str:
    for mod in ("pypdf", "PyPDF2"):
        try:
            pdf_mod = __import__(mod)
            reader = pdf_mod.PdfReader(str(path))
            partes = [(page.extract_text() or "").strip() for page in reader.pages[:40]]
            texto = "\n\n".join(p for p in partes if p)
            if texto:
                return texto
        except Exception:  # noqa: BLE001
            pass
    try:
        import fitz  # type: ignore[import-not-found]

        with fitz.open(str(path)) as doc:
            partes = [doc[i].get_text().strip() for i in range(min(40, len(doc)))]
            texto = "\n\n".join(p for p in partes if p)
            if texto:
                return texto
    except Exception:  # noqa: BLE001
        pass

    # Fallback puro para PDFs de texto simples (Tj/TJ strings)
    raw = path.read_bytes()
    literais = re.findall(rb"\(([^()\\]{3,200})\)\s*Tj", raw)
    if literais:
        return " ".join(x.decode("latin-1", errors="ignore") for x in literais[:400])
    raise PCAssistantError(
        "Não foi possível extrair texto deste PDF (pode ser digitalizado/imagem ou exigir pypdf). "
        "Sugestão: converta ou instale 'pypdf', ou use 'ocr_arquivo' se for imagem."
    )


def ler_documento(path: Path, *, max_chars: int = 12000) -> dict[str, Any]:
    if not path.is_file():
        raise PCAssistantError(f"Arquivo não encontrado: {path}")

    ext = path.suffix.lower()
    extra: dict[str, Any] = {}
    if ext == ".docx":
        conteudo = _ler_docx_texto(path)
    elif ext == ".xlsx":
        conteudo, rows = _ler_xlsx_texto(path)
        extra["linhas_preview"] = len(rows)
    elif ext == ".pdf":
        conteudo = _ler_pdf_texto(path)
    elif ext == ".csv":
        with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as fh:
            reader = list(csv.reader(fh))
        extra["total_linhas"] = len(reader)
        conteudo = "\n".join(" | ".join(r) for r in reader[:120])
    elif ext == ".json":
        obj = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        conteudo = json.dumps(obj, ensure_ascii=False, indent=2)
    else:
        conteudo = path.read_text(encoding="utf-8", errors="replace")

    return {
        "caminho": str(path),
        "extensao": ext,
        "tamanho": _fmt_bytes(path.stat().st_size),
        "caracteres": len(conteudo),
        "conteudo": conteudo[:max(200, int(max_chars))],
        "truncado": len(conteudo) > max_chars,
        **extra,
    }


def _escrever_docx_fallback(destino: Path, titulo: str, paragrafos: list[str]) -> Path:
    destino.parent.mkdir(parents=True, exist_ok=True)
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )
    blocos = [titulo] + [str(p) for p in paragrafos if str(p).strip()]
    xml_p = "".join(
        f"<w:p><w:r><w:t xml:space=\"preserve\">{html.escape(texto)}</w:t></w:r></w:p>"
        for texto in blocos
    )
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{xml_p}<w:sectPr/></w:body></w:document>"
    )
    with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", doc_xml)
    return destino


def criar_documento(
    config: Config,
    *,
    titulo: str,
    paragrafos: list[str] | None = None,
    dados: list[dict[str, Any] | list[Any]] | None = None,
    formato: str = "md",
    caminho_doc: str = "",
) -> Path:
    fmt = (formato or Path(caminho_doc).suffix.lstrip(".") or "md").strip().lower()
    if fmt not in {"md", "txt", "html", "csv", "json", "docx"}:
        fmt = "md"

    if caminho_doc:
        destino = _resolver_arquivo_usuario(caminho_doc, config)
    else:
        slug = safe_filename(titulo or "documento", fallback="documento")[:60]
        destino = config.reports_dir / f"{slug}_{datetime.now():%Y%m%d_%H%M%S}.{fmt}"

    destino.parent.mkdir(parents=True, exist_ok=True)
    lista_p = [str(p) for p in (paragrafos or []) if str(p).strip()]

    if fmt == "docx":
        try:
            from .docx_task import criar_documento_docx

            return criar_documento_docx(destino, titulo or "Documento Climo", lista_p, config)
        except Exception:  # noqa: BLE001
            return _escrever_docx_fallback(destino, titulo or "Documento Climo", lista_p)

    if fmt == "json":
        payload = {"titulo": titulo, "paragrafos": lista_p, "dados": dados or []}
        destino.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return destino

    if fmt == "csv":
        with destino.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            if dados:
                if isinstance(dados[0], Mapping):
                    cols = list(dados[0].keys())
                    writer.writerow(cols)
                    for row in dados:
                        writer.writerow([row.get(c, "") if isinstance(row, Mapping) else row for c in cols])
                else:
                    for row in dados:
                        writer.writerow(list(row) if isinstance(row, (list, tuple)) else [row])
            else:
                writer.writerow(["Conteudo"])
                for p in lista_p:
                    writer.writerow([p])
        return destino

    if fmt == "html":
        corpo = "\n".join(f"<p>{html.escape(p)}</p>" for p in lista_p)
        html_doc = (
            "<!doctype html><html lang='pt-BR'><head><meta charset='utf-8'>"
            f"<title>{html.escape(titulo or 'Documento Climo')}</title></head>"
            f"<body><h1>{html.escape(titulo or 'Documento Climo')}</h1>{corpo}</body></html>"
        )
        destino.write_text(html_doc, encoding="utf-8")
        return destino

    # md / txt
    linhas = ([f"# {titulo}", ""] if fmt == "md" and titulo else ([titulo, "=" * len(titulo), ""] if titulo else []))
    linhas.extend(lista_p)
    destino.write_text("\n\n".join(linhas) + "\n", encoding="utf-8")
    return destino


def converter_documento(origem: Path, destino_formato: str, config: Config, *, caminho_destino: str = "") -> Path:
    fmt = destino_formato.strip().lower().lstrip(".")
    if fmt not in {"csv", "json", "md", "html", "docx", "txt"}:
        raise PCAssistantError(f"Formato de destino não suportado: {fmt!r}")

    ext_in = origem.suffix.lower()
    dados_tab: list[dict[str, Any]] = []
    paragrafos: list[str] = []

    if ext_in == ".csv":
        with origem.open("r", encoding="utf-8-sig", errors="replace", newline="") as fh:
            reader = list(csv.DictReader(fh))
        dados_tab = [dict(r) for r in reader]
        paragrafos = [" | ".join(f"{k}: {v}" for k, v in r.items()) for r in dados_tab]
    elif ext_in == ".json":
        obj = json.loads(origem.read_text(encoding="utf-8", errors="replace"))
        if isinstance(obj, list) and obj and isinstance(obj[0], Mapping):
            dados_tab = [dict(x) for x in obj]
            paragrafos = [json.dumps(x, ensure_ascii=False) for x in obj]
        else:
            paragrafos = [json.dumps(obj, ensure_ascii=False, indent=2)]
    else:
        lido = ler_documento(origem, max_chars=50000)
        paragrafos = [line for line in lido["conteudo"].splitlines() if line.strip()]
        if fmt == "csv":
            dados_tab = [{"linha": idx + 1, "texto": ln} for idx, ln in enumerate(paragrafos)]

    alvo = (
        _resolver_arquivo_usuario(caminho_destino, config)
        if caminho_destino
        else origem.with_suffix(f".{fmt}")
    )
    if fmt == "json" and dados_tab:
        alvo.parent.mkdir(parents=True, exist_ok=True)
        alvo.write_text(json.dumps(dados_tab, ensure_ascii=False, indent=2), encoding="utf-8")
        return alvo
    return criar_documento(
        config,
        titulo=origem.stem,
        paragrafos=paragrafos,
        dados=dados_tab or None,
        formato=fmt,
        caminho_doc=str(alvo),
    )


# --------------------------------------------------------------------------- #
# 3. Área de Transferência (Clipboard)
# --------------------------------------------------------------------------- #

def ler_clipboard() -> str:
    try:
        import pyperclip  # type: ignore[import-not-found]

        return str(pyperclip.paste() or "")
    except Exception:  # noqa: BLE001
        pass

    if os.name == "nt":
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout or ""
    raise PCAssistantError("Não foi possível ler a área de transferência neste ambiente.")


def escrever_clipboard(texto: str) -> int:
    conteudo = str(texto or "")
    try:
        import pyperclip  # type: ignore[import-not-found]

        pyperclip.copy(conteudo)
        return len(conteudo)
    except Exception:  # noqa: BLE001
        pass

    if os.name == "nt":
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", "$input | Set-Clipboard"],
            input=conteudo,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
        if proc.returncode == 0:
            return len(conteudo)
    raise PCAssistantError("Não foi possível escrever na área de transferência neste ambiente.")


def copiar_arquivo_clipboard(caminho: Path) -> str:
    if not caminho.exists():
        raise PCAssistantError(f"Arquivo não encontrado: {caminho}")
    if os.name != "nt":
        raise PCAssistantError("Cópia de arquivo/imagem na área de transferência (CF_HDROP) só funciona no Windows.")

    ps = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        f"$col = New-Object System.Collections.Specialized.StringCollection; "
        f"[void]$col.Add('{str(caminho).replace(chr(39), chr(39)*2)}'); "
        "[System.Windows.Forms.Clipboard]::SetFileDropList($col)"
    )
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-STA", "-Command", ps],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=8,
        check=False,
    )
    if proc.returncode != 0:
        raise PCAssistantError(f"Falha ao copiar arquivo para o clipboard: {proc.stderr.strip()}")
    return str(caminho)


# --------------------------------------------------------------------------- #
# 4. Janelas, Mídia, Tema & Notificações do Windows
# --------------------------------------------------------------------------- #

def controlar_janela(subacao: str, *, janela: str = "", janela2: str = "") -> dict[str, Any]:
    from .. import winapi

    op = (subacao or "maximize").strip().lower()
    if os.name != "nt":
        raise PCAssistantError("Controle de janelas nativas Win32 requer Windows.")

    def _achar(nome: str) -> dict[str, Any]:
        if nome:
            hit = winapi.encontrar_janela(nome)
            if hit:
                return hit
            raise PCAssistantError(f"Janela não encontrada: {nome!r}")
        foco = winapi.janela_em_foco()
        if not foco:
            raise PCAssistantError("Nenhuma janela ativa encontrada.")
        return foco

    alvo = _achar(janela)
    hwnd = int(alvo["handle"])
    if op in {"snap_left", "esquerda"}:
        ok = winapi.encaixar_janela(hwnd, "left")
    elif op in {"snap_right", "direita"}:
        ok = winapi.encaixar_janela(hwnd, "right")
    elif op in {"maximize", "maximizar"}:
        ok = winapi.maximizar_janela(hwnd)
    elif op in {"minimize", "minimizar"}:
        ok = winapi.minimizar_janela(hwnd)
    elif op in {"restore", "restaurar", "focus", "focar"}:
        ok = winapi.focar(hwnd)
    elif op in {"close", "fechar"}:
        ok = winapi.fechar_janela(hwnd)
    elif op in {"tile_pair", "dividir"}:
        ok_left = winapi.encaixar_janela(hwnd, "left")
        ok_right = True
        if janela2:
            alvo2 = _achar(janela2)
            ok_right = winapi.encaixar_janela(int(alvo2["handle"]), "right")
        ok = ok_left and ok_right
    else:
        raise PCAssistantError(
            f"Subação de janela desconhecida: {op!r}. Use snap_left, snap_right, maximize, minimize, restore, close ou tile_pair."
        )

    return {"janela": alvo["titulo"], "operacao": op, "sucesso": bool(ok)}


_VK_MIDIA: dict[str, int] = {
    "mute": 0xAD,
    "mutar": 0xAD,
    "silenciar": 0xAD,
    "volume_down": 0xAE,
    "baixar_volume": 0xAE,
    "volume_up": 0xAF,
    "aumentar_volume": 0xAF,
    "next": 0xB0,
    "proxima": 0xB0,
    "prev": 0xB1,
    "anterior": 0xB1,
    "stop": 0xB2,
    "parar": 0xB2,
    "play_pause": 0xB3,
    "pausar": 0xB3,
    "tocar": 0xB3,
}


def controlar_midia(comando_midia: str, *, passos: int = 1) -> dict[str, Any]:
    op = (comando_midia or "play_pause").strip().lower()
    vk = _VK_MIDIA.get(op)
    if vk is None:
        raise PCAssistantError(
            f"Comando de mídia desconhecido: {op!r}. Use: play_pause, next, prev, stop, volume_up, volume_down, mute."
        )
    if os.name != "nt":
        raise PCAssistantError("Teclas de mídia Win32 exigem Windows.")

    import ctypes

    user32 = ctypes.windll.user32
    reps = max(1, min(20, int(passos or 1)))
    for _ in range(reps):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, 0x0002, 0)
    return {"comando": op, "passos": reps}


def alternar_tema_windows(modo: str = "toggle") -> dict[str, Any]:
    alvo = (modo or "toggle").strip().lower()
    if os.name != "nt":
        raise PCAssistantError("Tema claro/escuro do sistema requer Windows.")
    reg_path = r"HKCU:\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
    if alvo in {"dark", "escuro"}:
        val_expr = "0"
    elif alvo in {"light", "claro"}:
        val_expr = "1"
    else:
        val_expr = "$cur = (Get-ItemProperty -Path '" + reg_path + "' -Name AppsUseLightTheme -ErrorAction SilentlyContinue).AppsUseLightTheme; if ($cur -eq 0) { 1 } else { 0 }"

    ps = (
        f"$v = ({val_expr}); "
        f"New-Item -Path '{reg_path}' -Force | Out-Null; "
        f"Set-ItemProperty -Path '{reg_path}' -Name AppsUseLightTheme -Value $v -Type DWord; "
        f"Set-ItemProperty -Path '{reg_path}' -Name SystemUsesLightTheme -Value $v -Type DWord; "
        "Write-Output $v"
    )
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", ps],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=8,
        check=False,
    )
    if proc.returncode != 0:
        raise PCAssistantError(f"Falha ao alternar tema do Windows: {proc.stderr.strip()}")
    novo = "claro" if proc.stdout.strip().endswith("1") else "escuro"
    return {"tema_atual": novo}


def notificar_toast(titulo: str, mensagem: str) -> dict[str, Any]:
    tit = (titulo or "Climo").strip()[:80]
    msg = (mensagem or "Tarefa concluída.").strip()[:240]
    if os.name != "nt":
        return {"enviada": False, "titulo": tit, "mensagem": msg, "nota": "Toast nativo apenas no Windows"}

    ps = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "Add-Type -AssemblyName System.Drawing; "
        "$n = New-Object System.Windows.Forms.NotifyIcon; "
        "$n.Icon = [System.Drawing.SystemIcons]::Information; "
        f"$n.BalloonTipTitle = '{tit.replace(chr(39), chr(39)*2)}'; "
        f"$n.BalloonTipText = '{msg.replace(chr(39), chr(39)*2)}'; "
        "$n.Visible = $true; $n.ShowBalloonTip(3000); "
        "Start-Sleep -Milliseconds 300; $n.Dispose()"
    )
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", ps],
        capture_output=True,
        timeout=8,
        check=False,
    )
    return {"enviada": True, "titulo": tit, "mensagem": msg}


# --------------------------------------------------------------------------- #
# 5. Telemetria de Hardware, Rede & Limpeza Segura
# --------------------------------------------------------------------------- #

def _listar_discos() -> list[dict[str, Any]]:
    discos: list[dict[str, Any]] = []
    if os.name == "nt":
        import string

        for letra in string.ascii_uppercase:
            raiz = Path(f"{letra}:\\")
            if raiz.exists():
                try:
                    u = shutil.disk_usage(raiz)
                    discos.append(
                        {
                            "unidade": f"{letra}:",
                            "total": _fmt_bytes(u.total),
                            "livre": _fmt_bytes(u.free),
                            "usado_pct": round(100 * (u.used / max(1, u.total)), 1),
                        }
                    )
                except OSError:
                    continue
    else:
        u = shutil.disk_usage("/")
        discos.append(
            {
                "unidade": "/",
                "total": _fmt_bytes(u.total),
                "livre": _fmt_bytes(u.free),
                "usado_pct": round(100 * (u.used / max(1, u.total)), 1),
            }
        )
    return discos


def _lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return str(s.getsockname()[0])
    except OSError:
        return "127.0.0.1"


def telemetria_sistema() -> dict[str, Any]:
    info: dict[str, Any] = {
        "sistema": f"{platform.system()} {platform.release()}",
        "arquitetura": platform.machine(),
        "hostname": platform.node(),
        "ip_lan": _lan_ip(),
        "discos": _listar_discos(),
    }

    try:
        import psutil  # type: ignore[import-not-found]

        vm = psutil.virtual_memory()
        info["ram"] = {
            "total": _fmt_bytes(vm.total),
            "disponivel": _fmt_bytes(vm.available),
            "usado_pct": round(float(vm.percent), 1),
        }
        info["cpu_pct"] = round(float(psutil.cpu_percent(interval=0.2)), 1)
        info["cpu_nucleos"] = psutil.cpu_count(logical=True)
        bat = psutil.sensors_battery()
        if bat is not None:
            info["bateria"] = {
                "percentual": round(float(bat.percent), 1),
                "carregando": bool(bat.power_plugged),
            }
        uptime_s = max(0, int(time.time() - psutil.boot_time()))
        info["uptime_horas"] = round(uptime_s / 3600, 1)
    except Exception:  # noqa: BLE001
        info["cpu_nucleos"] = os.cpu_count() or 1

    # Latência TCP básica (sem ICMP elevado)
    try:
        t0 = time.perf_counter()
        with socket.create_connection(("1.1.1.1", 443), timeout=1.5):
            info["latencia_internet_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    except OSError:
        info["latencia_internet_ms"] = None

    return info


def limpar_temporarios(
    *,
    pasta_alvo: Path | None = None,
    dias_minimos: int = 3,
    dry_run: bool = True,
) -> dict[str, Any]:
    import tempfile

    alvo = pasta_alvo or Path(os.environ.get("TEMP") or tempfile.gettempdir())
    if not alvo.exists() or not alvo.is_dir():
        raise PCAssistantError(f"Pasta temporária inexistente: {alvo}")

    cutoff = time.time() - max(0, int(dias_minimos)) * 86400
    candidatos = 0
    bytes_totais = 0
    removidos = 0
    bytes_liberados = 0

    for item in alvo.iterdir():
        try:
            st = item.stat()
        except OSError:
            continue
        if st.st_mtime > cutoff:
            continue
        if item.is_file():
            candidatos += 1
            bytes_totais += st.st_size
            if not dry_run:
                try:
                    item.unlink()
                    removidos += 1
                    bytes_liberados += st.st_size
                except OSError:
                    pass

    return {
        "pasta": str(alvo),
        "dry_run": dry_run,
        "dias_minimos": dias_minimos,
        "candidatos": candidatos,
        "espaco_estimado": _fmt_bytes(bytes_totais),
        "removidos": removidos,
        "espaco_liberado": _fmt_bytes(bytes_liberados),
    }


# --------------------------------------------------------------------------- #
# 6. Processamento de Imagem & OCR de Arquivo
# --------------------------------------------------------------------------- #

def processar_imagem(
    origem: Path,
    *,
    largura: int = 0,
    altura: int = 0,
    formato: str = "",
    qualidade: int = 85,
    caminho_saida: str = "",
    config: Config,
) -> dict[str, Any]:
    if not origem.is_file():
        raise PCAssistantError(f"Imagem não encontrada: {origem}")
    try:
        from PIL import Image
    except ImportError as exc:
        raise PCAssistantError("Pillow não instalado neste ambiente para processar imagem.") from exc

    fmt_ext = (formato or origem.suffix.lstrip(".") or "png").strip().lower()
    if fmt_ext == "jpg":
        fmt_ext = "jpeg"

    out_path = (
        _resolver_arquivo_usuario(caminho_saida, config)
        if caminho_saida
        else origem.with_name(f"{origem.stem}_editado.{ 'jpg' if fmt_ext == 'jpeg' else fmt_ext }")
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with Image.open(origem) as img:
        orig_size = img.size
        im = img
        if largura > 0 or altura > 0:
            w = largura if largura > 0 else max(1, int(round(img.width * (altura / img.height))))
            h = altura if altura > 0 else max(1, int(round(img.height * (largura / img.width))))
            im = img.resize((w, h), Image.Resampling.LANCZOS)
        if fmt_ext == "jpeg" and im.mode in {"RGBA", "P"}:
            im = im.convert("RGB")
        im.save(out_path, format=fmt_ext.upper(), quality=max(30, min(98, int(qualidade or 85))))
        final_size = im.size

    return {
        "origem": str(origem),
        "saida": str(out_path),
        "dimensao_original": list(orig_size),
        "dimensao_final": list(final_size),
        "tamanho": _fmt_bytes(out_path.stat().st_size),
    }


def ocr_arquivo(origem: Path) -> dict[str, Any]:
    if not origem.is_file():
        raise PCAssistantError(f"Imagem para OCR não encontrada: {origem}")
    try:
        import numpy as np
        from PIL import Image
        from rapidocr_onnxruntime import RapidOCR  # type: ignore[import-not-found]
    except ImportError as exc:
        raise PCAssistantError(
            "OCR local requer rapidocr-onnxruntime, Pillow e numpy instalados."
        ) from exc

    with Image.open(origem) as img:
        arr = np.asarray(img.convert("RGB"))
    motor = RapidOCR()
    resultado, _ = motor(arr)
    linhas: list[dict[str, Any]] = []
    for item in resultado or []:
        try:
            txt = str(item[1]).strip()
            conf = round(float(item[2]), 2)
        except (IndexError, TypeError, ValueError):
            continue
        if txt:
            linhas.append({"texto": txt, "confianca": conf})
    texto_completo = "\n".join(item["texto"] for item in linhas)
    return {"arquivo": str(origem), "linhas": len(linhas), "texto": texto_completo, "itens": linhas[:80]}


# --------------------------------------------------------------------------- #
# 7. Web Fetch Leve com Guarda SSRF
# --------------------------------------------------------------------------- #

def validar_url_publica(url: str, *, allow_private: bool = False) -> str:
    parsed = urllib.parse.urlparse((url or "").strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise PCAssistantError(f"URL inválida (apenas http/https): {url!r}")
    host = parsed.hostname.lower().strip("[]")
    if not allow_private:
        if host in {"localhost", "metadata.google.internal"}:
            raise PCAssistantError(f"Host privado/interno bloqueado por proteção SSRF: {host!r}")
        try:
            ip = ipaddress.ip_address(host)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                raise PCAssistantError(f"IP privado/reservado bloqueado por proteção SSRF: {host}")
        except ValueError:
            pass
    return url.strip()


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip = 0
        self.title = ""
        self._in_title = False
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:  # noqa: ANN001
        t = tag.lower()
        if t in {"script", "style", "noscript"}:
            self._skip += 1
        elif t == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in {"script", "style", "noscript"} and self._skip > 0:
            self._skip -= 1
        elif t == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._skip > 0:
            return
        clean = " ".join(data.split())
        if not clean:
            return
        if self._in_title and not self.title:
            self.title = clean
        self.parts.append(clean)


def buscar_url(
    url: str,
    config: Config,
    *,
    salvar_em: str = "",
    max_chars: int = 8000,
    timeout_s: int = 15,
    allow_private: bool = False,
) -> dict[str, Any]:
    alvo_url = validar_url_publica(url, allow_private=allow_private)
    req = urllib.request.Request(
        alvo_url,
        headers={"User-Agent": "Climo/3.3.0 (+https://isaque-medeiros.github.io/Gemini-Integration-Projetc/)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=max(3, min(60, int(timeout_s or 15)))) as resp:
            ctype = str(resp.headers.get("Content-Type") or "")
            raw = resp.read(5 * 1024 * 1024)
            final_url = resp.geturl()
            status = int(resp.status)
    except urllib.error.URLError as exc:
        raise PCAssistantError(f"Falha ao acessar {alvo_url}: {exc}") from exc

    if salvar_em:
        dest = _resolver_arquivo_usuario(salvar_em, config)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)
        return {
            "url": final_url,
            "status": status,
            "content_type": ctype,
            "salvo_em": str(dest),
            "tamanho": _fmt_bytes(len(raw)),
        }

    text_raw = raw.decode("utf-8", errors="replace")
    if "html" in ctype.lower() or "<html" in text_raw[:500].lower():
        parser = _TextExtractor()
        parser.feed(text_raw)
        extraido = "\n".join(parser.parts)
        return {
            "url": final_url,
            "status": status,
            "titulo": parser.title,
            "conteudo": extraido[:max_chars],
        }

    return {
        "url": final_url,
        "status": status,
        "content_type": ctype,
        "conteudo": text_raw[:max_chars],
    }


# --------------------------------------------------------------------------- #
# Despachante principal do Executor
# --------------------------------------------------------------------------- #

def executar_pc_assistant(ordem: Order, config: Config) -> tuple[str, list[str]]:
    """Executa uma ordem do tipo ``pc_assistant`` de forma determinística (0 tokens)."""
    acao = (ordem.acao or "").strip().lower()
    if acao not in ACOES_PC_ASSISTANT:
        raise PCAssistantError(
            f"Ação inválida para pc_assistant: {acao!r}. Suportadas: {', '.join(ACOES_PC_ASSISTANT)}."
        )

    p = _params(ordem)
    artefatos: list[str] = []

    if acao == "buscar_arquivos":
        pasta = _resolver_pasta_usuario(ordem.caminho or str(p.get("pasta") or ""), config, padrao="Downloads")
        exts = p.get("extensoes") if isinstance(p.get("extensoes"), list) else []
        res = buscar_arquivos(
            pasta,
            termo=ordem.alvo or str(p.get("termo") or ordem.instrucao or ""),
            extensoes=exts,
            conteudo=str(p.get("conteudo") or ""),
            dias_recentes=int(p.get("dias") or 0),
            min_mb=float(p.get("min_mb") or 0),
            limite=ordem.top or int(p.get("limite") or 50),
            recursivo=bool(p.get("recursivo", True)),
        )
        linhas = [f"Busca em {res['pasta']}: {res['total']} arquivo(s) encontrado(s)."]
        for arq in res["arquivos"][:30]:
            linhas.append(f"- {arq['nome']} ({arq['tamanho']}) -> {arq['caminho']}")
        return "\n".join(linhas), artefatos

    if acao == "organizar_pasta":
        pasta = _resolver_pasta_usuario(ordem.caminho or str(p.get("pasta") or ""), config, padrao="Downloads")
        res = organizar_pasta(
            pasta,
            modo=str(p.get("modo") or ordem.ordenar or "categoria"),
            dry_run=ordem.dry_run,
        )
        prefixo = "[DRY-RUN] " if res["dry_run"] else ""
        linhas = [
            f"{prefixo}Organização de {res['pasta']} ({res['modo']}): "
            f"{res['movidos']}/{res['total_planejado']} arquivo(s) movido(s), {res['ignorados']} ignorado(s)."
        ]
        for it in res["itens"][:25]:
            linhas.append(f"- [{it['categoria']}] {Path(it['origem']).name} -> {it['destino']}")
        return "\n".join(linhas), artefatos

    if acao == "renomear_em_lote":
        pasta = _resolver_pasta_usuario(ordem.caminho or str(p.get("pasta") or ""), config, padrao="Downloads")
        res = renomear_em_lote(
            pasta,
            padrao_busca=str(p.get("padrao_busca") or ordem.alvo or ""),
            substituir_por=str(p.get("substituir_por") or ""),
            prefixo=str(p.get("prefixo") or ""),
            sufixo=str(p.get("sufixo") or ""),
            dry_run=ordem.dry_run,
        )
        return json.dumps(res, ensure_ascii=False, indent=2), artefatos

    if acao == "encontrar_duplicados":
        pasta = _resolver_pasta_usuario(ordem.caminho or str(p.get("pasta") or ""), config, padrao="Downloads")
        res = encontrar_duplicados(pasta, min_bytes=int(p.get("min_bytes") or 1024))
        linhas = [
            f"Duplicados em {res['pasta']}: {res['grupos_duplicados']} grupo(s), "
            f"espaço recuperável estimado: {res['espaco_recuperavel']}."
        ]
        for g in res["grupos"][:15]:
            linhas.append(f"- [{g['tamanho']}, {len(g['arquivos'])} cópias]: " + " | ".join(g["arquivos"]))
        return "\n".join(linhas), artefatos

    if acao == "compactar_zip":
        origem = _resolver_arquivo_usuario(ordem.caminho or str(p.get("origem") or ""), config)
        destino_raw = str(p.get("destino") or ordem.caminho_doc or "")
        destino = (
            _resolver_arquivo_usuario(destino_raw, config)
            if destino_raw
            else config.reports_dir / f"{safe_filename(origem.stem)}.zip"
        )
        if ordem.dry_run:
            return f"[DRY-RUN] Compactaria {origem} -> {destino}", artefatos
        res = compactar_zip(origem, destino)
        artefatos.append(res["arquivo_zip"])
        return json.dumps(res, ensure_ascii=False, indent=2), artefatos

    if acao == "extrair_zip":
        arquivo_zip = _resolver_arquivo_usuario(ordem.caminho or str(p.get("origem") or ""), config)
        dest_dir = _resolver_pasta_usuario(str(p.get("destino") or ""), config, padrao="Downloads")
        if ordem.dry_run:
            return f"[DRY-RUN] Extrairia {arquivo_zip} em {dest_dir}", artefatos
        res = extrair_zip(arquivo_zip, dest_dir)
        return json.dumps(res, ensure_ascii=False, indent=2), artefatos

    if acao == "ler_documento":
        arq = _resolver_arquivo_usuario(ordem.caminho or ordem.caminho_doc or str(p.get("arquivo") or ""), config)
        res = ler_documento(arq, max_chars=int(p.get("max_chars") or 12000))
        return (
            f"DOCUMENTO: {res['caminho']} ({res['tamanho']}, {res['caracteres']} chars)\n\n"
            f"{res['conteudo']}",
            artefatos,
        )

    if acao == "criar_documento":
        if ordem.dry_run:
            return f"[DRY-RUN] Criaria documento '{ordem.titulo_doc or 'documento'}' ({p.get('formato', 'md')}).", artefatos
        parags = list(ordem.paragrafos or p.get("paragrafos") or [])
        if not parags and ordem.mensagem:
            parags = [ordem.mensagem]
        elif not parags and ordem.instrucao:
            parags = [ordem.instrucao]
        dados = p.get("dados") if isinstance(p.get("dados"), list) else None
        out = criar_documento(
            config,
            titulo=ordem.titulo_doc or str(p.get("titulo") or "Documento Climo"),
            paragrafos=parags,
            dados=dados,
            formato=str(p.get("formato") or "md"),
            caminho_doc=ordem.caminho_doc or ordem.caminho,
        )
        artefatos.append(str(out))
        return f"Documento gerado em: {out}", artefatos

    if acao == "converter_documento":
        origem = _resolver_arquivo_usuario(ordem.caminho or ordem.caminho_doc or "", config)
        fmt_dst = str(p.get("formato") or p.get("destino_formato") or "json")
        if ordem.dry_run:
            return f"[DRY-RUN] Converteria {origem} para .{fmt_dst}", artefatos
        out = converter_documento(origem, fmt_dst, config, caminho_destino=str(p.get("destino") or ""))
        artefatos.append(str(out))
        return f"Arquivo convertido para: {out}", artefatos

    if acao == "ler_clipboard":
        txt = ler_clipboard()
        return f"CONTEÚDO DO CLIPBOARD ({len(txt)} chars):\n{txt[:8000]}", artefatos

    if acao == "escrever_clipboard":
        texto = ordem.mensagem or str(p.get("texto") or ordem.instrucao or "")
        n = escrever_clipboard(texto)
        return f"Texto copiado para a área de transferência ({n} caracteres).", artefatos

    if acao == "copiar_arquivo_clipboard":
        arq = _resolver_arquivo_usuario(ordem.caminho or ordem.anexo or "", config)
        copiado = copiar_arquivo_clipboard(arq)
        return f"Arquivo copiado para a área de transferência: {copiado}", artefatos

    if acao == "controlar_janela":
        res = controlar_janela(
            str(p.get("operacao") or p.get("subacao") or "maximize"),
            janela=ordem.janela or ordem.app or str(p.get("janela") or ""),
            janela2=str(p.get("janela2") or ""),
        )
        return json.dumps(res, ensure_ascii=False), artefatos

    if acao == "controlar_midia":
        res = controlar_midia(
            str(p.get("comando_midia") or ordem.alvo or "play_pause"),
            passos=int(p.get("passos") or 1),
        )
        return json.dumps(res, ensure_ascii=False), artefatos

    if acao == "alternar_tema":
        res = alternar_tema_windows(str(p.get("modo") or "toggle"))
        return json.dumps(res, ensure_ascii=False), artefatos

    if acao == "notificar_toast":
        res = notificar_toast(ordem.titulo_doc or "Climo", ordem.mensagem or ordem.instrucao or "Aviso")
        return json.dumps(res, ensure_ascii=False), artefatos

    if acao == "telemetria_sistema":
        res = telemetria_sistema()
        linhas = [
            f"Sistema: {res['sistema']} ({res['arquitetura']}) | Host: {res['hostname']} | IP LAN: {res['ip_lan']}",
        ]
        if "cpu_pct" in res:
            linhas.append(f"CPU: {res['cpu_pct']}% ({res.get('cpu_nucleos')} núcleos)")
        if "ram" in res:
            linhas.append(
                f"RAM: {res['ram']['usado_pct']}% em uso ({res['ram']['disponivel']} livre de {res['ram']['total']})"
            )
        if "bateria" in res:
            st_bat = "carregando" if res["bateria"]["carregando"] else "na bateria"
            linhas.append(f"Bateria: {res['bateria']['percentual']}% ({st_bat})")
        for d in res["discos"]:
            linhas.append(f"Disco {d['unidade']}: {d['livre']} livres de {d['total']} ({d['usado_pct']}% usado)")
        if res.get("latencia_internet_ms") is not None:
            linhas.append(f"Internet: online (latência TCP {res['latencia_internet_ms']} ms)")
        return "\n".join(linhas), artefatos

    if acao == "limpar_temporarios":
        pasta = _resolver_pasta_usuario(ordem.caminho, config) if ordem.caminho else None
        res = limpar_temporarios(
            pasta_alvo=pasta,
            dias_minimos=int(p.get("dias") or 3),
            dry_run=bool(ordem.dry_run or not p.get("executar", False)),
        )
        return json.dumps(res, ensure_ascii=False, indent=2), artefatos

    if acao == "processar_imagem":
        arq = _resolver_arquivo_usuario(ordem.caminho or ordem.anexo or "", config)
        res = processar_imagem(
            arq,
            largura=int(p.get("largura") or 0),
            altura=int(p.get("altura") or 0),
            formato=str(p.get("formato") or ""),
            qualidade=int(p.get("qualidade") or 85),
            caminho_saida=str(p.get("destino") or ""),
            config=config,
        )
        artefatos.append(res["saida"])
        return json.dumps(res, ensure_ascii=False, indent=2), artefatos

    if acao == "ocr_arquivo":
        arq = _resolver_arquivo_usuario(ordem.caminho or ordem.anexo or "", config)
        res = ocr_arquivo(arq)
        return f"OCR ({res['linhas']} linha(s)) em {res['arquivo']}:\n\n{res['texto']}", artefatos

    if acao == "buscar_url":
        url = str(p.get("url") or ordem.alvo or "")
        if not url and ordem.instrucao:
            m = re.search(r"https?://[^\s\"'<>)\]]+", ordem.instrucao, re.IGNORECASE)
            if m:
                url = m.group(0)
        res = buscar_url(
            url,
            config,
            salvar_em=str(p.get("destino") or ""),
            max_chars=int(p.get("max_chars") or 8000),
            allow_private=bool(p.get("allow_private", False)),
        )
        if res.get("salvo_em"):
            artefatos.append(res["salvo_em"])
        return json.dumps(res, ensure_ascii=False, indent=2), artefatos

    raise PCAssistantError(f"Ação não implementada: {acao}")


__all__ = [
    "PCAssistantError",
    "alternar_tema_windows",
    "buscar_arquivos",
    "buscar_url",
    "compactar_zip",
    "controlar_janela",
    "controlar_midia",
    "converter_documento",
    "copiar_arquivo_clipboard",
    "criar_documento",
    "encontrar_duplicados",
    "escrever_clipboard",
    "executar_pc_assistant",
    "extrair_zip",
    "ler_clipboard",
    "ler_documento",
    "limpar_temporarios",
    "notificar_toast",
    "ocr_arquivo",
    "organizar_pasta",
    "processar_imagem",
    "renomear_em_lote",
    "telemetria_sistema",
    "validar_url_publica",
]
