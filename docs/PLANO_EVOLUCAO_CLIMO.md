# Climo — Análise Arquitetural Completa e Plano de Evolução em Fases (v3.3.0 → v5.0 Microsoft Store)

> **Objetivo deste documento:** apresentar o raio-x técnico completo do repositório atual do **Climo** (`source/autoagent`, `source/installer`, `source/tests` e camada web), explicar a **causa raiz exata no código** de cada falha relatada em uso real e fornecer um **roteiro sequencial em 8 fases (Fase 0 a Fase 7)** com **prompts prontos e autossuficientes** para enviar a agentes de desenvolvimento passo a passo até atingir um sistema autônomo, fluido, testado e pronto para publicação na **Microsoft Store**.

---

## Sumário

1. [Parte 1 — Diagnóstico Técnico do Sistema Atual (Raio-X do Código)](#parte-1--diagnóstico-técnico-do-sistema-atual-raio-x-do-código)
   - [1.1 Mapa da Arquitetura Atual](#11-mapa-da-arquitetura-atual)
   - [1.2 Causa Raiz dos Problemas Relatados (Comprovada no Código)](#12-causa-raiz-dos-problemas-relatados-comprovada-no-código)
   - [1.3 Lacunas Estruturais para a Visão Final (Central Web, Streaming, Voz e Store)](#13-lacunas-estruturais-para-a-visão-final-central-web-streaming-voz-e-store)
2. [Parte 2 — Arquitetura Alvo (Climo "True Jarvis")](#parte-2--arquitetura-alvo-climo-true-jarvis)
3. [Parte 3 — Fases de Desenvolvimento e Prompts Prontos para Agentes](#parte-3--fases-de-desenvolvimento-e-prompts-prontos-para-agentes)
   - [Fase 0 — Correções Críticas Imediatas, Hardening e Suíte de Regressão](#fase-0--correções-críticas-imediatas-hardening-e-suíte-de-regressão)
   - [Fase 1 — Roteador Multi-LLM com Visão Real (VLM) e Set-of-Marks (SoM)](#fase-1--roteador-multi-llm-com-visão-real-vlm-e-set-of-marks-som)
   - [Fase 2 — Motor de Browser v2 (`browser.py`), iFrames/Canvas e Adaptadores Web (Google Chat)](#fase-2--motor-de-browser-v2-browserpy-iframescanvas-e-adaptadores-web-google-chat)
   - [Fase 3 — Motor Desktop Jarvis v2, Coordenadas DPI-Aware, Verificação Pós-Ação e Memória de Skills](#fase-3--motor-desktop-jarvis-v2-coordenadas-dpi-aware-verificação-pós-ação-e-memória-de-skills)
   - [Fase 4 — Motor de Código Autônomo Multi-LLM e Pipeline Git/GitHub](#fase-4--motor-de-código-autônomo-multi-llm-e-pipeline-gitgithub)
   - [Fase 5 — Control Plane Web em Tempo Real e Central de Controle Unificada (Fim do Google Drive)](#fase-5--control-plane-web-em-tempo-real-e-central-de-controle-unificada-fim-do-google-drive)
   - [Fase 6 — Transmissão de Tela ao Vivo (Streaming), Controle Remoto e Pipeline de Voz (STT/TTS)](#fase-6--transmissão-de-tela-ao-vivo-streaming-controle-remoto-e-pipeline-de-voz-stttts)
   - [Fase 7 — App Desktop Nativo, Empacotamento Autocontido, Segurança e Publicação na Microsoft Store (MSIX)](#fase-7--app-desktop-nativo-empacotamento-autocontido-segurança-e-publicação-na-microsoft-store-msix)
4. [Parte 4 — Checklist Mestre de Validação e Qualidade](#parte-4--checklist-mestre-de-validação-e-qualidade)

---

## Parte 1 — Diagnóstico Técnico do Sistema Atual (Raio-X do Código)

### 1.1 Mapa da Arquitetura Atual

Hoje o Climo (`source/autoagent`, versão `3.3.0`) opera como um sistema em pipeline assíncrono baseado em arquivos JSON:

| Camada | Módulos Principais | Como funciona hoje | Limitação Central |
|---|---|---|---|
| **Entrada / Transporte** | `source/watcher.py`, `source/inbox_server.py`, `source/autoagent/queue.py` | `watcher.py` monitora `QUEUE_DIR` (Google Drive ou pasta local) por `watchdog` + polling de `10s`, executando `MAX_PARALLEL=1` ordem por vez. `inbox_server.py` é um `ThreadingHTTPServer` mínimo com 1 formulário HTML, `GET /health` e `POST /ordem`. | Sem WebSocket/SSE, sem stream de tela, sem endpoint de status/relatórios/mídia, sem fila prioritária ou cancelamento em tempo real. |
| **Planejamento e Economia** | `source/autoagent/executor.py`, `source/autoagent/token_optimizer.py`, `source/autoagent/schemas.py` | `planejar()` decide bypass zero-token (`system_shell`, `captura_midia`, URL pura) ou rebaixa tarefas leves para `gemma4-local`. `Executor` aplica timeout global, retries e captura vídeo opcional via `GravadorVideo`. | Heurística `_tarefa_leve()` olha apenas `len(instrucao) <= 320` e palavras-chave de código; rebaixa tarefas visuais/GUI complexas para um modelo local pequeno (`gemma4:e4b-it-qat`). |
| **Roteamento LLM** | `source/autoagent/llm.py`, `source/autoagent/config.py` | `LLMClient` usa SDK `openai` com 4 rotas rígidas: `deepseek-api`, `deepseek-reasoner`, `deepseek-local`, `gemma4-local` (via Ollama). | **Apenas texto** (`messages: list[dict[str, str]]`). Não suporta entrada multimodal (imagens), Gemini API nativo, nem roteamento por capacidade (`vision`, `coder`, `planner`). |
| **Automação Desktop** | `source/autoagent/tasks/desktop_jarvis.py`, `source/autoagent/winapi.py` | Loop `observar → decidir → agir` via UI Automation (`pywinauto` limitado a 60 controles), `rapidocr-onnxruntime` (orçamento de 3 chamadas) e `pyautogui`/`pyperclip`. | Nunca envia screenshot ao modelo; OCR descarta textos `<= 2` chars; `plano_deterministico()` é curto; `drag()` só faz reta única; sem verificação visual de pós-condição. |
| **Automação Web / Mensageria** | `source/autoagent/tasks/browser.py`, `chrome.py`, `whatsapp.py` | Playwright síncrono usando `_JS_OBSERVAR` para numerar elementos DOM no `document` principal e enviar lista textual ao LLM. `whatsapp.py` automatiza WhatsApp Web por seletores específicos. | `_JS_OBSERVAR` não entra em `<iframe>` nem Shadow DOM, ignora `<canvas>`/`<svg>` e `<input type="file">` oculto; `browser.py` não tem ações de `upload`, `hover`, `click_xy` ou `drag`/desenho. |
| **Desenvolvimento de Código** | `source/autoagent/tasks/code.py` | Invoca subprocesso externo `DSH_CMD` (`dsh` — DeepSeek Harness) com `danger-full-access` e opcionalmente cria/envia repo via `gh` CLI. | Acoplamento total a uma CLI externa (`dsh`). Se `DSH_CMD` não existir ou o usuário quiser usar Gemini/Ollama/outro agente, o tipo `codigo` falha imediatamente. |
| **Captura de Mídia** | `source/autoagent/media_capture.py` | `mss` + Pillow (PNG) e `cv2.VideoWriter` (`mp4v`, 12 FPS) salvo ao término em `REPORTS_DIR`. | Só captura `sct.monitors[1]` (ignora multi-monitor virtual); grava apenas em disco pós-execução; sem streaming ao vivo. |
| **Empacotamento e Setup** | `source/AutoAgent.bat`, `source/installer/build_exe.py`, `AutoAgent-Setup.ps1`, `Instalar.ps1` | Launcher C# (`.NET 4.x`) extrai ZIP em `%TEMP%` e chama PowerShell, que copia arquivos para `%LOCALAPPDATA%\Climo`. No 1º boot, `AutoAgent.bat` cria `venv`, roda `pip install` e `playwright install chromium`. | Incompatível com Microsoft Store (MSIX proíbe `pip install` e escrita na pasta do app), abre consoles CMD visíveis, sem UI desktop/tray nativa e sem assinatura Authenticode confiável. |

---

### 1.2 Causa Raiz dos Problemas Relatados (Comprovada no Código)

#### Problema A — *"Pedi para abrir um app de desenho no Chrome e desenhar: abriu com dificuldade, não achou o pincel, errou X e Y, não desenhou e marcou concluído"*

Existem **6 causas combinadas** no código atual:

1. **Cegueira visual total nos dois motores:**
   - Em `source/autoagent/tasks/desktop_jarvis.py`, a própria arquitetura declara que o modelo *"NÃO vê imagens"*, operando só sobre texto UIA/OCR.
   - Em `source/autoagent/tasks/browser.py`, a docstring assume explicitamente *"não dependemos de visão multimodal"*.
   - Em `source/autoagent/llm.py`, `LLMClient.chat()` aceita apenas `messages: list[dict[str, str]]`. Nenhum screenshot capturado por `mss` ou Playwright chega a um modelo de visão (VLM).
2. **`browser.py` é estruturalmente incapaz de operar um app de desenho:**
   - `_JS_OBSERVAR` consulta apenas `a[href],button,input,textarea,select,[role="button"],[role="link"],[role="tab"],[role="menuitem"],[role="checkbox"],[role="radio"],[contenteditable="true"],[onclick]`. Elementos `<canvas>`, `<svg>` puros ou botões customizados sem `aria-label`/texto visível são descartados (`if (!rot && el.tagName !== 'INPUT' ...)`).
   - O vocabulário de ações de `browser.py` tem apenas `goto`, `click`, `fill`, `press`, `select`, `scroll`, `wait`, `back`, `extract`, `finish`, `fail`. **Não existem ações de `click_xy`, `mouse_move`, `mouse_down`, `mouse_up` ou `draw_path`/`drag`** para desenhar sobre um `<canvas>`.
3. **Quando cai no `desktop_jarvis.py`, os ícones do pincel somem:**
   - Dentro do Chrome, a árvore UIA expõe controles da janela do navegador, mas ícones de ferramentas em `<canvas>` ou toolbars sem `Name` acessível ficam sem rótulo; `compactar_elementos()` em `token_optimizer.py` executa `if not texto: continue`, descartando todo controle sem nome textual.
   - Em `DesktopJarvis.ocr_textos()`, resultados com `len(texto) <= 2` são descartados (apagando ícones/letras únicas de ferramentas como `B`, `P`, `L`, `+`, `-`). Além disso, `_orcamento_ocr = 3` bloqueia o OCR após 3 usos na tarefa inteira, e `observar()` **suprime o OCR** automaticamente sempre que a varredura UIA retorna qualquer controle da janela (`elif not incluir_ocr: incluir_ocr = True` só roda quando `elementos` está vazio).
4. **Cálculo frágil e incompatível de coordenadas X/Y:**
   - `desktop_jarvis.py` ativa `SetProcessDpiAwareness(2)` apenas no momento do import, enquanto `media_capture.py` captura apenas `sct.monitors[1]` (monitor primário fixo, sem somar offsets negativos/positivos de múltiplos monitores via `sct.monitors[0]`) e `system_shell.py` chama `pyautogui` sem normalização unificada de DPI.
   - Em `DesktopJarvis.click_xy()`, a validação `if not x and not y:` rejeita `(0, 0)` por acidente e **não registra `self._ultimo_clique = (x, y)`** (ao contrário do `click` por índice/texto).
   - `DesktopJarvis.drag()` implementa apenas um `pyautogui.dragTo(x2, y2)` em linha reta única (`x1,y1 -> x2,y2`). Não existe ação de traço multi-ponto (`draw_path`), curva ou polígono para realmente desenhar algo.
5. **Falso positivo de conclusão (marca sucesso sem ter desenhado):**
   - No loop principal de `DesktopJarvis`, quando o modelo retorna `objetivo_concluido=True` ou `acao="done"`, o código incrementa `indice_objetivo += 1` e encerra como `SUCESSO` **sem nenhuma verificação programática de pós-condição** (não checa se os pixels da região `<canvas>` mudaram após o suposto desenho, nem valida estado visual).
   - Em `plano_deterministico()` (`desktop_jarvis.py`), ao casar `_RE_ABRIR` ou `_RE_DIGITAR`, ele avança `indice_objetivo += 1` assim que o comando retorna, mesmo que a página ainda esteja carregando ou não tenha aberto o aplicativo certo. Há inclusive um bug literal de sintaxe na linha de verificação de vídeo: `if "v[íi]deo" in baixo:` (checa o padrão regex como texto literal em vez de `re.search`).
6. **Rebaixamento silencioso de modelo em `token_optimizer.py`:**
   - Quando `TOKEN_ECONOMY_MODE=true` (ou `modo_economia=True`), `_tarefa_leve(instrucao)` devolve `True` para **qualquer instrução com até 320 caracteres** que não tenha palavras de programação (`arquitetura`, `refator`, etc.). Assim, um comando curto porém difícil como *"Abra o Chrome no site de desenho, pegue o pincel e desenhe uma casa"* é rebaixado para `gemma4-local`, reduzindo drasticamente a capacidade de raciocínio e planejamento.

---

#### Problema B — *"Abra o Google Chat na conversa X e mande uma mensagem e uma imagem: demorou muito, pesquisou o nome duas vezes, não viu que já estava em recentes, clicou errado e não enviou a imagem"*

1. **Cegueira a `<iframe>` e Shadow DOM (`browser.py`):**
   - O Google Chat (`chat.google.com`) renderiza a lista de conversas recentes, o campo de busca, o compositor de mensagens e botões de anexo dentro de **iframes aninhados/cross-origin** e listas virtualizadas (`role="row"`, `role="option"`, `div[tabindex]`).
   - `_JS_OBSERVAR` em `browser.py` executa `document.querySelectorAll(...)` exclusivamente no documento principal (`top frame`). Tudo que está dentro de `<iframe>`s ou Shadow DOM **simplesmente não existe** para o `browser.py`.
2. **Sem suporte a upload/anexo de arquivo no `browser.py`:**
   - `_JS_OBSERVAR` descarta elementos invisíveis (`if (r.width < 2 || r.height < 2) continue;`, `display === 'none'`, `opacity === '0'`). No Google Chat (e na maioria dos apps web modernos), o `<input type="file">` de enviar imagem é oculto atrás de um botão de ícone (clipe/foto).
   - Mesmo que o agente clique no botão de foto, abriria o diálogo nativo do Windows Explorer (onde o Playwright DOM não alcança), porque `browser.py` **não possui uma ação `upload` usando `page.set_input_files()` / `expect_file_chooser()`**.
3. **Se executado via `desktop_jarvis.py`, a janela do Chrome mascara os recentes:**
   - Como UIA enxerga botões/abas da moldura do Chrome, `elementos` vem preenchido e `observar()` não ativa OCR. O agente lê apenas a barra superior do Chrome, tenta usar OCR tardiamente ou digita busca manual no lugar errado.
   - E na lógica irmã de mensageria (`source/autoagent/tasks/whatsapp.py::_enviar_por_busca`), existe um **bug literal de busca duplicada**: o código chama `_consultar_contato(page, busca, destinatario)` antes do laço `while tentativas < 5:` e **chama `_consultar_contato(page, busca, destinatario)` novamente logo na primeira linha dentro do laço**, repetindo a busca duas vezes seguidas — exatamente o padrão comportamental observado pelo usuário. Além disso, `_anexar_e_enviar` envia o primeiro `input[type="file"].first` sem aguardar carregamento da miniatura/preview da imagem nem tratar múltiplos seletores de imagem vs documento.

---

#### Problema C — *"Bloquear e desbloquear a máquina demorou muito (era só Win+L) e o agente escolhe cliques lentos em vez de atalhos/comandos"*

1. **Ausência de roteador de intenções de Sistema Operacional (`plano_deterministico`):**
   - `plano_deterministico()` em `desktop_jarvis.py` reconhece apenas `abrir app/URL`, `fechar`, `buscar`, `digitar`, `fullscreen` e `tocar vídeo`. Não possui atalhos diretos para controle do Windows (`bloquear_tela` → `ctypes.windll.user32.LockWorkStation()` ou `Win+L`, minimizar tudo `Win+D`, trocar janela `Alt+Tab`, captura rápida `Win+Shift+S`, volume/mudo, desligar/suspender, nova aba `Ctrl+T`, fechar aba `Ctrl+W`, etc.).
   - Resultado: *"bloqueie a máquina"* cai no loop completo de LLM (`observar UIA → pensar → clicar Menu Iniciar → esperar → observar → clicar Usuário/Energia → Bloquear`), gastando dezenas de segundos e vários prompts onde uma chamada de 10 ms resolvia.
2. **Restrição nativa do Windows para *Desbloquear* a máquina (Boundary de Segurança do SO):**
   - Importante deixar 100% claro na arquitetura: quando o Windows executa `LockWorkStation()` (`Win+L`), o sistema muda para a **Secure Desktop (`Winlogon`)**. Por política de segurança do kernel Windows (UIPI / isolamento de sessão), **nenhum processo de usuário** (`pyautogui`, `SendInput`, `pywinauto`, Playwright) consegue digitar a senha nem mover o mouse na tela de bloqueio do Windows.
   - **Solução arquitetural correta para o Climo:**
     - **Bloquear:** execução instantânea (< 50 ms) via API Win32 `LockWorkStation()`.
     - **Desbloquear:** oferecer dois modos explícitos ao usuário: (a) **Bloqueio Lógico do Climo (Screen Shield)** em modo kiosk/automação assistida — cobre a(s) tela(s) com overlay seguro em primeiro plano exigindo PIN/autenticação na Central Web ou voz para liberar, permitindo que o próprio Climo desbloqueie instantaneamente sem perder a sessão interativa; e (b) **Desbloqueio físico do Windows**, explicando honestamente que requer Wake-on-LAN/RDP autenticado ou Credential Provider assinado em nível `SYSTEM` (fora do escopo padrão de apps de usuário na Microsoft Store).
3. **Sem Hierarquia de Custo de Ação nem Memória de Skills:**
   - Os system prompts de `desktop_jarvis.py` e `browser.py` não impõem uma ordem de preferência determinística (Atalho/API/CLI > DOM/UIA > SoM+VLM > OCR/XY). E o agente não grava em cache um *playbook* quando descobre como realizar um fluxo com sucesso, re-improvisando lentamente toda vez.

---

### 1.3 Lacunas Estruturais para a Visão Final (Central Web, Streaming, Voz e Store)

1. **Desenvolvimento autônomo + GitHub preso ao `dsh` (`tasks/code.py`):**
   - Só funciona se o binário externo `dsh` existir no sistema. Não possui motor nativo multi-modelo (DeepSeek, Gemini, Ollama) com ferramentas (`read_file`, `write_file`, `edit_file`, `run_tests`, `git/gh`) e ciclo automático de correção baseado na saída de testes.
2. **Transporte atual via Google Drive e `inbox_server.py` impede controle instantâneo:**
   - Usuário quer substituir a gambiarra de mandar JSON pelo Google Drive + abrir links de arquivos em relatórios por um **site/app próprio** com **chat direto, transmissão ao vivo da tela, prints/vídeos instantâneos inline e comando por voz**.
   - `watcher.py` hoje tem latência de fila + execução serial (`MAX_PARALLEL=1`), e `inbox_server.py` não tem WebSocket, autenticação de sessão/JWT ou endpoints para mídia e stream.
3. **Empacotamento atual bloqueado na Microsoft Store:**
   - A Microsoft Store exige pacote **MSIX** assinado, binários **autocontidos** (proibido rodar `pip install` ou baixar venv dentro da pasta instalada), separação rígida entre binário somente-leitura e dados do usuário (`%LOCALAPPDATA%` / `LocalCache`), interface gráfica limpa (sem janelas pretas de CMD `Climo - Listener`), declaração de capacidades (`runFullTrust` justificada), consentimento explícito do usuário para gravação de tela/controle de entrada e conformidade com o **Windows App Certification Kit (WACK)**.

---

## Parte 2 — Arquitetura Alvo (Climo "True Jarvis")

```text
+-------------------------------------------------------------------------+
|                    CENTRAL DE CONTROLE CLIMO (Web + Desktop App)        |
|  Chat Unificado | Stream Ao Vivo (WebRTC/WS) | Voz (STT/TTS) | Galeria  |
+-----------------------------------+-------------------------------------+
                                    | HTTPS / WSS / WebRTC (Tailscale/LAN)
+-----------------------------------v-------------------------------------+
|                    CONTROL PLANE LOCAL (FastAPI + EventBus)             |
|  Auth/Token | Fila Prioritária | API de Status/Mídia | Bridge Voz       |
+-----------------------------------+-------------------------------------+
                                    |
+-----------------------------------v-------------------------------------+
|                    ORQUESTRADOR & ROTEADOR HÍBRIDO                      |
|  1. Fast-Path Determinístico (SO/Atalhos/Playbooks/Skill Cache)         |
|  2. Model Router por Capacidade (Planner | Vision/VLM | Coder | Local)  |
|  3. Verificador Pós-Ação (Diff Visual + Delta DOM/UIA + Artefatos)      |
+--------+---------------------+----------------------+-------------------+
         |                     |                      |
+--------v--------+   +--------v--------+   +---------v---------+
| Browser Engine  |   | Desktop Engine  |   | Coding Engine     |
| Playwright v2   |   | Win32 + UIA     |   | Native Tool-Loop  |
| iFrames/Shadow  |   | Coords DPI v2   |   | (DeepSeek/Gemini/ |
| Upload + Canvas |   | SoM + VLM + OCR |   | Ollama) + dsh + gh|
| SoM + Adaptad.  |   | Bezier/DrawPath |   | Auto Test-Fix     |
+-----------------+   +-----------------+   +-------------------+
```

### Princípios Arquiteturais da Nova Versão

1. **Executar na velocidade de código quando possível; usar visão real quando necessário:**
   - *Camada 1 (0 ms – 100 ms):* Comandos diretos do SO (`LockWorkStation`, atalhos, CLI, PowerShell validado) e **Skills em Cache** (sequências já validadas).
   - *Camada 2 (100 ms – 800 ms):* DOM profundo (`browser.py` com iframes + Shadow DOM) e UI Automation (`pywinauto` + `winapi`).
   - *Camada 3 (Visão Real com SoM):* Captura DPI-corrigida com caixas numeradas `[1] [2] [3]` (**Set-of-Marks**) enviada a um **VLM** (Gemini / Qwen-VL / Gemma multimodal / OpenAI-compatible) sempre que houver `<canvas>`, ícones sem texto ou ambiguidade visual.
   - *Camada 4 (Fallback OCR):* `rapidocr-onnxruntime` sem cortes destrutivos de caracteres curtos para telas sem acessibilidade ou modo offline puro.
2. **Nunca declarar sucesso sem prova:**
   - Toda ação crítica exige **verificação de pós-condição** (mudança de hash perceptual/pixels na região do canvas, mudança de URL/DOM, arquivo salvo em disco, miniatura do anexo renderizada antes de clicar em Enviar).
3. **Unificação de Coordenadas em Todo o Sistema:**
   - Um único módulo `coordinates.py` gerencia **Per-Monitor DPI Awareness v2** e a geometria do desktop virtual (`mss.monitors[0]`), convertendo coordenadas de captura ↔ coordenadas físicas do Windows ↔ viewport CSS do Playwright sem desvios de escala (100%, 125%, 150%, 200%).

---

## Parte 3 — Fases de Desenvolvimento e Prompts Prontos para Agentes

> **Como usar estas fases:** execute **uma fase por vez** na ordem numérica (`Fase 0 → Fase 7`). Ao final de cada fase, exija que o agente rode `pytest`, o linter e os critérios de aceite antes de avançar para a próxima. Cada prompt abaixo pode ser copiado e colado integralmente para um agente de engenharia.

---

### Fase 0 — Correções Críticas Imediatas, Hardening e Suíte de Regressão

- **Por que vem primeiro:** elimina imediatamente os bugs já identificados no código atual (`desktop_jarvis.py`, `whatsapp.py`, `token_optimizer.py`, `media_capture.py`) sem quebrar nenhuma interface existente, criando a rede de segurança de testes antes de refatorar os motores.
- **Arquivos principais:** `source/autoagent/tasks/desktop_jarvis.py`, `source/autoagent/tasks/whatsapp.py`, `source/autoagent/token_optimizer.py`, `source/autoagent/media_capture.py`, `source/tests/`.

#### Prompt Pronto — Fase 0

```text
Atue como Engenheiro de Software Sênior no repositório Climo (`source/autoagent`).
Seu objetivo na FASE 0 é corrigir bugs reais já existentes na base de código, melhorar a inteligência determinística imediata e criar testes de regressão sólidos, mantendo 100% de compatibilidade com a CLI (`cli.py`), watcher (`watcher.py`) e schemas (`schemas.py`).

REALIZE ESTAS CORREÇÕES EXATAS:

1. `source/autoagent/tasks/desktop_jarvis.py`:
   - Corrija o bug na checagem de vídeo dentro de `plano_deterministico`: hoje está `if "v[íi]deo" in baixo:` (string literal). Substitua por `re.search(r"v[íi]deo", baixo)` compilando a regex no topo do módulo.
   - Corrija `click_xy()`:
     * Troque `if not x and not y:` por validação explícita `if x is None or y is None:` (permitindo coordenadas `(0, 0)` válidas se dentro da tela).
     * Atualize `self._ultimo_clique = (ix, iy)` após `pyautogui.click(ix, iy)` (atualmente só `click` por texto/índice registra `_ultimo_clique`).
   - Corrija `ocr_textos()`:
     * Remova ou reduza o filtro destrutivo `len(texto) <= 2`: permita tokens de 1–2 caracteres quando forem alfanuméricos ou símbolos reconhecidos de ferramentas (ex.: `B`, `I`, `U`, `X`, `+`, `-`, `OK`), descartando apenas ruído de pontuação isolada vazia/espaços.
     * Aumente o orçamento padrão `_orcamento_ocr` de `3` para `12` (configurável) e garanta que `observar()` possa incluir OCR mesmo quando a árvore UIA retornar controles genéricos do Chrome/janela se houver poucos controles acionáveis úteis (`< 5` controles com rótulo real).
   - Expanda `plano_deterministico()` com **Atalhos e APIs de Sistema Operacional (Fast-Path)**:
     * Bloquear PC/máquina/tela: reconhecer comandos como `"bloqueie a máquina"`, `"bloquear tela"`, `"trancar pc"` e executar diretamente `ctypes.windll.user32.LockWorkStation()` (ou fallback `hotkey("win", "l")` em modo dry-run/teste), sem entrar no loop lento de UIA/LLM.
     * Desbloquear PC: se a ordem pedir para desbloquear uma sessão do Windows bloqueada no nível do kernel (`Winlogon`), falhar imediatamente com erro claro explicando a restrição de segurança do Windows (Secure Desktop) em vez de gastar 20 passos tentando clicar às cegas, registrando sugestão do futuro modo Screen Shield.
     * Atalhos rápidos determinísticos quando explícitos na ordem isolada: minimizar tudo (`win+d`), alternar janela (`alt+tab`), fechar aba (`ctrl+w`), nova aba (`ctrl+t`), captura rápida (`win+shift+s`), controle de volume/mudo (`volumeup`, `volumedown`, `volumemute`).

2. `source/autoagent/tasks/whatsapp.py`:
   - Corrija o bug em `_enviar_por_busca()` onde `_consultar_contato(page, busca, destinatario)` é chamado antes do loop `while tentativas < 5:` e chamado novamente na iteração `0` do loop (causando busca duplicada). Execute a leitura/checagem inicial uma única vez antes de tentar nova busca ou reestruture o loop para só reconsultar após aguardar resultado novo.
   - Em `_anexar_e_enviar()`, após preencher o `<input type="file">`, aguarde confirmação visual de que o preview/miniatura ou o botão de envio do modal de mídia ficou visível e habilitado antes de pressionar envio.

3. `source/autoagent/token_optimizer.py`:
   - Corrija `_tarefa_leve(instrucao)`: hoje qualquer texto com `<= 320` caracteres sem palavras de programação é enviado para `gemma4-local` em modo economia.
   - Adicione uma lista `_PALAVRAS_COMPLEXAS_GUI` (ex.: `desenh`, `pincel`, `canvas`, `anex`, `envie uma imagem`, `google chat`, `conversa`, `arraste`, `drag`, `multi`, `passo`, `etapa`, `depois`, `configure`, `crie`, `compare`, `login`, `autentic`) e NÃO considere tarefa leve se houver mais de 1 ação encadeada (múltiplos verbos/cláusulas com `" e "` / `","` / `" depois "`), evitando degradar tarefas multi-etapa curtas para o modelo local fraco.
   - Só redirecione para `gemma4-local` quando for tarefa realmente simples (1 objetivo único de leitura/resumo curto) ou quando o usuário pedir explicitamente modelo local.

4. `source/autoagent/media_capture.py`:
   - Torne a captura resiliente a múltiplos monitores permitindo selecionar monitor alvo (`monitor_index` ou virtual desktop `sct.monitors[0]` quando solicitado) mantendo `_tela_principal()` como padrão seguro, e corrija dimensões ímpares com segurança no `_abrir_writer`.

5. Testes Automatizados (`source/tests/`):
   - Crie `source/tests/test_fase0_regressions.py` testando com mocks (sem exigir Windows real ou API externa):
     * Regex de vídeo em `plano_deterministico` e fast-path de bloqueio de máquina;
     * `click_xy(0, 0)` e atualização de `_ultimo_clique`;
     * `ocr_textos` preservando rótulos curtos úteis (`"B"`, `"+"`);
     * `_enviar_por_busca` no `whatsapp.py` garantindo que `_consultar_contato` NÃO seja chamado duas vezes desnecessariamente na primeira tentativa bem-sucedida;
     * `_tarefa_leve` mantendo tarefas curtas porém complexas (ex.: *"abra o site e desenhe uma casa"*, *"abra o google chat na conversa X e envie imagem"*) no modelo forte em vez de rebaixar para `gemma4-local`.

CRITÉRIOS DE ACEITE:
- Rode `cd source && python -m pytest` e `ruff check source/autoagent source/tests` (se disponível) e garanta 100% dos testes passando sem quebrar nenhum dos 45 testes existentes.
- Não modifique o site estático da raiz (`/index.html`, `/assets/`, `/server.js`).
```

---

### Fase 1 — Roteador Multi-LLM com Visão Real (VLM) e Set-of-Marks (SoM)

- **Por que agora:** o agente só deixa de errar cliques, ícones de pincel, chats modernos e posições X/Y quando **enxerga a tela de verdade** usando modelos multimodais + anotações visuais numeradas (Set-of-Marks), sem depender apenas de texto UIA/OCR.
- **Arquivos principais:** `source/autoagent/config.py`, `source/autoagent/llm.py`, `source/autoagent/schemas.py`, novo `source/autoagent/vision_som.py`, `source/.env.example`, `source/tests/`.

#### Prompt Pronto — Fase 1

```text
Atue como Engenheiro de Software Sênior no repositório Climo (`source/autoagent`).
Seu objetivo na FASE 1 é dotar o Climo de **visão multimodal real (VLM)**, **roteamento inteligente multi-provedor por capacidade** e um **pipeline de Set-of-Marks (SoM)** para grounding visual preciso.

REQUISITOS DETALHADOS:

1. Expansão de Configuração e Schemas (`config.py`, `schemas.py`, `.env.example`):
   - Adicione suporte opcional no `.env` e `Config` para:
     * `GEMINI_API_KEY`, `MODEL_GEMINI_FAST` (ex.: `gemini-2.5-flash`), `MODEL_GEMINI_REASONING` (ex.: `gemini-2.5-pro`) — utilizando o SDK oficial `google-genai` ou HTTP/OpenAI-compatible compatível, sem quebrar instalações que só tenham DeepSeek/Ollama.
     * `OPENAI_API_KEY`, `OPENAI_BASE_URL` (suporta OpenAI, OpenRouter, etc.) e `MODEL_VISION_CLOUD`.
     * `MODEL_VISION_LOCAL` (ex.: `qwen2.5vl:7b` ou `gemma3:12b` via Ollama).
     * `VISION_ENABLED=true|false` e `SOM_OVERLAY_ENABLED=true|false`.
   - Mantenha total retrocompatibilidade com `MODELOS` atuais em `schemas.py` (`deepseek-api`, `deepseek-reasoner`, `deepseek-local`, `gemma4-local`) e adicione novas chaves opcionais (`auto`, `gemini-flash`, `gemini-pro`, `vision-local`, `vision-cloud`).

2. Novo Roteador Multimodal (`source/autoagent/llm.py`):
   - Evolua `LLMClient.chat()` e crie `chat_vision()` (ou aceite `ContentPart` com texto + imagem PNG/JPEG em bytes/base64/Path).
   - Implemente adaptação automática por provedor:
     * Para OpenAI / OpenRouter / Ollama VLM: converta imagens para blocos `{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,..."}}`.
     * Para Gemini: use `google-genai` com imagem inline (`Part.from_bytes`) ou endpoint compatível.
     * Para rotas somente texto (`deepseek-api`/`deepseek-reasoner`): se uma chamada pedir visão e só houver modelo texto disponível, degrade graciosamente removendo a imagem e usando descrição textual + OCR, registrando aviso claro na telemetria (nunca envie payload `image_url` inválido para API que não aceita imagem).
   - Adicione método `select_route(capability: Literal["planner", "vision", "coder", "fast_text"], preferred_model: str = "")`:
     * Escolhe automaticamente o melhor modelo disponível e mais econômico para aquela capacidade específica (ex.: `vision` prioriza `vision-local` se online e suficiente ou `gemini-flash`/`vision-cloud`; `coder` prioriza `deepseek-reasoner`/`gemini-pro`/`deepseek-api`; `fast_text` pode usar local).
   - Atualize `token_optimizer.registrar_chamada()` para contabilizar prompts multimodais sem quebrar o cálculo de estimativa quando `content` for lista de partes.

3. Módulo de Set-of-Marks (`source/autoagent/vision_som.py`):
   - Implemente uma biblioteca limpa e testável que recebe:
     * Uma imagem da tela/viewport (`PIL.Image` ou bytes PNG);
     * Uma lista de candidatos interativos detectados (vindos do DOM, da árvore UIA ou de detecção de contornos/botões via OpenCV para áreas sem acessibilidade como toolbars de ícones e `<canvas>`).
   - Funções obrigatórias:
     * `detectar_regioes_visuais_opencv(imagem, min_area=196, max_area=40000)`: detecta ícones/botões não rotulados (toolbars de pintura, botões SVG sem aria-label) via bordas/componentes conectados/morfologia, filtrando ruído e duplicatas por IoU.
     * `anotar_som(imagem, elementos, *, escala_xy=1.0) -> tuple[bytes, dict[int, BBox]]`: desenha caixas de alto contraste e tags numéricas compactas `[1]`, `[2]`, `[3]` sem obstruir o centro do elemento; retorna a imagem comprimida (JPEG/WebP adaptativo max 1280px no maior lado para economizar tokens) + mapa `id -> {x, y, width, height, cx, cy, origem, rotulo}`.
     * `calcular_grade_canvas(bbox_canvas, subdivisoes=(8, 8))`: quando o alvo for uma área de desenho `<canvas>`, gera opcionalmente uma grade sutil rotulada (`A1..H8`) sobre a área do canvas para permitir que o VLM especifique coordenadas ou traços com precisão milimétrica.
     * `diff_perceptual(img_antes, img_depois, regiao=None) -> float`: calcula porcentagem de mudança visual (0.0 a 1.0) para verificação pós-ação na Fase 2 e Fase 3.

4. Atualização de `requirements.txt` e `cli.py doctor`:
   - Adicione `google-genai` como dependência opcional/suportada com fallback seguro se não instalada.
   - Atualize `cmd_doctor()` para mostrar status de modelos de visão locais/nuvem e suporte SoM.

5. Testes (`source/tests/test_vision_som.py` e `source/tests/test_llm_multimodal.py`):
   - Teste geração de imagem anotada SoM e integridade do mapa de coordenadas (`cx, cy` exatamente dentro de cada bounding box).
   - Teste detecção de ícones sintéticos via OpenCV em imagem mock de toolbar de app de desenho.
   - Teste `diff_perceptual` com imagens idênticas (`~0.0`) vs imagem com traço desenhado (`> 0.0`).
   - Teste conversão de payloads multimodais e downgrade seguro para rota texto-only no `llm.py`.

CRITÉRIOS DE ACEITE:
- `pytest` 100% verde.
- Chamadas antigas `llm.chat([{"role": "user", "content": "..."}])` continuam funcionando exatamente igual.
```

---

### Fase 2 — Motor de Browser v2 (`browser.py`), iFrames/Canvas e Adaptadores Web (Google Chat)

- **Por que agora:** resolve de forma definitiva os dois maiores cenários web relatados pelo usuário: **apps de desenho baseados em `<canvas>`** e **Google Chat / apps complexos com `<iframe>`, Shadow DOM e upload de imagem**.
- **Arquivos principais:** `source/autoagent/tasks/browser.py`, `source/autoagent/tasks/chrome.py`, novo `source/autoagent/tasks/web_adapters.py`, `source/tests/`.

#### Prompt Pronto — Fase 2

```text
Atue como Engenheiro de Software Sênior no repositório Climo (`source/autoagent`).
Seu objetivo na FASE 2 é transformar `source/autoagent/tasks/browser.py` em um motor de automação web de nível humano, capaz de enxergar e operar `<iframe>`s, Shadow DOM, `<canvas>`, uploads de arquivo e aplicativos complexos como o Google Chat, sem looping ou falsos positivos.

REQUISITOS DETALHADOS:

1. Observação Profunda do DOM (`_JS_OBSERVAR` v2 em `browser.py`):
   - Refatore a coleta DOM para usar a API `page.frames` do Playwright (não apenas `document` raiz), indexando elementos em todos os frames visíveis (atribuindo `frame_idx` + `aa_idx` único por elemento, com bounding box já convertida para coordenadas globais do viewport da página!).
   - Dentro do script injetado em cada frame, atravesse recursivamente `ShadowRoot` abertos (`el.shadowRoot`).
   - Inclua no seletor e classificação:
     * `<canvas>` (reportando explicitamente `tipo: "canvas"`, largura, altura e bounding box em viewport);
     * `<svg>` clicáveis ou botões com `<svg>`/`<img>` interno mesmo sem texto (usando `aria-label`, `title`, `alt`, `data-tooltip` ou `[sem texto — ícone]`);
     * `[role="row"]`, `[role="option"]`, `[role="listitem"]`, `[tabindex]:not([tabindex="-1"])`, `[data-message-id]` (essencial para listas virtualizadas de Google Chat, Gmail, Notion, Figma, etc.);
     * `<input type="file">` MESMO quando oculto (`display:none`, `opacity:0`, `1x1px`), marcando-o como `tipo: "file_input"` e ligando ao botão/área próxima se possível, para permitir upload direto sem abrir modal do sistema operacional.
   - Preserve um registro estruturado `ElementoDOM` por passo contendo `indice`, `frame_url`, `bbox`, `tag`, `rotulo`, `visivel`, `eh_canvas`, `eh_file_input`.

2. Novo Vocabulário de Ações Web (`browser.py`):
   Além das ações atuais, implemente e valide todas estas ações no loop do agente:
   - `click_xy`: `{x, y, button="left", clicks=1}` — clica em coordenada CSS do viewport (essencial para `<canvas>` e elementos sem seletor).
   - `hover`: `{indice}` ou `{x, y}` — passa o mouse para revelar tooltips/menus suspensos.
   - `upload`: `{caminho_arquivo, indice?}` — localiza o `<input type="file">` (por índice ou via `page.expect_file_chooser()` ao clicar no botão de clipe/anexo!) e injeta o arquivo com `set_input_files()`, validando antes se o arquivo existe e está dentro das raízes permitidas por `security.py`.
   - `mouse_stroke`: `{pontos: [[x, y], ...], passos_interpolacao?: int, pausa_ms?: int}` ou `{tipo_forma: "linha|retangulo|circulo|livre", ...}` — executa sequência real com Playwright:
     `page.mouse.move(x0, y0)` → `page.mouse.down()` → interpolação suave ponto-a-ponto (`steps`) com leve cadência humana → `page.mouse.up()`.
   - `scroll_area`: `{indice, delta_y}` — rola listas internas virtualizadas (como a lista de mensagens ou conversas recentes do Google Chat), não só a janela inteira.

3. Modo Híbrido Visão + SoM + Verificação Pós-Ação no `browser.py`:
   - Quando a página contiver `<canvas>` visível, ou muitos botões de ícone sem rótulo, ou após uma ação falhar/não alterar o estado:
     * Capture `page.screenshot()` e anote com `vision_som.anotar_som()` (mesclando bounding boxes do DOM + regiões de ícones OpenCV + grade opcional no `<canvas>`).
     * Consulte a rota `vision` do `llm.py` (`select_route("vision")`) enviando a imagem anotada junto ao DOM resumido.
   - **Verificação Obrigatória Antes de `finish`:**
     * Impeça o agente de declarar `finish` imediatamente após apenas abrir a URL se a instrução exige interação (ex.: desenhar, enviar mensagem, anexar arquivo).
     * Para ações de desenho em `<canvas>`: calcule `vision_som.diff_perceptual()` na bounding box do `<canvas>` antes vs depois do `mouse_stroke`. Se a mudança visual for ~0%, o passo é considerado **falho** (pincel não selecionado ou canvas não focado) e o agente recebe feedback real para corrigir!
     * Mantenha histórico anti-loop com detecção de repetição: se repetir a mesma ação/busca com estado idêntico 2 vezes, injete alerta no prompt obrigando mudança de estratégia (ex.: usar elemento visível em recentes, usar SoM visual ou usar atalho de teclado).

4. Adaptadores Web Determinísticos (`source/autoagent/tasks/web_adapters.py`):
   - Crie uma camada modular de adaptadores por domínio/aplicação detectados automaticamente pela URL ou intenção:
     * **Adaptador Google Chat (`chat.google.com` / `mail.google.com/chat`):**
       - Helper para varrer todos os frames em busca de **conversas já visíveis em Recentes / Chat** (match normalizado sem acento) antes de acionar a caixa de pesquisa; só busca se não estiver visível ou após 1 scroll curto;
       - Prevenção de busca duplicada: se a busca já estiver aberta com os resultados renderizados, clicar diretamente no item correspondente;
       - Fluxo robusto de envio de **mensagem + imagem**:
         1. Garantir foco no compositor da conversa correta (confirmando cabeçalho com nome do destinatário);
         2. Se houver anexo: acionar botão de upload/usar `expect_file_chooser` ou `input[type="file"]` dentro do frame correto, **aguardar confirmação de thumbnail/chip de anexo carregado no DOM**, digitar mensagem (ou legenda) e enviar;
         3. Verificar que a nova mensagem/imagem apareceu no thread de mensagens antes de concluir.
     * **Adaptador Canvas / Apps de Desenho:**
       - Helper para identificar automaticamente o maior `<canvas>` ativo da página, calcular área segura de desenho com margens, selecionar ferramentas/cores via SoM+VLM quando não houver `aria-label`, e validar alteração de pixels após traço.

5. Testes (`source/tests/test_browser_v2.py` e `source/tests/test_web_adapters.py`):
   - Crie páginas HTML locais de teste (servidas via servidor local em teste ou `set_content` com Playwright/mocks) simulando:
     * Uma página com `<canvas>` de desenho e barra de ícones SVG sem texto → validar seleção de pincel + `mouse_stroke` alterando pixels reais do canvas (`diff_perceptual > 0`);
     * Uma página com `<iframe>` + lista de conversas recentes + `<input type="file">` oculto → validar detecção de conversa nos frames sem busca duplicada e anexo via `upload` com verificação pós-envio.
   - Mantenha todos os testes de segurança (`test_browser_helpers.py`) intactos e passando.

CRITÉRIOS DE ACEITE:
- `pytest` 100% verde incluindo testes do Browser v2 e adaptadores.
- `browser.py` continua respeitando rigorosamente `ALLOWED_DOMAINS`, `BROWSER_ALLOW_FILE_URLS` e `security.validate_url`.
```

---

### Fase 3 — Motor Desktop Jarvis v2, Coordenadas DPI-Aware, Verificação Pós-Ação e Memória de Skills

- **Por que agora:** resolve os problemas fora do navegador (ou quando controlando o SO completo) — elimina descompasso de escala de tela/múltiplos monitores, ensina o Jarvis a preferir atalhos/comandos em vez de cliques lentos, adiciona desenho contínuo no desktop e cria memória de fluxos repetidos.
- **Arquivos principais:** novo `source/autoagent/coordinates.py`, `source/autoagent/tasks/desktop_jarvis.py`, novo `source/autoagent/skill_memory.py`, `source/autoagent/tasks/system_shell.py`, `source/tests/`.

#### Prompt Pronto — Fase 3

```text
Atue como Engenheiro de Software Sênior no repositório Climo (`source/autoagent`).
Seu objetivo na FASE 3 é evoluir `desktop_jarvis.py` para o nível v2: coordenadas 100% consistentes em multi-monitor/DPI, execução hierárquica (atalho/API antes de clique), desenho contínuo no mouse, percepção SoM+VLM e verificação real pós-ação + memória de skills.

REQUISITOS DETALHADOS:

1. Serviço Unificado de Coordenadas (`source/autoagent/coordinates.py`):
   - Centralize a ativação de `SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)` com fallback seguro para `SetProcessDpiAwareness(2)`.
   - Modele `MonitorInfo` e `ScreenGeometry` a partir de `mss.monitors`:
     * `virtual_bounds()` (`monitors[0]` — suportando monitores à esquerda/acima com X ou Y negativos!);
     * `monitor_for_point(x, y)` e `monitor_for_window(rect)`;
     * Conversão explícita entre **coordenada relativa à janela/imagem recortada** e **coordenada absoluta do desktop virtual** (`to_screen_xy`, `clamp_to_screen`).
   - Integre `coordinates.py` em `desktop_jarvis.py`, `media_capture.py` e `system_shell.py` (`gui_actions`), eliminando suposições de monitor único `monitors[1]`.

2. Desenho Contínuo e Ações Mouse/Teclado Humanizadas (`desktop_jarvis.py`):
   - Adicione ações:
     * `draw_path`: recebe `pontos: list[[x, y]]` (ou primitivas `forma: "linha"|"retangulo"|"circulo"|"curva_bezier"`), calcula trajetória suave interpolada, move até o ponto inicial, pressiona botão esquerdo (`mouseDown`), percorre os pontos com `duration`/`pause` calibrável para não perder traços em apps de desenho (Paint, Krita, web canvas) e solta (`mouseUp`).
     * `double_click_xy`, `right_click_xy`, `hover_xy`, `hotkey` com foco garantido na janela-alvo antes de enviar teclas.
   - Antes de `click_xy`, `draw_path` ou `type`: valide se a janela esperada está em primeiro plano (`GetForegroundWindow`); se outra janela (notificação/popup) roubou o foco, traga a janela-alvo de volta antes de agir.

3. Hierarquia de Custo de Ação + Loop Multimodal SoM (`desktop_jarvis.py`):
   - Reestruture o loop do `DesktopJarvis` e seu prompt de sistema com prioridade explícita:
     * **Nível 1 (Determinístico Instantâneo):** APIs Win32 (`LockWorkStation`, minimizar/maximizar, abrir processo) e atalhos de teclado padrão (`Win+L`, `Win+R`, `Ctrl+L` na barra de endereço, `Ctrl+F`, `Ctrl+V`, `Alt+F4`, etc.).
     * **Nível 2 (Semântico UIA):** `pywinauto` + `winapi` com cache inteligente invalidado apenas após ação mutadora.
     * **Nível 3 (Visão SoM + VLM):** quando UIA tiver poucos controles úteis, falhar 2 vezes, ou envolver ícones/desenho/mídia → captura região ativa com `coordinates.py`, anota via `vision_som.anotar_som()`, chama rota `vision` do `llm.py` e mapeia o `[id]` escolhido para `(cx, cy)` exato em coordenadas da tela.
     * **Nível 4 (OCR + XY):** fallback offline puro caso VLM não esteja disponível.

4. Motor de Verificação de Pós-Condição + Anti-Falso-Positivo:
   - Nenhuma ordem multi-etapa do `DesktopJarvis` pode marcar `SUCESSO` apenas porque o LLM retornou `done`.
   - Implemente `verificar_pos_condicao(estado_antes, estado_depois, objetivo)`:
     * Verifica mudança real observável conforme o tipo do sub-objetivo (nova janela aberta para "abrir app", mudança de URL/título, texto/elemento presente ou `vision_som.diff_perceptual()` > limiar configurável na região de trabalho para ações visuais/desenho).
     * Se não houver evidência de mudança real, devolve ao loop com diagnóstico (`"Ação executada, porém a tela não mudou na região esperada"`), permitindo autocorreção em vez de encerrar falsamente.

5. Memória de Skills / Playbooks (`source/autoagent/skill_memory.py`):
   - Salve em `config.state_dir / "skills" / "<slug>.json"` sequências bem-sucedidas e verificadas (normalizadas com placeholders como `{destinatario}`, `{url}`), registrando taxa de sucesso e tempo médio.
   - Antes de acionar o LLM do zero para uma tarefa parecida, consulte `skill_memory.py` para reutilizar passos conhecidos com custo mínimo de tokens, caindo no raciocínio dinâmico caso a tela divirja.

6. Modo Bloqueio Seguro Lógico ("Screen Shield") como alternativa programática ao `Win+L`:
   - Documente e implemente em utilitário dedicado uma opção opcional `modo_bloqueio="logico"` (para automação assistida onde o usuário quer bloquear a tela e poder **desbloquear remotamente** pela futura Central Web sem violar a barreira `Winlogon` do Windows), mantendo `modo_bloqueio="windows"` (`LockWorkStation`) como padrão de segurança física.

7. Testes (`source/tests/test_coordinates.py`, `source/tests/test_desktop_jarvis_v2.py`, `source/tests/test_skill_memory.py`):
   - Teste conversão de coordenadas com monitor secundário à esquerda (`left=-1920`) e escala 150%.
   - Teste `draw_path` interpolando pontos e respeitando limites da tela + chamada `mouseDown`/`mouseUp`.
   - Teste bloqueio de falso `done` quando `diff_perceptual == 0` após tentativa de desenho.
   - Teste gravação e replay/match de `skill_memory.py`.

CRITÉRIOS DE ACEITE:
- `pytest` 100% verde.
- Nenhuma regressão no modo `dry_run` nem no `cli.py bench`.
```

---

### Fase 4 — Motor de Código Autônomo Multi-LLM e Pipeline Git/GitHub

- **Por que agora:** concretiza o sonho original do usuário — conversar/pedir um sistema completo, o Climo escolher o melhor modelo (DeepSeek, Gemini, Ollama local ou `dsh` externo se presente), desenvolver no notebook com verificação real de build/testes e publicar no GitHub sem intervenção manual.
- **Arquivos principais:** `source/autoagent/tasks/code.py`, novo `source/autoagent/tasks/native_coder.py`, `source/autoagent/executor.py`, `source/autoagent/token_optimizer.py`, `source/tests/`.

#### Prompt Pronto — Fase 4

```text
Atue como Engenheiro de Software Sênior no repositório Climo (`source/autoagent`).
Seu objetivo na FASE 4 é eliminar a dependência obrigatória do binário externo `dsh` (`DeepSeek Harness`) em `source/autoagent/tasks/code.py`, implementando um **Motor de Desenvolvimento Autônomo Nativo Multi-LLM** com ciclo completo de edição, execução de testes, autocorreção e publicação no GitHub.

REQUISITOS DETALHADOS:

1. Novo Motor Nativo de Código (`source/autoagent/tasks/native_coder.py`):
   - Implemente um agente autônomo de engenharia em Python puro usando `LLMClient` (`llm.py`) com loop estruturado de ferramentas (`tool-calling` ou protocolo JSON estrito validado):
     * `list_files(subpath)`: lista arquivos dentro de `pasta_projeto` (confinado com `security.assert_within()`).
     * `read_file(path, start_line?, end_line?)`: lê conteúdo com numeração de linhas.
     * `write_file(path, content)` e `patch_file(path, old_text, new_text)`: cria/edita arquivos de forma segura e confinada ao projeto.
     * `run_project_command(command)`: executa testes/linters/builds (`pytest`, `npm test`, `npm run build`, `python -m py_compile`, `ruff`) dentro de `pasta_projeto` com timeout e captura de `stdout/stderr`, passando por validação de segurança contra command injection e caminhos fora do projeto.
     * `finish_project(summary)`: só aceita concluir após pelo menos 1 verificação bem-sucedida se houver testes ou build configurados (ou `py_compile`/checagem sintática automática).
   - Suporte a seleção de modelo via ordem/roteador: `deepseek-reasoner`, `deepseek-api`, `gemini-pro`, `gemini-flash`, `deepseek-local` (Ollama), com fallback configurável.
   - Orçamento de iterações (ex.: `max_code_steps=20`) e telemetria detalhada de tokens + arquivos alterados.

2. Integração Inteligente em `source/autoagent/tasks/code.py`:
   - Adicione campo/parâmetro `backend_codigo: "auto" | "native" | "dsh"`:
     * `"native"`: usa sempre `native_coder.py`;
     * `"dsh"`: exige o binário externo `dsh` como antes;
     * `"auto"` (novo padrão): usa `dsh` apenas se explicitamente preferido e disponível no ambiente **ou** seleciona o motor nativo automaticamente sempre que `dsh` estiver ausente ou quando o modelo escolhido na ordem não for DeepSeek CLI (ex.: Gemini / Ollama).
   - Atualize `token_optimizer.py` e `cli.py doctor` para que `DSH_CMD` ausente não seja mais um `[!!] FAIL` fatal bloqueando tarefas `codigo` quando houver LLM configurado no `.env`.

3. Pipeline Robusto Git / GitHub (`code.py`):
   - Antes de criar/enviar repositório, valide estado de `git`, `gh auth status` e presença de arquivos sensíveis (`.env`, chaves, tokens) para **bloquear commit acidental de segredos**.
   - Gere `.gitignore` mínimo adequado ao stack detectado (Python/Node) caso não exista.
   - Suporte a modo `criar_repo`, `commit_e_push` em repo existente ou abertura de branch + Pull Request (`gh pr create`) quando solicitado na ordem.

4. Integração com Tarefa `hibrido` (`executor.py`):
   - Garanta que ordens `hibrido` (desenvolver código + validar no navegador via Browser v2) consigam iniciar servidor local temporário de desenvolvimento, aguardar porta responder, rodar verificação visual/funcional no Playwright e encerrar processos filhos sem vazamento.

5. Testes (`source/tests/test_native_coder.py` e atualização de `test_code_helpers.py`):
   - Simule com `LLMClient` mockado a criação completa de um micro-projeto Python com bug intencional no 1º passo, execução real de `pytest` falhando, leitura do erro pelo agente, correção automática no 2º passo e aprovação final.
   - Teste bloqueio de path traversal (`../../outside.txt`) e bloqueio de commit de arquivo `.env`.

CRITÉRIOS DE ACEITE:
- Ordens de `tipo: "codigo"` funcionam sem `dsh` instalado.
- `pytest` 100% verde.
```

---

### Fase 5 — Control Plane Web em Tempo Real e Central de Controle Unificada (Fim do Google Drive)

- **Por que agora:** substitui a dependência do Google Drive + links estáticos por uma **Central de Controle Web própria e em tempo real**, onde o usuário conversa com o Climo em linguagem natural, acompanha cada passo instantaneamente e vê prints e vídeos direto na tela.
- **Arquivos principais:** novo `source/control_server.py` (substituindo/evoluindo `source/inbox_server.py`), `source/autoagent/executor.py`, `source/autoagent/reporter.py`, `source/watcher.py`, novo frontend React/Vite/Tailwind da Central (ex.: `source/ui/` ou `control-app/`).

#### Prompt Pronto — Fase 5

```text
Atue como Arquiteto Full-Stack Sênior no repositório Climo.
Seu objetivo na FASE 5 é substituir a dependência de pastas do Google Drive e o `inbox_server.py` limitado por um **Control Plane em Tempo Real (API + WebSocket)** e uma **Central de Controle Web Unificada** onde o usuário dá comandos em chat natural, vê o andamento ao vivo e visualiza prints e vídeos diretamente na interface.

REQUISITOS DETALHADOS:

1. Backend Control Plane (`source/control_server.py` — mantendo compatibilidade retroativa com `inbox_server.py`):
   - Crie servidor HTTP + WebSocket assíncrono em **FastAPI + Uvicorn** (atualize `source/requirements.txt`).
   - Implemente um **EventBus em memória** conectado ao `Executor`, `DesktopJarvis`, `Browser` e `Watcher` emitindo eventos estruturados em tempo real via `WS /ws/events`:
     * `task.queued`, `task.started`, `task.step` (com número do passo, ação escolhida, modelo usado, miniatura/thumbnail opcional), `task.completed`, `task.failed`, `screen.shield_changed`.
   - Endpoints REST autenticados via Bearer Token (`INBOX_TOKEN` / sessão de dispositivo pareado com `hmac.compare_digest` + rate limiting básico em auth):
     * `GET /api/health` (sem expor segredos/caminhos internos);
     * `POST /api/chat` — recebe **linguagem natural do usuário** (não exige JSON manual!), mantém histórico de conversa em `state/conversations.json`, usa o roteador LLM + schema builder para transformar a conversa em `Order` validada (exibindo preview/confirmação automática para ações destrutivas como apagar arquivos ou `git push`) e despacha na fila imediata;
     * `POST /ordem` — compatível com o contrato antigo de JSON direto;
     * `GET /api/tasks` e `GET /api/tasks/{id}` — status, logs estruturados, telemetria de tokens e modelos;
     * `POST /api/tasks/{id}/cancel` — cancelamento cooperativo seguro de tarefa em andamento;
     * `GET /api/media` e `GET /api/media/{filename}` — serve prints (`.png`/`.webp`) e vídeos (`.mp4` com suporte a HTTP `Range` requests para player fluido no navegador!), validando estritamente `safe_filename` dentro de `REPORTS_DIR` (zero path traversal);
     * `GET /api/skills` e `GET /api/models` — lista skills em cache e status em tempo real de DeepSeek, Gemini e Ollama;
     * `POST /api/screen-shield/unlock` — desbloqueia o Screen Shield lógico do Climo por PIN/autenticação.
   - Mantenha `QUEUE_DIR` local/Drive opcional funcionando em paralelo para quem quiser compatibilidade offline.

2. Central de Controle Web (`source/control-ui/` em React + TypeScript + Vite + Tailwind CSS):
   - Siga estritamente a identidade visual oficial descrita em `docs/DESENVOLVIMENTO.md` (tema claro branco `#FFFFFF`, superfícies `#EEF4FF`, azul primário `#0A5CFF`, tipografia `Plus Jakarta Sans` + `Figtree`, logo "C" aberto com faísca — SEM adicionar visuais genéricos escuros/roxo neon).
   - Módulos da interface:
     * **Chat Jarvis Unificado:** conversa contínua com o Climo; exibe plano de ação gerado, escolha do modelo (Nuvem/Local/Econômico), cartões de progresso passo a passo ao vivo e **imagens/vídeos renderizados inline** dentro da resposta (nunca apenas caminhos de pasta ou links externos);
     * **Timeline & Logs em Tempo Real:** mostra qual motor está atuando (`Fast-Path`, `Browser v2`, `Desktop Jarvis`, `Coding Engine`), consumo de tokens e economia;
     * **Galeria de Mídias & Relatórios:** grade de prints e player MP4 inline das execuções recentes;
     * **Painel de Segurança & Permissões:** seletor de modo (`Restrito` vs `Autônomo`), botão de emergência (`Parar Tarefa / Failsafe`), troca rápida de modelo padrão e gerenciamento de conexões remotas (Tailscale/LAN).
   - Configure o `control_server.py` para servir os estáticos compilados da `control-ui` em produção local (`dist/`).

3. Testes (`source/tests/test_control_server.py` + testes de UI):
   - Teste endpoints REST (`/api/health`, `/api/chat`, `/api/tasks`, `/api/media` com `Range`, bloqueio de path traversal `../`, rejeição 401 sem token).
   - Teste entrega de eventos no WebSocket `/ws/events` ao executar tarefa mockada.
   - Teste build da `control-ui` (`npm run build`).

CRITÉRIOS DE ACEITE:
- Usuário abre `http://127.0.0.1:8787` (ou túnel seguro), digita uma frase em português no chat e vê o Climo executar e devolver resultado + print/vídeo diretamente na interface sem usar Google Drive.
- Não quebre a landing page estática da raiz do repositório (`/index.html`).
```

---

### Fase 6 — Transmissão de Tela ao Vivo (Streaming), Controle Remoto e Pipeline de Voz (STT/TTS)

- **Por que agora:** concretiza os dois diferenciais pedidos pelo usuário para a central dedicada: **assistir à tela do computador em tempo real** (e poder assumir mouse/teclado remotamente quando quiser) + **dar comandos instantâneos por voz** com resposta falada.
- **Arquivos principais:** novo `source/autoagent/stream_server.py`, `source/autoagent/media_capture.py`, novo `source/autoagent/voice.py`, atualização da `control-ui`, `source/tests/`.

#### Prompt Pronto — Fase 6

```text
Atue como Engenheiro de Software Sênior no repositório Climo.
Seu objetivo na FASE 6 é adicionar **Transmissão de Tela ao Vivo de baixa latência (Streaming)**, **Controle Remoto Interativo opcional** e **Comando por Voz Instantâneo (STT + TTS)** integrados à Central de Controle Web da Fase 5.

REQUISITOS DETALHADOS:

1. Transmissão de Tela ao Vivo (`source/autoagent/stream_server.py` + `media_capture.py`):
   - Implemente `ScreenStreamer` com captura de alta performance no Windows:
     * Tente usar `dxcam` (Desktop Duplication API via DirectX, baixíssima latência) com fallback automático para `mss` quando indisponível (ex.: sessões sem GPU DXGI ou testes).
     * Suporte multi-monitor usando `coordinates.py` (permitindo escolher Monitor 1, Monitor 2 ou Todos).
   - Transporte dual eficiente:
     * **Principal:** canal WebRTC de vídeo (`aiortc`) para streaming adaptativo em tempo real quando disponível;
     * **Fallback universal:** stream binário via WebSocket (`/ws/stream`) enviando frames JPEG/WebP comprimidos dinamicamente com detecção de diferença de quadro (pula frames idênticos para economizar banda) e FPS configurável (`5` a `30 FPS`, escala `50%` a `100%`).
   - Adicione camada de telemetria opcional sobre o stream (metadados leves via data channel/JSON: posição atual do cursor do Climo, caixas SoM ativas e passo atual sendo clicado) para renderização em overlay no navegador sem degradar o vídeo.
   - Exponha controle remoto opcional (desligado por padrão; ativado por toggle explícito com token autenticado): clique, movimento, scroll e digitação enviados do player da Central Web mapeados via `coordinates.py` para o desktop local.

2. Pipeline de Voz Instantâneo (`source/autoagent/voice.py` + endpoints + UI):
   - **No Navegador (Web Client):** botão *Segurar para falar / Comando contínuo* usando Web Speech API com fallback de gravação WebM/WAV enviada via WebSocket/REST ao backend quando o navegador não suportar ou quando o usuário preferir processamento local privado.
   - **No Backend (`voice.py`):**
     * Transcrição (STT) local via `faster-whisper` (opcional/configurável com modelo leve `small`/`base` em `pt`) ou API cloud configurada;
     * **Síntese de Voz (TTS)** opcional para respostas curtas do Climo ("Tarefa concluída", "Preciso de confirmação para excluir arquivos") via `edge-tts` ou Web Speech Synthesis no cliente;
     * **Trava de Segurança por Voz:** comandos classificados como alto risco (shell destrutivo, exclusão de arquivos, compras, git push) exigem confirmação visual ou por frase de confirmação antes de executar.

3. Interface na `control-ui`:
   - Nova aba/painel **"Tela ao Vivo"** com seletor de monitor, indicador de FPS/latência, toggle **"Permitir Controle Remoto"**, botão **"Capturar Print Instantâneo"** e **"Gravar Clipe"** direto do stream.
   - Botão flutuante de **Microfone** no chat com indicador de onda de áudio, transcrição instantânea editável ou envio automático (`Hands-Free Mode`).

4. Testes (`source/tests/test_stream_server.py`, `source/tests/test_voice.py`):
   - Teste `ScreenStreamer` com captura mockada gerando frames e pulando frames duplicados (delta zero).
   - Teste autenticação WebSocket de `/ws/stream` (rejeita conexão sem token) e mapeamento proporcional de coordenadas clique-remoto → monitor virtual.
   - Teste pipeline de validação de risco em transcrições de voz.

CRITÉRIOS DE ACEITE:
- Stream abre na Central Web com latência fluida sem travar o loop de execução de tarefas do Climo.
- Comando por voz dispara criação/execução de tarefa no chat em poucos segundos.
- `pytest` e build da UI 100% verdes.
```

---

### Fase 7 — App Desktop Nativo, Empacotamento Autocontido, Segurança e Publicação na Microsoft Store (MSIX)

- **Por que é a fase final:** transforma o sistema já funcional, visual e testado em um **produto comercial empacotado profissionalmente**, livre de `.bat` e `pip install` em runtime, seguro por padrão e em total conformidade com as políticas técnicas e jurídicas da **Microsoft Store**.
- **Arquivos principais:** `source/installer/*`, `source/autoagent/config.py`, novo wrapper desktop (Tauri/WebView2 ou PySide/WinUI3 + System Tray), `AppxManifest.xml` / config MSIX, `.github/workflows/release-msix.yml`, `docs/PRIVACIDADE.md`, `docs/MICROSOFT_STORE_CHECKLIST.md`.

#### Prompt Pronto — Fase 7

```text
Atue como Engenheiro Principal de Release Windows / Microsoft Store no repositório Climo.
Seu objetivo na FASE 7 é eliminar os bloqueadores atuais de empacotamento (`AutoAgent.bat`, criação de `venv` e `pip install` em runtime, console CMD aberto, dados misturados na pasta do programa) e preparar o Climo completo para distribuição **autossuficiente em MSIX e publicação na Microsoft Store**.

REQUISITOS DETALHADOS:

1. Separação Estrita de Dados Graváveis vs Código Somente-Leitura (`config.py` e paths):
   - Hoje `Config` e os scripts gravam `.env`, `logs/`, `state/`, `queue/`, `projects/` e `ChromeProfile/` dentro de `base_dir` (onde ficam os binários). Em MSIX (`C:\Program Files\WindowsApps\...`), a pasta de instalação é **estritamente somente-leitura**.
   - Refatore `Config` para distinguir:
     * `install_dir` (recursos estáticos embutidos, somente leitura);
     * `data_dir` (gravável): usa `%LOCALAPPDATA%\Climo` por padrão fora da Store ou automaticamente detecta container MSIX (`ApplicationData.Current.LocalFolder` / `%LOCALAPPDATA%\Packages\<PFN>\LocalCache\Local\Climo`).
   - Migre `.env` → arquivo estruturado `settings.json` (mantendo importador automático de `.env` legado), usando `keyring` (Cofre de Credenciais do Windows) para todas as chaves de API (`DEEPSEEK_API_KEY`, `GEMINI_API_KEY`, `INBOX_TOKEN`, `QUEUE_SECRET`) em vez de deixá-las em texto puro!

2. Backend Autocontido (Zero `AutoAgent.bat`, Zero `pip install` no usuário final):
   - Crie pipeline de congelamento com **PyInstaller (modo `--onedir`) ou Nuitka** gerando `climo-engine.exe` + runtime Python 3.11+ embutido com todas as dependências (`fastapi`, `uvicorn`, `playwright`, `rapidocr-onnxruntime`, `pywinauto`, `mss`, `opencv-python-headless`, `google-genai`, `openai`, etc.).
   - Para o navegador do Playwright: utilize prioritariamente o **Microsoft Edge ou Google Chrome já instalado no sistema** via channel (`channel="msedge"` / `channel="chrome"`) como padrão em pacotes Store (evitando baixar 150 MB extra no primeiro uso) ou empacote o headless shell de forma explícita e controlada em `data_dir` sob solicitação do usuário.

3. App Desktop Nativo + Bandeja do Sistema (System Tray) — Adeus Janelas CMD:
   - Construa a casca desktop do Climo (usando **WebView2 / Tauri / PyWebView ou WinUI 3 leve**) com:
     * Ícone oficial do Climo na **Bandeja do Sistema (System Tray)** com menu rápido: *Abrir Central de Controle*, *Pausar/Retomar Agente (Kill Switch)*, *Status dos Modelos*, *Sair*;
     * Abertura nativa da **Central de Controle Web (Fase 5/6)** dentro de uma janela desktop moderna (sem barra preta de terminal);
     * **Fluxo obrigatório de Onboarding & Consentimento Explícito (exigência Microsoft Store):** na primeira execução, antes de ativar automação ou stream, exibe termo claro explicando que o usuário autoriza controle local de mouse/teclado, leitura de tela, microfone (opcional) e envio de contexto apenas aos provedores de IA configurados por ele;
     * Botão de **Failsafe global (`Ctrl+Alt+Shift+Esc` ou `ESC` múltiplo)** que interrompe imediatamente qualquer ação de mouse/teclado em andamento.

4. Empacotamento MSIX e Conformidade Microsoft Store:
   - Crie pasta `source/msix/` com:
     * `AppxManifest.xml` parametrizado (Identity, Publisher DN com CNPJ/Fornecedor `Isaque de Medeiros Pinto`, `TargetDeviceFamily` Windows.Desktop 10.0.19041.0+, `runFullTrust` capability declarada com documentação justificativa para o processo de certificação da Store);
     * Todos os assets visuais exigidos pela Store (`Square44x44Logo`, `Square150x150Logo`, `Wide310x150Logo`, `Square310x310Logo`, `StoreLogo` nas escalas 100/125/150/200/400 derivados do vetor oficial `assets/logo-mark.svg`);
     * Script `build_msix.ps1` automatizando: build da UI → freeze do backend (`climo-engine.exe`) → empacotamento `makeappx.exe` → assinatura com **Azure Trusted Signing** (ou certificado PFX em CI) → validação automática com **Windows App Certification Kit (`appcert.exe`)**.
   - Crie `docs/PRIVACIDADE.md` (Política de Privacidade pronta para publicar na URL da Store) e `docs/MICROSOFT_STORE_CHECKLIST.md` detalhando o preenchimento do Partner Center (justificativa `runFullTrust`, classificação etária, notas para o revisor da Microsoft testar com segurança sem chaves privadas expostas).

5. Suíte Final End-to-End & CI (`source/tests/test_packaging_paths.py`, `.github/workflows/ci.yml`):
   - Teste que **nenhuma** escrita ocorre em `install_dir` simulando pasta somente-leitura (`chmod`/permissão read-only em `install_dir` durante execução de `Config`, `Executor`, `Reporter`, `SkillMemory` e `ControlServer`!).
   - Teste migração `.env` → `settings.json` + Cofre de Credenciais (`keyring` mockado).
   - Workflow de CI rodando `pytest`, `ruff`, build da `control-ui`, checagem de segurança de dependências (`pip-audit`/`npm audit`) e build do artefato em runner `windows-latest`.

CRITÉRIOS DE ACEITE:
- Executar o binário compilado em uma máquina Windows limpa (sem Python instalado no PATH e sem acesso de escrita à pasta de instalação) abre o Climo na bandeja do sistema + janela nativa, passa no onboarding e executa tarefas sem nenhum console CMD.
- Pacote `.msix` / `.msixbundle` validado sem erros críticos no Windows App Certification Kit (WACK).
```

---

## Parte 4 — Checklist Mestre de Validação e Qualidade

Antes de considerar o Climo pronto para produção e submissão na Microsoft Store, todas as metas abaixo devem ser verificadas com testes reais:

| Categoria | Cenário de Teste Real | Critério de Sucesso Esperado |
|---|---|---|
| **Visão & Desenho (Canvas)** | *"Abra o Chrome em um app de desenho (ex.: Excalidraw/Sketchpad/Paint), selecione o pincel e desenhe uma casa"* | Seleciona ferramenta via SoM+VLM, executa `mouse_stroke` contínuo, verifica `diff_perceptual > 0` no `<canvas>` e envia print real na resposta. Nunca marca `SUCESSO` com canvas em branco. |
| **Apps Web Complexos (iFrames/Upload)** | *"Abra o Google Chat na conversa X, mande 'Bom dia' e envie a imagem Y"* | Identifica conversa em Recentes nos frames sem duplicar busca, anexa imagem via `set_input_files`/file chooser, aguarda miniatura carregar e confirma envio no thread. |
| **Atalhos Rápidos & SO** | *"Bloqueie a máquina"* / *"Feche a aba atual"* / *"Diminua o volume"* | Executa em `< 200 ms` via `LockWorkStation()` / atalho direto sem abrir loop LLM. Pedido de *"desbloquear Windows"* informa corretamente a limitação `Winlogon` ou usa modo Screen Shield. |
| **Código Autônomo + GitHub** | *"Pegue a ideia X, crie o projeto em Node/Python, rode os testes e suba no GitHub"* | Funciona sem `dsh` externo, corrige erros de lint/teste antes de concluir, bloqueia vazamento de `.env` e cria repo/PR limpo via `gh`. |
| **Central Web + Streaming + Voz** | Enviar comando de voz pelo celular/navegador enquanto assiste à tela | Transcrição gera ordem em linguagem natural, stream ao vivo mostra ação ocorrendo em tempo real, print/vídeo aparece inline no chat sem Google Drive. |
| **Segurança & Store (MSIX)** | Instalar pacote `.msix` em Windows limpo sem Python no PATH | Zero `pip install`, zero escrita fora de `%LOCALAPPDATA%`/container, chaves no Windows Credential Manager, onboarding de privacidade ativo, aprovado no WACK. |
