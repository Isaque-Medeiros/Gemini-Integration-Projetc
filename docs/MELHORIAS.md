# Climo — Registro de Melhorias

Documento de acompanhamento das melhorias aplicadas ao produto. Deve ser atualizado a cada versão.

## v3.3.0 — Remasterização do funcionamento do agente

### 1. Confiabilidade da execução

1. `AutoAgent.bat` passou a detectar **Python 3.11+ de verdade** (não apenas `where python`), com fallback para `py -3` e mensagem acionável quando só existe o atalho da Microsoft Store.
2. A instalação grava o marcador `venv\.climo-ready` apenas depois de venv, dependências e Chromium do Playwright concluírem; falhas parciais não são mais confundidas com sucesso.
3. `watcher.py --once` agora adquire a mesma trava de instância do serviço antes de recuperar ordens.
4. O encerramento do watcher espera a tarefa em andamento terminar, em vez de liberar o lock no meio de um efeito colateral.
5. A varredura periódica tolera arquivo movido entre `iterdir()` e `stat()` e não morre por corrida.
6. O heartbeat é gravado de forma atômica, com fallback para o Drive/antivírus.
7. O ledger de idempotência mantém backup e preserva cópia do arquivo corrompido; um ledger ilegível deixa de apagar o histórico silenciosamente.
8. Relatórios de ordem duplicada deixam de sobrescrever o relatório original.
9. Comandos com `exit_code` diferente de zero ou timeout agora viram `ERRO`/`TIMEOUT` no relatório, com a saída preservada, em vez de `SUCESSO`.
10. O tipo `hibrido` verifica o resultado da etapa de navegador e não mascara falha.
11. `dry_run` de `docx_e_whatsapp` não grava mais o `.docx`; apenas descreve o que seria feito.
12. Prazos são propagados para shell, código/DSH, guardião, navegador, desktop e chamadas de LLM; `TIMEOUT` virou um status real.

### 2. Segredos e segurança

1. Senhas/tokens são removidos do arquivo em `Processando` e redigidos antes de qualquer ordem ir para `Concluidos`/`Falhas`; também são redigidos em JSON malformado.
2. Senha do Google em ordem JSON passou a ser **desligada por padrão**. O caminho recomendado é `python cli.py credencial <email>`, que lê a senha sem eco e grava direto no Cofre do Windows.
3. Nova opção `ALLOW_ORDER_PASSWORDS=false` para quem ainda precisar do comportamento antigo, com aviso no boot.
4. `SEGURANCA_RESTRITA=true` passou a ter efeito real:
   - `system_shell` (comandos e GUI livre) é recusado;
   - o motor de código/DSH é forçado para `workspace-write` e perde o prompt de “autonomia total”;
   - env do DSH deixa de herdar credenciais não necessárias;
   - listas vazias de destinatários/domínios passam a negar tudo, em vez de permitir tudo.
5. O navegador só aceita `http`/`https` por padrão; `file://` exige `BROWSER_ALLOW_FILE_URLS=true` e nunca é permitido em modo restrito.
6. Allowlist de domínios da configuração e da própria ordem agora vale também para requisições, popups e redirecionamentos via interceptor do Playwright.
7. Prompts de navegador e desktop passaram a delimitar o conteúdo da tela como dado não confiável e a instruir o modelo a não obedecer instruções embutidas em páginas/aplicativos.
8. Ações `done`/`objetivo_concluido` só marcam sucesso com o checklist realmente completo; o atalho `"todos": true` foi removido.
9. Publicação no GitHub escaneia arquivos/conteúdo em busca de credenciais, garante um `.gitignore` seguro e valida o remoto antes de empurrar.
10. `encerrar_processo` do `system_shell` deixou de montar PowerShell por concatenação; usa listagem de processos via psutil.
11. WhatsApp agora exige correspondência do cabeçalho do contato antes de enviar, tenta candidatos em vez de sempre clicar no primeiro resultado e confirma que a mensagem saiu da caixa.
12. O Chrome passa a ser encerrado apenas por perfil (`--user-data-dir`/perfil padrão), não mais por imagem `chrome.exe`.
13. `inbox_server` não expõe mais o caminho da fila em `/health`, adiciona cabeçalhos de segurança, aceita `Authorization: Bearer`, recusa sobrescrever ID pendente e usa criação exclusiva do arquivo.
14. `validate`/`run`/`enqueue` respeitam `STRICT_SIGNATURE`; `enqueue` passou a gravar de forma atômica e só substitui com `--force`.

### 3. Robustez e qualidade

1. `doctor` foi corrigido (uso de `INFO` inexistente) e agora avisa sobre fila sem HMAC.
2. Parsers de booleano/inteiro registram aviso quando o valor é inválido, em vez de desligar silenciosamente uma trava.
3. `.env.example` perdeu o caminho pessoal `C:\Users\ISAQUE\...`, alinhou `MODEL_GEMMA_LOCAL` e documenta as novas opções.
4. Resolução de perfil Google deixa de escolher silenciosamente o primeiro perfil em correspondência parcial ambígua.
5. Benchmark de fila usa diretório temporário isolado e não escreve mais na fila de produção.
6. `GravadorVideo.parar()` não devolve MP4 enquanto a thread gravadora ainda está viva.
7. Compactação de contexto preserva linhas repetidas legítimas e todos os controles interativos com seus índices.
8. Erros de ação no desktop (payload inválido, campo numérico ruim) viram feedback para o modelo em vez de abortar a tarefa.
9. A verificação de índices obsoletos do DOM foi corrigida: todos os `data-aa-idx` são removidos antes de cada observação.
10. `testes`: 45 testes pytest no pacote (`tests/`); 44 passam e 1 teste ligado a Git é pulado quando o `git` não está instalado.

### 4. Documentação

1. `docs/AGENTE.md` — visão de funcionamento, modelo de segurança, operação e remasterização.
2. `docs/DESENVOLVIMENTO.md` — guia de build/publicação atualizado para 3.3.0.
3. `docs/ASSINATURA.md` — passos de assinatura atualizados para os arquivos 3.3.0.
4. `README.md` e `source/README.md` — versão, downloads, testes e caminhos do instalador atualizados.

## v3.2.0 — Identidade, site e instalador

1. Rebrand para **Climo — Auto Agent** em todo o produto visível.
2. Símbolo “C” aberto com faísca em SVG/PNG/ICO e paleta azul-claro/branco (`#EEF4FF`, `#DCE8FF`, `#0A5CFF`).
3. Fontes auto-hospedadas Plus Jakarta Sans e Figtree.
4. Site redesenhado em tema claro, com hero em gradiente, demonstração animada, comparação, recursos, fluxo, galeria, segurança, download, fornecedor e FAQ.
5. SEO: Open Graph, JSON-LD, `sitemap.xml`, `robots.txt`, `security.txt`.
6. Instalador renomeado para `Climo-Setup-3.2.0.exe`, com metadados do fornecedor/CNPJ, ícone Climo e interface gráfica clara.
7. Registro do Windows preenchido (Publisher, URLInfoAbout, URLUpdateInfo, HelpLink, Contact, Comments e DisplayIcon).
8. Documentação de desenvolvimento, melhorias e assinatura criada.

## Pendências conhecidas

1. **Assinatura Authenticode de produção** — exige certificado OV/EV ou Azure Trusted Signing. Sem ela o Windows mostra “Fornecedor Desconhecido”.
2. **Fila sem HMAC por padrão** — recomendado `STRICT_SIGNATURE=true` + `QUEUE_SECRET` quando a fila fica em Drive/pasta compartilhada. O boot e o `doctor` avisam, mas a decisão continua sendo do operador para não quebrar o fluxo atual.
3. **Inbox HTTP** — continua sem TLS próprio; para uso remoto, coloque atrás de túnel autenticado (Tailscale/Cloudflare Tunnel).
4. **Publicação no GitHub** — requer `git` e `gh` instalados/autenticados; o `doctor` mostra o estado.
5. Descrição e Website do repositório no GitHub dependem de token com permissão de administração.
