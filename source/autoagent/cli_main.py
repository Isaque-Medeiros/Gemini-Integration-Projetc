"""Interface de linha de comando do Climo.

    python cli.py doctor                 # diagnóstico do ambiente
    python cli.py validate ordem.json    # valida o schema
    python cli.py run ordem.json         # executa na hora (sem passar pela fila)
    python cli.py enqueue ordem.json     # joga na fila (o watcher executa)
    python cli.py status [id]            # último status / histórico
    python cli.py sign ordem.json        # adiciona assinatura HMAC
    python cli.py credencial email       # guarda senha Google no Cofre do Windows
    python cli.py examples               # recria os exemplos na pasta exemplos/
"""

from __future__ import annotations

import argparse
import getpass
import importlib
import json
import os
import shutil
import sys
from pathlib import Path

from autoagent.config import Config, get_config
from autoagent.logging_setup import get_logger, setup_logging
from autoagent.reporter import Reporter
from autoagent.schemas import MODELOS, TIPOS, Order, OrderValidationError
from autoagent.security import safe_filename

log = get_logger("cli")

OK = "[ok]"
FAIL = "[!!]"
WARN = "[~]"


# --------------------------------------------------------------------------- #
# doctor
# --------------------------------------------------------------------------- #

def cmd_doctor(config: Config, checar_whatsapp: bool = False) -> int:
    """Verifica cada dependência e imprime um relatório acionável."""
    problemas = 0
    avisos = 0

    def linha(status: str, texto: str) -> None:
        nonlocal problemas, avisos
        if status == FAIL:
            problemas += 1
        elif status == WARN:
            avisos += 1
        print(f"{status} {texto}")

    print("=" * 68)
    print(" DIAGNÓSTICO DO AMBIENTE — Climo")
    print("=" * 68)

    # Python
    versao = sys.version_info
    if versao >= (3, 11):
        linha(OK, f"Python {versao.major}.{versao.minor}.{versao.micro}")
    else:
        linha(FAIL, f"Python {versao.major}.{versao.minor} — precisa 3.11+")

    # .env
    env_file = config.base_dir / ".env"
    if env_file.exists():
        linha(OK, f"Arquivo de configuração: {env_file}")
    else:
        linha(FAIL, f".env ausente em {env_file} — copie de .env.example")

    # Modo de segurança (política de acesso)
    from autoagent.security import descricao_modo

    if config.seguranca_restrita:
        linha(OK, f"Modo de segurança: {descricao_modo()}")
    else:
        linha(WARN, f"Modo de segurança: {descricao_modo()}")

    # Pastas
    try:
        config.ensure_dirs()
        linha(OK, f"Pastas da fila: {config.queue_dir}")
    except OSError as exc:
        linha(FAIL, f"Não foi possível criar as pastas: {exc}")

    # Binários / Motor de código (native_coder Multi-LLM + dsh opcional)
    from autoagent.llm import get_client
    from autoagent.tasks.code import CodeEngineError  # noqa: F401  (garante import)

    llm_doc = get_client(config, refresh=True)
    if config.dsh_available:
        linha(OK, f"DeepSeek Harness (dsh): {config.dsh_cmd}")
        linha(
            OK if config.dsh_permission_mode == "danger-full-access" else WARN,
            f"Permissão do motor de código: {config.dsh_permission_mode}",
        )
    elif llm_doc.cloud_configured() or llm_doc.ollama_available():
        linha(OK, "Motor de código nativo Multi-LLM pronto (DSH_CMD opcional não configurado)")
    else:
        linha(
            WARN,
            "DSH_CMD ausente e nenhum LLM detectado ainda — configure API de nuvem, Ollama ou DSH_CMD",
        )

    if Path(config.chrome_path).exists():
        linha(OK, f"Chrome: {config.chrome_path}")
    else:
        linha(FAIL, f"Chrome não encontrado em {config.chrome_path}")

    if config.perfil_chrome_principal.exists():
        linha(OK, f"Perfil real do Chrome (usar_perfil_principal): {config.perfil_chrome_principal}")
    else:
        linha(WARN, f"Perfil real do Chrome não encontrado em {config.perfil_chrome_principal}")

    # Dependências de GUI (system_shell)
    for modulo, pacote in (("pyautogui", "pyautogui"), ("pyperclip", "pyperclip"), ("cv2", "opencv-python-headless")):
        try:
            importlib.import_module(modulo)
            linha(OK, f"GUI: {modulo} disponível")
        except Exception:  # noqa: BLE001
            linha(WARN, f"GUI: {modulo} ausente (pip install {pacote}) — ações de GUI/gui_actions indisponíveis")

    # --- Capacidades JARVIS -------------------------------------------------
    try:
        import pywinauto

        from pywinauto import Desktop

        total_janelas = len(Desktop(backend="uia").windows())
        linha(OK, f"UI Automation: pywinauto {pywinauto.__version__} ({total_janelas} janela(s) visível(is))")
    except Exception as exc:  # noqa: BLE001
        linha(WARN, f"UI Automation indisponível ({type(exc).__name__}) — desktop_jarvis cairá para OCR/coordenadas")

    try:
        import mss

        with mss.mss() as sct:
            monitor = sct.monitors[1]
        linha(OK, f"Captura de tela: mss ({monitor['width']}x{monitor['height']})")
    except Exception as exc:  # noqa: BLE001
        linha(WARN, f"Captura de tela indisponível (mss): {exc}")

    try:
        import rapidocr_onnxruntime  # noqa: F401

        linha(OK, "OCR: rapidocr-onnxruntime instalado")
    except Exception:  # noqa: BLE001
        linha(WARN, "OCR ausente — fallback visual do desktop_jarvis ficará limitado (pip install rapidocr-onnxruntime)")

    try:
        import psutil

        linha(OK, f"Processos: psutil {psutil.__version__}")
    except Exception:  # noqa: BLE001
        linha(WARN, "psutil ausente — system_guardian não lista processos")

    try:
        import keyring

        linha(OK, f"Cofre de credenciais: {keyring.get_keyring().__class__.__name__}")
    except Exception as exc:  # noqa: BLE001
        linha(WARN, f"keyring indisponível ({exc}) — multi-contas sem senha armazenada")

    from autoagent.system_guardian import listar_apps_iniciar, localizar_mpcmdrun

    mpcmd = localizar_mpcmdrun()
    linha(OK if mpcmd else WARN, f"Windows Defender: {mpcmd or 'MpCmdRun.exe não encontrado'}")

    try:
        total_apps = len(listar_apps_iniciar())
        linha(OK, f"Menu Iniciar: {total_apps} app(s) indexado(s)")
    except Exception as exc:  # noqa: BLE001
        linha(WARN, f"Menu Iniciar indisponível: {exc}")

    # Perfis do Chrome (multi-contas)
    try:
        from autoagent.google_accounts import listar_perfis

        perfis = listar_perfis(config)
        com_conta = sum(1 for p in perfis if p["email"])
        linha(OK, f"Perfis do Chrome: {len(perfis)} ({com_conta} com conta Google)")
    except Exception as exc:  # noqa: BLE001
        linha(WARN, f"Perfis do Chrome não lidos: {exc}")

    linha(
        OK if config.token_economy_modo else WARN,
        "Economia de tokens: "
        + ("ATIVA (TOKEN_ECONOMY_MODE=true)" if config.token_economy_modo else "desligada (ligue com TOKEN_ECONOMY_MODE=true)"),
    )

    # Higiene de disco
    from autoagent.housekeeping import espaco_livre_mb

    prints = config.logs_dir / "screenshots"
    total_mb = 0.0
    if prints.exists():
        total_mb = sum(p.stat().st_size for p in prints.rglob("*.png")) / (1024 * 1024)
    linha(
        OK,
        f"Prints acumulados: {total_mb:.1f} MB (retenção: {config.retencao_dias} dia(s))",
    )
    livre = espaco_livre_mb(config.base_dir)
    if livre is not None:
        linha(OK if livre > 500 else WARN, f"Espaço livre no disco: {livre} MB")

    # Playwright
    try:
        import playwright  # noqa: F401

        linha(OK, "Playwright instalado")
    except ImportError:
        linha(WARN, "Playwright ausente — browser/WhatsApp indisponíveis (pip install playwright)")

    # Git / gh
    git = shutil.which("git")
    linha(OK if git else WARN, f"git: {git or 'não encontrado'}")
    gh = shutil.which("gh")
    if gh:
        linha(OK, f"GitHub CLI: {gh}")
    else:
        linha(WARN, "gh ausente — publicação no GitHub indisponível (winget install --id GitHub.cli)")

    # LLMs & Visão Multimodal (SoM)
    from autoagent.llm import get_client

    llm = get_client(config, refresh=True)
    if llm.deepseek_configured():
        linha(OK, f"API DeepSeek configurada ({config.deepseek_base_url})")
    elif llm.cloud_configured():
        linha(WARN, "DEEPSEEK_API_KEY ausente (usando outro provedor na nuvem)")
    else:
        linha(FAIL, "Nenhuma API de nuvem configurada (DEEPSEEK_API_KEY / GEMINI_API_KEY / OPENAI_API_KEY)")

    if llm.gemini_configured():
        try:
            import google.genai  # noqa: F401

            linha(OK, f"Gemini configurado ({config.model_gemini_fast} / {config.model_gemini_reasoning}, SDK google-genai)")
        except ImportError:
            linha(WARN, f"Gemini configurado ({config.model_gemini_fast}), SDK google-genai ausente (usando fallback HTTP)")
    else:
        linha(WARN, "GEMINI_API_KEY não configurada (visão multimodal Gemini inativa)")

    if llm.openai_configured():
        linha(OK, f"OpenAI/OpenRouter Vision configurada ({config.model_vision_cloud})")

    if llm.ollama_available(ttl_s=0):
        linha(OK, f"Ollama online em {config.ollama_base_url}")
        try:
            import urllib.request

            base = config.ollama_base_url.rstrip("/")
            if base.endswith("/v1"):
                base = base[:-3]
            with urllib.request.urlopen(f"{base}/api/tags", timeout=5) as resp:  # noqa: S310
                dados = json.loads(resp.read().decode("utf-8"))
            nomes = [m.get("name", "?") for m in dados.get("models", [])]
            linha(OK if nomes else WARN, f"Modelos locais: {', '.join(nomes) if nomes else '(nenhum baixado)'}")
            for esperado in (config.model_deepseek_local, config.model_gemma_local, config.model_vision_local):
                if not any(n.startswith(esperado.split(":")[0]) for n in nomes):
                    linha(WARN, f"Modelo '{esperado}' não encontrado no Ollama (ollama pull {esperado})")
        except Exception as exc:  # noqa: BLE001
            linha(WARN, f"Ollama respondeu, mas não listei os modelos: {exc}")
    else:
        linha(WARN, "Ollama offline — modelos locais indisponíveis (o sistema degrada para a nuvem)")

    # Suporte Set-of-Marks (SoM)
    try:
        import PIL  # noqa: F401
        import cv2  # noqa: F401

        linha(
            OK if config.vision_enabled and config.som_overlay_enabled else WARN,
            f"Visão SoM: Pillow + OpenCV prontos (VISION_ENABLED={config.vision_enabled}, SOM_OVERLAY_ENABLED={config.som_overlay_enabled})",
        )
    except Exception:  # noqa: BLE001
        linha(WARN, "Visão SoM limitada — Pillow/OpenCV ausentes (pip install Pillow opencv-python-headless)")

    linha(
        OK if config.llm_fallback_local else WARN,
        "Fallback nuvem→local: "
        + ("ATIVO (se a nuvem falhar, tenta o Ollama)" if config.llm_fallback_local else "desligado"),
    )
    if not config.strict_signature:
        linha(
            WARN,
            "Fila sem autenticação HMAC (STRICT_SIGNATURE=false). "
            "Ative QUEUE_SECRET+STRICT_SIGNATURE se a pasta for compartilhada/sincronizada.",
        )
    if config.seguranca_restrita and not config.allowed_domains:
        linha(WARN, "Modo restrito sem ALLOWED_DOMAINS: nenhum domínio será acessado.")
    if config.seguranca_restrita and not config.allowed_recipients:
        linha(WARN, "Modo restrito sem ALLOWED_RECIPIENTS: nenhum WhatsApp será enviado.")

    # WhatsApp
    if checar_whatsapp:
        from autoagent.tasks import verificar_sessao_whatsapp

        estado, detalhe = verificar_sessao_whatsapp(config)
        linha(OK if estado else WARN, f"WhatsApp: {detalhe}")
    else:
        linha(WARN, "Sessão do WhatsApp não verificada (use: python cli.py doctor --whatsapp)")

    # Config da fila
    if str(config.queue_dir).upper().startswith(("G:", "H:")):
        linha(OK, f"Fila apontando para o Google Drive: {config.queue_dir}")
    else:
        linha(
            WARN,
            f"Fila local ({config.queue_dir}). Para o fluxo Gemini -> Drive, instale o "
            "Google Drive para Desktop e ajuste QUEUE_DIR no .env.",
        )

    print("-" * 68)
    print(f" Problemas: {problemas}   Avisos: {avisos}")
    print("=" * 68)
    return 1 if problemas else 0


# --------------------------------------------------------------------------- #
# ordens
# --------------------------------------------------------------------------- #

def _carregar(caminho: Path) -> dict:
    texto = caminho.read_text(encoding="utf-8-sig")
    try:
        return json.loads(texto)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"JSON inválido em {caminho}: {exc}") from exc


def cmd_validate(config: Config, caminho: Path) -> int:
    dados = _carregar(caminho)
    try:
        ordem = Order.parse(dados)
    except OrderValidationError as exc:
        print(f"{FAIL} Ordem inválida ({len(exc.erros)} problema(s)):")
        for erro in exc.erros:
            print(f"   - {erro}")
        return 1
    print(f"{OK} Ordem válida: {ordem.resumo}")
    if config.strict_signature:
        valida = ordem.verify(config.queue_secret)
        print(f"{OK if valida else FAIL} Assinatura: {'válida' if valida else 'AUSENTE/INVÁLIDA'}")
        if not valida:
            return 1
    return 0


def cmd_run(config: Config, caminho: Path) -> int:
    dados = _carregar(caminho)
    try:
        ordem = Order.parse(dados)
    except OrderValidationError as exc:
        print(f"{FAIL} Ordem inválida:")
        for erro in exc.erros:
            print(f"   - {erro}")
        return 1

    if config.strict_signature and not ordem.verify(config.queue_secret):
        print(f"{FAIL} STRICT_SIGNATURE=true: assinatura HMAC ausente ou inválida.")
        return 1

    from autoagent.executor import Executor

    relatorio = Executor(config).executar(ordem)
    print()
    print("=" * 68)
    print(f" STATUS: {relatorio.status}   ({relatorio.duracao_s}s)")
    if relatorio.erro:
        print(f" ERRO:   {relatorio.erro}")
    print("=" * 68)
    print(relatorio.detalhes[:6000])
    print()
    print(f"Relatório: {config.reports_dir / f'relatorio_{safe_filename(ordem.id)}.md'}")
    return 0 if relatorio.status == "SUCESSO" else 1


def cmd_enqueue(config: Config, caminho: Path, *, force: bool = False) -> int:
    dados = _carregar(caminho)
    try:
        ordem = Order.parse(dados)
    except OrderValidationError as exc:
        print(f"{FAIL} Ordem inválida:")
        for erro in exc.erros:
            print(f"   - {erro}")
        return 1

    if config.strict_signature and not ordem.verify(config.queue_secret):
        print(f"{FAIL} STRICT_SIGNATURE=true: assinatura HMAC ausente ou inválida.")
        return 1

    config.ensure_dirs()
    destino = config.queue_dir / f"{safe_filename(ordem.id)}.json"
    if destino.exists() and not force:
        print(
            f"{FAIL} Já existe uma ordem pendente em {destino}. "
            "Use '--force' para substituir de forma atômica ou remova o arquivo."
        )
        return 1

    temporario = destino.with_name(f".{destino.name}.{os.getpid()}.tmp")
    try:
        temporario.write_text(
            json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(temporario, destino)
    finally:
        temporario.unlink(missing_ok=True)
    print(f"{OK} Ordem '{ordem.id}' enfileirada em {destino}")
    print("   O watcher vai processar em segundos (se estiver rodando).")
    return 0


def cmd_status(config: Config, ordem_id: str) -> int:
    reporter = Reporter(config)
    if ordem_id:
        info = reporter.status_de(ordem_id)
        if not info:
            print(f"{WARN} Nenhuma ordem com id '{ordem_id}'.")
            return 1
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0

    status_file = config.state_dir / "status.json"
    if not status_file.exists():
        print(f"{WARN} Nenhuma ordem processada ainda.")
        return 0
    dados = json.loads(status_file.read_text(encoding="utf-8"))
    if not dados:
        print(f"{WARN} Nenhuma ordem processada ainda.")
        return 0
    print(f"{'ID':<28} {'TIPO':<18} {'STATUS':<10} {'FIM':<20} {'DURAÇÃO':>8}")
    print("-" * 88)
    for item in sorted(dados.values(), key=lambda d: d.get("fim", ""), reverse=True)[:30]:
        print(
            f"{item.get('id', '?'):<28} {item.get('tipo', '?'):<18} "
            f"{item.get('status', '?'):<10} {item.get('fim', '')[:19]:<20} {item.get('duracao_s', 0):>7}s"
        )
    return 0


def cmd_credencial(config: Config, conta: str) -> int:
    """Guarda a senha do Google no Cofre do Windows, sem deixá-la em arquivo/ordem."""
    if not conta.strip():
        print(f"{FAIL} Informe o e-mail da conta.")
        return 1
    from autoagent.google_accounts import guardar_credencial

    senha = getpass.getpass(f"Senha do Google para {conta} (não será exibida): ")
    if not senha:
        print(f"{FAIL} Senha vazia; nada foi gravado.")
        return 1
    try:
        print(f"{OK} {guardar_credencial(conta, senha)}")
    except Exception as exc:  # noqa: BLE001
        print(f"{FAIL} {exc}")
        return 1
    return 0


def cmd_sign(config: Config, caminho: Path) -> int:
    if not config.queue_secret:
        print(f"{FAIL} Defina QUEUE_SECRET no .env antes de assinar ordens.")
        return 1
    dados = _carregar(caminho)
    try:
        ordem = Order.parse(dados)
    except OrderValidationError as exc:
        print(f"{FAIL} Ordem inválida; corrija antes de assinar:")
        for erro in exc.erros:
            print(f"   - {erro}")
        return 1
    dados["assinatura"] = ordem.signature(config.queue_secret)
    destino = caminho.with_name(f"{caminho.stem}_assinada.json")
    destino.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{OK} Assinatura gerada: {destino}")
    return 0


# --------------------------------------------------------------------------- #
# exemplos
# --------------------------------------------------------------------------- #

EXEMPLOS: dict[str, dict] = {
    "docx_whatsapp.json": {
        "id": "doc_whatsapp_demo",
        "tipo": "docx_e_whatsapp",
        "modelo": "gemma4-local",
        "titulo_doc": "Pauta de Reunião",
        "paragrafos": [
            "1. Revisão de arquitetura do sistema autônomo.",
            "2. Definição de prioridades para a próxima semana.",
            "3. Validação de entregas.",
        ],
        "destinatario": "Meu Numero",
        "mensagem": "documento enviado atraves do robo automático",
    },
    "ler_site.json": {
        "id": "leitura_site_demo",
        "tipo": "browser",
        "modelo": "deepseek-api",
        "instrucao": (
            "Acesse https://example.com, leia o conteúdo visível e me diga em 3 tópicos "
            "o que a página apresenta."
        ),
    },
    "criar_scraper.json": {
        "id": "dev_extrator_demo",
        "tipo": "codigo",
        "modelo": "deepseek-reasoner",
        "pasta_projeto": "ExtratorProdutos",
        "usar_rea": False,
        "publicar_git": False,
        "nome_repo": "extrator-produtos-auto",
        "instrucao": (
            "Crie um script Python assíncrono que baixe https://example.com e escreva "
            "o título e os parágrafos da página em dados.csv. Inclua requirements.txt e README.md."
        ),
    },
    "ligar_bot.json": {
        "id": "ativar_bot_links",
        "tipo": "script_local",
        "modelo": "gemma4-local",
        "alvo": "bot_links",
    },
    "whatsapp_direto.json": {
        "id": "zap_demo",
        "tipo": "whatsapp_direto",
        "modelo": "gemma4-local",
        "destinatario": "5511999999999",
        "mensagem": "Teste do Climo.",
    },
    "hibrido.json": {
        "id": "hibrido_demo",
        "tipo": "hibrido",
        "modelo": "deepseek-api",
        "pasta_projeto": "DashboardDemo",
        "instrucao_codigo": (
            "Crie um index.html com um contador em JavaScript e um servidor.py "
            "que sirva a pasta na porta 8000."
        ),
        "instrucao_browser": (
            "Abra http://localhost:8000 e verifique se o contador aparece."
        ),
    },
    "dry_run_exemplo.json": {
        "id": "teste_dry_run",
        "tipo": "browser",
        "modelo": "deepseek-api",
        "dry_run": True,
        "instrucao": "Acesse https://example.com e resuma a página.",
    },
    "system_shell.json": {
        "id": "shell_demo",
        "tipo": "system_shell",
        "shell": "powershell",
        "comando": [
            "Write-Output ('Usuario: ' + $env:USERNAME)",
            "Write-Output ('Maquina: ' + $env:COMPUTERNAME)",
            "Get-PSDrive -PSProvider FileSystem | Select-Object Name,Used,Free | Format-Table",
        ],
    },
    "gui_demo.json": {
        "id": "gui_demo",
        "tipo": "system_shell",
        "gui_actions": [
            {"acao": "atalho", "teclas": ["win", "r"]},
            {"acao": "esperar", "segundos": 0.8},
            {"acao": "digitar", "texto": "notepad"},
            {"acao": "pressionar", "tecla": "enter"},
            {"acao": "esperar", "segundos": 1.5},
            {"acao": "colar", "texto": "Escrito pelo Climo via gui_actions (pyautogui + pyperclip)."},
        ],
    },
    "browser_perfil_principal.json": {
        "id": "browser_perfil_real",
        "tipo": "browser",
        "modelo": "deepseek-api",
        "usar_perfil_principal": True,
        "instrucao": (
            "Abra https://web.whatsapp.com e verifique se a sessão já está autenticada "
            "(a lista de conversas aparece, sem QR Code). Use finish dizendo se está logado."
        ),
    },
    "desktop_jarvis.json": {
        "id": "jarvis_demo",
        "tipo": "desktop_jarvis",
        "modelo": "deepseek-api",
        "modo_economia": True,
        "max_steps": 8,
        "instrucao": (
            "Abra o Notepad e escreva a frase 'Climo no controle'. Depois pare."
        ),
    },
    "captura_midia.json": {
        "id": "midia_demo",
        "tipo": "captura_midia",
        "acao": "ambos",
        "duracao_s": 8,
        "janela": "",
    },
    "contas_google.json": {
        "id": "contas_demo",
        "tipo": "gerenciar_contas_google",
        "acao": "listar",
    },
    "system_guardian.json": {
        "id": "guardian_demo",
        "tipo": "system_guardian",
        "acao": "auditar",
        "incluir_winget": False,
    },
    "economia_zero_token.json": {
        "id": "economia_demo",
        "tipo": "browser",
        "modelo": "deepseek-api",
        "modo_economia": True,
        "instrucao": "Abra https://example.com",
    },
}


def cmd_examples(config: Config) -> int:
    pasta = config.base_dir / "exemplos"
    pasta.mkdir(parents=True, exist_ok=True)
    for nome, dados in EXEMPLOS.items():
        (pasta / nome).write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{OK} {len(EXEMPLOS)} exemplos criados em {pasta}")
    print("   Teste um deles com: python cli.py run exemplos/dry_run_exemplo.json")
    return 0


# --------------------------------------------------------------------------- #
# running (usado pelo .bat de inicialização)
# --------------------------------------------------------------------------- #

def cmd_running(config: Config) -> int:
    """Código 0 = watcher já está em execução; 1 = livre (pode iniciar)."""
    from autoagent.queue import SingleInstance

    trava = SingleInstance(config.state_dir / "watcher.lock", config.queue_dir)
    if trava.acquire():
        trava.release()
        print("livre")
        return 1
    print("rodando")
    return 0


def cmd_funcoes(config: Config) -> int:
    """Varredura completa: todos os tipos de tarefa e acoes disponiveis."""
    from autoagent.funcoes import formatar

    print(formatar())
    return 0


def cmd_metricas(config: Config) -> int:
    """Painel de saúde: fila, watcher, modelos e custo por tipo de tarefa."""
    import json as _json

    from autoagent.llm import get_client

    print("=" * 66)
    print(" CLIMO - METRICAS")
    print("=" * 66)

    # 1) fila e watcher
    try:
        pendentes = len(list(config.queue_dir.glob("*.json")))
    except OSError:
        pendentes = -1
    print(f" fila: {config.queue_dir} ({pendentes} pendente(s))")

    heartbeat = config.state_dir / "watcher_heartbeat.json"
    if heartbeat.exists():
        try:
            dados = _json.loads(heartbeat.read_text(encoding="utf-8"))
            print(
                f" watcher: pid {dados.get('pid')} | batidas {dados.get('batidas')} | "
                f"vivo em {dados.get('vivo_em')}"
            )
        except (OSError, _json.JSONDecodeError):
            print(" watcher: heartbeat ilegível")
    else:
        print(" watcher: sem heartbeat (não iniciado)")

    # 2) modelos
    try:
        cliente = get_client(config)
        nuvem = "configurada" if cliente.cloud_configured() else "AUSENTE"
        local = "online" if cliente.ollama_available() else "offline"
        print(f" modelos: nuvem {nuvem} | ollama {local} | fallback local {config.llm_fallback_local}")
    except Exception as exc:  # noqa: BLE001
        print(f" modelos: erro ao consultar ({exc})")

    # 3) custo por tipo
    status_json = config.state_dir / "status.json"
    if not status_json.exists():
        print("\n sem histórico ainda")
        return 0
    try:
        dados = _json.loads(status_json.read_text(encoding="utf-8"))
    except (OSError, _json.JSONDecodeError):
        print("\n histórico ilegível")
        return 0

    por_tipo: dict[str, dict[str, int]] = {}
    for item in dados.values():
        tipo = str(item.get("tipo", "?"))
        acumulado = por_tipo.setdefault(tipo, {"n": 0, "tok": 0, "cham": 0, "cache": 0, "erro": 0})
        acumulado["n"] += 1
        tokens = item.get("tokens") or {}
        acumulado["tok"] += int(tokens.get("tokens_totais", 0))
        acumulado["cham"] += int(tokens.get("chamadas_llm", 0))
        acumulado["cache"] += int(tokens.get("tokens_cache", 0))
        if item.get("status") == "ERRO":
            acumulado["erro"] += 1

    print("\n tipo                  exec  erro   tok   tok/chamada  cache")
    print(" " + "-" * 62)
    for tipo, d in sorted(por_tipo.items(), key=lambda kv: -kv[1]["n"]):
        por_chamada = round(d["tok"] / d["cham"]) if d["cham"] else 0
        pct = f"{round(100 * d['cache'] / d['tok'])}%" if d["tok"] else "-"
        print(f" {tipo:<20} {d['n']:>4} {d['erro']:>5} {d['tok']:>6} {por_chamada:>10}  {pct:>5}")

    total_tok = sum(d["tok"] for d in por_tipo.values())
    total_err = sum(d["erro"] for d in por_tipo.values())
    total_exec = sum(d["n"] for d in por_tipo.values())
    taxa = round(100 * (total_exec - total_err) / total_exec, 1) if total_exec else 0.0
    print(" " + "-" * 62)
    print(f" total: {total_exec} execuções | sucesso {taxa}% | {total_tok} tokens")
    print()
    return 0


def cmd_bench(config: Config) -> int:
    """Mede as latências locais que mais afetam a experiência."""
    from autoagent import benchmark

    print("Executando benchmark (pode levar ~15s)...\n")
    medidas = benchmark.executar(config)
    print(benchmark.formatar(medidas))
    return 0


def cmd_limpar(config: Config) -> int:
    """Aplica as políticas de retenção (prints antigos, histórico grande)."""
    from autoagent import housekeeping

    resultado = housekeeping.executar(config)
    print(f"{OK} {resultado.resumo()}")
    livre = housekeeping.espaco_livre_mb(config.reports_dir)
    if livre is not None:
        print(f"    Espaço livre no volume dos relatórios: {livre} MB")
    return 0


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cli.py",
        description="Climo — Auto Agent para Windows (ordens em linguagem natural → execução local)",
    )
    parser.add_argument("--queue", type=str, default="", help="sobrepõe QUEUE_DIR")
    sub = parser.add_subparsers(dest="comando", required=True)

    p_doctor = sub.add_parser("doctor", help="diagnóstico do ambiente")
    p_doctor.add_argument("--whatsapp", action="store_true", help="abre o Chrome e testa a sessão do WhatsApp")

    p_validate = sub.add_parser("validate", help="valida o schema de uma ordem")
    p_validate.add_argument("arquivo", type=Path)

    p_run = sub.add_parser("run", help="executa uma ordem agora")
    p_run.add_argument("arquivo", type=Path)

    p_enqueue = sub.add_parser("enqueue", help="coloca a ordem na fila")
    p_enqueue.add_argument("arquivo", type=Path)
    p_enqueue.add_argument(
        "--force", action="store_true", help="substitui atomicamente uma ordem pendente com o mesmo id"
    )

    p_status = sub.add_parser("status", help="status das ordens")
    p_status.add_argument("ordem_id", nargs="?", default="")

    p_sign = sub.add_parser("sign", help="assina a ordem com QUEUE_SECRET")
    p_sign.add_argument("arquivo", type=Path)

    p_cred = sub.add_parser("credencial", help="guarda a senha do Google no Cofre do Windows")
    p_cred.add_argument("conta", nargs="+", help="e-mail da conta Google")

    sub.add_parser("examples", help="cria JSONs de exemplo")

    sub.add_parser(
        "running",
        help="sai com código 0 se o watcher já estiver rodando (usado pelo .bat)",
    )

    sub.add_parser("funcoes", help="lista todos os tipos de tarefa e acoes")
    sub.add_parser("metricas", help="painel de saude: fila, modelos e custo por tipo")
    sub.add_parser("bench", help="mede latências locais (janelas, OCR, fila)")
    sub.add_parser("limpar", help="aplica retenção (prints antigos, histórico)")

    args = parser.parse_args(argv)

    config = get_config()
    if args.queue:
        config.queue_dir = Path(args.queue).expanduser().resolve()
        config.done_dir = config.queue_dir / "Concluidos"
        config.failed_dir = config.queue_dir / "Falhas"
        config.processing_dir = config.queue_dir / "Processando"
        config.reports_dir = config.queue_dir / "Relatorios"

    setup_logging(config.logs_dir)

    if args.comando == "doctor":
        return cmd_doctor(config, checar_whatsapp=args.whatsapp)
    if args.comando == "validate":
        return cmd_validate(config, args.arquivo)
    if args.comando == "run":
        return cmd_run(config, args.arquivo)
    if args.comando == "enqueue":
        return cmd_enqueue(config, args.arquivo, force=args.force)
    if args.comando == "status":
        return cmd_status(config, args.ordem_id)
    if args.comando == "sign":
        return cmd_sign(config, args.arquivo)
    if args.comando == "credencial":
        return cmd_credencial(config, " ".join(args.conta))
    if args.comando == "examples":
        return cmd_examples(config)
    if args.comando == "running":
        return cmd_running(config)
    if args.comando == "bench":
        return cmd_bench(config)
    if args.comando == "funcoes":
        return cmd_funcoes(config)
    if args.comando == "metricas":
        return cmd_metricas(config)
    if args.comando == "limpar":
        return cmd_limpar(config)

    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
