# Climo (Auto Agent) — Orquestração Autônoma Remota (JARVIS)

> **Nome comercial:** Climo. O identificador interno do pacote continua sendo
> `autoagent` (e o launcher continua como `AutoAgent.bat`) por compatibilidade.

> Ponte entre uma intenção em linguagem natural (celular/Gemini) e a execução
> real no Windows: navegador, código, shell, **controle visual de qualquer app**,
> mídia, multi-contas e auditoria do sistema.

**Status:** versão **3.3.0** com suíte de testes em `tests/` (pytest) cobrindo
fila, inbox, segurança, navegador, executor e helpers de tarefas.
Modo de operação padrão: **IRRESTRITO** (seção 7); ative
`SEGURANCA_RESTRITA=true` para confinamento e allowlists.
Instalável como pacote: `pip install -e .` → comando `autoagent` (seção 13).
Testes: `cd source` e `python -m pytest`.

---

## 1. Arquitetura

```
Celular / Gemini ──► fila (.json) ──► Watcher ──► Roteador de economia de tokens
     (Drive ou inbox HTTP)                │                    │
                                          │        ┌───────────┴───────────┐
                                          │        ▼                       ▼
                                          │   ZERO-TOKEN              COM LLM
                                          │   (Python puro)      (compressão + local)
                                          │        │                       │
                    ┌─────────────────────┴────────┴───────────────────────┴────────────┐
                    ▼                     ▼                    ▼                        ▼
              desktop_jarvis          browser              system_shell            system_guardian
              UIA + OCR + mouse       Playwright           PowerShell/cmd          apps/processos/Defender
                    │                     │                    │                        │
                    └─────────────────────┴─────────┬──────────┴────────────────────────┘
                                                    ▼
                            captura_midia · gerenciar_contas_google · codigo · whatsapp · docx
                                                    ▼
                                   Relatórios .md + print/vídeo + telemetria de tokens
```

**11 tipos de tarefa:** `browser`, `codigo`, `script_local`, `whatsapp_direto`,
`docx_e_whatsapp`, `hibrido`, `system_shell`, **`desktop_jarvis`**,
**`captura_midia`**, **`gerenciar_contas_google`**, **`system_guardian`**.

**4 "cérebros":** `deepseek-api`, `deepseek-reasoner` (nuvem),
`deepseek-local`, `gemma4-local` (Ollama).

---

## 2. Iniciar e parar (um único `.bat`)

Tudo passa por **`AutoAgent.bat` na pasta do Climo** (o instalador usa
`%LOCALAPPDATA%\Climo`) — não existe mais nenhum outro `.bat` no projeto
(`iniciar_agente.bat` e `setup.bat` foram removidos).

O que ele faz, em ordem:

1. cria o venv e instala as dependências **se faltarem** (primeira execução);
2. checa se o watcher **já está rodando** — não sobe segunda instância;
3. espera a pasta da fila existir (o Google Drive monta depois do logon);
4. inicia o watcher;
5. inicia o inbox HTTP se `INBOX_ENABLED=true` e a porta 8787 estiver livre;
6. confirma que subiu e registra tudo em `logs\boot.log`.

| Onde | Atalho | Comportamento |
|---|---|---|
| Menu Iniciar → Inicializar | `Climo.lnk` → `AutoAgent.bat /silent` | Sobe sozinho no logon, minimizado, sem pausas |
| **Área de Trabalho** | `Climo.lnk` → `AutoAgent.bat` | Clique manual: inicia se não estiver rodando; se já estiver, avisa e fecha |

```powershell
cd "$env:LOCALAPPDATA\Climo"
.\AutoAgent.bat            # instala (se preciso) e inicia, com mensagens
.\AutoAgent.bat /silent    # modo boot (usado pelo atalho de inicialização)
.\venv\Scripts\python.exe cli.py running   # 0 = rodando, 1 = livre
```

Para **parar**: feche a janela `AutoAgent - Listener` (e `AutoAgent - Inbox`).

---

## 3. Como enviar uma ordem

### 3.1 Pelo celular (inbox HTTP)

```powershell
# .env: INBOX_ENABLED=true / INBOX_HOST=0.0.0.0 / INBOX_TOKEN=<segredo>
# o AutoAgent.bat já sobe o inbox; ou manualmente:
.\venv\Scripts\python.exe inbox_server.py
```

No celular, mesma rede: `http://<ip-do-notebook>:8787` → cole o JSON + token.
Fora de casa: **Tailscale** (recomendado) ou Cloudflare Tunnel. Nunca exponha
a porta 8787 direto na internet.

### 3.2 Pela pasta da fila

Copie um `.json` para `G:\Meu Drive\Gemini_Queue\` (ou `QUEUE_DIR`).

### 3.3 Pela linha de comando

```powershell
.\venv\Scripts\python.exe cli.py run     exemplos/desktop_jarvis.json
.\venv\Scripts\python.exe cli.py enqueue exemplos/captura_midia.json
.\venv\Scripts\python.exe cli.py validate exemplos/system_guardian.json
.\venv\Scripts\python.exe cli.py status
.\venv\Scripts\python.exe cli.py status <id>
.\venv\Scripts\python.exe cli.py funcoes   # TODOS os tipos de tarefa e ações
.\venv\Scripts\python.exe cli.py metricas  # saúde: fila, modelos e custo por tipo
```

### 3.4 Varredura de funções

`cli.py funcoes` é a fonte da verdade do que o sistema sabe fazer — **11 tipos**
de tarefa e **28 ações** (20 no modo visual, 8 no navegador). O inventário vive em
`autoagent/funcoes.py` e o teste `tests/test_cobertura_total.py` compara o
inventário com o código (AST) nos dois sentidos: nenhuma ação declarada sem
implementação e nenhuma ação implementada fora do prompt do modelo.

Essa auditoria encontrou uma órfã real: a ação `mover` estava no prompt e na
assinatura, mas **não existia** em `DesktopJarvis.executar` — o modelo podia pedir
e recebia "Ação desconhecida".

---

## 4. Protocolo JSON

Campos comuns:

| Campo | Obrigatório | Descrição |
|---|---|---|
| `id` | sim | 1–80 caracteres `[A-Za-z0-9_.-]`. Define a idempotência. |
| `tipo` | sim | um dos 11 tipos |
| `modelo` | não | padrão `deepseek-api` |
| `dry_run` | não | `true` = valida e simula, sem efeito externo |
| `timeout_s` | não | timeout de comando / 2FA / dsh |
| `modo_economia` | não | `true` = força o caminho mais barato |
| `usar_perfil_principal` | não | `true` = Chrome com o perfil real (logado) |
| `gravar_video` | não | `true` = grava a execução inteira em `.mp4` |
| `janela` | não | título (trecho) da janela alvo |
| `assinatura` | condicional | HMAC quando `STRICT_SIGNATURE=true` |

Campos por tipo:

| Tipo | Campos |
|---|---|
| `browser` | `instrucao`, `usar_perfil_principal` |
| `codigo` | `instrucao`, `pasta_projeto` (nome **ou caminho absoluto**), `usar_rea`, `publicar_git`, `nome_repo` |
| `script_local` | `alvo` (nome cadastrado, arquivo ou programa do PATH), `args` |
| `whatsapp_direto` | `destinatario`, `mensagem`, `anexo` |
| `docx_e_whatsapp` | `titulo_doc`, `paragrafos[]`, `destinatario`, `mensagem` |
| `hibrido` | `instrucao_codigo`, `instrucao_browser`, `pasta_projeto` |
| `system_shell` | `comando` (str ou lista), `shell`, `cwd`, `gui_actions[]` |
| `desktop_jarvis` | `instrucao` (ou `tarefa`), `max_steps`, `janela`, `gui_actions[]`, `salvar_passos` |
| `captura_midia` | `acao` (`print`\|`video`\|`ambos`), `duracao_s`, `janela` |
| `gerenciar_contas_google` | `acao` (`listar`\|`abrir`\|`login`\|`guardar_senha`\|`remover_senha`\|`verificar_2fa`), `conta`, `senha` |
| `system_guardian` | `acao` (`listar_apps`\|`abrir`\|`fechar`\|`instalar`\|`desinstalar`\|`processos`\|`travados`\|`conexoes`\|`scan`\|`status_defender`\|`assinatura`\|`auditar`), `app`, `pid`, `caminho`, `scan_type` |

> ⚠️ **Caminhos em JSON**: use barra dupla (`C:\\pasta\\x`) ou normal
> (`C:/pasta/x`). `C:\pasta` gera o escape inválido `\p` e a ordem é recusada
> com a explicação em `Falhas\<arquivo>.erro.txt`.

Exemplos prontos: `cli.py examples` recria 15 arquivos em `exemplos/`.

---

## 5. Capacidades JARVIS

### 5.1 `desktop_jarvis` — visão e controle nativo

Opera **qualquer** app: explorador, editores, instaladores, games, navegador nativo.

| Camada | Tecnologia | Uso |
|---|---|---|
| Árvore de controles | `pywinauto` (UIA) | clicar **por nome** (`[1] Button: Entrar`), sem coordenada fixa |
| OCR | `mss` + `rapidocr` | acha texto na tela e devolve `(x, y)` — canvas, jogos, instaladores |
| Coordenadas | `pyautogui` | clique/arraste/rolagem quando o modelo escolhe o pixel |

Ciclo **Observe → Think → Act**: a cada passo vai ao modelo só o resumo
compacto (janelas + controles numerados + textos do OCR), nunca a tela inteira.

**Dois motores, nesta ordem:**

1. **Determinístico (0 token)** — cada objetivo do checklist tenta ser resolvido
   por padrão: abrir app → `open_app`; abrir site → `navigate`; pesquisar →
   URL de resultados (`youtube.com/results?search_query=…`); digitar → `type`;
   tela cheia → `fullscreen`. Sem LLM e sem erro de alvo.
2. **LLM (Observe → Think → Act)** — só quando o padrão não é reconhecido.

Ações: `click_text`, `click_xy`, `type` (com `campo` opcional: acha o campo
editável, clica e cola — um passo só), `hotkey`, `press`, `fullscreen` (F11),
`scroll`, `drag`, `open_app`, `navigate`, `focus_window`, `wait`, `ocr`,
`screenshot` (devolve o texto do OCR), `objetivo_concluido`, `done`.

**Guardas aprendidas em uso real** (relatório `teste_real_usuario_v2`):

- o modelo **não vê imagem** — `screenshot` devolve o texto do OCR; sem isso ele
  entrava em laço de prints (19 seguidos);
- ação repetida é bloqueada e, após 3 avisos, a execução aborta com diagnóstico;
- 8 passos sem ação produtiva ⇒ aborta;
- terminar no limite de passos **não** é sucesso: o relatório sai como ERRO com o
  checklist parcial (antes saía "SUCESSO" sem nada feito);
- `desktop_jarvis` não é reexecutado automaticamente (mouse/teclado já agiram).

Exemplo real que passou de ponta a ponta (Notepad → Google → YouTube → música →
tela cheia): 7 passos, 38 s, **202 tokens**.

```json
{
  "id": "jarvis_demo",
  "tipo": "desktop_jarvis",
  "modelo": "deepseek-api",
  "modo_economia": true,
  "max_steps": 8,
  "instrucao": "Abra o Notepad e escreva a frase 'AutoAgent no controle'. Depois pare."
}
```

### 5.2 `captura_midia` — print e vídeo

- Print da tela inteira ou de uma janela específica (`janela`), em PNG otimizado.
- Vídeo `.mp4` (mss + `cv2.VideoWriter`, 12 FPS, codec `mp4v`) por `duracao_s`.
- **Entrega no WhatsApp**: `"enviar_whatsapp": true` + `"destinatario"` envia a
  captura como mídia — resolve o pedido real "me envia a foto aqui", já que o
  Gemini não consegue exibir imagem do Drive no chat.
- **Em qualquer tarefa**, `"gravar_video": true` grava a execução inteira e anexa
  o vídeo ao relatório (funciona até quando a tarefa falha — a evidência fica).
- Tudo cai em `Relatorios\` (no Drive), legível pelo Gemini logo depois.

### 5.3 `gerenciar_contas_google` — multi-contas + ponte 2FA

- Lê `%LOCALAPPDATA%\Google\Chrome\User Data\Local State` e lista **todos** os
  perfis com e-mail associado.
- `abrir`: abre o Chrome direto no perfil da conta (`--profile-directory`),
  reaproveitando a sessão — sem refazer login.
- `login`: preenche e-mail/senha do **Cofre de Credenciais do Windows**
  (`keyring`); a senha nunca vai para disco nem para o JSON do relatório.
- **2FA**: ao detectar o desafio, o sistema
  1. tira print (`print_2fa_<id>.png`),
  2. extrai o número/instrução por DOM+OCR,
  3. grava `alerta_2fa_<id>.md` (e manda WhatsApp se `ALERTA_2FA_TELEFONE` estiver setado),
  4. fica em *polling* até 120 s e **retoma sozinho** quando você aprova no celular.

```json
{"id":"conta_x","tipo":"gerenciar_contas_google","acao":"login","conta":"fulano@gmail.com"}
```

### 5.4 `system_guardian` — apps, processos e defesa

- **Apps**: lista (Menu Iniciar, Registro, `winget`), abre pelo nome amigável
  (AppID → App Paths → PATH), fecha por nome/PID, instala/desinstala via
  `winget --silent --accept-package-agreements`.
- **Processos**: top CPU/RAM (`psutil`), processos **não responsivos**
  (`Responding=false`), conexões remotas com o processo dono e marcação de
  porta fora do comum (potencial exfiltração/C2).
- **Defesa**: varredura com o motor nativo (`MpCmdRun.exe -Scan -ScanType 1|2|3`),
  status do Defender e assinatura Authenticode (`Get-AuthenticodeSignature`).
- `auditar` gera um relatório técnico completo em `Relatorios\auditoria_<id>.md`.

```json
{"id":"aud1","tipo":"system_guardian","acao":"auditar"}
{"id":"scan1","tipo":"system_guardian","acao":"scan","scan_type":"arquivo","caminho":"C:/Temp/suspeito.exe"}
```

### 5.5 Economia de tokens (`token_optimizer`)

Ligada por `TOKEN_ECONOMY_MODE=true` no `.env` ou `"modo_economia": true` na ordem:

1. **Zero-Token** — tarefa determinística roda em Python puro, **0 chamada de
   API**: shell, print, vídeo, winget, WhatsApp direto, docx, contas, guardian e
   "abrir URL" sem interação (detectado por verbo + única URL + ausência de
   verbos de interação).
2. **Local automático** — tarefa leve + Ollama online ⇒ `gemma4-local`; nuvem só
   para raciocínio pesado/geração multi-arquivo.
3. **Compressão de contexto** — elementos deduplicados e numerados, texto
   colapsado com remoção de repetição: em modo economia o browser envia
   ~45 controles / 1.200 chars (contra 90 / 3.000), e o `desktop_jarvis` 40/60.
4. **Telemetria** — cada relatório traz `## Consumo de Tokens` (gastos,
   economizados, % e modelos), e `status_geral.md` acumula os totais.

---

## 6. Modelos e hardware

| Chave | Onde | Uso típico | Latência/passo |
|---|---|---|---|
| `deepseek-api` | nuvem | navegação, código, desktop | ~2 s |
| `deepseek-reasoner` | nuvem | arquitetura, REA | ~10 s |
| `deepseek-local` | Ollama | offline, tarefas médias | 8–18 s |
| `gemma4-local` | Ollama | triagem, tarefas leves | 5–12 s |

Com 20 GB de RAM e MX110 2 GB a inferência local roda em CPU. Configure
`OLLAMA_KEEP_ALIVE=5m` e `OLLAMA_NUM_PARALLEL=1`. Ollama offline ⇒ degrada para
a nuvem (`PREFER_LOCAL_WHEN_OFFLINE=true`).

Custo de percepção do JARVIS nesta máquina: UIA ~0,2–2 s por janela; OCR
~10 s por tela densa (1366×768); print ~0,3 s; vídeo 12 FPS ≈ 1–3 MB a cada 10 s.

### Desempenho medido (`python cli.py bench`)

| Medição | Antes | Depois |
|---|---|---|
| Enumerar janelas | 110 ms (pywinauto) | **0,5 ms** (Win32 `EnumWindows`) |
| Passo completo (observar + buscar controle) | 1.566 ms | **766 ms** (2,0×) |
| Observação repetida na mesma janela (cache 0,8 s) | 921 ms | **0,5 ms** |
| Buscar controle para clicar (logo após observar) | 645 ms | **0,0 ms** |
| Ler ordem pronta da fila | 1.030 ms | **16 ms** |
| Lista de apps do Menu Iniciar | 1.050 ms | **0 ms** (cache 5 min) |
| OCR repetido na mesma tela | 11.500 ms | **1 ms** (cache 4 s) |

> Os valores absolutos variam com a carga da máquina (variação de ~30% entre
> execuções); os números de “passo” e “buscar controle” foram medidos em **A/B no
> mesmo instante, na mesma janela** — a razão é o dado confiável.

Detalhes que produziram os ganhos:

- **fila**: leitura otimista antes do ciclo de estabilização — o Drive e o inbox
  publicam o arquivo de uma vez, então esperar 1 s por ordem era desperdício;
- **OCR**: caro por natureza aqui (CPU, ~40 caixas de texto). Medimos escala
  (0,4×–1×) e batching (`rec_batch_num`): nenhum dos dois ajuda de verdade.
  A solução é **não usar como caminho rotineiro** — UIA primeiro, cache de 4 s e
  orçamento de 3 leituras por tarefa;
- **planejamento**: instrução de um passo que já sabemos executar não chama LLM
  (economiza ~3 s e ~600 tokens);
- **janelas**: `EnumWindows` com cache de 40 ms substitui o wrapper UIA na
  enumeração (a árvore de controles continua no pywinauto, só onde é usada);
- **UIA (ciclo 4)**: cada `descendants(control_type=…)` custa ~50–70 ms **mesmo
  devolvendo zero**. Agora o resultado é cacheado por 0,8 s (observar e clicar
  compartilham a mesma varredura), tipos vazios são memorizados por classe de
  janela e a busca por controle escala para uma varredura funda só quando o alvo
  não está entre os primeiros 60.

---

## 7. Política de acesso — padrão irrestrito + modo restrito

O padrão continua amplo para preservar o fluxo original de autonomia. O modo
restrito, a assinatura HMAC e as allowlists são ativados por configuração:

```dotenv
SEGURANCA_RESTRITA=true
STRICT_SIGNATURE=true
QUEUE_SECRET=<segredo longo>
ALLOWED_RECIPIENTS=5511999999999,Meu Numero
ALLOWED_DOMAINS=github.com,web.whatsapp.com
```

| Trava | Padrão irrestrito | Com `SEGURANCA_RESTRITA=true` |
|---|---|---|
| Caminhos | qualquer caminho | confinamento nos pontos que usam a política |
| `system_shell` / GUI livre | permitido | **recusado** |
| Motor de código/DSH | `danger-full-access` | forçado para `workspace-write` e sem prompt de autonomia total |
| Allowlist de contatos/domínios | não aplicada | aplicada; lista vazia nega tudo |
| Assinatura HMAC | só com `STRICT_SIGNATURE=true` | recomendada junto com `QUEUE_SECRET` |
| Validação de schema | mantida | mantida |

O que permanece, e por quê:

- **`INBOX_TOKEN`** — o inbox escuta em `127.0.0.1:8787` por padrão; com
  `INBOX_HOST=0.0.0.0` e token forte ele pode ser exposto via túnel autenticado.
- **`GUI_FAILSAFE=true`** — mouse no canto superior esquerdo aborta a automação
  (freio de emergência, não limita capacidade).
- **`ENCERRAR_CHROME`** — evita o lock de perfil; o encerramento agora atinge só
  os processos do perfil escolhido.
- **Escrita atômica** de relatórios, ledger, heartbeat e ordem; segredos de ordens
  são removidos dos arquivos arquivados.
- **Senhas do Google** — por padrão ficam só no Cofre do Windows
  (`python cli.py credencial`); senha em JSON exige `ALLOW_ORDER_PASSWORDS=true`.

> Em uma fila sincronizada (Google Drive) ou compartilhada, ative o modo restrito
> e a assinatura HMAC. Trate a pasta da fila como uma credencial: quem grava um
> `.json` nela pode pedir execução local.

---

## 8. Estrutura

```
%LOCALAPPDATA%\Climo\
├── AutoAgent.bat          # ÚNICO ponto de entrada (instala + inicia tudo)
├── autoagent\
│   ├── config.py  llm.py  schemas.py  security.py  reporter.py  queue.py  executor.py
│   ├── token_optimizer.py # economia: bypass, roteamento local, compressão, telemetria
│   ├── media_capture.py   # print (mss) + vídeo (cv2/mp4v)
│   ├── google_accounts.py # perfis Chrome, keyring, ponte 2FA
│   ├── system_guardian.py # apps, processos, rede, Defender, auditoria
│   └── tasks\
│       ├── desktop_jarvis.py  # UIA + OCR + mouse/teclado + loop autônomo
│       ├── browser.py  code.py  whatsapp.py  docx_task.py  system_shell.py
│       ├── chrome.py   # perfil dedicado ou perfil real do usuário
│       └── script_local.py
├── cli.py  watcher.py  inbox_server.py
├── exemplos\  tests\  docs\
├── logs\        # autoagent.log (rotativo), boot.log, screenshots\, imagens\
├── state\       # ledger.json, status.json, tasks.jsonl, watcher_heartbeat.json
└── .env

G:\Meu Drive\Gemini_Queue\   # fila ativa + Relatorios\ (relatórios, prints, vídeos)
```

---

## 9. Operação e diagnóstico

```powershell
.\venv\Scripts\python.exe cli.py doctor          # ambiente e capacidades
.\venv\Scripts\python.exe cli.py doctor --whatsapp
.\venv\Scripts\python.exe cli.py bench           # latências locais
.\venv\Scripts\python.exe cli.py limpar          # aplica retenção de prints/histórico
.\venv\Scripts\python.exe cli.py running         # 0 = rodando
Get-Content state\watcher_heartbeat.json
Get-Content logs\autoagent.log -Tail 30 -Wait
Get-Content logs\boot.log -Tail 20
.\venv\Scripts\python.exe -m unittest discover -s tests -t .
```

Problemas comuns:

| Sintoma | Causa | Solução |
|---|---|---|
| Nada acontece ao dar dois cliques | Atalho quebrado | Rode `%LOCALAPPDATA%\Climo\AutoAgent.bat` direto |
| "não confirmou a inicialização" | Fila/Drive ausente ou dependência faltando | Veja `logs\boot.log` e `logs\autoagent.log` |
| `system_shell` falha com caminho | escape no JSON | `C:\\pasta` ou `C:/pasta` |
| `gui_actions`/`desktop_jarvis` não movem o mouse | sessão 0, tela bloqueada | rode na sessão logada e destrave a tela |
| OCR lento (≈3 s) | CPU sem GPU | normal; use UIA quando o app expõe árvore |
| 2FA estourou 120 s | aprovação não chegou | veja `Relatorios\alerta_2fa_<id>.md` |
| Varredura completa do Defender demora | ScanType 2 | use `rapida` ou `arquivo` |
| `perfil do Chrome em uso` | Chrome aberto | `ENCERRAR_CHROME=true` fecha sozinho |
| Ordem em `Falhas\` | schema/JSON inválido | leia o `.erro.txt` ao lado |

---

## 10. Prompt-mestre para o Gemini

> Você é o Arquiteto de Automação do meu computador pessoal. Sempre que eu pedir
> uma ação, responda SOMENTE com um objeto JSON válido, em um bloco de código,
> sem explicações, seguindo este schema: `id` (único, `[a-z0-9_.-]`), `tipo`
> (`browser|codigo|script_local|whatsapp_direto|docx_e_whatsapp|hibrido|system_shell|desktop_jarvis|captura_midia|gerenciar_contas_google|system_guardian`),
> `modelo` (`deepseek-api|deepseek-reasoner|deepseek-local|gemma4-local`),
> `modo_economia` (bool, use true quando a tarefa for simples).
> Campos por tipo: `browser`→`instrucao`; `codigo`→`instrucao`, `pasta_projeto`,
> `usar_rea`, `publicar_git`, `nome_repo`; `script_local`→`alvo`, `args`;
> `whatsapp_direto`→`destinatario`, `mensagem`; `docx_e_whatsapp`→`titulo_doc`,
> `paragrafos[]`, `destinatario`, `mensagem`; `hibrido`→`instrucao_codigo`,
> `instrucao_browser`; `system_shell`→`comando` (PowerShell), `shell`, `cwd`,
> `gui_actions[]`; `desktop_jarvis`→`instrucao` (objetivo visual),
> `max_steps`, `janela`; `captura_midia`→`acao`, `duracao_s`, `janela`;
> `gerenciar_contas_google`→`acao`, `conta`; `system_guardian`→`acao`, `app`,
> `pid`, `caminho`, `scan_type`.
> Em caminhos Windows use `\\` ou `/`. Nunca invente campos fora do schema.

---

## 11. Limitações conhecidas

- **`desktop_jarvis`**: UIA depende do app expor acessibilidade (Chrome expõe
  árvore enorme; OCR cobre o resto). Apps em tela cheia exclusiva (jogos
  DirectX) só respondem por OCR/coordenadas.
- **Sessão interativa**: `pyautogui` não funciona com a tela bloqueada ou em
  serviço/sessão 0 — os comandos PowerShell continuam funcionando.
- **`system_shell` não tem retentativa** (evita duplicar efeito colateral);
  exit code ≠ 0 aparece no relatório.
- **2FA**: a automação do formulário Google é frágil por design (anti-bot); o
  caminho garantido é a ponte de alerta + polling.
- **Defender**: `ScanType 2` pode levar dezenas de minutos; prefira `rapida` ou
  `arquivo` no dia a dia.
- **Vídeo**: grava a tela ativa; limite de 900 s por execução.
- **WhatsApp**: depende de sessão logada; seletores mudam com frequência (o
  código tenta vários e salva screenshot ao falhar).
- **`gh`** ainda não instalado (publicação no GitHub fica pendente).

---

## 12. O que mudou em relação ao documento original

| Documento | Implementado | Por quê |
|---|---|---|
| Google Drive como transporte | Fila local + Drive + inbox HTTP | O chat do Gemini não grava arquivo em pasta arbitrária; o inbox resolve |
| `browser-use` + visão | Agente próprio por DOM + `desktop_jarvis` por UIA/OCR | `deepseek-chat` não aceita imagem; UIA é mais barato e determinístico |
| `harness main.py --prompt` | `dsh headless --approval-policy never -` | Esse `main.py` não existe; o CLI real é `dsh` |
| `pyautogui` solto | Camada UIA → OCR → coordenada | Coordenada pura quebra com tema/resolução |
| Sem autenticação | HMAC opcional + token do inbox | A fila executa código real |
| `time.sleep` + JSON direto | Estabilização + claim atômico + ledger | Drive grava `.tmp` e renomeia |
| Sem retentativa | Retry com backoff (exceto efeitos irreversíveis) | Falhas de rede/Drive são passageiras |

---

## 13. Empacotamento (caminho para o app instalável)

O código já está no formato de pacote Python, sem depender de arquivos soltos na
raiz:

```powershell
cd "$env:LOCALAPPDATA\Climo"
.\venv\Scripts\python.exe -m pip install -e .        # modo desenvolvedor
autoagent doctor                                    # console script
python -m autoagent bench                           # equivalente
```

| Peça | Onde |
|---|---|
| Metadados, dependências, extras (`ocr`, `dev`) | `pyproject.toml` |
| Versão (fonte única) | `autoagent/__init__.py` → `3.1.0` |
| Entry point | `autoagent = autoagent.cli_main:main` |
| Compatibilidade | `cli.py` (shim de 12 linhas) e `python -m autoagent` |

Para gerar o instalador (.exe/.msi) os próximos passos são PyInstaller
(`--onedir`, ocultando `playwright`/`onnxruntime` como dados) e Inno Setup
empacotando `AutoAgent.bat`, o atalho de Startup e o `.env` como template.

### Instalador (pronto para uso)

Dois caminhos, ambos sem exigir administrador:

```powershell
# 1) pacote portátil + instalador PowerShell (funciona hoje)
.\installer\build.ps1
#    gera dist\AutoAgent-<versao>\  e  dist\AutoAgent-<versao>.zip

dist\AutoAgent-<versao>\installer\Instalar.ps1        # instala
dist\AutoAgent-<versao>\installer\Desinstalar.ps1     # remove
```

```powershell
# 2) instalador .exe clássico (opcional)
winget install --id JRSoftware.InnoSetup
.\installer\build.ps1 -Inno
#    gera dist\AutoAgent-Setup-<versao>.exe
```

O que o `Instalar.ps1` faz:

| Etapa | Detalhe |
|---|---|
| Copia a aplicação | para `%LOCALAPPDATA%\AutoAgent` (ou `-Destino`) |
| Configuração | cria `.env` a partir do `.env.example` — **preserva** o existente em atualizações |
| Pastas de execução | `logs\ state\ queue\ projects\ ChromeProfile\` |
| Atalhos | Área de Trabalho e Inicializar (`/silent`, minimizado) |
| Desinstalação | registra em "Aplicativos e recursos" (`HKCU`, versão, ícone) |
| Ambiente Python | criado no **primeiro uso** pelo `AutoAgent.bat` (o instalador não trava 5 min) |

Desinstalação segura: por padrão remove só o programa e **preserva dados**
(`.env`, fila, logs, projetos, perfil do Chrome); `-RemoverDados` apaga tudo.
O desinstalador encerra **apenas os processos daquela instalação** (identificados
pelo `watcher_heartbeat.json`/`watcher.lock` e pelo caminho do executável) —
testado para não derrubar outra instalação rodando em paralelo.

> Os scripts `.ps1` e o `.iss` são **ASCII de propósito**: o PowerShell 5.1 lê
> `.ps1` sem BOM como ANSI e acentos quebrariam a execução.

### Site de distribuição (download + instruções)

Publica o pacote numa página com botão de download, SHA-256 e passo a passo:

```powershell
python site\build_site.py      # monta o pacote, copia o .zip e gera a página
site\Abrir_Site.bat            # sobe o servidor e abre o navegador
```

| Recurso | Detalhe |
|---|---|
| Página | `site/index.html` gerada de template — **offline**, sem CDN |
| Download | `site/downloads/AutoAgent-<versão>.zip` |
| Integridade | SHA-256 publicado na página, conferível com `Get-FileHash` |
| Servidor | `site/servir.py` em `http://<ip-da-máquina>:8090` (porta alternativa automática se ocupada) |
| Celular | layout responsivo; blocos de código quebram linha em telas estreitas |

O site é gerado a partir do **mesmo build** do instalador (`installer/build.ps1`),
então versão, tamanho e hash nunca divergem do artefato. Para republicar depois de
uma mudança: `python site\build_site.py`.

---

## 14. Operação 24/7 (retenção e resiliência)

O sistema fica ligado; sem teto, três coisas cresciam para sempre. Agora há
política explícita (`RETENCAO_DIAS=7`, `LEDGER_MAX=1000`), aplicada no boot do
watcher e sob demanda com `cli.py limpar`:

| O que crescia | Política |
|---|---|
| `logs/screenshots/` (250–700 KB por falha) | prints com mais de 7 dias são apagados |
| `state/tasks.jsonl` | rotacionado ao passar de 5 MB (mantém `tasks.jsonl.1`) |
| `state/ledger.json` | mantém as 1.000 ordens mais recentes |

Resiliência acrescentada no ciclo 3:

- **gravação do relatório** sobrevive a lock do Google Drive/antivírus
  (3 tentativas + escrita direta como último recurso — antes o relatório era
  perdido);
- **inbox** publica a ordem de forma atômica (`.tmp` → `replace`), então o
  watcher nunca lê um JSON pela metade;
- **erros do navegador** passam a ser traduzidos: "o Chrome foi fechado durante
  a tarefa" em vez de `TargetClosedError`;
- **p50/p95 por tipo de tarefa** no `status_geral.md`, para detectar degradação
  sem abrir log.

---

## 15. Correções vindas do uso real (12/12/2026)

Uma sessão de uso real (enviar mensagem no Google Chat) gerou 6 defeitos. Cada um
virou teste de regressão em `tests/test_feedback_pdf.py`.

| # | O que aconteceu | Causa raiz | Correção |
|---|---|---|---|
| 1 | "Digitar X no campo de busca do Google Chat" abria uma **pesquisa no Google** (`google.com/search?q=Digitar+…`) | o planejador chamava de busca qualquer objetivo que contivesse "busca/pesquisar", mesmo descrevendo a interface | só é busca se o objetivo **começa** com o verbo e não cita UI (campo, botão, topo, lista…) |
| 2 | "Abrir o Google Chat" abria o **Google** | o mapa testava `google` antes de `google chat` | chaves específicas primeiro: `google chat`, `google drive`, `google docs`, `gmail`, depois `google` |
| 3 | Digitou no campo errado (barra global em vez do painel aberto) | vencia o primeiro controle com o nome parecido | nome **exato** primeiro, `Edit` antes de `ComboBox`, e o campo **mais próximo do último clique** |
| 4 | O agente "não via" o painel e repetia o OCR | devolvia só 12 textos — a faixa das abas do navegador | até 30 textos cobrindo **topo e base**, sem duplicados e sem ruído de 1–2 caracteres |
| 5 | Relatório dizia **SUCESSO** com a tarefa não feita (tela de login) | `finish` era sinônimo de sucesso | detecta login wall / resposta admitindo fracasso → **ERRO** com instrução (`usar_perfil_principal`) |
| 6 | Ordem **reexecutada** após `DesktopError: 'tecla' obrigatório` | retry decidido por substring e o texto não casava | retry decidido por **classe de exceção** — `DesktopError`, `SystemShellError`, `MediaError`… nunca repetem |

Também atendido o pedido "me envia a foto aqui": `captura_midia` com
`"enviar_whatsapp": true` + `"destinatario"` entrega a imagem no WhatsApp, porque
o Gemini não consegue exibir arquivo do Drive no chat.

> **Sobre o mojibake de emoji**: os 26 relatórios do Drive foram verificados e são
> UTF-8 válido (`utf-8` estrito decodifica sem erro). O `ð\x9f\x92\xaa` aparece em
> quem lê o arquivo como cp1252 (visualizador/Gemini), não na gravação.

---

## 16. "Mandei a ordem e ele não leu" — o que mudou

Uma ordem criada como **Google Docs** (`.gdoc`) na pasta da fila nunca era
executada: o watcher só lê `.json` e não dava nenhum retorno. Isso agora é visível:

| Situação | Comportamento |
|---|---|
| Arquivo `.gdoc`/`.md`/`.txt` na fila | grava `Relatorios\aviso_arquivo_ignorado.md` com o nome do arquivo e como converter para JSON, e registra `WARNING` no log |
| Aviso repetido | uma vez por arquivo (não polui a pasta a cada 10 s) |
| "Fechar o Gerenciador de Tarefas" | agora é `close_app` determinístico → encerra o processo `taskmgr` direto, sem clicar em nada |
| OCR com outro app aberto | lê primeiro a **janela em foco** (com fallback para a tela inteira) — antes lia a barra de abas do Chrome |
| Texto entre aspas mal formado | é descartado em vez de ser digitado (o agente colou `") - test integração"` no chat) |
| `hotkey ctrl+s` vs `ctrl+a` | assinaturas distintas — antes a segunda era bloqueada como "repetição" |

> **Regra prática**: a fila executa **apenas `.json`**. Um Google Docs é um atalho
> (`.gdoc`), não o documento. Para mandar uma ordem, salve o JSON na pasta
> `Gemini_Queue` ou cole na página do inbox.

---

## 17. Desempenho e custo (medido)

A otimização foi guiada por medição, não por palpite. A/B na **mesma ordem**
(`desktop_jarvis`: abrir Chrome + pesquisar no Google + ler 3 títulos):

| | Tempo | Tokens | Chamadas | Passos |
|---|---|---|---|---|
| antes | 39,52 s | 12.837 | 7 | 8 |
| depois | **31,39 s** | **10.642** | **6** | 7 |

O que mudou:

| Otimização | Ganho |
|---|---|
| Nome de controle deduplicado (`window_text` == `element_info.name`) | observação −30% (3.102 → 2.178 chars) e match exato voltou a funcionar |
| Prompt de sistema reescrito mantendo todas as regras | −41% (3.550 → 2.082 chars ≈ −370 tokens por chamada) |
| Histórico 8 → 5 passos | −~200 tokens por chamada |
| Rolagem indo e voltando bloqueada | −1 chamada por tarefa |
| "Foque a janela X" determinístico | −2 chamadas por tarefa |
| Texto da página repetido omitido (browser) | −~300 tokens por passo em tela estática |
| Espera pós-clique 0,4 s → 0,25 s | −0,15 s por clique |

Monitoramento:

- **tokens reais da API** (`usage`), com fallback para estimativa, e **cache de
  prefixo** contabilizado (`prompt_cache_hit_tokens` / `prompt_tokens_details`) —
  medido 45% de reaproveitamento em chamadas com contexto repetido;
- `status_geral.md` traz **tok/chamada** e **% de cache** por tipo;
- `cli.py metricas` mostra fila, watcher, modelos e custo por tipo em um painel;
- **verificação pós-ação**: se um clique/atalho não muda nada na tela, o passo
  volta com "[sem mudança visível de janela]" para o modelo tentar outra coisa.

Sincronia de modelos: `PREFER_LOCAL_WHEN_OFFLINE` (local caiu -> nuvem) e
`LLM_FALLBACK_LOCAL` (nuvem caiu -> Ollama), ambos visíveis no `doctor`.

---

## Publicação e suporte

- **Fornecedor:** Isaque de Medeiros Pinto
- **CNPJ:** 69.410.752/0001-27
- **Site oficial:** https://isaque-medeiros.github.io/Gemini-Integration-Projetc/
- **GitHub:** https://github.com/Isaque-Medeiros/Gemini-Integration-Projetc
- **Contato:** medeirosisaque765@gmail.com
- **Contato profissional:** isaque.medeiros@ext.totvs.com.br
