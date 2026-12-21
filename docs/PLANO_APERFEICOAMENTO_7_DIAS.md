# Plano de Aperfeiçoamento Individual do Climo — 7 Dias (Base Atualizada Pós-Pull)

> **Data da nova auditoria:** 2026-12-19 (após pull completo do repositório)  
> **Versão base inspecionada:** Climo `v3.3.0` (`38.039` linhas somando backend, Control UI, shell desktop e 29 arquivos de teste)  
> **Objetivo:** dar a cada agente **1 melhoria concreta, isolada e executável em 1 dia**, sempre partindo do **que já existe de verdade** no pull atual — sem reinventar o que já está pronto.

---

## 0. Raio-X Real do Repositório Pós-Pull

A atualização trazida no pull ampliou muito a base do projeto. Abaixo está o mapa exato de módulos, linhas e responsabilidades **verificados diretamente no workspace**:

### 0.1 Estrutura geral

| Camada | Arquivo / Diretório | Linhas | Estado real pós-pull |
| :--- | :--- | ---: | :--- |
| **Control Plane** | `source/control_server.py` | 3.421 | FastAPI + fallback stdlib HTTP/RFC 6455 WS; chat NL com `modo: "conversa"` + `_classificar_conversa_deterministica`; **abas/limpar/excluir histórico (`/api/conversations*`)**; `/api/stream/*` + `WS /ws/stream`; `/api/voice/*`; `/api/tunnel/*`; `/api/schedules/*`; `/api/telemetry` |
| **Desktop Jarvis** | `source/autoagent/tasks/desktop_jarvis.py` | 3.090 | Loop `observar → decidir → agir`, UIA, OCR, SoM, Paint multi-traço (`coord_mode: "canvas"`, `strokes`), SkillMemory, Screen Shield |
| **PC Assistant** | `source/autoagent/tasks/pc_assistant.py` | 1.565 | Operações **zero-token determinísticas**: busca/organização/duplicados/ZIP seguro, DOCX/XLSX/PDF, clipboard, janelas/snap, volume/mídia/energia |
| **Browser** | `source/autoagent/tasks/browser.py` | 1.477 | Playwright + Chrome DevTools + adaptadores (`web_adapters.py`, 734 linhas) |
| **Chat UI** | `source/control-ui/src/components/ChatView.tsx` | 1.210+ | `ClimoMascot` vivo, voz (STT/TTS/Hands-Free), **Espiar Tela ao Vivo** inline, gaveta **Mídias**, Lightbox, e agora **barra de abas/renomear/limpar/excluir histórico** |
| **LLM Router** | `source/autoagent/llm.py` | 995 | Multimodal (`google-genai` + OpenAI-compat + Ollama), degradação segura texto, seleção por capability (`planner`, `vision`, `coder`, `fast_text`) — **sem `QuotaLedger`/429 nem pipeline multi-modelo em 1 tarefa** |
| **CLI** | `source/autoagent/cli_main.py` | 852 | CLI e diagnósticos |
| **System Guardian** | `source/autoagent/system_guardian.py` | 810 | Auditoria de apps, processos e ações protegidas |
| **Stream ao Vivo UI** | `source/control-ui/src/components/LiveStreamView.tsx` | 766 | Stream WebSocket + controle por toque mobile (`390x844`) |
| **Desktop App Shell** | `source/desktop_app.py` | 761 | System Tray (`pystray`), WebView2, `GlobalFailsafeListener`, janela hub de fallback + `ensure_control_token` |
| **Segurança UI** | `source/control-ui/src/components/SecurityPanelView.tsx` | 737 | Chaves de IA (Gemini/DeepSeek/OpenAI), modo Wi-Fi vs PC/Tailscale, túnel HTTPS, Screen Shield, skills, modelos |
| **Stream Engine** | `source/autoagent/stream_server.py` | 723 | **`ScreenStreamer` com `dxcam` (DirectX) + fallback `mss`**, delta-zero, FPS 5–30, overlay telemetria, `map_remote_xy` |
| **App Shell UI** | `source/control-ui/src/App.tsx` | 718+ | Sidebar desktop + bottom-nav mobile, `demoMode` (`?demo=1`), `PWAInstallButton`, WS reconectável + **estado de abas de conversa** |
| **Código / Shell / Coder** | `code.py` (691) + `system_shell.py` (679) + `native_coder.py` (664) | 2.034 | Edição, PowerShell protegido e PR guard Git/GitHub |
| **Contas Google** | `source/autoagent/google_accounts.py` | 655 | Perfis Chrome locais + `keyring` + ponte 2FA |
| **Fila & Executor** | `queue.py` (643) + `executor.py` (603) + `watcher.py` (316) | 1.562 | Fila, idempotência, cancelamento via `EventBus` (`watcher.py` ainda com **`MAX_PARALLEL=1`**) |
| **Tokens** | `source/autoagent/token_optimizer.py` | 601 | Bypass zero-token, compactação de DOM/texto e telemetria thread-local |
| **Visão / SoM** | `source/autoagent/vision_som.py` | 580 | Contornos OpenCV, IoU dedup, grade `A1..H8` canvas, overlay SoM, `diff_perceptual` |
| **Voz (STT/TTS)** | `source/autoagent/voice.py` | 428 | `faster-whisper` / OpenAI Whisper / Gemini STT + `edge-tts` + `validar_risco_voz` |
| **Agendador** | `source/autoagent/scheduler.py` | 360 | `once` / `interval` / `daily` persistidos em `schedules.json` |
| **Túnel HTTPS** | `source/autoagent/tunnel.py` | 355 | Cloudflare Quick Tunnel (`cloudflared`) + detecção automática Tailscale |
| **Settings & Cofre** | `source/autoagent/settings_store.py` | 327 | `settings.json` + OS `keyring` + consentimento MSIX |
| **Mascote Vivo** | `source/control-ui/src/components/ClimoMascot.tsx` | 247 | SVG leve com `idle|happy|thinking|listening|speaking|alert` — **falta olhar seguindo digitação ao vivo, orelhinha animada na gravação e toggle global de animações** |
| **PWA Mobile** | `mobile/` + `source/control-ui/vite.config.ts` | — | Build `vite-plugin-pwa`, `manifest.webmanifest`, `sw.js`, Workbox, ícones `180/192/512/maskable` |
| **Empacotamento & CI** | `source/installer/`, `source/msix/`, `.github/workflows/ci.yml` | — | Instalador WPF (`AutoAgent-Setup.ps1`), `ClimoLauncher.cs`, `climo_engine.spec`, MSIX Store, CI Windows automático |
| **Suíte de Testes** | `source/tests/` (`29` arquivos `test_*.py`) | — | Cobertura cobrindo backend, stream, voz, desktop app, empacotamento, visão, browser, conversação e abas |

### 0.2 O que já existe (NÃO refazer!) vs. o que realmente falta em cada dia

| Dia | O que JÁ está pronto no pull | Lacuna REAL que o agente do dia deve resolver |
| :--- | :--- | :--- |
| **Dia 1** | `stream_server.py` já tem captura `dxcam`/`mss`; `pc_assistant.py` já gerencia arquivos/janelas/volume zero-token; `coordinates.py` faz DPI/multi-monitor | **Zero** `SendInput` / mouse relativo (`dx, dy`) / `scancode` para jogos; sem índice rápido de apps; sem loop reativo ROI desacoplado do LLM para reagir a movimento/players |
| **Dia 2** | `vision_som.py` já detecta contornos OpenCV, IoU, grade canvas e `diff_perceptual`; OCR/UIA já existem parcialmente em `desktop_jarvis.py` | Falta um `SceneGraphBuilder` unificado (classificando papel semântico + HUD/alertas) e um `IntentVisualGrounder` que cruza *"esse botão ali"*, *"a barra de vida"* com a tela antes de chamar VLM |
| **Dia 3** | `llm.py` tem `select_route`, multimodal, degradação segura para texto e fallback Ollama; `token_optimizer.py` faz bypass zero-token e telemetria | **Zero** rastreamento de cota/`429`/`RESOURCE_EXHAUSTED`/`Retry-After` em `source/autoagent/`; **zero** orquestração multi-modelo dentro de 1 mesma tarefa; não garante "só para se NENHUM modelo tiver cota" |
| **Dia 4** | `_classificar_conversa_deterministica` responde saudações em ms; `stream_server.py` tem delta-zero; `llm.py` memoiza `_clients` | `POST /api/chat` ainda é **síncrono/bloqueante** no LLM + disco + duplo round-trip (`POST` seguido de `GET /api/chat`); sem ACK < 50 ms nem streaming de tokens (`chat.delta`) |
| **Dia 5** | `control_server.py` já separa `"modo": "conversa"` vs ordem executável; `scheduler.py` agenda tarefas; `EventBus` gerencia eventos/cancelamento | `modo: "conversa"` é tímido/neutro (sem pensamento livre/opinião estruturada); **`watcher.py` continua `MAX_PARALLEL=1`**; falta `BackgroundJobPool` com locks por recurso (`screen` exclusivo vs `code`/`research` paralelos) e painel de jobs ativos enquanto o chat segue livre |
| **Dia 6** | `ClimoMascot.tsx` vivo com 6 humores; PWA mobile (`mobile/`) com bottom-nav thumb-zone; Live Peek, gaveta de mídias e Lightbox; **abas/limpar/excluir histórico concluídas agora** | Mascote **não segue a digitação/caret com os olhos** e **não tem orelhinha animada ouvindo áudio**; sem **toggle de animações**; sem **busca e filtros inteligentes** em Chat/Mídia/Timeline; bundle `control-ui` **acima de 500 kB** (precisa code-splitting e otimização extra para **Galaxy A16 Lite**) |
| **Dia 7** | `google_accounts.py` gerencia perfis Chrome locais + keyring + 2FA; `native_coder.py` tem PR guard; `settings_store.py` guarda segredos no `keyring` | Auth do Control Plane ainda é só **token estático `INBOX_TOKEN`**; sem login Gmail com verificação de e-mail, sem OAuth 2.0 + PKCE (Google, Microsoft, GitHub) e sem tela/API de vínculo de repositórios GitHub |

### 0.3 Pré-requisito de conversas (sincronizado sobre o código atualizado)
- **Backend (`source/control_server.py`)** e **cliente (`source/control-ui/src/api.ts` + `types.ts`)** já vieram no pull com `/api/conversations` (`GET`, `POST`, `PATCH`, `POST /{id}/clear`, `DELETE /{id}`, `DELETE /api/conversations`), persistência retrocompatível (`state/conversation_tabs.json` + `state/conversations.json`) e título automático.
- **UI (`source/control-ui/src/App.tsx` e `ChatView.tsx`)** recebeu agora a integração completa da barra de abas, botão **Nova aba**, renomeação inline, botão **Limpar** e **Excluir histórico** (com confirmação inline, zero `window.confirm`, e suporte total tanto no modo real quanto no **Modo Preview `?demo=1`**), preservando 100% do `ClimoMascot`, voz/TTS, Live Peek, gaveta de mídias e Lightbox.

### 0.4 Nota importante sobre `AutoAgent.bat` / processo unificado
No `source/AutoAgent.bat` atualizado, o boot agora sobe diretamente `desktop_app.py` (ou `climo-engine.exe`), que centraliza o servidor e a janela/tray — verifique sempre se `EventBus` e `QueueProcessor` compartilham o mesmo processo no cenário de teste do dia. Além disso, o `.github/workflows/ci.yml` executa `ruff`, `pytest`, build da `control-ui`, sincronização de `mobile/` e geração de `.exe`/`.zip`.

---

## 1. Regras Globais para os 7 Agentes

1. **Escopo cirúrgico:** 1 melhoria principal por dia; não desfaça nem simplifique módulos recém-chegados no pull (`pc_assistant`, `stream_server`, `voice`, `tunnel`, `scheduler`, `settings_store`, `ClimoMascot`, `LiveStreamView`, `demoData`, `mobile/`).
2. **Dupla compatibilidade em `control_server.py`:** toda nova rota HTTP deve existir tanto em FastAPI (`create_app`) quanto em `FallbackControlHandler`.
3. **Sem `window.alert` / `window.confirm` / `window.open`:** use UI inline/modais acessíveis.
4. **Segurança & Privacidade:** segredos somente no `keyring`/cofre server-side via `settings_store.py`; respeitar `SEGURANCA_RESTRITA`, `Screen Shield`, `validar_risco_voz` e cancelamento cooperativo via `EventBus`.
5. **Empacotamento sincronizado:** se criar novo módulo Python em `source/autoagent/`, confira se ele precisa entrar em `source/installer/climo_engine.spec` (`hiddenimports`) para não quebrar o `.exe`.
6. **Validação obrigatória ao encerrar cada dia:** testes novos com mocks em `source/tests/`, `py_compile`, `ruff` (quando disponível) e `npm run build --prefix source/control-ui` se tocar no frontend.

---

## DIA 1 — Controle de PC/Mouse, Abertura Rápida de Apps e Reação em Tempo Real (Nível Jogo)

### Objetivo & Meta Única do Dia
Reaproveitar o `ScreenStreamer` (`dxcam`/`mss`) já existente em `stream_server.py` e o `pc_assistant.py` para construir um **motor de ação reativa de baixa latência**: abrir apps instantaneamente, executar input nativo Windows (`SendInput`, movimento relativo `dx/dy`, `scancode` compatível com jogos) e reagir continuamente a eventos de tela/ROI (ex.: acompanhar/desviar/clicar em alvos e jogadores) **sem esperar o LLM a cada quadro**.

### Diagnóstico no Código Real
- `source/autoagent/stream_server.py` (723 linhas) **já resolve** captura rápida `dxcam`/`mss` e multi-monitor — **não reescrever a captura**, expor um método leve para leitura de frame bruto RGB/NumPy em ROI!
- `source/autoagent/tasks/desktop_jarvis.py` (3.090 linhas) ainda dirige mouse/teclado via `pyautogui` em passos lentos guiados pelo LLM.
- Busca em todo `source/autoagent/` retornou **zero** ocorrências de `SendInput`, `move_rel` ou `scancode` — jogos em primeira pessoa e apps DirectX frequentemente ignoram eventos de `pyautogui`.
- Falta `AppLauncherIndex` local indexando atalhos `.lnk`, `PATH`, registro e aliases PT-BR para abertura em < 150 ms.

### Arquitetura & Design Técnico
```text
StreamServer (dxcam/mss já pronto) ──► read_raw_roi(rect)  [16–50 ms]
                                             │
                                             ▼
                                   ReactiveControlEngine
                       ┌─────────────────────┴─────────────────────┐
                       ▼                                           ▼
              ROITracker (rápido)                        StrategyUpdater (lento/async)
   (OpenCV contornos/cor/template/fluxo óptico,          (VLM/LLM só quando estado macro
    rastreia alvo/player com previsão dx/dy)              muda ou a cada N segundos)
                       │
                       ▼
              LowLevelInputDriver
   (Win32 SendInput: move_abs, move_rel, hold_key, scancode;
    liberação garantida de teclas em finally; fallback pyautogui/mock)
                       │
                       ▼
         SafetyGuard (Screen Shield + Failsafe F12/Ctrl+Alt+Shift+Esc
                      + user-override quando usuário mexe o mouse físico)
```

### Arquivos a Criar / Modificar
- **Criar:** `source/autoagent/app_launcher.py`, `source/autoagent/input_driver.py`, `source/autoagent/reactive_loop.py`, `source/tests/test_reactive_control.py`
- **Modificar:** `source/autoagent/stream_server.py` (expor `grab_raw_frame(roi=None)` reutilizando o backend `dxcam`/`mss` já ativo), `source/autoagent/tasks/desktop_jarvis.py` (integrar `launch_app_fast`, `mouse_relative`, `key_hold`, `reactive_watch`), `source/autoagent/winapi.py`, `source/installer/climo_engine.spec` (adicionar `hiddenimports`)

### Critérios de Aceite & Testes
- Busca + abertura de app por alias PT-BR em < 150 ms (com validação anti-injection e mock em testes).
- `move_rel(dx, dy)` e `key_scancode(code, pressed)` liberam **todas** as teclas pressionadas em caso de exceção ou cancelamento.
- `ReactiveControlEngine` rastreia um alvo sintético móvel em stream fake a >= 20 FPS com **zero** chamadas LLM dentro do loop rápido.
- Movimento físico do mouse do usuário (user-override) ou `cancel_token` pausa o loop em < 100 ms.

### Riscos & Segurança
- Não burlar anti-cheats de kernel; documentar uso voltado a produtividade, acessibilidade, automação local e jogos offline/sandbox.
- Rate-limit estrito de cliques/teclas e respeito imediato ao `Screen Shield` e `GlobalFailsafeListener`.

### Prompt Pronto para o Agente do Dia 1
```text
Execute o DIA 1 de docs/PLANO_APERFEICOAMENTO_7_DIAS.md no projeto Climo (base pós-pull).
REAPROVEITE source/autoagent/stream_server.py (dxcam/mss já implementado) e source/autoagent/tasks/pc_assistant.py — não reescreva captura do zero.
Crie source/autoagent/app_launcher.py (índice local rápido com aliases PT-BR), source/autoagent/input_driver.py (Win32 SendInput com move_abs, move_rel, hold_key e scancode + liberação segura de teclas em finally + fallback mock/pyautogui) e source/autoagent/reactive_loop.py (loop rápido por ROI desacoplado do LLM, com user-override e Failsafe).
Exponha grab_raw_frame(roi) em stream_server.py, registre as novas ações em desktop_jarvis.py, atualize source/installer/climo_engine.spec com os novos módulos e crie source/tests/test_reactive_control.py. Rode testes e py_compile.
```

---

## DIA 2 — Leitura de Tela com Visão Computacional & Compreensão de Intenção

### Objetivo & Meta Única do Dia
Evoluir `vision_som.py` (que já faz contornos OpenCV, IoU dedup, grade canvas e `diff_perceptual`) para um **pipeline completo de compreensão semântica de tela** (`ScreenScene`) acoplado a um **grounder de intenção do usuário** (`IntentVisualGrounder`) — entendendo *o que está na tela* e *exatamente o que o usuário pediu* antes de acionar qualquer VLM caro.

### Diagnóstico no Código Real
- `source/autoagent/vision_som.py` (580 linhas) tem blocos geométricos sólidos (`calcular_iou`, `_deduplicar_por_iou`, `mesclar_candidatos`, `detectar_regioes_visuais_opencv`, `calcular_grade_canvas`, `diff_perceptual`).
- Falta uma camada acima que: (1) combine UIA/DOM + OCR + OpenCV em um grafo semântico tipado (`button`, `input`, `alert`, `menu`, `hud_bar`, `chat_msg`), (2) entenda referências naturais PT-BR (*"fecha esse aviso vermelho"*, *"lê a barra de vida"*, *"clica no salvar"*), (3) detecte ambiguidade e (4) mascare dados sensíveis antes de enviar texto ao LLM.

### Arquitetura & Design Técnico
- **`ScreenScene`** (`source/autoagent/scene_understanding.py`):
  - `frame_hash` (cache instantâneo se `diff_perceptual` baixo).
  - `scene_type`: `desktop_app | browser | terminal | game | modal | paint_canvas | unknown`.
  - `elements[]`: `{id, role, label, text, bbox, center, source: "uia|ocr|cv|vlm", confidence, interactive}`.
  - `alerts[]`, `hud_metrics{}` (barras de progresso/HP/timer em modo jogo) e `summary_compact` (< 250 tokens, com **redação automática de senhas/chaves/tokens via `security.redact_sensitive`**).
- **`IntentVisualGrounder`**:
  - Pontua candidatos por correspondência semântica PT-BR, posição relativa (*"no topo"*, *"canto direito"*, *"embaixo"*), cor/tipo (*"botão azul"*, *"campo de busca"*).
  - **Confiança >= 0.72:** executa direto (zero VLM extra).
  - **Ambiguidade:** retorna `ambiguous=True` + candidatos para confirmação rápida.
  - **Confiança < 0.72:** recorta ROI relevante (crop) e envia ao VLM focado (menor latência e menos tokens).

### Arquivos a Criar / Modificar
- **Criar:** `source/autoagent/scene_understanding.py`, `source/tests/test_scene_understanding.py`
- **Modificar:** `source/autoagent/vision_som.py` (reexportar helpers estruturados reutilizáveis), `source/autoagent/tasks/desktop_jarvis.py` (usar `ScreenScene` antes de disparar VLM), `source/installer/climo_engine.spec`

### Critérios de Aceite & Testes
- Fusão de candidatos UIA + OCR + OpenCV sem duplicatas (usando `mesclar_candidatos`/`calcular_iou` já existentes).
- Grounding PT-BR resolve posições relativas, cores e sinônimos (*"fechar"/"X"*, *"confirmar"/"OK"*).
- Mascaramento confirmado de credenciais/tokens em `summary_compact`.
- Cache por `frame_hash` evita reprocessamento em tela parada.
- Redução >= 40% de chamadas VLM em fluxo simulado onde UIA/OCR cobrem o alvo.

### Prompt Pronto para o Agente do Dia 2
```text
Execute o DIA 2 de docs/PLANO_APERFEICOAMENTO_7_DIAS.md no projeto Climo (base pós-pull).
REAPROVEITE calcular_iou, mesclar_candidatos, detectar_regioes_visuais_opencv e diff_perceptual de source/autoagent/vision_som.py e redact_sensitive de source/autoagent/security.py.
Crie source/autoagent/scene_understanding.py com ScreenScene, SceneGraphBuilder (tipagem button/input/alert/hud_bar/modal, scene_type, summary_compact mascarado < 250 tokens, cache por frame_hash) e IntentVisualGrounder (resolução PT-BR com posição relativa, cor e detecção de ambiguidade, acionando VLM focado em crop só se confiança < 0.72).
Integre em desktop_jarvis.py sem quebrar draw_path/Paint canvas nem testes existentes, atualize climo_engine.spec e crie source/tests/test_scene_understanding.py. Rode testes e py_compile.
```

---

## DIA 3 — Integridade Multi-Modelo, Economia de Tokens & Failover Total de Cota

### Objetivo & Meta Única do Dia
Fazer o Climo **combinar vários modelos na mesma tarefa** (roteador/planner barato + visão multimodal + coder forte + revisor econômico), **respeitar orçamento de tokens** e **rastrear cotas reais por provedor/modelo** — trocando automaticamente ao bater `429` / `insufficient_quota` / `RESOURCE_EXHAUSTED` / timeout e **parando APENAS quando NENHUM modelo (nuvem ou local Ollama) tiver cota disponível**.

### Diagnóstico no Código Real
- Busca em todo `source/autoagent/` confirmou **ZERO** tratamento de `429`, `RESOURCE_EXHAUSTED`, `insufficient_quota`, `Retry-After` ou livro-razão de cotas.
- `source/autoagent/llm.py` (995 linhas) escolhe **1 rota** por chamada (`select_route`) e só faz fallback simples para Ollama quando a nuvem falha.
- `source/autoagent/token_optimizer.py` (601 linhas) já faz bypass zero-token e telemetria thread-local, mas não coordena **múltiplos modelos dentro de uma mesma tarefa** nem controla cooldown persistido.

### Arquitetura & Design Técnico
- **`QuotaLedger`** persistido atomicamente em `<state_dir>/model_quotas.json`:
  - Por modelo/provedor: `status` (`available | cooldown | exhausted | unconfigured`), `cooldown_until`, `last_error_kind`, `last_retry_after_s`, `tokens_used_today`, `requests_today`, `avg_latency_ms`, `consecutive_failures`.
  - Classifica erros reais de **OpenAI**, **Gemini (`google-genai` e compat)**, **DeepSeek** e **Ollama**.
- **`MultiModelOrchestrator`** (`source/autoagent/model_orchestrator.py`):
  - `execute_with_failover(capability, preferred, fn)`: percorre **toda** a cadeia ordenada por `(economia, capacidade, latência média)`, pulando modelos em cooldown/sem chave; marca cooldown imediatamente em `429`/cota e salta para o próximo sem abortar a tarefa.
  - Só lança `AllModelsExhaustedError` quando **100%** dos candidatos estiverem esgotados/offline (com relatório do motivo de cada um e previsão do próximo reset).
  - `run_multi_model_task(stages)`: permite executar **planner (barato/local) → vision → coder (forte) → verify (econômico)** na mesma tarefa, respeitando `TokenBudgetGuard` e consolidando economia na telemetria de `token_optimizer.py`.
- **Observabilidade limpa:** evento `model.failover` no `EventBus` + campo adicional `quotas` em `GET /api/models` (mantendo todas as chaves atuais para compatibilidade com `SecurityPanelView.tsx`!).

### Arquivos a Criar / Modificar
- **Criar:** `source/autoagent/model_orchestrator.py`, `source/tests/test_model_orchestrator.py`
- **Modificar:** `source/autoagent/llm.py` (integrar `QuotaLedger` e cadeia completa de failover), `source/autoagent/token_optimizer.py` (orçamento por etapa), `source/autoagent/events.py` (`emit_model_failover`), `source/control_server.py` (expor `quotas` em `models_status()`), `source/control-ui/src/components/SecurityPanelView.tsx` (status enxuto de cota/cooldown), `source/installer/climo_engine.spec`

### Critérios de Aceite & Testes
- Failover em cadeia com 3 modelos: `429` (respeitando `Retry-After`) no #1 + `insufficient_quota` no #2 → completa automaticamente no #3.
- `AllModelsExhaustedError` só é lançado quando **todos** os provedores (incluindo Ollama se disponível) falharem.
- Persistência real de cooldown em `model_quotas.json` sobrevive à recriação do cliente.
- Uma tarefa multi-etapa executa modelos distintos (`planner` + `coder` + `verify`) e consolida gasto/economia sem vazar chaves de API em logs/erros.

### Prompt Pronto para o Agente do Dia 3
```text
Execute o DIA 3 de docs/PLANO_APERFEICOAMENTO_7_DIAS.md no projeto Climo (base pós-pull).
Hoje source/autoagent/llm.py não rastreia 429/cota/Retry-After nem combina múltiplos modelos na mesma tarefa.
Crie source/autoagent/model_orchestrator.py com QuotaLedger persistido atomicamente em state/model_quotas.json, classificação de erros (429, insufficient_quota, RESOURCE_EXHAUSTED, timeout, rede), execute_with_failover percorrendo TODA a cadeia disponível (parando APENAS com AllModelsExhaustedError quando nenhum modelo tiver cota) e run_multi_model_task (planner/vision/coder/verify com TokenBudgetGuard).
Integre com llm.py, token_optimizer.py, events.py (model.failover), control_server.py (GET /api/models retrocompatível) e climo_engine.spec. Escreva source/tests/test_model_orchestrator.py com mocks completos e valide todos os testes.
```

---

## DIA 4 — Latência Mínima (Recebimento → Processamento → Resposta)

### Objetivo & Meta Única do Dia
Eliminar qualquer delay perceptível entre o envio da pergunta/comando e o início do processamento/resposta: **ACK imediato (< 50 ms p95)**, **streaming progressivo de tokens (`chat.delta`) via WebSocket**, **zero round-trip duplo no frontend** e **conexões quentes + fast-path em memória**.

### Diagnóstico no Código Real
- `source/control_server.py` já possui `_classificar_conversa_deterministica` (rápido!), mas para qualquer outra mensagem `handle_chat()` bloqueia o HTTP aguardando `self.llm.complete_json()` + escrita em disco.
- No frontend (`source/control-ui/src/App.tsx`), `handleSendChat()` espera o `POST /api/chat` terminar e depois ainda dispara `listConversations` + `getChat` (round-trip triplo!).
- `source/autoagent/llm.py` já memoiza clientes `OpenAI` (`_clients`), mas ainda não expõe streaming de texto/deltas nem pré-aquecimento (pre-warm) em background no startup.
- Ponto bônus descoberto no relatório (`docs/RELATORIO_TESTES_SISTEMA.md`): garantir que `desktop_app.py` / `control_server.py` despachem em memória direto quando no mesmo processo, sem latência de polling em disco.

### Arquitetura & Design Técnico
- **`source/autoagent/fast_router.py`**:
  - Cache LRU+TTL em memória para intenções repetidas (`msg_normalizada + modelo → rota/ordem`), evitando 400–2000 ms de LLM em comandos recorrentes.
  - Fast-path determinístico ampliado (saudações, status, print, volume, abrir app, cancelar, data/hora, lembrete simples) resolvido em < 10 ms.
- **Pipeline assíncrono em `control_server.py`** (mantendo `?sync=true` / modo síncrono compatível com testes antigos!):
  - Modo rápido (`async_ack=true`): grava mensagem do usuário, retorna `202` em **< 50 ms** com `user_message` + `pending_assistant_id` + `ack_ms`.
  - Thread/task imediata processa a intenção, emite `chat.delta` (streaming quando provedor suporta) e `chat.completed` no `WS /ws/events` (com métricas `ack_ms`, `first_token_ms`, `total_ms` internas).
- **UI otimista (`App.tsx` + `ChatView.tsx`)**:
  - Insere bolha do usuário **instantaneamente** no submit (`0 ms`), mostra indicador sutil de raciocínio, preenche a resposta por `chat.delta` sem disparar `GET /api/chat` redundante!
- **Pre-warming no startup** (`desktop_app.py` / `control_server.py`): aquece índice de apps, probe Ollama e pool HTTP em thread daemon não-bloqueante.

### Arquivos a Criar / Modificar
- **Criar:** `source/autoagent/fast_router.py`, `source/tests/test_latency_pipeline.py`
- **Modificar:** `source/control_server.py` (ACK rápido + `chat.delta`/`chat.completed` em FastAPI **e** Fallback stdlib), `source/autoagent/llm.py` (`stream_text()` opcional + reuse pool), `source/autoagent/events.py` (`emit_chat_delta`, `emit_chat_completed`), `source/control-ui/src/App.tsx`, `ChatView.tsx`, `api.ts`, `types.ts`, `source/installer/climo_engine.spec`

### Critérios de Aceite & Testes
- Benchmark local: `POST /api/chat` em modo assíncrono responde **ACK < 50 ms p95** mesmo com LLM mockado levando 1.500 ms.
- `chat.delta` chega ao WebSocket **antes** de `chat.completed`.
- Cache TTL no `fast_router.py` responde comando repetido em < 5 ms sem chamar LLM uma segunda vez.
- Compatibilidade total com testes existentes (`test_control_server.py` e `test_conversational_and_fixes.py`).

### Prompt Pronto para o Agente do Dia 4
```text
Execute o DIA 4 de docs/PLANO_APERFEICOAMENTO_7_DIAS.md no projeto Climo (base pós-pull).
Foque em reduzir ao máximo o tempo entre receber a pergunta e começar a processar/responder (ACK < 50 ms, streaming de tokens via WS /ws/events, fast-path + cache LRU/TTL em memória e eliminação do round-trip redundante na Control UI).
Crie source/autoagent/fast_router.py, adicione emit_chat_delta/emit_chat_completed em events.py, stream_text() em llm.py, modo async_ack em control_server.py (FastAPI e Fallback stdlib, preservando compatibilidade síncrona!), atualização otimista em App.tsx/ChatView.tsx e atualize climo_engine.spec.
Adicione source/tests/test_latency_pipeline.py comprovando ACK p95 < 50 ms com LLM lento mockado, cache hit e streaming WS. Rode testes e build da control-ui.
```

---

## DIA 5 — Pensamento Livre, Opiniões Próprias e Multitarefa Real em Segundo Plano

### Objetivo & Meta Única do Dia
Evoluir o modo `"conversa"` já existente em `control_server.py` para **pensamento livre com opinião própria fundamentada** e transformar o processamento de tarefas de fila única (`MAX_PARALLEL=1`) em um **pool multitarefa real em segundo plano** — onde tarefas longas (ex.: pesquisa, código, auto-desempenho, análise) ficam registradas como ativas no sistema enquanto o usuário continua conversando normalmente no chat.

### Diagnóstico no Código Real
- `source/control_server.py` **já distingue** `"modo": "conversa"` vs ordem executável (`_interpretar_mensagem_chat` e `test_conversational_and_fixes.py`). Porém o prompt ainda é focado em triagem curta — não há modo de **opinião crítica, prós/contras, raciocínio livre e memória conversacional de tema**.
- `source/watcher.py` (316 linhas) ainda opera explicitamente com **`MAX_PARALLEL=1`** (um único worker).
- Não existe um `BackgroundJobPool` com **locks por recurso** (impedindo duas tarefas de disputarem o mouse/tela, mas deixando código/pesquisa/análise/chat rodarem juntos em paralelo!) nem um registro persistido `state/background_jobs.json` com tray visível no chat.

### Arquitetura & Design Técnico
- **`source/autoagent/intent_router.py`**:
  - Classifica em 4 modos claros: `chat_opinion` (pensamento livre, crítica construtiva, brainstorm, explicação com ponto de vista), `quick_action` (ação curta no PC), `background_job` (tarefa longa/pesada/auto-desempenho) e `scheduled_task` (reaproveita `scheduler.py` existente!).
  - Persona de opinião configurável: posicionamento claro + justificativa + riscos/alternativas (evita respostas genéricas em cima do muro).
- **`source/autoagent/background_pool.py`**:
  - `ThreadPoolExecutor(max_workers=MAX_PARALLEL)` (padrão `3`, configurável no `.env`/`settings.json`).
  - **Resource locks por categoria:**
    - `screen` (exclusivo — `desktop_jarvis`, `reactive_watch`, mouse/teclado).
    - `browser:<perfil>` (exclusivo por perfil Chrome).
    - `cpu`/`network`/`code`/`self_perf` (paralelos até o limite do pool).
  - Persistência em `<state_dir>/background_jobs.json` (sobrevive a refresh da UI e marca jobs interrompidos em restart).
  - Rotas REST em FastAPI + Fallback: `GET /api/jobs`, `POST /api/jobs/{id}/pause`, `POST /api/jobs/{id}/resume`, `POST /api/jobs/{id}/cancel`.
- **UI discreta (`ActiveJobsTray.tsx`):** pílula/painel expansível mostrando jobs ativos em segundo plano (título, progresso, recurso bloqueado, botão cancelar) sem atrapalhar a conversa no `ChatView`.

### Arquivos a Criar / Modificar
- **Criar:** `source/autoagent/intent_router.py`, `source/autoagent/background_pool.py`, `source/control-ui/src/components/ActiveJobsTray.tsx`, `source/tests/test_multitask_and_chat.py`
- **Modificar:** `source/watcher.py` (delegar ao `BackgroundJobPool` com `MAX_PARALLEL` configurável e lock por recurso), `source/control_server.py` (enriquecer modo opinião + rotas `/api/jobs*` em FastAPI e Fallback), `source/control-ui/src/App.tsx`, `api.ts`, `types.ts`, `source/installer/climo_engine.spec`

### Critérios de Aceite & Testes
- Perguntas de opinião (*"o que você acha dessa ideia?"*, *"qual stack você recomenda?"*) retornam resposta argumentada em `chat_opinion` com **zero** arquivos criados na fila.
- Duas tarefas de código/pesquisa/autodesempenho rodam **ao mesmo tempo** enquanto uma mensagem de chat responde em paralelo sem travar.
- Duas tarefas com lock `"screen"` são **serializadas** automaticamente (zero disputa de mouse/teclado).
- `GET /api/jobs` lista os jobs ativos corretamente após reload e cancela individualmente sem afetar outros jobs.

### Prompt Pronto para o Agente do Dia 5
```text
Execute o DIA 5 de docs/PLANO_APERFEICOAMENTO_7_DIAS.md no projeto Climo (base pós-pull).
REAPROVEITE o modo "conversa" já existente em control_server.py e o scheduler.py existente.
Crie source/autoagent/intent_router.py (modos chat_opinion com pensamento livre/opinião fundamentada, quick_action, background_job e scheduled_task), source/autoagent/background_pool.py (ThreadPoolExecutor configurável MAX_PARALLEL=3 com locks por recurso: "screen" exclusivo, "code"/"research"/"self_perf" paralelos, persistido em state/background_jobs.json) e ActiveJobsTray.tsx na control-ui.
Evolua watcher.py e control_server.py (/api/jobs em FastAPI e Fallback stdlib), atualize climo_engine.spec e crie source/tests/test_multitask_and_chat.py provando opinião sem enfileirar, paralelismo real sem travar o chat e serialização por lock de tela. Rode testes e build da UI.
```

---

## DIA 6 — Design Gráfico Final: Climo Totalmente Vivo + Leve no Galaxy A16 Lite

### Objetivo & Meta Única do Dia
Levar o `ClimoMascot.tsx`, o `ChatView.tsx` e toda a organização da `control-ui` / PWA (`mobile/`) ao **nível final de polimento visual e fluidez**:
- **Olhos acompanham ao vivo** o que você digita (movimento suave das pupilas seguindo o cursor/comprimento do texto).
- **Orelhinha animada** surge e pulsa com o volume real enquanto você grava áudio (e reage ao estado `listening`).
- **Opção clara de ativar/desativar animações** (no cabeçalho/Configurações + respeito automático a `prefers-reduced-motion`).
- **Organização intuitiva e pesquisa + filtragem inteligente** em Chat, Mídias, Timeline e Configurações (sem poluir a tela!).
- **Desempenho excelente em celulares básicos** como o **Galaxy A16 Lite** (4 GB RAM, GPU modesta).

### Diagnóstico no Código Real
- `source/control-ui/src/components/ClimoMascot.tsx` (247 linhas) já é uma base SVG linda com 6 expressões (`idle|happy|thinking|listening|speaking|alert`) — **evoluir o próprio componente**, não descartá-lo!
- Lacunas reais encontradas:
  1. As pupilas **ainda não seguem a digitação ao vivo** (apenas oscilam em `thinking`).
  2. No modo `listening`, os olhos crescem, mas **não existe uma orelhinha animada** reagindo à voz.
  3. Não há **interruptor global de animações** (`animations_enabled` em `settings.json` / `localStorage` + `data-motion="off"`).
  4. Falta **barra de busca e filtros inteligentes** consistentes nas views (Chat por aba/texto/mídia/erro; Mídias por tipo/data/nome; Timeline por status/modelo/motor).
  5. Bundle atual (`source/control-ui/dist/assets/index-*.js`) está em **664.89 kB** (`172.75 kB` gzip — acima do alerta do Vite > 500 kB, já sinalizado no `RELATORIO_TESTES_SISTEMA.md`) — precisa de **`React.lazy`/`Suspense`** para carregar rápido no Galaxy A16 Lite! *(Obs.: o `package-lock.json` foi sincronizado com `vite-plugin-pwa` via `npm install`, o que também evita falha no `npm ci` do CI.)*

### Arquitetura & Design Técnico
1. **Evolução do `ClimoMascot.tsx` (100% SVG GPU-only: `transform` / `opacity`):**
   - Nova prop `gaze?: { x: number; y: number }` (`-1..1`): desloca suavemente olhos + brilhos internos enquanto o usuário digita (`useTypingGaze`) — e acompanha o ponteiro no desktop sutilmente quando ocioso.
   - Nova prop `audioLevel?: number` (`0..1`): quando `mood === 'listening'`, exibe uma **orelhinha estilizada azul/branca** na lateral do mascot com ondas suaves escaladas por `scaleY`/`opacity` via amplitude real do microfone (`AnalyserNode`, com pulso suave de fallback se bloqueado).
   - Micro-expressões rápidas ao concluir tarefa (`happy`), erro (`alert`), pensar (`thinking`).
2. **`MotionContext.tsx` (Toggle global de animações):**
   - Chave `animations_enabled` (`true` por padrão se `prefers-reduced-motion` não estiver ativo).
   - Aplica `data-motion="off"` no `<html>`, desligando todos os keyframes CSS/SVG instantaneamente (zero consumo extra de bateria/GPU).
3. **`SmartFilterBar.tsx` + Organização intuitiva:**
   - **Chat:** filtrar mensagens por texto, aba, apenas com mídia, apenas erros/confirmações.
   - **Mídias:** filtrar por imagem / vídeo / relatório + busca por nome + ordenação recente/antiga.
   - **Timeline:** filtrar por status (`executando`, `sucesso`, `erro`) + modelo + busca textual.
   - **Configurações (`SecurityPanelView.tsx`):** agrupar em cartões limpos e escaneáveis (Aparência & Animações, Voz & Climo Vivo, IA & Economia, Celular & Rede, Segurança & Contas Vinculadas).
4. **Orçamento de performance para Galaxy A16 Lite:**
   - `React.lazy` + `Suspense` em `LiveStreamView`, `TimelineView`, `MediaGalleryView` e `SecurityPanelView` (**elimina o aviso > 500 kB do Vite**, meta chunk inicial < 220 kB / < 75 kB gzip).
   - **Somente `transform` e `opacity` animados** (sem `filter: blur()` contínuo nem WebGL pesado; remover `drop-shadow` animado no modo mobile leve se necessário).
   - `content-visibility: auto` em listas longas de mensagens e miniaturas da galeria (`loading="lazy"`, `decoding="async"`).
   - Manter alvos de toque >= `44px`, `100dvh` e barra inferior fixa na thumb-zone (já implementados no pull!).
   - Sincronizar `mobile/` ao final apenas se o usuário desejar publicar (ou rodar o build de `source/control-ui/`).

### Arquivos a Criar / Modificar
- **Criar:** `source/control-ui/src/context/MotionContext.tsx`, `source/control-ui/src/hooks/useTypingGaze.ts`, `source/control-ui/src/components/SmartFilterBar.tsx`
- **Modificar:** `source/control-ui/src/components/ClimoMascot.tsx` (olhos `gaze` + **orelhinha `audioLevel`**), `source/control-ui/src/components/ChatView.tsx` (plugar gaze do textarea, amplitude de voz, busca/filtro de mensagens), `MediaGalleryView.tsx`, `TimelineView.tsx`, `SecurityPanelView.tsx` (toggle de animações + seções organizadas), `App.tsx` (`React.lazy`/`Suspense` + `MotionProvider`), `index.css` (`[data-motion="off"]`, `content-visibility`), `source/control_server.py` (persistir `animations_enabled` opcional em `/api/settings`)

### Critérios de Aceite & Testes
- Ao digitar no chat, os olhinhos do Climo se movem suavemente acompanhando a posição do cursor/texto.
- Ao gravar áudio, a **orelhinha** aparece e pulsa com o volume real (ou pulso suave de fallback).
- Toggle **Animações ON/OFF** pausa imediatamente animações CSS/SVG e persiste após reload.
- Busca e filtros funcionam instantaneamente em Chat, Mídia e Timeline em viewport **360px** sem scroll horizontal.
- `npm run build --prefix source/control-ui` conclui **sem nenhum aviso de chunk > 500 kB**.

### Prompt Pronto para o Agente do Dia 6
```text
Execute o DIA 6 de docs/PLANO_APERFEICOAMENTO_7_DIAS.md no projeto Climo (source/control-ui/).
EVOLUA o ClimoMascot.tsx já existente (não o substitua!), mantendo o visual claro oficial (#FFFFFF, #EEF4FF, #0A5CFF) e todos os recursos do pull (Live Peek, Mídias, Voz, TTS, Demo Mode, Abas de conversa).
Implemente: (1) olhos seguindo a digitação/caret ao vivo (useTypingGaze), (2) orelhinha animada reagindo ao volume real durante gravação de áudio (audioLevel via AnalyserNode com fallback suave), (3) MotionContext com toggle global de animações (data-motion="off" + prefers-reduced-motion), (4) SmartFilterBar em Chat, Mídia e Timeline + Configurações bem organizadas, e (5) React.lazy/Suspense + otimização GPU-only para rodar super liso no Galaxy A16 Lite.
Rode npm run build --prefix source/control-ui e confirme que o aviso de chunk > 500 kB desapareceu.
```

---

## DIA 7 — Login por Gmail (Verificação), Auto-Login (Google/Microsoft/GitHub) e Vínculo de Repositórios

### Objetivo & Meta Única do Dia
Adicionar autenticação real e moderna ao Climo **sem quebrar o modo legado `INBOX_TOKEN`**:
- **Login com Gmail / e-mail com verificação** por código de 6 dígitos (hash + TTL + rate-limit).
- **Auto-login via OAuth 2.0 + PKCE** para **Google/Gmail**, **Microsoft (Entra/MSA)** e **GitHub**.
- **Vínculo de repositórios GitHub** diretamente na UI (listar, vincular, definir branch padrão e desvincular) usando o token guardado **apenas no cofre server-side** (`settings_store.py` / `keyring`).

### Diagnóstico no Código Real
- `source/control_server.py` autentica exclusivamente via `INBOX_TOKEN` estático em `verify_auth()`.
- `source/autoagent/settings_store.py` (327 linhas) **já tem abstração de `keyring` do sistema** + `settings.json` — reaproveitar para armazenar tokens OAuth com segurança!
- `source/autoagent/google_accounts.py` (655 linhas) gerencia perfis Chrome locais + 2FA — **não confundir** com OAuth web; manter separado para automações do navegador.
- `source/autoagent/tasks/native_coder.py` (664 linhas) já possui PR guard para Git/GitHub — poderá consumir o repositório vinculado pelo Dia 7.

### Arquitetura & Design Técnico
```text
[AuthGateView.tsx]
  ├── Opção 1: Gmail / E-mail com verificação
  │     ├── POST /api/auth/register-email  (código 6 dígitos -> PBKDF2/hash, TTL 10 min, max 5 tentativas)
  │     └── POST /api/auth/verify-email    (cria conta verificada + sessão server-side)
  │
  ├── Opção 2: Auto-Login OAuth 2.0 + PKCE (state + code_verifier anti-CSRF)
  │     ├── GET  /api/auth/oauth/{provider}/start    (google | microsoft | github)
  │     ├── GET  /api/auth/oauth/{provider}/callback (troca code no BACKEND, valida email_verified)
  │     ├── GET  /api/auth/me
  │     └── POST /api/auth/logout
  │
  └── Opção 3: Token local (INBOX_TOKEN) / Modo Preview (?demo=1) mantidos intactos

[ConnectedAccountsView.tsx + repo_linker.py]
  ├── GET    /api/integrations/github/repos
  ├── GET    /api/integrations/github/linked
  ├── POST   /api/integrations/github/link         ({owner, repo, default_branch, auto_pr})
  └── DELETE /api/integrations/github/linked/{id}
```

### Requisitos de Segurança
- PKCE (`S256`) + `state` aleatório de uso único (TTL 5 min) contra CSRF; whitelist estrita de `redirect_uri` (zero open redirect).
- Cookies de sessão `HttpOnly; SameSite=Lax; Secure` (em HTTPS) ou token de sessão opaco revogável no logout.
- Tokens OAuth e `client_secret` **jamais** retornam para o frontend nem vão para `localStorage` — ficam em `settings_store` (`keyring`) ou arquivo criptografado.
- Validar estritamente `owner/repo` contra injection/path traversal.
- Variáveis documentadas **sem segredos reais** em `.env.example` e `source/.env.example`: `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `MICROSOFT_CLIENT_ID`, `MICROSOFT_CLIENT_SECRET`, `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, `CLIMO_SESSION_SECRET`, `CLIMO_OAUTH_REDIRECT_BASE`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`.

### Arquivos a Criar / Modificar
- **Criar:** `source/autoagent/auth_service.py`, `source/autoagent/repo_linker.py`, `source/control-ui/src/components/AuthGateView.tsx`, `source/control-ui/src/components/ConnectedAccountsView.tsx`, `source/tests/test_auth_and_repos.py`
- **Modificar:** `source/control_server.py` (middleware de sessão híbrida + `/api/auth/*` e `/api/integrations/github/*` em FastAPI **e** Fallback stdlib), `source/control-ui/src/App.tsx`, `SecurityPanelView.tsx`, `api.ts`, `types.ts`, `.env.example`, `source/.env.example`, `source/installer/climo_engine.spec`

### Critérios de Aceite & Testes
- Registro Gmail envia código (mock SMTP nos testes), rejeita código errado/expirado, bloqueia após 5 erros e autentica ao acertar.
- OAuth PKCE rejeita `state` inválido/reutilizado, exige `email_verified=true` no Google e nunca expõe `access_token` na resposta JSON.
- Logout revoga a sessão imediatamente.
- Vínculo/desvínculo de repo GitHub validado com mock da API GitHub + bloqueio de `owner/repo` inválido.
- `INBOX_TOKEN` legado e `?demo=1` continuam funcionando 100%.

### Prompt Pronto para o Agente do Dia 7
```text
Execute o DIA 7 de docs/PLANO_APERFEICOAMENTO_7_DIAS.md no projeto Climo (base pós-pull).
REAPROVEITE source/autoagent/settings_store.py (keyring) para armazenar tokens OAuth apenas no servidor e mantenha INBOX_TOKEN legado + Modo Preview (?demo=1) funcionando.
Crie source/autoagent/auth_service.py (login Gmail/e-mail com verificação por código PBKDF2/TTL/rate-limit + OAuth 2.0 PKCE para Google, Microsoft e GitHub + sessões revogáveis), source/autoagent/repo_linker.py (API REST GitHub + repos vinculados), AuthGateView.tsx e ConnectedAccountsView.tsx.
Integre rotas /api/auth/* e /api/integrations/github/* em control_server.py (FastAPI e Fallback stdlib), documente env vars sem segredos em .env.example e source/.env.example, atualize climo_engine.spec e adicione source/tests/test_auth_and_repos.py com mocks de SMTP/OAuth/GitHub. Rode testes e build da UI.
```

---

## 2. Checklist de Acompanhamento

- [x] **Pré-requisito concluído no pull + UI:** Abas de conversa, criar nova aba, renomear inline, limpar conversa e excluir aba/todo o histórico (`control_server.py` + `api.ts` + `App.tsx` + `ChatView.tsx`).
- [ ] **Dia 1:** Launcher rápido + `SendInput`/relativo/`scancode` + loop reativo em cima do `stream_server.py`.
- [ ] **Dia 2:** `ScreenScene` + `IntentVisualGrounder` em cima do `vision_som.py`.
- [ ] **Dia 3:** `QuotaLedger` (429/cota/`Retry-After`) + `MultiModelOrchestrator` (vários modelos/tarefa; só para se nenhum tiver cota).
- [ ] **Dia 4:** ACK < 50 ms + streaming `chat.delta` + `fast_router.py` + UI otimista sem round-trip extra.
- [ ] **Dia 5:** Pensamento livre/opinião estruturada + `BackgroundJobPool` paralelo com locks por recurso + `ActiveJobsTray`.
- [ ] **Dia 6:** Evoluir `ClimoMascot` (olhos seguem digitação + orelhinha de áudio) + toggle de animações + filtros/busca + code-splitting leve p/ Galaxy A16 Lite.
- [ ] **Dia 7:** Login Gmail verificado + OAuth2 PKCE (Google/Microsoft/GitHub) + vínculo de repositórios GitHub.
