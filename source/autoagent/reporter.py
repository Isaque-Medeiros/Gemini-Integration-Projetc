"""Relatórios e telemetria do AutoAgent (Camada 5).

Para cada ordem processada geramos:
  * ``Relatorios/relatorio_<id>.md`` — legível pelo Gemini/humano no Drive.
  * ``state/tasks.jsonl``            — histórico append-only, uma linha por evento.
  * ``state/status.json``            — mapa id -> último status (consulta rápida).
  * ``Relatorios/status_geral.md``   — resumo consolidado que o Gemini lê para
                                       responder "qual o status das tarefas?".
"""

from __future__ import annotations

import json
import math
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from .config import Config
from .logging_setup import get_logger
from .security import safe_filename

log = get_logger("reporter")

Status = Literal["SUCESSO", "ERRO", "PARCIAL", "VALIDACAO", "TIMEOUT", "DUPLICADA"]

_lock = threading.Lock()


# --------------------------------------------------------------------------- #
# Modelo do relatório
# --------------------------------------------------------------------------- #

def _percentil(valores: list[float], p: float) -> float:
    """Percentil por interpolação linear (tolera listas pequenas)."""
    if not valores:
        return 0.0
    ordenados = sorted(valores)
    if len(ordenados) == 1:
        return ordenados[0]
    posicao = (len(ordenados) - 1) * p
    inferior = math.floor(posicao)
    superior = math.ceil(posicao)
    if inferior == superior:
        return ordenados[int(posicao)]
    fracao = posicao - inferior
    return ordenados[inferior] + (ordenados[superior] - ordenados[inferior]) * fracao


@dataclass(slots=True)
class TaskReport:
    ordem_id: str
    tipo: str
    modelo: str
    status: Status
    inicio: datetime = field(default_factory=datetime.now)
    fim: datetime = field(default_factory=datetime.now)
    tentativa: int = 1
    sumario: str = ""
    detalhes: str = ""
    erro: str = ""
    artefatos: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)
    tokens: dict[str, Any] = field(default_factory=dict)

    @property
    def duracao_s(self) -> float:
        return round((self.fim - self.inicio).total_seconds(), 2)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.ordem_id,
            "tipo": self.tipo,
            "modelo": self.modelo,
            "status": self.status,
            "inicio": self.inicio.isoformat(timespec="seconds"),
            "fim": self.fim.isoformat(timespec="seconds"),
            "duracao_s": self.duracao_s,
            "tentativa": self.tentativa,
            "sumario": self.sumario,
            "erro": self.erro,
            "artefatos": self.artefatos,
            "meta": self.meta,
            "tokens": self.tokens,
        }

    # -- markdown -----------------------------------------------------------

    def to_markdown(self, truncar_detalhes: int = 12000) -> str:
        emoji = {
            "SUCESSO": "✅",
            "ERRO": "❌",
            "PARCIAL": "⚠️",
            "VALIDACAO": "🚫",
            "TIMEOUT": "⏱️",
            "DUPLICADA": "♻️",
        }[self.status]

        detalhes = self.detalhes or "(sem saída)"
        if len(detalhes) > truncar_detalhes:
            detalhes = (
                detalhes[:truncar_detalhes]
                + f"\n\n... [truncado: {len(detalhes) - truncar_detalhes} caracteres omitidos]"
            )

        linhas = [
            f"# Relatório de Execução: `{self.ordem_id}`",
            "",
            f"- {emoji} **Status:** `{self.status}`",
            f"- **Tipo:** `{self.tipo}`",
            f"- **Modelo:** `{self.modelo}`",
            f"- **Início:** {self.inicio.strftime('%d/%m/%Y %H:%M:%S')}",
            f"- **Fim:** {self.fim.strftime('%d/%m/%Y %H:%M:%S')}",
            f"- **Duração:** {self.duracao_s}s",
            f"- **Tentativa:** {self.tentativa}",
        ]
        if self.sumario:
            linhas += ["", "## Resumo", "", self.sumario]
        if self.erro:
            linhas += ["", "## Erro", "", "```text", self.erro.strip(), "```"]
        if self.meta:
            linhas += ["", "## Metadados", "", "```json", json.dumps(self.meta, ensure_ascii=False, indent=2), "```"]
        if self.tokens:
            from .token_optimizer import bloco_relatorio

            linhas += ["", bloco_relatorio(self.tokens)]
        linhas += ["", "## Saída / Detalhes", "", "```text", detalhes, "```"]
        if self.artefatos:
            linhas += ["", "## Artefatos", ""]
            linhas += [f"- `{a}`" for a in self.artefatos]
        linhas += ["", "---", f"_Gerado por AutoAgent em {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}_", ""]
        return "\n".join(linhas)


# --------------------------------------------------------------------------- #
# Persistência
# --------------------------------------------------------------------------- #

class Reporter:
    """Grava relatórios em disco de forma thread-safe e atômica."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.reports_dir = config.reports_dir
        self.state_dir = config.state_dir
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self._tasks_jsonl = self.state_dir / "tasks.jsonl"
        self._status_json = self.state_dir / "status.json"

    # -- escrita ------------------------------------------------------------

    def _atomic_write(self, path: Path, texto: str) -> None:
        """Escreve de forma atômica, sobrevivendo a lock do Google Drive.

        ``Path.replace`` falha com ``PermissionError`` quando o sincronizador (ou
        o antivírus) está com o arquivo aberto. Antes isso derrubava o relatório
        inteiro; agora tentamos de novo e, em último caso, escrevemos direto —
        melhor um relatório sem garantia atômica do que nenhum relatório.
        """
        temp = path.with_suffix(path.suffix + f".{threading.get_ident()}.tmp")
        temp.write_text(texto, encoding="utf-8")

        for tentativa in range(3):
            try:
                temp.replace(path)
                return
            except PermissionError:
                if tentativa < 2:
                    time.sleep(0.2 * (tentativa + 1))
                    continue
                log.warning(
                    "Arquivo %s bloqueado; gravando direto (sem troca atômica).",
                    path.name,
                )
                path.write_text(texto, encoding="utf-8")
                temp.unlink(missing_ok=True)
                return
            except OSError as exc:
                log.error("Falha ao gravar %s: %s", path.name, exc)
                temp.unlink(missing_ok=True)
                raise

    def save(self, report: TaskReport) -> Path:
        """Persiste relatório .md + histórico append + status consolidado."""
        nome = f"relatorio_{safe_filename(report.ordem_id)}.md"
        destino = self.reports_dir / nome
        with _lock:
            self._atomic_write(destino, report.to_markdown())
            with self._tasks_jsonl.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(report.to_dict(), ensure_ascii=False) + "\n")
            self._atualizar_status(report)
            self._atualizar_status_geral()
        log.info("Relatório salvo: %s (%s)", destino.name, report.status)
        return destino

    def _atualizar_status(self, report: TaskReport) -> None:
        dados: dict[str, Any] = {}
        if self._status_json.exists():
            try:
                dados = json.loads(self._status_json.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                dados = {}
        dados[report.ordem_id] = report.to_dict()
        # Mantém os 200 mais recentes para o arquivo não crescer sem limite.
        if len(dados) > 200:
            ordenado = sorted(
                dados.items(), key=lambda kv: kv[1].get("fim", ""), reverse=True
            )[:200]
            dados = dict(ordenado)
        self._atomic_write(self._status_json, json.dumps(dados, ensure_ascii=False, indent=2))

    def _atualizar_status_geral(self) -> None:
        dados: dict[str, Any] = {}
        if self._status_json.exists():
            try:
                dados = json.loads(self._status_json.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                dados = {}

        recentes = sorted(dados.values(), key=lambda d: d.get("fim", ""), reverse=True)[:25]
        contagem: dict[str, int] = {}
        for item in dados.values():
            contagem[item.get("status", "?")] = contagem.get(item.get("status", "?"), 0) + 1

        gastos = sum(int((i.get("tokens") or {}).get("tokens_totais", 0)) for i in dados.values())
        economizados = sum(
            int((i.get("tokens") or {}).get("tokens_economizados", 0)) for i in dados.values()
        )
        total = gastos + economizados
        percentual = round(100 * economizados / total, 1) if total else 0.0

        linhas = [
            "# Status das Tarefas — AutoAgent",
            "",
            f"_Atualizado em {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}_",
            "",
            "## Totais (últimas 200 ordens)",
            "",
        ]
        linhas += [f"- **{status}:** {n}" for status, n in sorted(contagem.items())] or ["- (nenhuma ordem processada)"]
        linhas += [
            "",
            "## Consumo de tokens (acumulado)",
            "",
            f"- **Tokens gastos:** {gastos}",
            f"- **Tokens economizados:** {economizados} ({percentual}% de economia)",
        ]

        # Duração por tipo: detecta degradação sem abrir log.
        por_tipo: dict[str, list[float]] = {}
        tokens_tipo: dict[str, list[int]] = {}
        chamadas_tipo: dict[str, list[int]] = {}
        cache_tipo: dict[str, list[int]] = {}
        for item in dados.values():
            try:
                duracao = float(item.get("duracao_s") or 0)
            except (TypeError, ValueError):
                continue
            tipo = str(item.get("tipo", "?"))
            por_tipo.setdefault(tipo, []).append(duracao)

            info = item.get("tokens") or {}
            if info:
                tokens_tipo.setdefault(tipo, []).append(int(info.get("tokens_totais", 0)))
                chamadas_tipo.setdefault(tipo, []).append(int(info.get("chamadas_llm", 0)))
                cache_tipo.setdefault(tipo, []).append(int(info.get("tokens_cache", 0)))

        if por_tipo:
            linhas += [
                "",
                "## Duração e custo por tipo",
                "",
                "| Tipo | Execuções | p50 (s) | p95 (s) | máx (s) | tok/chamada | cache |",
                "|---|---|---|---|---|---|---|",
            ]
            for tipo, valores in sorted(por_tipo.items(), key=lambda kv: -len(kv[1])):
                totais = tokens_tipo.get(tipo, [])
                chamadas = chamadas_tipo.get(tipo, [])
                caches = cache_tipo.get(tipo, [])
                # tok/chamada só faz sentido quando houve chamada de LLM
                soma_tok = sum(totais)
                soma_cham = sum(chamadas)
                por_chamada = f"{round(soma_tok / soma_cham)}" if soma_cham else "0 (sem LLM)"
                soma_cache = sum(caches)
                pct_cache = f"{round(100 * soma_cache / soma_tok)}%" if soma_tok else "-"
                linhas.append(
                    f"| {tipo} | {len(valores)} | {_percentil(valores, 0.5):.1f} | "
                    f"{_percentil(valores, 0.95):.1f} | {max(valores):.1f} | "
                    f"{por_chamada} | {pct_cache} |"
                )
        linhas += ["", "## Mais recentes", "", "| ID | Tipo | Status | Fim | Duração |", "|---|---|---|---|---|"]
        for item in recentes:
            linhas.append(
                f"| `{item['id']}` | {item['tipo']} | {item['status']} | "
                f"{item.get('fim', '')[:19].replace('T', ' ')} | {item.get('duracao_s', 0)}s |"
            )
        if not recentes:
            linhas.append("| — | — | — | — | — |")
        linhas.append("")

        self._atomic_write(self.reports_dir / "status_geral.md", "\n".join(linhas))

    # -- leitura ------------------------------------------------------------

    def status_de(self, ordem_id: str) -> dict[str, Any] | None:
        if not self._status_json.exists():
            return None
        try:
            return json.loads(self._status_json.read_text(encoding="utf-8")).get(ordem_id)
        except (json.JSONDecodeError, OSError):
            return None
