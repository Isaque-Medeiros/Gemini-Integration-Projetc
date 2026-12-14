"""Higiene do disco — o AutoAgent roda 24/7, então espaço e estado precisam de teto.

Três crescimentos sem limite foram identificados em uso real:

* ``logs/screenshots/`` — cada passo com falha salva um PNG de ~250–700 KB
  (7,5 MB depois de poucas horas de teste);
* ``state/tasks.jsonl`` — histórico append-only, uma linha por execução;
* ``state/ledger.json`` — usado para idempotência; o arquivo inteiro é reescrito
  a cada ordem, então crescer sem teto degrada o processamento.

Aqui ficam as políticas de retenção, executadas no boot do watcher e disponíveis
como tarefa/CLI.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config
from .logging_setup import get_logger

log = get_logger("housekeeping")


@dataclass(slots=True)
class ResultadoLimpeza:
    screenshots_removidos: int = 0
    bytes_liberados: int = 0
    pastas_removidas: int = 0
    tasks_rotacionado: bool = False
    detalhes: list[str] = field(default_factory=list)

    @property
    def mb_liberados(self) -> float:
        return round(self.bytes_liberados / (1024 * 1024), 2)

    def resumo(self) -> str:
        partes = [f"{self.screenshots_removidos} print(s) removido(s) ({self.mb_liberados} MB)"]
        if self.tasks_rotacionado:
            partes.append("tasks.jsonl rotacionado")
        if not self.screenshots_removidos and not self.tasks_rotacionado:
            partes.append("nada a limpar")
        return "; ".join(partes)


def limpar_screenshots(config: Config, dias: int | None = None) -> ResultadoLimpeza:
    """Remove prints mais antigos que ``RETENCAO_DIAS`` (padrão 7)."""
    resultado = ResultadoLimpeza()
    dias = config.retencao_dias if dias is None else max(0, dias)
    if dias <= 0:
        return resultado  # retenção desligada

    raiz = config.logs_dir / "screenshots"
    if not raiz.exists():
        return resultado

    corte = time.time() - dias * 86_400
    for arquivo in raiz.rglob("*.png"):
        try:
            info = arquivo.stat()
            if info.st_mtime >= corte:
                continue
            resultado.bytes_liberados += info.st_size
            arquivo.unlink()
            resultado.screenshots_removidos += 1
        except OSError:
            continue

    # Remove subpastas vazias (uma por execução do jarvis).
    for pasta in sorted(raiz.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if pasta.is_dir():
            try:
                pasta.rmdir()  # só funciona se estiver vazia
                resultado.pastas_removidas += 1
            except OSError:
                pass

    if resultado.screenshots_removidos:
        resultado.detalhes.append(
            f"retenção de {dias} dia(s): {resultado.mb_liberados} MB liberados"
        )
        log.info(
            "Higiene: %d print(s) removido(s), %.1f MB liberados",
            resultado.screenshots_removidos, resultado.mb_liberados,
        )
    return resultado


def rotacionar_tasks(config: Config, max_mb: float = 5.0) -> bool:
    """Gira ``state/tasks.jsonl`` quando passa do tamanho limite.

    Mantém exatamente um backup (``tasks.jsonl.1``): histórico antigo não vale
    ocupar disco, mas o ciclo atual ajuda no diagnóstico.
    """
    arquivo = config.state_dir / "tasks.jsonl"
    try:
        if not arquivo.exists() or arquivo.stat().st_size < max_mb * 1024 * 1024:
            return False
        backup = arquivo.with_name("tasks.jsonl.1")
        arquivo.replace(backup)
        log.info("Higiene: tasks.jsonl rotacionado (%.1f MB)", backup.stat().st_size / (1024 * 1024))
        return True
    except OSError as exc:
        log.warning("Falha ao rotacionar tasks.jsonl: %s", exc)
        return False


def executar(config: Config) -> ResultadoLimpeza:
    """Executa todas as políticas de retenção (chamado no boot do watcher)."""
    resultado = limpar_screenshots(config)
    resultado.tasks_rotacionado = rotacionar_tasks(config)
    return resultado


def espaco_livre_mb(caminho: Path | None = None) -> float | None:
    """Espaço livre no volume (usado no doctor)."""
    try:
        import shutil

        return round(shutil.disk_usage(str(caminho or Path.cwd())).free / (1024 * 1024))
    except OSError:
        return None
