"""Apoio comum aos testes: Config isolada em diretório temporário."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from autoagent.config import Config


def make_config(tmp_path: Path, **overrides) -> Config:
    """Config com todas as pastas apontando para ``tmp_path``."""
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    cfg = Config.load(env_file=env_file)
    base = Path(tmp_path)
    fila = base / "queue"
    padrao = dict(
        base_dir=base,
        queue_dir=fila,
        done_dir=fila / "Concluidos",
        failed_dir=fila / "Falhas",
        processing_dir=fila / "Processando",
        reports_dir=fila / "Relatorios",
        logs_dir=base / "logs",
        state_dir=base / "state",
        chrome_profile=base / "ChromeProfile",
        projects_dir=base / "projects",
        strict_signature=False,
        queue_secret="",
        seguranca_restrita=False,
        permitir_senha_em_ordem=False,
    )
    padrao.update(overrides)
    cfg = replace(cfg, **padrao)
    cfg.ensure_dirs()
    return cfg
