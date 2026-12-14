# Documentação Técnica: Sistema de Orquestração Autônoma Remota (Cloud-to-Local AI Bridge)

---

## 1. Intenção e Visão Geral do Projeto

### 1.1 O Problema
Interagir com agentes de desenvolvimento locais, ferramentas de extração de dados (como o REA) e automações de sistema operacional exige, tradicionalmente, presença física em frente ao computador ou conexões remotas pesadas (como TeamViewer ou AnyDesk), que são lentas em dispositivos móveis e exigem intervenção manual constante para formular prompts complexos.

### 1.2 A Intenção
Criar uma **ponte assíncrona inteligente** entre uma interface conversacional na nuvem (**Chat do Gemini**) e um ambiente de execução total no computador pessoal (**Windows / Notebook local**). O usuário expressa uma intenção em linguagem natural de qualquer lugar (inclusive pelo celular), e o sistema:
1. Refina a intenção em uma especificação técnica rigorosa e estruturada.
2. Transmite essa ordem de forma segura e gratuita através de uma fila sincronizada na nuvem (**Google Drive**).
3. Desperta um orquestrador local no computador que **seleciona dinamicamente o modelo de IA mais adequado** (API paga de alto raciocínio ou modelos locais via Ollama) e **executa ações reais** no sistema: navegar na web, ler telas, gerar software, operar ferramentas locais, enviar mensagens no WhatsApp Web e publicar código no GitHub.

---

## 2. Arquitetura da Solução

O sistema utiliza o padrão arquitetural **Planner-Executor (Arquiteto e Operário)** combinado com **Fila Assíncrona Orientada a Eventos (Event-Driven Polling)** e **Roteamento Dinâmico de LLMs**.

```
+-----------------------------------------------------------------------+
|  CAMADA 1: PLANEJAMENTO (Nuvem - Chat Web/Mobile Gemini)              |
|  - Recebe linguagem natural do usuário                                |
|  - Engenharia de prompt + Estruturação em JSON                        |
|  - Salva arquivo de ordem na pasta 'Gemini_Queue' do Google Drive     |
+-----------------------------------+-----------------------------------+
                                    | (Sincronização automática)
                                    v
+-----------------------------------------------------------------------+
|  CAMADA 2: VIGILÂNCIA E FILA (Windows Local - watcher.py)             |
|  - Monitora eventos do sistema de arquivos via biblioteca 'watchdog'  |
|  - Valida integridade do JSON e move para 'Concluidos' (Idempotência) |
+-----------------------------------+-----------------------------------+
                                    |
                                    v
+-----------------------------------------------------------------------+
|  CAMADA 3: ROTEAMENTO DE CÉREBRO (models_config.py)                   |
|  +-----------------------+  +-------------------+  +----------------+ |
|  | DeepSeek API (Nuvem)  |  | DeepSeek Local    |  | Gemma 4 Local  | |
|  | - deepseek-chat       |  | - Ollama (CPU/RAM)|  | - Ollama (Leve)| |
|  | - deepseek-reasoner   |  | - Tarefas médias  |  | - Triagem/Bots | |
|  +-----------------------+  +-------------------+  +----------------+ |
+-----------------------------------+-----------------------------------+
                                    |
                                    v
+-----------------------------------------------------------------------+
|  CAMADA 4: EXECUÇÃO TOTAL (executor.py)                               |
|  +-----------------+  +--------------------+  +---------------------+ |
|  | Browser Engine  |  | Code & Tool Engine |  | Local Script Engine | |
|  | - Playwright    |  | - DeepSeek Harness |  | - Bot de Links      | |
|  | - browser-use   |  | - REA (Extração)   |  | - Processos Windows | |
|  | - WhatsApp Web  |  | - Git / GitHub CLI |  | - PyAutoGUI         | |
|  +-----------------+  +--------------------+  +---------------------+ |
+-----------------------------------+-----------------------------------+
                                    |
                                    v
+-----------------------------------------------------------------------+
|  CAMADA 5: TELEMETRIA E RETORNO (Gemini_Queue/Relatorios)             |
|  - Gera logs detalhados (.md) e artefatos no Google Drive             |
|  - Permite que o Gemini leia o status e reporte ao usuário no chat    |
+-----------------------------------------------------------------------+
```

### 2.1 Estratégia de Hardware e Otimização de Memória
Considerando uma arquitetura de notebook com **20 GB de RAM DDR4** e GPU dedicada de entrada (**NVIDIA MX110 2 GB VRAM**):
* **Inferência Local (Ollama):** Modelos de 7B a 9B parâmetros (como `gemma4` ou `deepseek-r1:8b`) operam majoritariamente na memória RAM via CPU. Cada passo de decisão visual no navegador consome entre 8s e 18s.
* **Gerenciamento de Ciclo de Vida (`OLLAMA_KEEP_ALIVE`):** O Ollama é configurado para descarregar modelos da RAM após 5 minutos de inatividade (`5m`), evitando gargalos quando o navegador Chromium e o ambiente de desenvolvimento estiverem rodando simultaneamente.
* **Roteamento Inteligente:** Tarefas que exigem leitura rápida de DOM pesado (WhatsApp, YouTube, sites complexos) ou engenharia de software profunda são roteadas preferencialmente para a **API oficial do DeepSeek** (latência de ~2s por passo), enquanto automações recorrentes, triagem de texto e scripts auxiliares utilizam o **Gemma 4 / DeepSeek Local** a custo zero.

---

## 3. Pré-Requisitos e Preparação do Ambiente

### 3.1 Softwares Base Necessários no Windows
1. **Python 3.11+:** Instalado com a opção *"Add Python to PATH"* marcada.
2. **Google Drive para Desktop:** Configurado no modo *"Espelhar arquivos"* ou com a pasta de trabalho disponível offline em unidade mapeada (ex: `G:\Meu Drive\`).
3. **Ollama:** Instalado e rodando como serviço em `http://localhost:11434`, com os modelos locais baixados (`ollama pull gemma4` e `ollama pull deepseek-r1:8b`).
4. **Git & GitHub CLI (`gh`):** Instalados via terminal (`winget install --id Git.Git` e `winget install --id GitHub.cli`) e autenticados via `gh auth login`.
5. **Google Chrome:** Instalado no caminho padrão (`C:\Program Files\Google\Chrome\Application\chrome.exe`).

### 3.2 Variáveis de Ambiente do Sistema (Windows)
Configure no painel *Editar as variáveis de ambiente do sistema* do Windows:
* `OLLAMA_KEEP_ALIVE` = `5m` (libera RAM automaticamente após uso).
* `OLLAMA_NUM_PARALLEL` = `1` (evita concorrência de threads na CPU).

### 3.3 Estrutura de Diretórios
Crie a seguinte árvore de diretórios no disco local e no Google Drive:

```text
C:\AutoAgent\
├── venv\                  # Ambiente virtual Python isolado
├── ChromeProfile\         # Perfil persistente do navegador (WhatsApp/GitHub logados)
├── logs\                  # Logs internos de depuração do sistema
├── .env                   # Chaves de API e caminhos das ferramentas locais
├── models_config.py       # Roteador de LLMs (Nuvem vs Local)
├── skills_rapidas.py      # Atalhos determinísticos (WhatsApp direto, YouTube, Docs)
├── executor.py            # Motor principal de execução de tarefas
├── watcher.py             # Serviço vigilante da fila do Google Drive
└── iniciar_agente.bat     # Script de inicialização automática

G:\Meu Drive\Gemini_Queue\
├── Concluidos\            # Histórico de ordens JSON já processadas
└── Relatorios\            # Saídas, resumos e logs legíveis pelo Gemini na nuvem
```

---

## 4. Passo a Passo de Implementação

### Passo 1: Inicialização do Ambiente Virtual e Dependências
Abra o PowerShell como Administrador e execute:

```powershell
mkdir C:\AutoAgent\logs
mkdir C:\AutoAgent\ChromeProfile
cd C:\AutoAgent

python -m venv venv
.\venv\Scripts\activate

pip install --upgrade pip
pip install watchdog python-dotenv openai langchain-openai playwright browser-use pyautogui pyperclip pillow python-docx
playwright install chromium
```

### Passo 2: Configuração de Sessões Persistentes (Login Único)
Para que o agente envie mensagens no WhatsApp Web ou interaja com sites autenticados sem solicitar QR Code ou senhas:
1. Execute no PowerShell:
   ```powershell
   & "C:\Program Files\Google\Chrome\Application\chrome.exe" --user-data-dir="C:\AutoAgent\ChromeProfile"
   ```
2. Na janela aberta, acesse `https://web.whatsapp.com`, escaneie o QR Code e garanta que a sessão fique salva. Faça login também em outros serviços necessários.
3. Feche completamente essa janela do Chrome (o `browser-use` exigirá exclusividade de acesso à pasta `ChromeProfile` durante a execução).

### Passo 3: Arquivo de Configuração (`.env`)
Crie o arquivo `C:\AutoAgent\.env` ajustando os caminhos reais do seu computador:

```env
# Credenciais de API
DEEPSEEK_API_KEY=sk-sua-chave-oficial-deepseek
DEEPSEEK_BASE_URL=https://api.deepseek.com/v1
OLLAMA_BASE_URL=http://localhost:11434/v1

# Nomes exatos dos modelos no Ollama (verifique com 'ollama list')
MODELO_DEEPSEEK_LOCAL=deepseek-r1:8b
MODELO_GEMMA_LOCAL=gemma4

# Caminhos das ferramentas e projetos locais
CAMINHO_HARNESS=C:\Caminho\Para\Seu\DeepSeekHarness\main.py
CAMINHO_BOT_LINKS=C:\Caminho\Para\Seu\BotLinks\bot.py
CAMINHO_REA=C:\Caminho\Para\Seu\REA
PASTA_PROJETOS=C:\Users\SeuUsuario\Documents\Projetos
DRIVE_QUEUE_DIR=G:\Meu Drive\Gemini_Queue
```

---

## 5. Código-Fonte Completo dos Módulos

### 5.1 Módulo Roteador de Modelos (`models_config.py`)
Responsável por instanciar o cliente LLM correto com base na diretiva enviada pelo Gemini.

```python
import os
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI

load_dotenv()

def get_llm(modelo_escolhido: str) -> ChatOpenAI:
    """
    Retorna a instância do modelo solicitado:
    - 'deepseek-api': Modelo rápido e preciso na nuvem (ideal para Browser Use e código).
    - 'deepseek-reasoner': Modelo R1 na nuvem (ideal para arquitetura complexa e REA).
    - 'deepseek-local': Modelo DeepSeek rodando offline via Ollama.
    - 'gemma4-local': Modelo Gemma 4 rodando offline via Ollama (leve e rápido).
    """
    modelo = (modelo_escolhido or "deepseek-api").lower().strip()

    if modelo == "deepseek-api":
        return ChatOpenAI(
            model="deepseek-chat",
            api_key=os.getenv("DEEPSEEK_API_KEY"),
            base_url=os.getenv("DEEPSEEK_BASE_URL"),
            temperature=0.1,
            max_retries=3
        )

    elif modelo == "deepseek-reasoner":
        return ChatOpenAI(
            model="deepseek-reasoner",
            api_key=os.getenv("DEEPSEEK_API_KEY"),
            base_url=os.getenv("DEEPSEEK_BASE_URL"),
            max_retries=2
        )

    elif modelo == "deepseek-local":
        return ChatOpenAI(
            model=os.getenv("MODELO_DEEPSEEK_LOCAL", "deepseek-r1:8b"),
            api_key="ollama",
            base_url=os.getenv("OLLAMA_BASE_URL"),
            temperature=0.1
        )

    elif modelo == "gemma4-local":
        return ChatOpenAI(
            model=os.getenv("MODELO_GEMMA_LOCAL", "gemma4"),
            api_key="ollama",
            base_url=os.getenv("OLLAMA_BASE_URL"),
            temperature=0.2
        )

    raise ValueError(f"Provedor de modelo desconhecido: {modelo_escolhido}")
```

### 5.2 Módulo de Skills Rápidas (`skills_rapidas.py`)
Acelera ações determinísticas (geração de `.docx`, envio direto no WhatsApp via URL scheme) para que o sistema execute em ~10 segundos mesmo usando modelos locais.

```python
import time
import urllib.parse
from pathlib import Path
from docx import Document
from playwright.sync_api import sync_playwright

def criar_documento_docx(caminho_saida: str, titulo: str, paragrafos: list[str]) -> str:
    """Gera um arquivo Microsoft Word (.docx) formatado."""
    doc = Document()
    doc.add_heading(titulo, level=1)
    for p in paragrafos:
        doc.add_paragraph(p)
    
    path = Path(caminho_saida)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    return str(path.resolve())

def enviar_whatsapp_direto(telefone_ou_nome: str, mensagem: str, caminho_anexo: str = None) -> str:
    """
    Abre o WhatsApp Web usando o perfil persistente, localiza o contato/número,
    anexa documento (se houver) e envia a mensagem.
    """
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=r"C:\AutoAgent\ChromeProfile",
            executable_path=r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            headless=False
        )
        page = context.pages[0] if context.pages else context.new_page()

        # Se for número puro com DDI (ex: 5511999999999), usa atalho direto de URL
        apenas_digitos = "".join(filter(str.isdigit, telefone_ou_nome))
        if len(apenas_digitos) >= 12 and not caminho_anexo:
            texto_url = urllib.parse.quote(mensagem)
            page.goto(f"https://web.whatsapp.com/send?phone={apenas_digitos}&text={texto_url}")
            page.wait_for_selector('span[data-icon="send"]', timeout=45000)
            time.sleep(1)
            page.click('span[data-icon="send"]')
            time.sleep(3)
            context.close()
            return f"Mensagem enviada diretamente para {apenas_digitos}."

        # Fluxo por nome de contato ou com envio de arquivo anexo
        page.goto("https://web.whatsapp.com")
        # Aguarda barra de pesquisa carregar
        caixa_busca = page.wait_for_selector('div[contenteditable="true"][data-tab="3"]', timeout=60000)
        caixa_busca.click()
        caixa_busca.fill(telefone_ou_nome)
        time.sleep(2)
        page.keyboard.press("Enter")
        time.sleep(1.5)

        if caminho_anexo and Path(caminho_anexo).exists():
            # Clica no ícone de anexar (+)
            page.click('span[data-icon="plus"]')
            time.sleep(1)
            # Injeta o arquivo diretamente no input file oculto
            input_arquivo = page.locator('input[type="file"]').first
            input_arquivo.set_input_files(caminho_anexo)
            time.sleep(2.5)
            if mensagem:
                page.keyboard.type(mensagem, delay=30)
            page.keyboard.press("Enter")
            time.sleep(4)
        else:
            caixa_msg = page.locator('div[contenteditable="true"][data-tab="10"]')
            caixa_msg.fill(mensagem)
            page.keyboard.press("Enter")
            time.sleep(3)

        context.close()
        return f"Operação concluída no WhatsApp para '{telefone_ou_nome}'."
```

### 5.3 Módulo Executor Central (`executor.py`)
Orquestra navegação autônoma por visão/DOM, execução do DeepSeek Harness + REA + Git, disparo de scripts locais e fluxos híbridos.

```python
import os
import asyncio
import subprocess
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv
from browser_use import Agent, Browser, BrowserConfig
from models_config import get_llm
from skills_rapidas import criar_documento_docx, enviar_whatsapp_direto

load_dotenv()

QUEUE_DIR = Path(os.getenv("DRIVE_QUEUE_DIR", r"G:\Meu Drive\Gemini_Queue"))
RELATORIOS_DIR = QUEUE_DIR / "Relatorios"
RELATORIOS_DIR.mkdir(parents=True, exist_ok=True)

def salvar_relatorio(tarefa_id: str, status: str, detalhes: str):
    arquivo = RELATORIOS_DIR / f"relatorio_{tarefa_id}.md"
    conteudo = (
        f"# Relatório de Execução: {tarefa_id}\n"
        f"- **Data/Hora:** {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}\n"
        f"- **Status:** {status}\n\n"
        f"## Saída / Detalhes\n```text\n{detalhes}\n```\n"
    )
    arquivo.write_text(conteudo, encoding="utf-8")

async def rodar_browser_autonomo(instrucao: str, modelo: str) -> str:
    """Usa IA para navegar livremente, ler telas e interagir com qualquer site."""
    llm = get_llm(modelo)
    config = BrowserConfig(
        headless=False,
        chrome_instance_path=r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        extra_chromium_args=[r"--user-data-dir=C:\AutoAgent\ChromeProfile"]
    )
    browser = Browser(config=config)
    agent = Agent(task=instrucao, llm=llm, browser=browser)
    
    try:
        historico = await agent.run(max_steps=20)
        return str(historico.final_result())
    finally:
        await browser.close()

def rodar_harness_desenvolvimento(
    instrucao: str,
    modelo: str,
    pasta_projeto: str,
    usar_rea: bool = False,
    publicar_git: bool = False,
    nome_repo: str = ""
) -> str:
    """Aciona o DeepSeek Harness na pasta do projeto com suporte a REA e GitHub."""
    base_projetos = Path(os.getenv("PASTA_PROJETOS"))
    destino = base_projetos / pasta_projeto
    destino.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["ACTIVE_MODEL"] = modelo

    prompt_final = instrucao
    if usar_rea:
        caminho_rea = os.getenv("CAMINHO_REA")
        prompt_final += (
            f"\n\n[INSTRUÇÃO OBRIGATÓRIA - REA]: Utilize a ferramenta REA localizada em "
            f"'{caminho_rea}' para inspecionar e extrair a estrutura/endpoints do alvo "
            f"antes de implementar o código."
        )

    if publicar_git:
        repo = nome_repo or pasta_projeto
        prompt_final += (
            f"\n\n[INSTRUÇÃO OBRIGATÓRIA - GITHUB]: Após finalizar e validar os arquivos, "
            f"execute via terminal: 'git init', 'git add .', 'git commit -m \"feat: initial commit\"' "
            f"e crie/envie para o GitHub usando 'gh repo create {repo} --public --source=. --remote=origin --push'."
        )

    # Adapte os argumentos abaixo conforme a interface CLI do seu DeepSeek Harness
    comando = [
        "python",
        os.getenv("CAMINHO_HARNESS"),
        "--model", modelo,
        "--auto-approve",
        "--prompt", prompt_final
    ]

    proc = subprocess.run(
        comando,
        cwd=str(destino),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace"
    )
    return f"EXIT CODE: {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"

def rodar_script_local(alvo: str, modelo: str, args_extras: list[str] = None) -> str:
    """Inicia scripts ou bots locais configurando o modelo desejado via variável de ambiente."""
    env = os.environ.copy()
    env["LLM_PROVIDER"] = modelo
    args = args_extras or []

    if alvo == "bot_links":
        script = os.getenv("CAMINHO_BOT_LINKS")
        subprocess.Popen(
            ["python", script, *args],
            cwd=str(Path(script).parent),
            env=env,
            creationflags=subprocess.CREATE_NEW_CONSOLE
        )
        return f"Bot de Links iniciado em nova janela usando o modelo '{modelo}'."

    return f"Alvo de script '{alvo}' não mapeado."

async def processar_ordem(ordem: dict):
    tarefa_id = ordem.get("id", datetime.now().strftime("%Y%m%d_%H%M%S"))
    tipo = ordem.get("tipo")
    modelo = ordem.get("modelo", "deepseek-api")

    print(f"[*] Iniciando Tarefa [{tarefa_id}] | Tipo: {tipo} | Modelo: {modelo}")

    try:
        if tipo == "browser":
            resultado = await rodar_browser_autonomo(ordem["instrucao"], modelo)

        elif tipo == "codigo":
            resultado = rodar_harness_desenvolvimento(
                instrucao=ordem["instrucao"],
                modelo=modelo,
                pasta_projeto=ordem.get("pasta_projeto", f"proj_{tarefa_id}"),
                usar_rea=ordem.get("usar_rea", False),
                publicar_git=ordem.get("publicar_git", False),
                nome_repo=ordem.get("nome_repo", "")
            )

        elif tipo == "script_local":
            resultado = rodar_script_local(
                alvo=ordem["alvo"],
                modelo=modelo,
                args_extras=ordem.get("args", [])
            )

        elif tipo == "whatsapp_direto":
            resultado = enviar_whatsapp_direto(
                telefone_ou_nome=ordem["destinatario"],
                mensagem=ordem.get("mensagem", ""),
                caminho_anexo=ordem.get("anexo")
            )

        elif tipo == "docx_e_whatsapp":
            caminho_doc = criar_documento_docx(
                caminho_saida=ordem.get("caminho_doc", rf"C:\AutoAgent\logs\doc_{tarefa_id}.docx"),
                titulo=ordem.get("titulo_doc", "Documento Gerado Automaticamente"),
                paragrafos=ordem.get("paragrafos", [])
            )
            resultado_zap = enviar_whatsapp_direto(
                telefone_ou_nome=ordem["destinatario"],
                mensagem=ordem.get("mensagem", "Documento enviado através do robô automático"),
                caminho_anexo=caminho_doc
            )
            resultado = f"Documento salvo em: {caminho_doc}\n{resultado_zap}"

        elif tipo == "hibrido":
            res_cod = rodar_harness_desenvolvimento(
                instrucao=ordem["instrucao_codigo"],
                modelo=modelo,
                pasta_projeto=ordem.get("pasta_projeto", f"proj_{tarefa_id}"),
                usar_rea=ordem.get("usar_rea", False),
                publicar_git=ordem.get("publicar_git", False)
            )
            res_web = await rodar_browser_autonomo(ordem["instrucao_browser"], modelo)
            resultado = f"--- ETAPA CÓDIGO ---\n{res_cod}\n\n--- ETAPA BROWSER ---\n{res_web}"

        else:
            raise ValueError(f"Tipo de tarefa inválido: {tipo}")

        salvar_relatorio(tarefa_id, "SUCESSO", resultado)
        print(f"[+] Tarefa [{tarefa_id}] concluída.")

    except Exception as e:
        salvar_relatorio(tarefa_id, "ERRO", str(e))
        print(f"[!] Erro na tarefa [{tarefa_id}]: {e}")
```

### 5.4 Módulo Vigilante da Fila (`watcher.py`)
Fica em execução contínua no Windows monitorando a chegada de novos arquivos `.json` sincronizados pelo Google Drive.

```python
import os
import time
import json
import shutil
import asyncio
from pathlib import Path
from dotenv import load_dotenv
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler
from executor import processar_ordem

load_dotenv()

FILA_DIR = Path(os.getenv("DRIVE_QUEUE_DIR", r"G:\Meu Drive\Gemini_Queue"))
CONCLUIDOS_DIR = FILA_DIR / "Concluidos"
FILA_DIR.mkdir(parents=True, exist_ok=True)
CONCLUIDOS_DIR.mkdir(parents=True, exist_ok=True)

class OrdemHandler(FileSystemEventHandler):
    def _processar_arquivo(self, caminho_str: str):
        arquivo = Path(caminho_str)
        if not arquivo.exists() or arquivo.is_dir():
            return
        # Ignora arquivos temporários de sincronização do Google Drive
        if arquivo.suffix.lower() != ".json" or arquivo.name.startswith("~"):
            return

        print(f"\n[>>>] Nova ordem detectada: {arquivo.name}")
        # Aguarda estabilização da escrita em disco pelo Google Drive Desktop
        time.sleep(2.5)

        try:
            conteudo = arquivo.read_text(encoding="utf-8")
            ordem = json.loads(conteudo)

            # Move para 'Concluidos' imediatamente para garantir idempotência
            destino = CONCLUIDOS_DIR / f"{int(time.time())}_{arquivo.name}"
            shutil.move(str(arquivo), str(destino))

            asyncio.run(processar_ordem(ordem))

        except json.JSONDecodeError:
            print(f"[!] Arquivo {arquivo.name} ainda incompleto ou JSON inválido.")
        except Exception as e:
            print(f"[!] Falha crítica ao processar {arquivo.name}: {e}")

    def on_created(self, event):
        self._processar_arquivo(event.src_path)

    def on_moved(self, event):
        # O Google Drive Desktop frequentemente cria um arquivo .tmp e o renomeia para .json
        self._processar_arquivo(event.dest_path)

if __name__ == "__main__":
    print("==========================================================")
    print("  SISTEMA AUTÔNOMO REMOTO INICIADO - ESCUTANDO O DRIVE")
    print(f"  Pasta Monitorada: {FILA_DIR}")
    print("==========================================================")

    observer = Observer()
    observer.schedule(OrdemHandler(), str(FILA_DIR), recursive=False)
    observer.start()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        observer.stop()
    observer.join()
```

### 5.5 Script de Inicialização Automática (`iniciar_agente.bat`)
Salve em `C:\AutoAgent\iniciar_agente.bat`:

```bat
@echo off
title Agente Autonomo Remoto - Listener
cd /d C:\AutoAgent
call venv\Scripts\activate
python watcher.py
pause
```

Para iniciar junto com o Windows:
1. Pressione `Win + R`, digite `shell:startup` e pressione **Enter**.
2. Crie um atalho apontando para `C:\AutoAgent\iniciar_agente.bat`.
3. Em **Painel de Controle > Opções de Energia**, configure o plano ativo para **Nunca suspender** enquanto estiver na tomada.

---

## 6. Protocolo de Comunicação (Schema JSON)

Para que o Gemini (aqui no chat) envie ordens compreensíveis pelo seu computador, ele deve gerar arquivos `.json` na pasta `Gemini_Queue` do seu Google Drive seguindo estritamente o esquema abaixo:

```json
{
  "id": "identificador_unico_da_tarefa",
  "tipo": "browser | codigo | script_local | whatsapp_direto | docx_e_whatsapp | hibrido",
  "modelo": "deepseek-api | deepseek-reasoner | deepseek-local | gemma4-local",
  "instrucao": "Descrição detalhada e passo a passo do que a IA deve fazer",
  "pasta_projeto": "NomeDaPasta (usado quando tipo = codigo)",
  "usar_rea": true,
  "publicar_git": true,
  "nome_repo": "nome-do-repositorio-github",
  "alvo": "bot_links (usado quando tipo = script_local)",
  "destinatario": "Nome do Contato ou 5511999999999",
  "mensagem": "Texto da mensagem do WhatsApp",
  "titulo_doc": "Título do arquivo Word",
  "paragrafos": ["Parágrafo 1", "Parágrafo 2"]
}
```

### Exemplos Práticos de Uso no Chat do Gemini

#### Caso 1: Ler uma página web e gerar relatório no Drive
* **Seu pedido no chat:** *"Abre o Google, entra no site X, lê o que está na tela, fecha o site e salva um resumo para eu ler."*
* **JSON salvo pelo Gemini em `Gemini_Queue/ler_site.json`:**
  ```json
  {
    "id": "leitura_site_01",
    "tipo": "browser",
    "modelo": "deepseek-api",
    "instrucao": "Acesse https://exemplo.com, aguarde o carregamento completo, extraia todos os dados e textos relevantes visíveis na tela, feche o navegador e salve um resumo bem estruturado em G:\\Meu Drive\\Gemini_Queue\\Relatorios\\resumo_site_01.md"
  }
  ```

#### Caso 2: Engenharia Reversa com REA + Criação de Software + GitHub
* **Seu pedido no chat:** *"Desenvolve um scraper em Python usando o REA no site Y, salva na pasta `ExtratorProdutos` e sobe no meu GitHub."*
* **JSON salvo pelo Gemini em `Gemini_Queue/criar_scraper.json`:**
  ```json
  {
    "id": "dev_extrator_01",
    "tipo": "codigo",
    "modelo": "deepseek-reasoner",
    "pasta_projeto": "ExtratorProdutos",
    "usar_rea": true,
    "publicar_git": true,
    "nome_repo": "extrator-produtos-auto",
    "instrucao": "Analise a estrutura de requisições do site https://alvo.com usando o REA, crie um script Python assíncrono completo com requirements.txt e README.md que extraia os dados estruturados para CSV."
  }
  ```

#### Caso 3: Ativar Bot Local com Modelo Específico (Gemma 4)
* **Seu pedido no chat:** *"Liga meu bot de links agora usando a API local do Gemma 4."*
* **JSON salvo pelo Gemini em `Gemini_Queue/ligar_bot.json`:**
  ```json
  {
    "id": "ativar_bot_links",
    "tipo": "script_local",
    "modelo": "gemma4-local",
    "alvo": "bot_links"
  }
  ```

#### Caso 4: Gerar Documento `.docx` e Enviar via WhatsApp Web
* **Seu pedido no chat:** *"Gera um arquivo docs com a pauta da reunião de amanhã, abre o WhatsApp Web e manda pra mim com o texto 'documento enviado atraves do robo automático'."*
* **JSON salvo pelo Gemini em `Gemini_Queue/envio_doc.json`:**
  ```json
  {
    "id": "doc_whatsapp_01",
    "tipo": "docx_e_whatsapp",
    "modelo": "gemma4-local",
    "titulo_doc": "Pauta de Reunião",
    "paragrafos": [
      "1. Revisão de arquitetura do sistema autônomo.",
      "2. Definição de prioridades para a próxima semana.",
      "3. Validação de entregas."
    ],
    "destinatario": "Meu Numero",
    "mensagem": "documento enviado atraves do robo automático"
  }
  ```

---

## 7. Prompt-Mestre para Uso no Chat do Gemini

Para que o Gemini atue como o arquiteto dessa ponte sempre que você iniciar uma nova conversa, cole ou salve nas instruções personalizadas o seguinte comando:

> *"Você é o Arquiteto de Automação do meu computador pessoal. Sempre que eu pedir para você executar uma ação, criar um projeto, acessar um site, acionar um bot local ou enviar algo no WhatsApp no meu computador, converta minha intenção em um arquivo JSON válido seguindo o schema do meu `executor.py` (tipos: `browser`, `codigo`, `script_local`, `whatsapp_direto`, `docx_e_whatsapp`, `hibrido`; modelos: `deepseek-api`, `deepseek-reasoner`, `deepseek-local`, `gemma4-local`) e salve esse arquivo diretamente na pasta `Gemini_Queue` do meu Google Drive. Sempre que eu perguntar pelo status de uma tarefa, leia os arquivos dentro de `Gemini_Queue/Relatorios` no meu Google Drive e me dê o retorno."*