"""Captura de tela e gravação de vídeo, integradas ao reporter.

Dois usos:

* **Sob demanda** — tarefa ``captura_midia`` (print, vídeo ou ambos).
* **Como sub-etapa de qualquer tarefa** — campo ``gravar_video: true`` na ordem:
  o executor inicia a gravação antes de despachar e finaliza ao terminar,
  anexando o ``.mp4`` ao relatório.

Tudo é salvo em ``REPORTS_DIR`` (no setup atual, a pasta
``G:\\Meu Drive\\Gemini_Queue\\Relatorios``), para o Gemini conseguir abrir pelo
Google Drive logo depois.

Implementação: ``mss`` para captura rápida (BGRA) e ``cv2.VideoWriter`` com
codec ``mp4v`` — leve, compatível com players e com o Drive (10–15 FPS é o ponto
de equilíbrio entre fluidez e tamanho).
"""

from __future__ import annotations

import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import Config
from .logging_setup import get_logger
from .security import safe_filename

log = get_logger("media_capture")

FPS_PADRAO = 12
DURACAO_MAX_S = 900


class MediaError(RuntimeError):
    """Falha ao capturar mídia."""


# --------------------------------------------------------------------------- #
# Infra
# --------------------------------------------------------------------------- #

def _abrir_mss():
    """Instancia o mss aceitando a API nova (``MSS``) e a antiga (``mss``)."""
    from .coordinates import ensure_dpi_awareness

    ensure_dpi_awareness()
    try:
        import mss
    except ImportError as exc:  # pragma: no cover
        raise MediaError("mss não instalado. Rode: pip install mss") from exc

    fabrica = getattr(mss, "MSS", None) or mss.mss
    try:
        return fabrica()
    except TypeError:  # pragma: no cover - assinaturas antigas
        return fabrica(display=None)


def _tela_principal(monitor_index: int = 1) -> dict[str, int]:
    """Retorna o retângulo do monitor pedido (0 = desktop virtual inteiro, 1 = primário)."""
    from .coordinates import ScreenGeometry

    with _abrir_mss() as sct:
        monitores = sct.monitors
        if not monitores:
            raise MediaError("Nenhum monitor detectado pelo mss.")
        geom = ScreenGeometry.from_mss(monitores)
        return geom.monitor_rect(monitor_index)


def regiao_da_janela(titulo: str) -> dict[str, int] | None:
    """Retângulo de uma janela pelo título (``pygetwindow``), ajustado ao desktop virtual."""
    if not titulo:
        return None
    try:
        import pygetwindow as gw
    except ImportError:  # pragma: no cover
        return None

    try:
        janelas = [w for w in gw.getAllWindows() if titulo.lower() in (w.title or "").lower()]
    except Exception:  # noqa: BLE001
        return None

    visiveis = [w for w in janelas if w.visible and w.width > 0 and w.height > 0]
    if not visiveis:
        return None

    # A maior janela costuma ser a principal (evita dialogs pequenos).
    janela = max(visiveis, key=lambda w: w.width * w.height)
    rect = {
        "left": int(janela.left),
        "top": int(janela.top),
        "width": int(janela.width),
        "height": int(janela.height),
    }
    try:
        from .coordinates import ScreenGeometry

        with _abrir_mss() as sct:
            if getattr(sct, "monitors", None):
                geom = ScreenGeometry.from_mss(sct.monitors)
                recortada = geom.window_region(rect, min_width=100, min_height=100)
                if recortada is not None:
                    return recortada
    except Exception:  # noqa: BLE001
        pass
    return rect


def _destino(config: Config, nome: str) -> Path:
    config.reports_dir.mkdir(parents=True, exist_ok=True)
    return config.reports_dir / safe_filename(nome, "midia")


def _para_rgb(captura) -> Any:
    """BGRA do mss → RGB para PIL/cv2 (sem depender do cv2 aqui)."""
    import numpy as np

    return np.asarray(captura)[:, :, :3][:, :, ::-1]


# --------------------------------------------------------------------------- #
# Print
# --------------------------------------------------------------------------- #

def capturar_print(
    config: Config,
    ordem_id: str = "manual",
    *,
    janela: str = "",
    destino: str | Path | None = None,
    regiao: dict[str, int] | None = None,
    monitor_index: int = 1,
) -> Path:
    """Captura a tela (ou uma janela) e salva PNG otimizado em ``REPORTS_DIR``.

    Ordem de precedência: ``regiao`` explícita → ``janela`` por título → monitor alvo.
    """
    try:
        from PIL import Image
    except ImportError as exc:  # pragma: no cover
        raise MediaError("Pillow não instalado.") from exc

    area = regiao or (regiao_da_janela(janela) if janela else None) or _tela_principal(monitor_index)

    with _abrir_mss() as sct:
        bruto = sct.grab(area)

    imagem = Image.fromarray(_para_rgb(bruto), mode="RGB")

    if destino:
        caminho = Path(destino)
        caminho.parent.mkdir(parents=True, exist_ok=True)
    else:
        carimbo = datetime.now().strftime("%Y%m%d_%H%M%S")
        caminho = _destino(config, f"print_{ordem_id}_{carimbo}.png")

    imagem.save(caminho, format="PNG", optimize=True)
    log.info("Print salvo: %s (%dx%d, %.0f KB)", caminho, imagem.width, imagem.height, caminho.stat().st_size / 1024)
    return caminho.resolve()


# --------------------------------------------------------------------------- #
# Vídeo
# --------------------------------------------------------------------------- #

def _abrir_writer(caminho: Path, fps: int, largura: int, altura: int):
    import cv2

    # H.264/mp4v exige dimensões pares e positivas (>= 2).
    largura = max(2, int(largura) - (int(largura) % 2))
    altura = max(2, int(altura) - (int(altura) % 2))
    writer = cv2.VideoWriter(
        str(caminho), cv2.VideoWriter_fourcc(*"mp4v"), float(fps), (largura, altura)
    )
    if not writer.isOpened():
        raise MediaError(f"Não foi possível abrir o encoder de vídeo para {caminho}")
    return writer, largura, altura


class GravadorVideo:
    """Gravação em thread separada (usada como sub-etapa de qualquer tarefa)."""

    def __init__(
        self,
        config: Config,
        ordem_id: str = "manual",
        *,
        fps: int = FPS_PADRAO,
        janela: str = "",
        duracao_max_s: int = DURACAO_MAX_S,
        destino: str | Path | None = None,
        monitor_index: int = 1,
    ) -> None:
        self.config = config
        self.ordem_id = ordem_id
        self.fps = max(1, min(int(fps or FPS_PADRAO), 30))
        self.janela = janela
        self.duracao_max_s = max(1, min(int(duracao_max_s or DURACAO_MAX_S), DURACAO_MAX_S))
        self.destino = Path(destino) if destino else None
        self.monitor_index = int(monitor_index)

        self._parar = threading.Event()
        self._thread: threading.Thread | None = None
        self._caminho: Path | None = None
        self._erro: str = ""
        self.frames = 0

    # -- ciclo de vida ------------------------------------------------------

    def iniciar(self) -> None:
        if self._thread is not None:
            return
        carimbo = datetime.now().strftime("%Y%m%d_%H%M%S")
        self._caminho = self.destino or _destino(
            self.config, f"video_{self.ordem_id}_{carimbo}.mp4"
        )
        self._caminho.parent.mkdir(parents=True, exist_ok=True)
        self._parar.clear()
        self._thread = threading.Thread(target=self._loop, name="gravador-video", daemon=True)
        self._thread.start()
        log.info("Gravação iniciada: %s (%d FPS)", self._caminho, self.fps)

    def _loop(self) -> None:
        import numpy as np

        area = (regiao_da_janela(self.janela) if self.janela else None) or _tela_principal(self.monitor_index)
        intervalo = 1.0 / self.fps
        inicio = time.time()

        writer = None
        try:
            with _abrir_mss() as sct:
                writer, largura, altura = _abrir_writer(
                    self._caminho, self.fps, area["width"], area["height"]
                )
                while not self._parar.is_set():
                    if time.time() - inicio > self.duracao_max_s:
                        log.warning("Gravação atingiu o limite de %ss", self.duracao_max_s)
                        break
                    proximo = time.time() + intervalo
                    quadro = np.asarray(sct.grab(area))[:, :, :3]
                    if quadro.shape[1] != largura or quadro.shape[0] != altura:
                        quadro = quadro[:altura, :largura]
                    writer.write(quadro)
                    self.frames += 1
                    espera = proximo - time.time()
                    if espera > 0:
                        time.sleep(espera)
        except Exception as exc:  # noqa: BLE001 - nunca derruba a tarefa
            self._erro = f"{type(exc).__name__}: {exc}"
            log.exception("Falha na gravação de vídeo")
        finally:
            if writer is not None:
                writer.release()

    def parar(self) -> Path | None:
        """Encerra e devolve o caminho do vídeo (``None`` se não gravou nada)."""
        if self._thread is None:
            return None
        self._parar.set()
        thread = self._thread
        thread.join(timeout=15)
        if thread.is_alive():
            # A thread ainda pode estar com o writer aberto. Não devolve um MP4
            # possivelmente corrompido; mantém o handle para não iniciar outro.
            self._erro = "a thread de gravação não terminou a tempo"
            log.error("Gravação ainda ativa após 15s; vídeo não será retornado.")
            return None
        self._thread = None

        if self._erro:
            log.error("Gravação terminou com erro: %s", self._erro)
            return None
        if self.frames <= 0 or self._caminho is None or not self._caminho.exists():
            log.warning("Gravação sem quadros; descartando.")
            return None

        tamanho_mb = self._caminho.stat().st_size / (1024 * 1024)
        log.info("Vídeo salvo: %s (%d quadros, %.1f MB)", self._caminho, self.frames, tamanho_mb)
        return self._caminho.resolve()


def gravar_video(
    config: Config,
    ordem_id: str = "manual",
    duracao_s: float = 10,
    *,
    fps: int = FPS_PADRAO,
    janela: str = "",
    destino: str | Path | None = None,
    monitor_index: int = 1,
) -> Path:
    """Grava a tela por ``duracao_s`` segundos e devolve o caminho do MP4."""
    duracao = max(1.0, min(float(duracao_s or 10), DURACAO_MAX_S))
    gravador = GravadorVideo(
        config,
        ordem_id,
        fps=fps,
        janela=janela,
        duracao_max_s=int(duracao) + 1,
        destino=destino,
        monitor_index=monitor_index,
    )
    gravador.iniciar()
    prazo = time.monotonic() + duracao
    try:
        while time.monotonic() < prazo:
            try:
                from .events import check_cancelled

                check_cancelled(ordem_id)
            except ImportError:
                pass
            time.sleep(min(0.25, max(0.05, prazo - time.monotonic())))
    finally:
        caminho = gravador.parar()
    if caminho is None:
        raise MediaError(
            "A gravação não produziu vídeo. Verifique se a sessão tem acesso à área "
            "de trabalho (não rode como serviço) e se o OpenCV tem o codec mp4v."
        )
    return caminho


# --------------------------------------------------------------------------- #
# Integração com a tarefa ``captura_midia``
# --------------------------------------------------------------------------- #

def executar_captura_midia(ordem, config: Config) -> tuple[str, list[str]]:
    """Despacha a ordem ``captura_midia`` (print, vídeo ou ambos)."""
    acao = (getattr(ordem, "acao", "") or "print").strip().lower()
    if acao in {"ambos", "print+video", "print_e_video"}:
        acao = "ambos"

    ordem_id = ordem.id
    janela = getattr(ordem, "janela", "") or ""
    artefatos: list[str] = []
    linhas: list[str] = []

    if getattr(ordem, "dry_run", False):
        return (
            f"[DRY-RUN] captura_midia: ação={acao}, janela={janela or '(tela toda)'}, "
            f"duracao_s={getattr(ordem, 'duracao_s', 0) or '(padrão)'}.\n"
            f"Destino: {config.reports_dir}",
            [],
        )

    if acao in {"print", "ambos"}:
        caminho = capturar_print(config, ordem_id, janela=janela)
        artefatos.append(str(caminho))
        linhas.append(f"Print salvo em: {caminho}")

    if acao in {"video", "ambos"}:
        duracao = float(getattr(ordem, "duracao_s", 0) or 10)
        caminho = gravar_video(config, ordem_id, duracao, janela=janela)
        artefatos.append(str(caminho))
        tamanho = caminho.stat().st_size / (1024 * 1024)
        linhas.append(f"Vídeo salvo em: {caminho} ({duracao:.0f}s, {tamanho:.1f} MB)")

    if not linhas:
        raise MediaError(f"Ação de mídia desconhecida: {acao!r}. Use print, video ou ambos.")

    # Entrega pelo WhatsApp: era o pedido real "me envia a foto aqui" — o
    # arquivo ficava só no Drive e o usuário não conseguia ver no celular.
    if bool(getattr(ordem, "enviar_whatsapp", False)):
        destinatario = (getattr(ordem, "destinatario", "") or "").strip()
        if not destinatario:
            raise MediaError("'enviar_whatsapp': true exige o campo 'destinatario'.")
        if not artefatos:
            raise MediaError("Nada foi capturado para enviar.")

        from .tasks.whatsapp import enviar_whatsapp_direto

        mensagem = (getattr(ordem, "mensagem", "") or "").strip() or f"Captura do Climo ({ordem.id})"
        envio = enviar_whatsapp_direto(
            destinatario=destinatario,
            mensagem=mensagem,
            config=config,
            caminho_anexo=artefatos[0],
            usar_perfil_principal=bool(getattr(ordem, "usar_perfil_principal", False)),
        )
        linhas.append(envio)

    return "\n".join(linhas), artefatos
