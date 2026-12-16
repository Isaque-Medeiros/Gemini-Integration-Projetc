# Prompt Completo para o DeepSeek — Auditoria, Execução Total de Testes, Correções e Captura de Resultados (Climo v3.3.0)

Copie e cole integralmente o prompt abaixo no DeepSeek (com acesso ao repositório local no Windows) para que ele execute toda a bateria real de testes, corrija eventuais falhas, gere os novos binários e grave tudo em `/docs/RELATORIO_TESTES_SISTEMA.md` para a etapa final de ajuste e remasterização.

---

```text
Você é o engenheiro sênior responsável pela validação completa, correção de defeitos e preparação final de release do projeto **Climo v3.3.0** (Auto Agent para Windows).

Antes de alterar qualquer arquivo, leia com atenção:
1. `docs/RELATORIO_TESTES_SISTEMA.md` (já contém os resultados base verificados em Linux e os campos `[PENDENTE]` que você deve preencher com dados reais do Windows).
2. `docs/PLANO_EVOLUCAO_CLIMO.md`, `source/control_server.py`, `source/desktop_app.py`, `source/AutoAgent.bat`.
3. `source/installer/AutoAgent-Setup.ps1`, `source/installer/Instalar.ps1`, `source/installer/build.ps1`, `source/installer/AutoAgent.iss`, `source/installer/climo_engine.spec`, `source/installer/build_exe.py`.
4. `index.html`, `assets/styles.css`, `assets/app.js`, `tools/qa-site.mjs` e `source/control-ui/src/*`.

## Contexto do que já foi remasterizado (não reverter o design)
- O site comercial (`/index.html`, `/assets/styles.css`, `/assets/app.js`) foi remasterizado em padrão comercial direto (estilo REA), mantendo os hooks usados por `tools/qa-site.mjs` e imagens novas (`/assets/showcase-workspace.jpg`, `/assets/showcase-security.jpg`).
- A Central Web (`/source/control-ui/src/*`) foi remasterizada para Desktop (sidebar 240px) e Mobile (`<=430px` com barra inferior fixa thumb-zone, botões >=44px, Touch Control Bar no LiveStream e `100dvh` no chat) e já compilada em `source/control-ui/dist`.
- Os scripts do instalador foram corrigidos para incluir `control_server.py`, `desktop_app.py`, `control-ui/dist/` e `msix/`. **IMPORTANTE:** todos os `.ps1` em `source/installer/` DEVEM permanecer 100% ASCII (bytes `<= 0x7F`, sem acentos literais sem BOM) porque o PowerShell 5.1 lê arquivos sem BOM como Windows-1252.
- `source/AutoAgent.bat` foi ajustado para lançar `control_server.py --no-dispatch` quando `INBOX_ENABLED=true` para não disputar a pasta `Ordens/` com `watcher.py`.

## Suas 6 Missões Obrigatórias (em ordem)

### Missão 1 — Instalar/Validar Ambiente Windows e Rodar Toda a Suíte Python
Execute em `source/`:
1. Verifique versões: `python --version`, `node -v`, `powershell -NoProfile -Command "$PSVersionTable.PSVersion"`.
2. Instale dependências e dev tools em venv se necessário (`pip install -r requirements.txt` + `pytest`, `ruff`, `fastapi`, `uvicorn`, `httpx`, `websockets`, `pillow`, `mss`, `pyinstaller`, etc.).
3. Execute `python -m ruff check .` e `pytest -vv --tb=short` em `source/`.
4. Corrija QUALQUER falha real encontrada nos testes ou avisos críticos de lint sem quebrar contratos da API REST/WebSocket nem a UI. Re-execute `pytest -vv` até atingir 100% PASS (ou justificar explicitamente testes dependentes de hardware/credencial externa).

### Missão 2 — Auditar e Melhorar Pontos Arquiteturais Pendentes
Analise e proponha/implemente melhorias seguras nestes pontos específicos:
1. **Sincronização de eventos entre `watcher.py` e `control_server.py` no `AutoAgent.bat`:**  
   Quando `AutoAgent.bat` roda `watcher.py` + `control_server.py --no-dispatch` em processos separados, eventos `task.step` e `shield.changed` emitidos pelo `EventBus` em memória do `watcher.py` não chegam automaticamente ao WebSocket `/ws/events` do `control_server.py`. Avalie e implemente a melhor solução segura (ex.: endpoint unificado opcional via `desktop_app.py --headless --server` ou canal leve de replay de ledger/JSONL para o `EventBus` do `control_server.py`) e escreva teste unitário cobrindo isso.
2. **Code splitting no `source/control-ui`:**  
   O bundle principal (`dist/assets/index-*.js`) está com ~560 KB (acima do alerta de 500 KB do Vite). Aplique `React.lazy` + `Suspense` para carregar `LiveStreamView`, `MediaGalleryView`, `SecurityPanelView` e `TimelineView` sob demanda, verifique `npm --prefix source/control-ui run build` sem warnings de chunk >500 KB e mantenha o design atual intacto.
3. **Compressão / WebP das imagens da Landing (`assets/showcase-workspace.jpg` e `assets/showcase-security.jpg`):**  
   Otimize os arquivos (ou gere `.webp` mantendo fallback/referência limpa em `index.html`) para ficarem abaixo de ~140 KB cada sem perda visual, preservando `gallery-card` / QA hooks.
4. **Hardening de `control_server.py`, `stream_server.py`, `voice.py` e `desktop_app.py`:**  
   Revise concorrência, timeouts, tratamento de desconexão WebSocket, CORS/origens locais, falha elegante quando `aiortc` ou `pywebview` ou `faster-whisper` estiver ausente, e proteções de confirmação em ações destrutivas por chat/voz.

### Missão 3 — QA Visual Real do Site e da Central Web (Desktop + Mobile)
1. Garanta que Playwright esteja disponível em `tools/_pw` ou execute `node tools/qa-site.mjs` no Windows com Chrome.
2. Inspecione visualmente e reporte `DESKTOP_CHECK`, `IMAGES_CHECK`, `COPY_CHECK`, `MOBILE_CHECK`, `MOBILE_NAV` e confirme `ERRORS: []` e zero overflow horizontal (`scrollWidth <= clientWidth` em `1440px` e `390px`).
3. Suba `python source/control_server.py --host 127.0.0.1 --port 8787 --no-dispatch` com um `INBOX_TOKEN` temporário e teste manualmente/via script HTTP+Playwright:
   - Tela de pareamento (`TokenPairGate`) com mostrar/ocultar token
   - Chat + Timeline + Lista de tarefas
   - LiveStreamView no viewport Desktop (`1440x900`) e Mobile (`390x844`) validando a Touch Control Bar e toggle de controle remoto
   - Streaming HTTP Range `206 Partial Content` em `/api/media/<arquivo>`
   - SecurityPanelView (Modo Seguro, kill-switch e auditoria)

### Missão 4 — Validar Instalador WinForms, `desktop_app.py`, Rebuild do `.exe`/`.zip` e MSIX
1. Verifique em PowerShell 5.1 que TODOS os `.ps1` passam no parser PowerShell sem erro de sintaxe nem encoding (`[System.Management.Automation.Language.Parser]::ParseFile(...)`) e continuam 100% ASCII.
2. Teste visualmente `source/installer/AutoAgent-Setup.ps1` (verifique alinhamento de labels, cards, combo de provedores, botão gerar/copiar `INBOX_TOKEN`, gravação em `.env`) — corrija qualquer corte de texto em DPI 125%/150%.
3. Execute `source/installer/build.ps1` e `source/installer/build_exe.py` para regerar `downloads/Climo-3.3.0.zip` e `downloads/Climo-Setup-3.3.0.exe` contendo TODOS os novos arquivos (`control_server.py`, `desktop_app.py`, `control-ui/dist`, `msix/`).
4. Recalcule os SHA-256 reais (`Get-FileHash -Algorithm SHA256`) dos dois novos arquivos em `downloads/` e atualize `index.html` e a página se os hashes mudarem.
5. Teste a compilação de `pyinstaller --clean --noconfirm source/installer/climo_engine.spec` (se PyInstaller estiver instalado) e registre se `dist/climo-engine.exe` sobe em modo `--headless` / `/health`.

### Missão 5 — Corrigir Tudo Que Falhar e Revalidar
- Não deixe testes quebrados sem causa documentada.
- Após qualquer correção de código ou UI, re-execute `pytest -vv`, `ruff check .`, `npm --prefix source/control-ui run build` e `node tools/qa-site.mjs`.

### Missão 6 — Documentar Tudo em `docs/RELATORIO_TESTES_SISTEMA.md`
Atualize o arquivo `docs/RELATORIO_TESTES_SISTEMA.md` preenchendo TODAS as seções `4.1` a `4.6` com:
- Versões exatas do ambiente Windows;
- Números reais de testes (total, passou, falhou, pulado);
- Saídas JSON reais do `qa-site.mjs`;
- Lista exata de cada bug encontrado, arquivo modificado, diff resumido da correção e resultado após correção;
- Novos hashes SHA-256 de `Climo-Setup-3.3.0.exe` e `Climo-3.3.0.zip`;
- Recomendações finais de polimento visual/UX que você observou ao abrir as telas reais (para que eu leve este relatório de volta para o ajuste final de remasterização).

**Regra absoluta de honestidade:** só marque `[PASS]` para comandos que você realmente executou e observou saída `0`. Se algum componente opcional (ex.: `makeappx.exe`, `ISCC.exe`, `ffmpeg`, Ollama local) não estiver instalado na máquina, marque `[NÃO EXECUTADO - dependência ausente]` com o comando exato para rodar depois.
```

---

## Como usar depois que o DeepSeek terminar
1. Rode o DeepSeek no seu repositório Windows usando o prompt acima.
2. Quando ele finalizar, traga de volta o conteúdo atualizado de **`docs/RELATORIO_TESTES_SISTEMA.md`** (ou me peça para ler o arquivo atualizado no workspace).
3. Com esses logs reais de runtime Windows em mãos, faremos a **passada final de remasterização cirúrgica** no design e nos últimos detalhes de UX.
