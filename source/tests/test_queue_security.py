from __future__ import annotations

import json
from pathlib import Path

from autoagent.queue import QueueProcessor
from autoagent.reporter import Reporter, TaskReport
from tests.helpers import make_config


class FakeExecutor:
    def __init__(self, observador=None, reporter: Reporter | None = None) -> None:
        self.chamadas: list[str] = []
        self.observador = observador
        self.reporter = reporter

    def executar(self, ordem, *, tentativa: int = 1) -> TaskReport:
        self.chamadas.append(ordem.id)
        if self.observador is not None:
            self.observador(ordem)
        relatorio = TaskReport(
            ordem_id=ordem.id,
            tipo=ordem.tipo,
            modelo=ordem.modelo,
            status="SUCESSO",
            sumario="fake",
        )
        if self.reporter is not None:
            self.reporter.save(relatorio)
        return relatorio


def _arquivos_com_texto(base: Path, segredo: str) -> list[Path]:
    achados: list[Path] = []
    for caminho in base.rglob("*"):
        if not caminho.is_file():
            continue
        try:
            if segredo in caminho.read_text(encoding="utf-8", errors="ignore"):
                achados.append(caminho)
        except OSError:
            continue
    return achados


def test_senha_da_ordem_nao_fica_em_processando_nem_no_arquivo_arquivado(tmp_path):
    cfg = make_config(tmp_path)
    observado: list[str] = []

    def observar(_ordem) -> None:
        for arquivo in cfg.processing_dir.glob("*.json"):
            observado.append(arquivo.read_text(encoding="utf-8"))
            assert "SEGREDO-SUPER-123" not in observado[-1]

    reporter = Reporter(cfg)
    executor = FakeExecutor(observar, reporter=reporter)
    processador = QueueProcessor(cfg, executor=executor, reporter=reporter)
    dados = {
        "id": "senha_01",
        "tipo": "gerenciar_contas_google",
        "modelo": "deepseek-api",
        "acao": "guardar_senha",
        "conta": "teste@example.com",
        "senha": "SEGREDO-SUPER-123",
    }
    arquivo = cfg.queue_dir / "senha_01.json"
    arquivo.write_text(json.dumps(dados), encoding="utf-8")

    relatorio = processador.processar_arquivo(arquivo)

    assert relatorio is not None and relatorio.status == "SUCESSO"
    assert executor.chamadas == ["senha_01"]
    assert observado, "o executor deveria ver o arquivo já em Processando"
    assert _arquivos_com_texto(tmp_path, "SEGREDO-SUPER-123") == []


def test_relatorio_duplicado_nao_sobrescreve_o_original(tmp_path):
    cfg = make_config(tmp_path)
    reporter = Reporter(cfg)
    processador = QueueProcessor(
        cfg, executor=FakeExecutor(reporter=reporter), reporter=reporter
    )
    dados = {
        "id": "dup_01",
        "tipo": "browser",
        "modelo": "deepseek-api",
        "instrucao": "Acesse https://example.com",
    }

    primeiro = cfg.queue_dir / "dup_primeiro.json"
    primeiro.write_text(json.dumps(dados), encoding="utf-8")
    assert processador.processar_arquivo(primeiro) is not None

    relatorio_original = cfg.reports_dir / "relatorio_dup_01.md"
    assert relatorio_original.exists()
    conteudo_original = relatorio_original.read_text(encoding="utf-8")

    segundo = cfg.queue_dir / "dup_segundo.json"
    segundo.write_text(json.dumps(dados), encoding="utf-8")
    resultado = processador.processar_arquivo(segundo)

    assert resultado is not None and resultado.status == "DUPLICADA"
    assert relatorio_original.read_text(encoding="utf-8") == conteudo_original
    duplicados = list(cfg.reports_dir.glob("relatorio_dup_01__duplicada_*.md"))
    assert duplicados
    assert "DUPLICADA" in duplicados[0].read_text(encoding="utf-8")


def test_ledger_corrompido_usa_backup_em_vez_de_perder_idempotencia(tmp_path):
    cfg = make_config(tmp_path)
    (cfg.state_dir / "ledger.json").write_text("{corrompido", encoding="utf-8")
    (cfg.state_dir / "ledger.json.bak").write_text(
        json.dumps({"antiga": {"status": "SUCESSO"}}), encoding="utf-8"
    )
    processador = QueueProcessor(cfg, executor=FakeExecutor(), reporter=Reporter(cfg))

    assert processador.ja_processada("antiga") == {"status": "SUCESSO"}
    assert list(cfg.state_dir.glob("ledger.corrupt.*.json"))
