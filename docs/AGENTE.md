# Climo — Funcionamento do Agente

Este documento descreve como o **Climo — Auto Agent** funciona por dentro, quais
são suas garantias, como operá-lo com segurança e o que mudou na remasterização
da versão **3.3.0**.

## 1. Visão geral

O Climo é um agente local para Windows. Uma **ordem** em JSON (criada à mão, pelo
Gemini ou pelo inbox HTTP) entra em uma fila. O **watcher** reivindica o arquivo,
o **executor** escolhe a engine e a tarefa roda na própria máquina. O resultado
vira um relatório Markdown, com status, saída e artefatos.

```text
ordem .json ──► pasta da fila ──► watcher ──► executor ──► tarefa ──► relatório .md
                 (Drive/local)      │           │
                                    │           └─ economia de tokens / roteamento de LLM
                                    └─ lock único, heartbeat, ledger, retentativas
```

Princípios do projeto:

- **Execução local**: arquivos, janelas, navegador e processos rodam no PC do usuário.
- **Nada invisível**: cada ordem gera relatório e entrada no histórico.
- **Autonomia com trilhos**: o modo padrão é amplo; o modo restrito e a assinatura
  HMAC existem para quem quer confinar e autenticar a fila.
- **Segredos fora do histórico**: senha/token são removidos dos arquivos arquivados.

## 2. Tipos de tarefa

| Tipo | Uso principal |
|---|---|
| `browser` | Navegação autônoma com Playwright: observar DOM, clicar, digitar, extrair. |
| `codigo` | Desenvolvimento de software via DeepSeek Harness (DSH), com workspace isolado. |
| `script_local` | Inicia scripts/programas cadastrados ou caminhos do disco. |
| `whatsapp_direto` | Envia mensagem/anexo pelo WhatsApp Web, com validação de contato. |
| `docx_e_whatsapp` | Gera um `.docx` e envia pelo WhatsApp. |
| `hibrido` | Etapa de código seguida de verificação no navegador. |
| `system_shell` | Comandos PowerShell/CMD e ações de GUI (mouse/teclado/janelas). |
| `desktop_jarvis` | Loop Observe → Think → Act com UIA, OCR, checklist e validação. |
| `captura_midia` | Print de tela e/ou gravação de vídeo. |
| `gerenciar_contas_google` | Lista perfis do Chrome, abre/login, 2FA e Cofre de credenciais. |
| `system_guardian` | Apps, processos, conexões, Defender, auditoria e assinatura de arquivos. |

A lista completa e os parâmetros de cada tipo estão em `source/README.md` e no
comando `python cli.py funcoes`.

## 3. Fila, idempotência e recuperação

- **Trava única**: `watcher.py` e `watcher.py --once` disputam a mesma trava de
  instância por fila. Não há dois consumidores processando a mesma pasta.
- **Reivindicação**: o arquivo é movido para `Processando/` antes de rodar.
- **Idempotência**: cada `id` fica em `state/ledger.json`. Reenviar uma ordem já
  concluída gera um relatório de duplicidade, sem reexecutar.
- **Backup do ledger**: toda gravação mantém `ledger.json.bak`. Se o ledger
  principal corromper, o backup é lido, o arquivo ruim é preservado e o boot
  registra o problema.
- **Arquivo parcial do Drive**: o JSON só é processado quando lê e estabiliza.
  JSON malformado vai para `Falhas/`.
- **Retentativas**: apenas `ERRO` transitório tem retentativa com backoff.
  `TIMEOUT`, validação, shell, browser, Chrome, WhatsApp, código e conflitos de
  segurança não são repetidos automaticamente.
- **Encerramento**: Ctrl+C para de aceitar novas ordens e espera a tarefa em
  andamento terminar antes de liberar a trava.
- **Heartbeat**: `state/watcher_heartbeat.json` é gravado de forma atômica a
  cada 30 s.

### Diretórios de runtime

Por padrão, dentro da pasta do Climo (instalador: `%LOCALAPPDATA%\Climo`):

| Pasta | Conteúdo |
|---|---|
| `queue/` | Ordens pendentes |
| `queue/Processando/` | Ordem em execução |
| `queue/Concluidos/` | Ordens concluídas (segredos redigidos) |
| `queue/Falhas/` | Ordens com erro/validação (segredos redigidos) |
| `queue/Relatorios/` | Relatórios `.md`, `status_geral.md`, prints |
| `state/` | Ledger, status consolidado, heartbeat, trava |
| `logs/` | `autoagent.log`, `boot.log`, screenshots |

## 4. Modelo de segurança

O padrão do projeto é **IRRESTRITO** para manter compatível o fluxo original de
autonomia total. Para filas sincronizadas (Google Drive) ou compartilhadas, use
o modo restrito e assinatura:

```dotenv
SEGURANCA_RESTRITA=true
STRICT_SIGNATURE=true
QUEUE_SECRET=<segredo longo gerado com secrets.token_urlsafe(48)>
ALLOWED_DOMAINS=github.com,web.whatsapp.com
ALLOWED_RECIPIENTS=5511999999999,Meu Numero
```

O que muda com `SEGURANCA_RESTRITA=true`:

- `system_shell` é recusado (comandos e GUI livre ficam indisponíveis).
- O DSH/código é forçado para `workspace-write` e recebe prompt sem “autonomia total”.
- O ambiente do DSH não herda credenciais que não sejam a chave necessária do provedor.
- Listas vazias de domínios/destinatários negam tudo, em vez de liberar tudo.
- Caminhos são conferidos contra as raízes permitidas nos pontos que usam a política.

Demais garantias:

- **Assinatura da ordem**: com `STRICT_SIGNATURE=true`, o watcher recusa ordem sem
  HMAC válido. Use `python cli.py sign ordem.json` para gerar uma cópia assinada.
- **`file://`**: o navegador só aceita `http`/`https`. Para testes locais, ative
  `BROWSER_ALLOW_FILE_URLS=true`; isso nunca é permitido em modo restrito.
- **Allowlist no navegador**: domínios da configuração e `allowed_domains` da
  ordem são aplicados a requisições, popups e redirecionamentos.
- **Inbox**: `INBOX_TOKEN` é obrigatório; o padrão é escutar em `127.0.0.1`.
  Para acesso remoto, use túnel autenticado (Tailscale, Cloudflare Tunnel). O
  servidor não oferece TLS próprio.
- **Senhas do Google**: `ALLOW_ORDER_PASSWORDS=false` por padrão. Use
  `python cli.py credencial <email>`, que lê a senha sem eco e grava no Cofre do
  Windows. Se a senha aparecer em uma ordem, ela é removida do arquivo em
  `Processando` e o arquivamento é redigido.
- **Publicação no GitHub**: exige `git` e `gh` no PATH; o publicador cria/checa
  `.gitignore`, escaneia credenciais nos arquivos preparados e valida o remoto.

> Recomendação operacional: trate a pasta da fila como uma credencial. Quem
> consegue gravar um `.json` nela pode pedir execução local. Se ela fica em pasta
> sincronizada/compartilhada, ative HMAC e restrinja o acesso à conta do Drive.

## 5. Relatórios, telemetria e economia

Cada execução grava:

- `Relatorios/relatorio_<id>.md` — status, duração, saída, artefatos e erro;
- `state/tasks.jsonl` — histórico append-only;
- `state/status.json` — último status por ordem;
- `Relatorios/status_geral.md` — resumo consolidado e consumo de tokens.

O modo de economia de tokens usa bypass zero-token para ações determinísticas,
roteamento local quando disponível e compressão de contexto. A compressão preserva
repetições legítimas e todos os controles interativos com seus índices.

Status possíveis: `SUCESSO`, `ERRO`, `PARCIAL`, `VALIDACAO`, `TIMEOUT`, `DUPLICADA`.

## 6. Operação no dia a dia

```powershell
# Na pasta do Climo (instalado)
.\AutoAgent.bat

# Diagnóstico
.\venv\Scripts\python.exe cli.py doctor

# Ordem
.\venv\Scripts\python.exe cli.py validate ordem.json
.\venv\Scripts\python.exe cli.py enqueue ordem.json
.\venv\Scripts\python.exe cli.py run ordem.json
.\venv\Scripts\python.exe cli.py status

# Senha do Google no Cofre
.\venv\Scripts\python.exe cli.py credencial seu@email.com

# Testes (a partir de source/)
python -m pytest
```

O instalador cria a pasta em `%LOCALAPPDATA%\Climo` e os atalhos `Climo.lnk`.
Nomes internos `autoagent`, `AutoAgent.bat` e o serviço `AutoAgent/Google` do
Cofre são mantidos por compatibilidade.

## 7. O que mudou na remasterização 3.3.0

Em resumo:

- instalação mais confiável e marcador de ambiente pronto;
- trava única em todos os modos, encerramento seguro e ledger com backup;
- segredos removidos da fila/arquivos e senha em ordem desligada por padrão;
- modo restrito realmente aplicado a shell, código/DSH, allowlists e navegador;
- status real (`TIMEOUT`/`ERRO`) para shell, DSH, guardião, browser e desktop;
- prazos propagados até chamadas de LLM;
- contato do WhatsApp validado pelo cabeçalho;
- Chrome encerrado por perfil, não por imagem;
- publicador do GitHub com segurança extra e erro claro sem `git`;
- 45 testes pytest (44 passam; 1 ligado a Git é pulado quando o Git não existe).

A lista completa está em [`MELHORIAS.md`](MELHORIAS.md).

## 8. Limitações conhecidas

1. A assinatura Authenticode de produção ainda depende de certificado OV/EV ou
   Azure Trusted Signing.
2. O padrão continua irrestrito e sem HMAC; o boot e o `doctor` avisam, mas a
   escolha por um modo mais rígido é do operador.
3. O inbox não tem TLS próprio; use túnel autenticado para acesso externo.
4. Publicação no GitHub exige `git` e `gh` instalados/autenticados.
5. A execução é serial (`MAX_PARALLEL=1` por padrão) para não disputar RAM entre
   navegador, OCR e modelos locais.

## 9. Relacionados

- [`DESENVOLVIMENTO.md`](DESENVOLVIMENTO.md) — build, site, instalador e publicação.
- [`ASSINATURA.md`](ASSINATURA.md) — certificado e assinatura de código.
- [`MELHORIAS.md`](MELHORIAS.md) — histórico de mudanças.
- [`../source/README.md`](../source/README.md) — referência técnica detalhada.
