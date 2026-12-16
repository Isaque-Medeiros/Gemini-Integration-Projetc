# Política de Privacidade — Climo (Auto Agent)

**Última atualização:** 2026-04-17  
**Desenvolvedor / Fornecedor:** Isaque de Medeiros Pinto (CNPJ `69.410.752/0001-27`)  
**Contato:** `medeirosisaque765@gmail.com`  
**Repositório oficial:** https://github.com/Isaque-Medeiros/Gemini-Integration-Projetc

---

## 1. Princípio de Execução Local e Controle do Usuário

O **Climo** é um agente de automação local para Windows projetado para operar diretamente no computador do próprio usuário, sob **consentimento explícito** exibido na primeira inicialização.

O aplicativo **não** coleta telemetria oculta, **não** vende dados e **não** envia informações para servidores do desenvolvedor.

## 2. Quais Dados São Processados Localmente

Dependendo dos recursos que o usuário decidir utilizar, o Climo processa localmente:

- **Configurações e estado:** salvos exclusivamente na pasta de dados do usuário (`%LOCALAPPDATA%\Climo` ou no contêiner isolado MSIX `%LOCALAPPDATA%\Packages\<PFN>\LocalCache\Local\Climo`), sem alterar a pasta de instalação.
- **Chaves de API e tokens:** armazenados de forma cifrada no **Cofre de Credenciais do Windows** (*Windows Credential Manager*) via `keyring`, nunca em texto plano após migração.
- **Capturas de tela e gravações de fluxo:** utilizadas localmente para Set-of-Marks (SoM), verificação de execução e transmissão ao vivo autenticada para a Central Web do próprio usuário. Os arquivos ficam salvos localmente e respeitam a política de retenção configurável (`RETENCAO_DIAS`).
- **Áudio e comandos de voz (opcional):** quando o usuário ativa o botão de microfone, o reconhecimento pode ocorrer localmente (`faster-whisper` ou Web Speech API do navegador) ou via provedor configurado pelo próprio usuário.

## 3. Compartilhamento com Provedores de IA Configurados pelo Usuário

Quando uma tarefa exige raciocínio em nuvem (por exemplo, DeepSeek, Google Gemini ou OpenAI), apenas o prompt da tarefa e o contexto estritamente necessário (como texto da página ou captura de tela da etapa) são enviados **diretamente** para a API configurada com a chave pessoal do usuário. Se o usuário optar por modelos locais via **Ollama**, nenhum dado de tarefa sai da máquina.

## 4. Permissões de Sistema e Segurança

- **Automação de mouse, teclado e janelas (`runFullTrust`):** ativa somente quando uma ordem é enviada ou quando o toggle **Permitir Controle Remoto** é ligado explicitamente na Central Web.
- **Trava contra ações destrutivas:** comandos críticos (exclusão recursiva, compras/pagamentos, `git push`, shell destrutivo) exigem confirmação explícita antes de serem enfileirados.
- **Failsafe global:** o usuário pode interromper imediatamente qualquer automação via `Ctrl+Alt+Shift+Esc`, botão **Failsafe** na Central Web ou movendo o mouse para o canto da tela.

## 5. Exclusão e Retenção de Dados

O usuário pode apagar histórico de conversas, capturas, logs e credenciais a qualquer momento removendo a pasta `%LOCALAPPDATA%\Climo` e limpando as entradas `Climo` no Cofre de Credenciais do Windows.
