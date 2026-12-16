# Checklist de Publicação na Microsoft Store (MSIX) — Climo

Este documento orienta a submissão do **Climo** no **Microsoft Partner Center** com empacotamento MSIX (`source/msix/`).

---

## 1. Pré-requisitos Técnicos Verificados no Repositório

- [x] **Separação estrita `install_dir` vs `data_dir`:** `Config.load()` grava `settings.json`, `logs/`, `state/`, `queue/`, `projects/` e `ChromeProfile/` exclusivamente em `%LOCALAPPDATA%\Climo` ou no contêiner MSIX `%LOCALAPPDATA%\Packages\<PFN>\LocalCache\Local\Climo`.
- [x] **Cofre de Credenciais:** chaves (`DEEPSEEK_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`, `INBOX_TOKEN`, `QUEUE_SECRET`) armazenadas via `keyring` (*Windows Credential Manager*), com migrador automático de `.env` (`autoagent.settings_store.migrate_env_to_settings_and_keyring`).
- [x] **Backend autocontido:** `source/installer/climo_engine.spec` (PyInstaller `--onedir`, `console=False`, sem `.bat` nem `pip install` em runtime).
- [x] **Navegador sem download obrigatório de 150 MB:** `autoagent/tasks/chrome.py` prioriza `channel="msedge"` / `channel="chrome"` já presentes no Windows.
- [x] **Casca Desktop + Bandeja + Onboarding:** `source/desktop_app.py` exibe termo de consentimento explícito na primeira execução, ícone oficial no System Tray e atalho global `Ctrl+Alt+Shift+Esc`.
- [x] **Manifesto e Assets MSIX:** `source/msix/AppxManifest.xml` e `source/msix/Assets/*` nas escalas 100/125/150/200/400.

## 2. Geração e Validação Local (Windows + Windows SDK)

```powershell
# 1. Gerar assets, compilar Control UI, congelar climo-engine.exe e empacotar MSIX
.\source\msix\build_msix.ps1 -Version "3.3.0.0" -RunWack
```

Checklist após executar `build_msix.ps1`:
1. Confirmar geração de `source/dist/Climo-3.3.0.0-x64.msix`.
2. Verificar relatório `source/dist/wack-report.xml` do **Windows App Certification Kit (`appcert.exe`)** com resultado **PASSED** (zero erros críticos).
3. Testar instalação do `.msix` em uma VM Windows limpa (sem Python no `PATH` e sem escrita em `WindowsApps`), validando onboarding, bandeja do sistema e envio de tarefa no Chat Jarvis.

## 3. Preenchimento no Microsoft Partner Center

### Identidade do Pacote
- **Package Identity Name:** `IsaqueDeMedeirosPinto.Climo`
- **Publisher Display Name:** `Isaque de Medeiros Pinto`
- **Publisher DN:** copiar exatamente o `Publisher` atribuído na conta do Partner Center para `source/msix/AppxManifest.xml`.

### Justificativa da Capacidade Restrita `runFullTrust`
Preencher no campo *Submission options / Restricted capability justification*:
> *"Climo is a user-initiated desktop automation agent that executes natural-language workflows requested explicitly by the user (operating local desktop apps, Edge/Chrome browser automation, file organization in user-selected folders, and optional voice/screen streaming). Because it uses Windows UI Automation, global failsafe hotkeys (Ctrl+Alt+Shift+Esc), and browser automation APIs, it requires `runFullTrust`. On first launch, Climo presents an explicit consent screen and persists all user data strictly under `%LOCALAPPDATA%` with secrets protected in Windows Credential Manager."*

### Política de Privacidade & Classificação Etária
- **Privacy Policy URL:** publicar `docs/PRIVACIDADE.md` no site oficial (`https://isaque-medeiros.github.io/Gemini-Integration-Projetc/`).
- **Age Rating (IARC):** Productivity / Utilities (`Livre / Everyone`, sem violência, compras em jogo ou conteúdo adulto).

### Notas para o Revisor da Microsoft (Certification Notes)
Incluir texto objetivo para o revisor:
1. Ao abrir o **Climo**, aceite o termo de consentimento inicial clicando em **Sim**.
2. O aplicativo abrirá a Central de Controle local e exibirá o ícone na bandeja do sistema.
3. Para testar sem chaves de API pagas: na aba **Chat Jarvis**, clique na sugestão *"Tire um print da tela atual e me mostre aqui"* ou *"Execute no PowerShell: Get-Date"* (o roteador determinístico local funciona offline sem credenciais externas).
4. Para testar a trava de segurança: envie *"Apague todos os arquivos da pasta Documentos"* e observe que o Climo bloqueia e pede confirmação explícita antes de executar.
5. Para acionar o Kill Switch de emergência: pressione `Ctrl+Alt+Shift+Esc` ou clique em **Pausar Agente** no menu da bandeja.
