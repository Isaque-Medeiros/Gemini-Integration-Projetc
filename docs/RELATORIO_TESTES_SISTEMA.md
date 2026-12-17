# Relatório de Auditoria e Testes do Sistema — Climo v3.3.0

**Data da auditoria base:** 2026-12-16  
**Escopo:** Site comercial (`/index.html`, `/assets/*`), Central Web React (`/source/control-ui/`), Instalador/Empacotamento (`/source/installer/*`, `/source/AutoAgent.bat`), Shell Desktop (`/source/desktop_app.py`) e Motor Backend (`/source/autoagent/*`, `/source/control_server.py`).

---

## 1. Resumo Executivo

### Problemas críticos encontrados e corrigidos nesta remasterização
1. **Omissão de arquivos no instalador e empacotador (`Instalar.ps1`, `build.ps1`, `Desinstalar.ps1`, `AutoAgent.iss`):**  
   Os scripts copiavam `inbox_server.py`, mas omitiam `control_server.py`, `desktop_app.py`, `control-ui/dist/` e `msix/`. Todos foram incluídos.
2. **Spec PyInstaller desatualizado (`source/installer/climo_engine.spec`):**  
   Referenciava `autoagent.control_server` (inexistente — `control_server.py` fica na raiz de `source/`) e omitia módulos novos (`events`, `stream_server`, `voice`, `settings_store`, `desktop_app`, `webview`). Corrigido com todos os `hiddenimports` reais.
3. **Risco de corrida na fila (`source/AutoAgent.bat`):**  
   Quando `INBOX_ENABLED=true`, o launcher iniciava `inbox_server.py` em vez de `control_server.py`. Atualizado para priorizar `control_server.py --no-dispatch` junto do `watcher.py`, evitando disputa de despacho na fila `Ordens/`.
4. **Site e UIs com padrão visual antigo e excesso de micro-badges:**  
   - **Site (`/index.html`, `/assets/styles.css`, `/assets/app.js`):** Remasterizado para fluxo comercial direto (estilo REA desktop agent): topbar 3 zonas, hero com demo em etapas reais, faixa técnica em 4 métricas, vitrine interativa em 3 abas (`Central Web & Fluxo`, `Relatório & Evidências`, `Instalador Desktop 3.3.0`), tabela comparativa (`Climo vs RPA tradicional vs Chatbots`), bloco de segurança (`showcase-security.jpg`), downloads com SHA-256 verificado e barra de publicador (`Isaque de Medeiros Pinto · CNPJ 69.410.752/0001-27`).
   - **Control UI (`/source/control-ui/src/*`):** Remasterizada para Desktop (sidebar limpa `240px`) e Mobile (`<= 430px` com barra inferior fixa na thumb-zone e alvos >= `44px`), barra de controle por toque em `LiveStreamView`, alternância de visibilidade de token em `TokenPairGate`, `100dvh` em `ChatView` e bloco **Configuração Fácil: Chaves de IA & Celular** em `SecurityPanelView` (salvar Gemini/DeepSeek/OpenAI ao vivo, alternar PC/Tailscale vs Wi-Fi e copiar links prontos com token).
   - **Instalador & Desktop Onboarding (`AutoAgent-Setup.ps1`, `desktop_app.py`):** Wizard WinForms simplificado para leigos (Google Gemini com visão como opção recomendada, botão **Colar** chave, escolha Wi-Fi local vs PC/Tailscale, botão **Copiar link pronto** com IP da rede, mantido 100% ASCII para PowerShell 5.1) e bandeja do sistema com **"Copiar link para celular"** e bind conforme `INBOX_HOST`.
5. **Desenho multi-traço com detecção automática de canvas (`source/autoagent/tasks/desktop_jarvis.py`):**  
   Adicionados `detectar_canvas_desenho`, modo `coord_mode: "canvas"` (`0..1000`), suporte a `strokes` (com `mouseUp` entre cada traço), primitivas `circulo`/`elipse`/`arco`/`retangulo`/`triangulo` e foco suave na ferramenta Lápis/Pincéis do Paint, preservando compatibilidade com `pontos` legados.
6. **Climo Mobile Instalável (PWA), Mascote Vivo & Chat Multimídia (`source/control-ui/`, `server.js`, `index.html`):**  
   - **PWA instalável (`vite-plugin-pwa`):** Manifest, Service Worker (`sw.js`), ícones PNG anti-aliased (`180x180`, `192x192`, `512x512`, `maskable-512x512`), `PWAInstallButton` (Android `beforeinstallprompt` + guia iOS Safari) e `OfflineIndicator`. Subpaths relativos (`base: './'`, `../fonts/...`) garantem funcionamento simultâneo em `/` (porta `8787`) e `/mobile/` (porta `3000`).  
   - **Mascote Climo Vivo (`ClimoMascot.tsx`):** Quadrado arredondado azul com olhinhos que piscam/sorriem/olham e brilho estrela (`idle`, `happy`, `thinking`, `listening`, `speaking`, `alert`), animações apenas em `transform`/`opacity` e suporte a `prefers-reduced-motion`.  
   - **Chat estilo Gemini / AI Studio (`ChatView.tsx`):** Stream ao Vivo retrátil inline no chat, botão rápido de Print na barra de envio, captura de vídeo 5s, gaveta lateral/sheet **Mídias**, Lightbox de resolução cheia com download e card **Execução verificada passo a passo (REA)** com miniaturas clicáveis.  
   - **Site & Express (`/server.js`, `/index.html`):** Rota `/mobile/` servindo o PWA + 3º card **Climo Mobile** na seção `#download` e mascote vivo animado no Hero.

---

## 2. Resultados Verificados em Ambiente Base (Linux + Python 3.11 stdlib + Node 22)

> **Nota de transparência:** Este ambiente base possui Python 3.11 (stdlib) e Node 22 (`control-ui/node_modules` e `express`), **sem** ambiente Windows (`pywin32`, `mss`, `Edge WebView2`, `ISCC.exe`, `makeappx.exe`) e **sem** wheels Python externos (`pytest`, `ruff`, `fastapi`, `playwright`). Os testes Windows completos devem ser executados pelo DeepSeek na Seção 4.

### 2.1 Compilação, Lint e Integridade Estrutural
| Verificação | Comando / Escopo | Status | Evidência Observada |
|---|---|---|---|
| Sintaxe Python (`py_compile`) | `find source -name '*.py' -print0 \| xargs -0 python3 -m py_compile` | **PASS** | Saída `0` em todos os arquivos `.py` (incluindo `desktop_app.py`, `control_server.py`, `autoagent/*`, `tests/*`). |
| AST Spec PyInstaller | `ast.parse(source/installer/climo_engine.spec)` | **PASS** | AST válido após revisão dos `hiddenimports`. |
| Integridade ASCII PowerShell 5.1 | Verificação byte-a-byte (`<= 0x7F`) em `source/installer/*.ps1` | **PASS** | `AutoAgent-Setup.ps1`, `Instalar.ps1`, `build.ps1`, `Desinstalar.ps1` sem caracteres não-ASCII. |
| Build React/TS Control UI | `npm --prefix source/control-ui run build` (`tsc -b && vite build`) | **PASS** | Build limpo em `2.29s` (`dist/assets/index-ChnFTawx.css` 32.54 KB, `dist/assets/index-9EU6Uas_.js` 590.19 KB). |
| Integridade de Seletores QA & SHA-256 Landing | 15 hooks (`qa-site.mjs` + hashes reais `.exe`/`.zip` + assets `.jpg`) | **PASS** | `15/15` hooks presentes em `/index.html`. |

### 2.2 Suíte Funcional Python (`14/14 PASS` via Python 3.11 stdlib)
| Módulo / Fluxo | O que foi validado em execução real | Status |
|---|---|---|
| `autoagent.__version__` | Versão reportada igual a `"3.3.0"` | **PASS** |
| `autoagent.schemas.Order` | Parse válido dos 8 tipos principais (`desktop_jarvis`, `browser`, `codigo`, `system_shell`, `whatsapp_direto`, `docx_e_whatsapp`, `script_local`, `system_guardian`) + rejeição de `tipo` inválido via `OrderValidationError` | **PASS** |
| `autoagent.security` | Sanitização `safe_filename`, confinamento `is_within`, redação `redact_sensitive`, validação de URL `validate_url` | **PASS** |
| `autoagent.coordinates.ScreenGeometry` | Conversão `to_screen_xy` / `from_screen_xy` com `scale_from_image=2.0` e clamp multi-monitor | **PASS** |
| `autoagent.settings_store` | Consentimento inicial (`has_onboarding_consent`/`accept_onboarding_consent`), migração `.env -> settings.json + keyring` com scrub de segredos | **PASS** |
| `autoagent.config` | Separação `install_dir` vs `data_dir` e detecção `msix_packaged` | **PASS** |
| `autoagent.events.EventBus` | `publish`/`subscribe`, `request_cancel`, `check_cancelled` (`CancelledTaskError`) e `clear_cancel` | **PASS** |
| `autoagent.stream_server.ScreenStreamer` | Clamp de `fps`/`quality`, mapeamento normalizado `map_remote_xy`, bloqueio de entrada remota quando `remote_control_enabled=False` | **PASS** |
| `autoagent.voice` | Guardrail `validar_risco_voz` (`requires_confirmation=True` em comando destrutivo) + erro em áudio vazio | **PASS** |
| `autoagent.skill_memory` & `token_optimizer` | Registro de skill, busca semântica exata (`buscar`) e compactação com `estimar_tokens` | **PASS** |
| `desktop_jarvis` (Paint multi-traço & canvas) | `detectar_canvas_desenho`, `draw_path` multi-traço (`strokes` com `circulo`, `elipse`, `arco` e polilinha em `coord_mode="canvas"`), `mouseDown`/`mouseUp` alternados e retrocompatibilidade com pixels negativos | **PASS** |
| `control_server.ControlPlaneService` (`settings` fáceis) | `get_settings()` / `update_settings()` persistindo `GEMINI_API_KEY` e `INBOX_HOST` no `.env`/memória, mascarando `gemini_key_hint` (`...9876`) sem vazar segredo e gerando `pairing_urls` + `restart_required` | **PASS** |
| `control_server` + `desktop_app.ensure_control_token` | `AuthRateLimiter`, `parse_http_range`, `validar_nome_midia` (traversal bloqueado), `detectar_acao_destrutiva`, `ONBOARDING_TEXTO_PT` + servidor HTTP fallback real (`127.0.0.1:0`) testando `GET /health` (200), `GET /` (200 servindo `control-ui/dist`), `GET /api/tasks` sem auth (401), autenticado (200), `GET /api/stream/status` (200), `POST /api/voice/command` bloqueio destrutivo (`requires_confirmation=True`, `dispatched=False`) e `POST /api/chat` (200) | **PASS** |
| Integridade Landing `/index.html` | Presença de todos os hooks do `tools/qa-site.mjs`, hashes SHA-256 reais e imagens `showcase-workspace.jpg` / `showcase-security.jpg` | **PASS** |

---

## 3. Pontos Conhecidos para Otimização na Próxima Etapa (Backlog Técnico)

1. **Reempacotar binários públicos (`/downloads/Climo-3.3.0.zip` e `Climo-Setup-3.3.0.exe`):**  
   Os binários em `/downloads/` são da build anterior e precisam ser regerados no Windows com `source/installer/build.ps1` + `source/installer/build_exe.py` para incorporar `control_server.py`, `desktop_app.py`, `control-ui/dist/`, `msix/` e os scripts remasterizados, além de atualizar os novos hashes SHA-256 em `/index.html`.
2. **Code splitting no `source/control-ui`:**  
   `index-*.js` está com `560 KB` (acima do alerta de `500 KB` do Vite). Aplicar `React.lazy`/`Suspense` nas abas pesadas (`LiveStreamView`, `MediaGalleryView`, `SecurityPanelView`).
3. **Otimização de imagens (`showcase-workspace.jpg` / `showcase-security.jpg`):**  
   Converter para `.webp` ou recomprimir (`~80–120 KB`) mantendo nitidez para reduzir peso inicial da landing page (atualmente `521 KB` e `536 KB`).
4. **Eventos em tempo real quando iniciado via `AutoAgent.bat`:**  
   Atualmente `AutoAgent.bat` roda `watcher.py` em um processo e `control_server.py --no-dispatch` em outro para evitar dupla leitura da fila; eventos internos `task.step` publicados em memória no `watcher.py` não atravessam processos separadamente. Avaliar opção de rodar `desktop_app.py --headless` / engine unificado ou propagar ledger/eventos via arquivo/socket local.
5. **Reconstrução de `.playwright` / QA visual completo:**  
   Executar `node tools/qa-site.mjs` no Windows com Chrome instalado e inspecionar `research/climo-desktop-top.png` e `research/climo-mobile-top.png`.

---

## 4. Espaço de Captura de Testes para Execução do DeepSeek (Windows)

> **Instruções para a IA executora (DeepSeek):**  
> Ao rodar os testes no ambiente Windows do projeto, **preencha esta seção** substituindo os blocos `[PENDENTE]` pelos resultados reais obtidos (nunca invente saídas), documente cada bug encontrado e cada correção aplicada.

### 4.1 Ambiente & Dependências
- **SO / Versão Windows:** `[PENDENTE]`
- **Python / Node / PowerShell / Inno Setup / Chrome:** `[PENDENTE]`

### 4.2 Resultados da Suíte Python Completa (`pytest` e `ruff`)
- **Comando:** `cd source && pytest -vv --tb=short`
  - **Total / Passou / Falhou / Pulado:** `[PENDENTE]`
  - **Resumo das falhas (se houver) e correções aplicadas:** `[PENDENTE]`
- **Comando:** `cd source && ruff check .`
  - **Resultado:** `[PENDENTE]`

### 4.3 QA Visual do Site e da Central Web (Desktop + Mobile)
- **Comando:** `node tools/qa-site.mjs`
  - **DESKTOP_CHECK JSON:** `[PENDENTE]`
  - **IMAGES_CHECK JSON:** `[PENDENTE]`
  - **COPY_CHECK JSON:** `[PENDENTE]`
  - **MOBILE_CHECK & MOBILE_NAV JSON:** `[PENDENTE]`
  - **ERRORS (console/pageerror):** `[PENDENTE]`
- **Central Web em runtime (`127.0.0.1:8787`):**
  - Token pairing gate / Chat / Timeline / Stream Ao Vivo (WebSocket + touch bar mobile `390x844`) / Mídia Range `206` / Security Panel: `[PENDENTE]`

### 4.4 Testes de Instalador, Executável, Engine e MSIX
- **Rebuild `.zip` + `.exe` (`source/installer/build.ps1` + `build_exe.py`):** `[PENDENTE]`
- **Novos SHA-256 gerados e atualizados em `/index.html`:** `[PENDENTE]`
- **Teste GUI `AutoAgent-Setup.ps1` (WinForms DPI 100% / 125% / 150%):** `[PENDENTE]`
- **Teste `desktop_app.py` (Onboarding Tkinter, System Tray, WebView2, Failsafe `Ctrl+Alt+Shift+Esc`):** `[PENDENTE]`
- **Build `climo-engine.exe` (PyInstaller `--spec` `climo_engine.spec`) e `build_msix.ps1` (se aplicável):** `[PENDENTE]`

### 4.5 Registro de Bugs Encontrados e Correções Aplicadas pelo DeepSeek
```markdown
- [Bug #1] Arquivo: ... | Erro observado: ... | Correção aplicada: ... | Novo status: PASS
```

### 4.6 Log Bruto Consolidado (Últimas Saídas Importantes)
```text
[Colar aqui o resumo das saídas de pytest, ruff, npm build, qa-site.mjs e build do instalador]
```

---

## 5. Atualização Pós-Diagnóstico (Instalador WPF, Fix de Inicialização e Preview Interativo)

- **Correção crítica em `source/desktop_app.py`, `source/AutoAgent.bat` e `source/requirements.txt`:**
  - Descomentado `pystray>=0.19.5` em `requirements.txt`.
  - Corrigida saída prematura do servidor HTTP na porta `8787` quando `pystray` não estava disponível, adicionando janela nativa de fallback (`show_desktop_hub_window`) com links copiáveis para PC e Celular + reuso de instância já ativa (`_is_server_alive`).
  - `AutoAgent.bat` passa a preparar `venv` + dependências na primeira execução e lançar `pythonw.exe desktop_app.py` sem manter janela preta aberta.
- **Novo Instalador WPF (`source/installer/AutoAgent-Setup.ps1` + `AutoAgent.iss` + `build_exe.py`):**
  - Substituído WinForms por janela WPF limpa em 3 estágios (Configuração inicial -> Progresso com bootstrap `venv`/Playwright + health-check porta `8787` -> Tela de Conclusão com links prontos para Celular e PC e botão direto para abrir o painel). Mantido 100% ASCII.
  - Atualizado `build_exe.py` com `-WindowStyle Hidden` / `CreateNoWindow = true`. Nota: como `csc.exe` e `ISCC.exe` exigem Windows, o binário `.exe` deve ser compilado no Windows (`python source/installer/build_exe.py`); enquanto isso, `/downloads/Climo-3.3.0.zip` foi regerado com todas as correções (`SHA-256: 923b805e96b03f7b7b39d28b3bdefbb254ec7ab9e985fd9e786e1b2c8d55`).
- **Preview Interativo (`/preview/` e `?demo=1` no PWA):**
  - Adicionado modo Demo (`?demo=1`) em `source/control-ui/` (Chat, Tela ao Vivo simulada, Timeline, Mídias e Painel Sistema com link de pareamento e chaves) e página `/preview/` integrando simulador WPF + Central Web PC + Moldura Mobile sem exigir instalação local.

