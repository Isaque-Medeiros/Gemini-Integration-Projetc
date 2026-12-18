"""Benchmarks locais — números antes/depois para guiar otimizações.

Mede só o que é determinístico e offline (sem gastar API): enumeração de janelas,
OCR, listagem de apps do Menu Iniciar e a latência de leitura da fila. É a régua
usada nos ciclos de otimização e pode rodar a qualquer momento com
``python cli.py bench``.
"""

from __future__ import annotations

import json
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from .config import Config


@dataclass(slots=True)
class Medida:
    nome: str
    segundos: float
    detalhe: str = ""
    amostras: int = 1

    @property
    def ms(self) -> float:
        return round(self.segundos * 1000 / max(1, self.amostras), 1)


def _cronometrar(nome: str, funcao: Callable[[], str], amostras: int = 1) -> Medida:
    """Roda a função `amostras` vezes e devolve o tempo médio por execução."""
    detalhe = ""
    inicio = time.perf_counter()
    for _ in range(amostras):
        try:
            detalhe = funcao()
        except Exception as exc:  # noqa: BLE001 - benchmark não deve quebrar
            detalhe = f"falhou: {type(exc).__name__}: {exc}"
    total = time.perf_counter() - inicio
    return Medida(nome, total, detalhe, amostras=amostras)


# --------------------------------------------------------------------------- #
# Medidas individuais
# --------------------------------------------------------------------------- #

def medir_janelas_winapi() -> Medida:
    from .winapi import invalidar_cache, listar_janelas

    def rodar() -> str:
        invalidar_cache()
        janelas = listar_janelas()
        return f"{len(janelas)} janela(s)"

    return _cronometrar("janelas/win32", rodar, amostras=5)


def medir_janelas_pywinauto() -> Medida:
    def rodar() -> str:
        from pywinauto import Desktop

        janelas = Desktop(backend="uia").windows()
        return f"{len(janelas)} janela(s)"

    return _cronometrar("janelas/pywinauto", rodar, amostras=3)


def medir_ocr() -> Medida:
    from .tasks.desktop_jarvis import DesktopJarvis

    # Duas leituras seguidas: a segunda deve vir do cache (TTL 4 s).
    controlador = DesktopJarvis.__new__(DesktopJarvis)
    inicio = time.perf_counter()
    detalhe = ""
    try:
        primeiro = controlador.ocr_textos(max_itens=15)
        t_cold = time.perf_counter() - inicio
        inicio2 = time.perf_counter()
        controlador.ocr_textos(max_itens=15)
        t_hot = time.perf_counter() - inicio2
        detalhe = (
            f"{len(primeiro)} texto(s) | frio {t_cold:.1f}s / cache {t_hot * 1000:.0f}ms"
        )
    except Exception as exc:  # noqa: BLE001
        detalhe = f"falhou: {type(exc).__name__}: {exc}"
    return Medida("ocr/tela cheia (frio)", time.perf_counter() - inicio, detalhe)


def medir_start_apps() -> Medida:
    from .system_guardian import _apps_iniciar_cache, invalidar_cache_apps

    invalidar_cache_apps()
    inicio = time.perf_counter()
    try:
        frio = len(_apps_iniciar_cache())
        t_frio = time.perf_counter() - inicio
        inicio2 = time.perf_counter()
        quente = len(_apps_iniciar_cache())
        t_quente = time.perf_counter() - inicio2
        detalhe = f"{frio}/{quente} app(s) | frio {t_frio:.2f}s / cache {t_quente * 1000:.1f}ms"
    except Exception as exc:  # noqa: BLE001
        detalhe = f"falhou: {type(exc).__name__}: {exc}"
    return Medida("menu iniciar (com cache)", time.perf_counter() - inicio, detalhe)


def medir_fila(config: Config) -> Medida:
    """Latência de aceitar uma ordem já completa (arquivo válido).

    Usa uma fila temporária isolada. Antes o benchmark escrevia na fila ativa,
    onde um watcher poderia reivindicar e executar a ordem de teste.
    """
    from .queue import QueueProcessor

    with tempfile.TemporaryDirectory(prefix="climo-bench-") as tmp:
        base = Path(tmp)
        fila = base / "queue"
        cfg = replace(
            config,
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
        )
        cfg.ensure_dirs()
        processador = QueueProcessor(cfg)

        def rodar() -> str:
            with tempfile.NamedTemporaryFile(
                "w", suffix=".json", dir=fila, delete=False, encoding="utf-8"
            ) as fh:
                json.dump({"id": "bench_fila", "tipo": "browser", "instrucao": "x"}, fh)
                destino = Path(fh.name)
            try:
                processador._ler_json_estavel(destino)
                return "ordem lida"
            finally:
                destino.unlink(missing_ok=True)

        return _cronometrar("fila: ler ordem pronta", rodar, amostras=3)


def medir_planejamento_local(config: Config) -> Medida:
    """Custo local (sem rede) de montar o estado de observação do desktop."""
    from .tasks.desktop_jarvis import DesktopJarvis

    controlador = DesktopJarvis(config, None, ordem_id="bench")
    inicio = time.perf_counter()
    try:
        estado = controlador.observar(max_itens=30)
        detalhe = f"{len(estado)} chars de estado"
    except Exception as exc:  # noqa: BLE001
        detalhe = f"falhou: {type(exc).__name__}: {exc}"
    return Medida("observar (UIA, sem OCR)", time.perf_counter() - inicio, detalhe)


# --------------------------------------------------------------------------- #
# Relatório
# --------------------------------------------------------------------------- #

def medir_varredura_uia(config: Config) -> Medida:
    """Custo da varredura UIA (frio) e do cache usado pelo clique."""
    from .tasks.desktop_jarvis import DesktopJarvis

    controlador = DesktopJarvis(config, None, ordem_id="bench")
    inicio = time.perf_counter()
    detalhe = ""
    try:
        frio = controlador._varrer()
        t_frio = time.perf_counter() - inicio
        inicio2 = time.perf_counter()
        quente = controlador._varrer()
        t_quente = time.perf_counter() - inicio2
        detalhe = (
            f"{len(frio)} controles | frio {t_frio * 1000:.0f} ms / "
            f"cache {t_quente * 1000:.1f} ms ({len(quente)} controles)"
        )
    except Exception as exc:  # noqa: BLE001
        detalhe = f"falhou: {type(exc).__name__}: {exc}"
    return Medida("varredura UIA (frio/cache)", time.perf_counter() - inicio, detalhe)


def executar(config: Config, *args) -> list[Medida]:
    """Roda a bateria completa e devolve as medidas."""
    medidas = [
        medir_janelas_winapi(),
        medir_janelas_pywinauto(),
        medir_start_apps(),
        medir_fila(config),
        medir_varredura_uia(config),
        medir_planejamento_local(config),
        medir_ocr(),
    ]
    return medidas


def formatar(medidas: list[Medida]) -> str:
    largura = max((len(m.nome) for m in medidas), default=10) + 2
    linhas = [
        "BENCHMARK LOCAL (média por execução)",
        "-" * (largura + 26),
        f"{'medição':<{largura}}{'tempo':>12}   detalhe",
        "-" * (largura + 26),
    ]
    for medida in medidas:
        unidade = f"{medida.ms} ms" if medida.ms < 1000 else f"{medida.segundos / medida.amostras:.2f} s"
        linhas.append(f"{medida.nome:<{largura}}{unidade:>12}   {medida.detalhe}")
    linhas.append("-" * (largura + 26))
    return "\n".join(linhas)
