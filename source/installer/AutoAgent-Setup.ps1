<#
.SYNOPSIS
    Instalador grafico do AutoAgent (tela unica).

.DESCRIPTION
    Janela unica com destino, opcoes, chave da API e log ao vivo. Por baixo ela
    chama o MESMO instalador de linha de comando (installer\Instalar.ps1), que ja
    e testado -- a tela so coleta as escolhas e mostra o andamento.

    ASCII de proposito: PowerShell 5.1 le .ps1 sem BOM como ANSI.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File AutoAgent-Setup.ps1
#>
[CmdletBinding()]
param(
    [string]$Destino = "",
    [switch]$SemTela,
    [string]$ChaveApi = ""
)

$ErrorActionPreference = "Stop"

# Raiz do pacote: pasta deste script (dentro do .exe self-extracting tambem).
$Raiz = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }
$Instalador = Join-Path $Raiz "installer\Instalar.ps1"
if (-not (Test-Path $Instalador)) {
    # Quando empacotado, os arquivos ficam na raiz do payload.
    $Instalador = Join-Path $Raiz "Instalar.ps1"
}
$RaizApp = if (Test-Path (Join-Path $Raiz "autoagent\config.py")) { $Raiz } else { Split-Path -Parent (Split-Path -Parent $Instalador) }

if (-not $Destino) {
    if ($env:LOCALAPPDATA) { $Destino = Join-Path $env:LOCALAPPDATA "AutoAgent" }
    else { $Destino = Join-Path $env:USERPROFILE "AutoAgent" }
}

# --------------------------------------------------------------------------- #
# Modo silencioso (usado por testes/automacao)
# --------------------------------------------------------------------------- #
if ($SemTela) {
    Write-Host "[setup] instalando em $Destino"
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $Instalador -Destino $Destino
    if ($ChaveApi) {
        $envFile = Join-Path $Destino ".env"
        if (Test-Path $envFile) {
            $conteudo = Get-Content $envFile -Raw
            if ($conteudo -match "DEEPSEEK_API_KEY=") {
                $conteudo = $conteudo -replace "DEEPSEEK_API_KEY=.*", "DEEPSEEK_API_KEY=$ChaveApi"
            } else {
                $conteudo += "`nDEEPSEEK_API_KEY=$ChaveApi`n"
            }
            Set-Content -Path $envFile -Value $conteudo -Encoding UTF8 -NoNewline
        }
    }
    Write-Host "[setup] concluido"
    exit 0
}

# --------------------------------------------------------------------------- #
# Tela
# --------------------------------------------------------------------------- #
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$fonteTitulo = New-Object Drawing.Font("Segoe UI", 18, [Drawing.FontStyle]::Bold)
$fonteSub = New-Object Drawing.Font("Segoe UI", 9)
$fonteLabel = New-Object Drawing.Font("Segoe UI", 9)
$fonteMono = New-Object Drawing.Font("Consolas", 8)

$fornecedor = "Isaque de Medeiros Pinto"
$cnpj = "69.410.752/0001-27"
$githubPerfil = "https://github.com/Isaque-Medeiros"
$contato = "medeirosisaque765@gmail.com"
$iconeSetup = Join-Path $PSScriptRoot "AutoAgent.ico"
$logoSetup = Join-Path $PSScriptRoot "AutoAgent-logo.png"

$form = New-Object Windows.Forms.Form
$form.Text = "AutoAgent - Instalacao"
$form.Size = New-Object Drawing.Size(760, 700)
$form.StartPosition = "CenterScreen"
$form.FormBorderStyle = "FixedSingle"
$form.MaximizeBox = $false
$form.BackColor = [Drawing.Color]::FromArgb(12, 16, 24)
$form.ForeColor = [Drawing.Color]::FromArgb(230, 235, 245)

if (Test-Path $iconeSetup) {
    try {
        $form.Icon = [Drawing.Icon]::new($iconeSetup, 64, 64)
    } catch {
        # icone opcional: nunca bloqueia a instalacao
    }
}

if (Test-Path $logoSetup) {
    try {
        $logo = New-Object Windows.Forms.PictureBox
        $logo.Image = [Drawing.Image]::FromFile($logoSetup)
        $logo.Location = New-Object Drawing.Point(24, 14)
        $logo.Size = New-Object Drawing.Size(54, 54)
        $logo.SizeMode = [Windows.Forms.PictureBoxSizeMode]::Zoom
        $logo.BackColor = $form.BackColor
        $logo.TabStop = $false
        $form.Controls.Add($logo)
    } catch {
        # marca opcional: nunca bloqueia a instalacao
    }
}

$titulo = New-Object Windows.Forms.Label
$titulo.Text = "AutoAgent"
$titulo.Font = $fonteTitulo
$titulo.ForeColor = [Drawing.Color]::FromArgb(111, 168, 255)
$titulo.Location = New-Object Drawing.Point(88, 15)
$titulo.Size = New-Object Drawing.Size(400, 36)
$form.Controls.Add($titulo)

$subtitulo = New-Object Windows.Forms.Label
$subtitulo.Text = "Orquestrador autonomo para Windows - instale e configure em uma tela."
$subtitulo.Font = $fonteSub
$subtitulo.ForeColor = [Drawing.Color]::FromArgb(150, 160, 180)
$subtitulo.Location = New-Object Drawing.Point(90, 53)
$subtitulo.Size = New-Object Drawing.Size(640, 20)
$form.Controls.Add($subtitulo)

$linhaTopo = New-Object Windows.Forms.Panel
$linhaTopo.Location = New-Object Drawing.Point(26, 80)
$linhaTopo.Size = New-Object Drawing.Size(696, 1)
$linhaTopo.BackColor = [Drawing.Color]::FromArgb(34, 44, 62)
$form.Controls.Add($linhaTopo)

# --- destino ---------------------------------------------------------------
$lblDestino = New-Object Windows.Forms.Label
$lblDestino.Text = "Pasta de instalacao"
$lblDestino.Location = New-Object Drawing.Point(26, 92)
$lblDestino.Size = New-Object Drawing.Size(200, 18)
$form.Controls.Add($lblDestino)

$txtDestino = New-Object Windows.Forms.TextBox
$txtDestino.Text = $Destino
$txtDestino.Location = New-Object Drawing.Point(26, 112)
$txtDestino.Size = New-Object Drawing.Size(600, 24)
$txtDestino.BackColor = [Drawing.Color]::FromArgb(22, 28, 40)
$txtDestino.ForeColor = $form.ForeColor
$txtDestino.BorderStyle = "FixedSingle"
$form.Controls.Add($txtDestino)

$btnProcurar = New-Object Windows.Forms.Button
$btnProcurar.Text = "..."
$btnProcurar.Location = New-Object Drawing.Point(634, 111)
$btnProcurar.Size = New-Object Drawing.Size(40, 26)
$btnProcurar.Add_Click({
    $dialogo = New-Object Windows.Forms.FolderBrowserDialog
    $dialogo.Description = "Escolha a pasta de instalacao"
    if ($dialogo.ShowDialog() -eq "OK") { $txtDestino.Text = $dialogo.SelectedPath }
})
$form.Controls.Add($btnProcurar)

# --- opcoes ----------------------------------------------------------------
$grupo = New-Object Windows.Forms.GroupBox
$grupo.Text = " Opcoes "
$grupo.ForeColor = $form.ForeColor
$grupo.Location = New-Object Drawing.Point(26, 148)
$grupo.Size = New-Object Drawing.Size(648, 96)
$form.Controls.Add($grupo)

$chkAtalhos = New-Object Windows.Forms.CheckBox
$chkAtalhos.Text = "Criar atalhos e iniciar com o Windows"
$chkAtalhos.Checked = $true
$chkAtalhos.Location = New-Object Drawing.Point(14, 22)
$chkAtalhos.Size = New-Object Drawing.Size(320, 22)
$grupo.Controls.Add($chkAtalhos)

$chkIniciar = New-Object Windows.Forms.CheckBox
$chkIniciar.Text = "Iniciar o AutoAgent ao terminar"
$chkIniciar.Checked = $true
$chkIniciar.Location = New-Object Drawing.Point(14, 48)
$chkIniciar.Size = New-Object Drawing.Size(320, 22)
$grupo.Controls.Add($chkIniciar)

$chkOllama = New-Object Windows.Forms.CheckBox
$chkOllama.Text = "Verificar modelos locais (Ollama)"
$chkOllama.Checked = $true
$chkOllama.Location = New-Object Drawing.Point(340, 22)
$chkOllama.Size = New-Object Drawing.Size(290, 22)
$grupo.Controls.Add($chkOllama)

$chkBaixar = New-Object Windows.Forms.CheckBox
$chkBaixar.Text = "Baixar modelo que faltar (~5 GB)"
$chkBaixar.Checked = $false
$chkBaixar.Location = New-Object Drawing.Point(340, 48)
$chkBaixar.Size = New-Object Drawing.Size(290, 22)
$grupo.Controls.Add($chkBaixar)

# --- chave da API ----------------------------------------------------------
$lblChave = New-Object Windows.Forms.Label
$lblChave.Text = "Chave da API DeepSeek (opcional agora; da para editar depois no .env)"
$lblChave.Location = New-Object Drawing.Point(26, 258)
$lblChave.Size = New-Object Drawing.Size(560, 18)
$form.Controls.Add($lblChave)

$txtChave = New-Object Windows.Forms.TextBox
$txtChave.Location = New-Object Drawing.Point(26, 278)
$txtChave.Size = New-Object Drawing.Size(560, 24)
$txtChave.UseSystemPasswordChar = $true
$txtChave.BackColor = [Drawing.Color]::FromArgb(22, 28, 40)
$txtChave.ForeColor = $form.ForeColor
$form.Controls.Add($txtChave)

$linkChave = New-Object Windows.Forms.LinkLabel
$linkChave.Text = "obter chave"
$linkChave.Location = New-Object Drawing.Point(594, 281)
$linkChave.Size = New-Object Drawing.Size(80, 20)
$linkChave.LinkColor = [Drawing.Color]::FromArgb(90, 170, 255)
$linkChave.Add_Click({ Start-Process "https://platform.deepseek.com/api_keys" })
$form.Controls.Add($linkChave)

# --- acao ------------------------------------------------------------------
$btnInstalar = New-Object Windows.Forms.Button
$btnInstalar.Text = "INSTALAR"
$btnInstalar.Location = New-Object Drawing.Point(26, 316)
$btnInstalar.Size = New-Object Drawing.Size(200, 40)
$btnInstalar.BackColor = [Drawing.Color]::FromArgb(59, 130, 246)
$btnInstalar.ForeColor = [Drawing.Color]::White
$btnInstalar.FlatStyle = "Flat"
$btnInstalar.Font = New-Object Drawing.Font("Segoe UI", 11, [Drawing.FontStyle]::Bold)
$form.Controls.Add($btnInstalar)

$btnAbrir = New-Object Windows.Forms.Button
$btnAbrir.Text = "Abrir AutoAgent"
$btnAbrir.Location = New-Object Drawing.Point(236, 316)
$btnAbrir.Size = New-Object Drawing.Size(150, 40)
$btnAbrir.Enabled = $false
$btnAbrir.Visible = $false
$form.Controls.Add($btnAbrir)

$progresso = New-Object Windows.Forms.ProgressBar
$progresso.Location = New-Object Drawing.Point(396, 326)
$progresso.Size = New-Object Drawing.Size(278, 20)
$form.Controls.Add($progresso)

$log = New-Object Windows.Forms.TextBox
$log.Location = New-Object Drawing.Point(26, 370)
$log.Size = New-Object Drawing.Size(648, 180)
$log.Multiline = $true
$log.ReadOnly = $true
$log.ScrollBars = "Vertical"
$log.Font = $fonteMono
$log.BackColor = [Drawing.Color]::FromArgb(8, 11, 16)
$log.ForeColor = [Drawing.Color]::FromArgb(120, 220, 160)
$form.Controls.Add($log)

$rodapeFornecedor = New-Object Windows.Forms.Label
$rodapeFornecedor.Text = "Fornecedor: $fornecedor  |  CNPJ $cnpj"
$rodapeFornecedor.Font = $fonteSub
$rodapeFornecedor.ForeColor = [Drawing.Color]::FromArgb(143, 154, 176)
$rodapeFornecedor.Location = New-Object Drawing.Point(26, 568)
$rodapeFornecedor.Size = New-Object Drawing.Size(696, 18)
$form.Controls.Add($rodapeFornecedor)

$rodapeContato = New-Object Windows.Forms.Label
$rodapeContato.Text = "Contato: $contato"
$rodapeContato.Font = $fonteSub
$rodapeContato.ForeColor = [Drawing.Color]::FromArgb(112, 123, 145)
$rodapeContato.Location = New-Object Drawing.Point(26, 592)
$rodapeContato.Size = New-Object Drawing.Size(320, 18)
$form.Controls.Add($rodapeContato)

$rodapeGitHub = New-Object Windows.Forms.LinkLabel
$rodapeGitHub.Text = "GitHub: @Isaque-Medeiros"
$rodapeGitHub.Font = $fonteSub
$rodapeGitHub.LinkColor = [Drawing.Color]::FromArgb(111, 168, 255)
$rodapeGitHub.ActiveLinkColor = [Drawing.Color]::FromArgb(126, 224, 255)
$rodapeGitHub.Location = New-Object Drawing.Point(370, 592)
$rodapeGitHub.Size = New-Object Drawing.Size(352, 18)
$rodapeGitHub.TextAlign = [Drawing.ContentAlignment]::MiddleRight
$rodapeGitHub.Add_Click({ Start-Process $githubPerfil })
$form.Controls.Add($rodapeGitHub)

function Escrever-Log([string]$texto) {
    $log.AppendText("$texto`r`n")
    $log.SelectionStart = $log.Text.Length
    $log.ScrollToCaret()
    [Windows.Forms.Application]::DoEvents()
}

function Definir-Progresso([int]$valor) {
    $progresso.Value = [Math]::Max(0, [Math]::Min(100, $valor))
    [Windows.Forms.Application]::DoEvents()
}

# --- fluxo de instalacao ---------------------------------------------------
$script:instalou = $false

$btnInstalar.Add_Click({
    $btnInstalar.Enabled = $false
    $txtDestino.Enabled = $false
    $log.Clear()
    $destinoEscolhido = $txtDestino.Text.Trim()

    try {
        Escrever-Log "== AutoAgent =="
        Escrever-Log "Destino: $destinoEscolhido"
        Definir-Progresso 5

        if (-not (Test-Path (Join-Path $RaizApp "autoagent\config.py"))) {
            Escrever-Log "[ERRO] pacote incompleto: nao encontrei autoagent\config.py"
            return
        }
        Escrever-Log "Pacote: $RaizApp"
        Definir-Progresso 15

        # 1) arquivos + pastas + atalhos + registro (script ja testado)
        Escrever-Log "Copiando arquivos..."
        $argumentos = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$Instalador`"", "-Destino", "`"$destinoEscolhido`"")
        if (-not $chkAtalhos.Checked) { $argumentos += @("-SemAtalhos", "-SemRegistro") }
        $saida = & powershell.exe @argumentos 2>&1
        foreach ($linha in $saida) { Escrever-Log "  $linha" }
        Definir-Progresso 55

        # 2) chave da API
        $chave = $txtChave.Text.Trim()
        $envFile = Join-Path $destinoEscolhido ".env"
        if ($chave -and (Test-Path $envFile)) {
            $conteudo = Get-Content $envFile -Raw
            if ($conteudo -match "DEEPSEEK_API_KEY=") {
                $conteudo = $conteudo -replace "DEEPSEEK_API_KEY=.*", "DEEPSEEK_API_KEY=$chave"
            } else {
                $conteudo = $conteudo.TrimEnd() + "`r`nDEEPSEEK_API_KEY=$chave`r`n"
            }
            Set-Content -Path $envFile -Value $conteudo -Encoding UTF8 -NoNewline
            Escrever-Log "Chave da API gravada no .env"
        } elseif (-not $chave) {
            Escrever-Log "Sem chave agora: edite o .env depois (DEEPSEEK_API_KEY)."
        }
        Definir-Progresso 65

        # 3) Ollama / modelos locais
        if ($chkOllama.Checked) {
            Escrever-Log "Verificando Ollama..."
            $ollamaExe = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
            if (-not (Test-Path $ollamaExe)) {
                $comando = Get-Command ollama -ErrorAction SilentlyContinue
                if ($comando) { $ollamaExe = $comando.Source }
            }
            if (-not (Test-Path $ollamaExe)) {
                Escrever-Log "[aviso] Ollama nao encontrado - o sistema usa so a nuvem."
                Escrever-Log "        Instale em https://ollama.com/download e rode este setup de novo."
            } else {
                try {
                    $modelos = (& $ollamaExe list) 2>&1
                    Escrever-Log "  modelos:"
                    foreach ($m in $modelos) { if ($m) { Escrever-Log "    $m" } }
                    $temGemma = ($modelos -join "`n") -match "gemma4"
                    if (-not $temGemma -and $chkBaixar.Checked) {
                        Escrever-Log "  baixando gemma4:e4b-it-qat (pode levar varios minutos)..."
                        & $ollamaExe pull gemma4:e4b-it-qat 2>&1 | ForEach-Object { Escrever-Log "    $_" }
                    } elseif (-not $temGemma) {
                        Escrever-Log "  [aviso] modelo gemma4 ausente (marque a opcao de baixar)."
                    }
                } catch {
                    Escrever-Log "  [aviso] nao consegui consultar o Ollama: $($_.Exception.Message)"
                }
            }
        }
        Definir-Progresso 90

        # 4) abrir ao final
        $script:instalou = $true
        $btnAbrir.Visible = $true
        $btnAbrir.Enabled = $true
        $btnAbrir.Tag = $destinoEscolhido
        Definir-Progresso 100
        Escrever-Log ""
        Escrever-Log "== CONCLUIDO =="
        Escrever-Log "Pasta: $destinoEscolhido"
        Escrever-Log "Atalho 'AutoAgent' na Area de Trabalho."
        if ($chkIniciar.Checked) {
            Escrever-Log "Iniciando o AutoAgent..."
            Start-Process -FilePath (Join-Path $destinoEscolhido "AutoAgent.bat") -WorkingDirectory $destinoEscolhido -WindowStyle Hidden
        }
    } catch {
        Escrever-Log ""
        Escrever-Log "[ERRO] $($_.Exception.Message)"
        Escrever-Log "Detalhes: $($_.ScriptStackTrace)"
    } finally {
        $btnInstalar.Enabled = $true
        $txtDestino.Enabled = $true
    }
})

$btnAbrir.Add_Click({
    $pasta = $btnAbrir.Tag
    if ($pasta -and (Test-Path (Join-Path $pasta "AutoAgent.bat"))) {
        Start-Process -FilePath (Join-Path $pasta "AutoAgent.bat") -WorkingDirectory $pasta
    }
})

[void]$form.ShowDialog()
