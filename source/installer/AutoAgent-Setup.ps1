<#
.SYNOPSIS
    Instalador grafico do Climo (tela unica).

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
    if ($env:LOCALAPPDATA) { $Destino = Join-Path $env:LOCALAPPDATA "Climo" }
    else { $Destino = Join-Path $env:USERPROFILE "Climo" }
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
# Tela (tema claro)
# --------------------------------------------------------------------------- #
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$fornecedor = "Isaque de Medeiros Pinto"
$cnpj = "69.410.752/0001-27"
$githubPerfil = "https://github.com/Isaque-Medeiros"
$contato = "medeirosisaque765@gmail.com"
$versaoTela = "3.3.0"
$iconeSetup = Join-Path $PSScriptRoot "Climo.ico"
$logoSetup = Join-Path $PSScriptRoot "Climo-logo.png"

$corFundo = [Drawing.Color]::FromArgb(255, 255, 255)
$corTexto = [Drawing.Color]::FromArgb(11, 27, 51)
$corMuted = [Drawing.Color]::FromArgb(90, 107, 133)
$corLinha = [Drawing.Color]::FromArgb(228, 234, 243)
$corAccent = [Drawing.Color]::FromArgb(10, 92, 255)
$corAccentHover = [Drawing.Color]::FromArgb(0, 71, 224)
$corCampo = [Drawing.Color]::FromArgb(245, 248, 255)

$form = New-Object Windows.Forms.Form
$form.Text = "Climo - Instalacao"
$form.Size = New-Object Drawing.Size(820, 790)
$form.StartPosition = "CenterScreen"
$form.FormBorderStyle = "FixedSingle"
$form.MaximizeBox = $false
$form.BackColor = $corFundo
$form.ForeColor = $corTexto

if (Test-Path $iconeSetup) {
    try { $form.Icon = [Drawing.Icon]::new($iconeSetup, 64, 64) } catch { }
}

function Aplicar-Arredondado($controle, [int]$raio) {
    try {
        $caminho = New-Object System.Drawing.Drawing2D.GraphicsPath
        $larg = $controle.Width
        $alt = $controle.Height
        $caminho.AddArc(0, 0, $raio, $raio, 180, 90)
        $caminho.AddArc($larg - $raio, 0, $raio, $raio, 270, 90)
        $caminho.AddArc($larg - $raio, $alt - $raio, $raio, $raio, 0, 90)
        $caminho.AddArc(0, $alt - $raio, $raio, $raio, 90, 90)
        $caminho.CloseFigure()
        $controle.Region = New-Object System.Drawing.Region($caminho)
    } catch {
        # arredondamento e opcional
    }
}

# --------------------------------------------------------------------------- #
# Cabecalho em gradiente azul
# --------------------------------------------------------------------------- #
$header = New-Object Windows.Forms.Panel
$header.Location = New-Object Drawing.Point(0, 0)
$header.Size = New-Object Drawing.Size(820, 112)
$header.Add_Paint({
    $retangulo = New-Object Drawing.Rectangle(0, 0, $header.Width, $header.Height)
    $brush = New-Object System.Drawing.Drawing2D.LinearGradientBrush($retangulo, $corAccent, [Drawing.Color]::FromArgb(56, 189, 248), [single]45)
    $_.Graphics.FillRectangle($brush, $retangulo)
    $brush.Dispose()
})
$form.Controls.Add($header)

if (Test-Path $logoSetup) {
    try {
        $logo = New-Object Windows.Forms.PictureBox
        $logo.Image = [Drawing.Image]::FromFile($logoSetup)
        $logo.Location = New-Object Drawing.Point(28, 22)
        $logo.Size = New-Object Drawing.Size(58, 58)
        $logo.SizeMode = [Windows.Forms.PictureBoxSizeMode]::Zoom
        $logo.Parent = $header
        $logo.BackColor = [Drawing.Color]::Transparent
        $logo.TabStop = $false
        $header.Controls.Add($logo)
    } catch { }
}

$titulo = New-Object Windows.Forms.Label
$titulo.Text = "Climo"
$titulo.Font = New-Object Drawing.Font("Segoe UI", 20, [Drawing.FontStyle]::Bold)
$titulo.ForeColor = [Drawing.Color]::White
$titulo.Location = New-Object Drawing.Point(100, 20)
$titulo.Size = New-Object Drawing.Size(360, 40)
$titulo.Parent = $header
$titulo.BackColor = [Drawing.Color]::Transparent
$header.Controls.Add($titulo)

$subtitulo = New-Object Windows.Forms.Label
$subtitulo.Text = "Auto Agent para Windows - instale e configure em uma tela."
$subtitulo.Font = New-Object Drawing.Font("Segoe UI", 9)
$subtitulo.ForeColor = [Drawing.Color]::FromArgb(232, 244, 255)
$subtitulo.Location = New-Object Drawing.Point(102, 58)
$subtitulo.Size = New-Object Drawing.Size(560, 20)
$subtitulo.Parent = $header
$subtitulo.BackColor = [Drawing.Color]::Transparent
$header.Controls.Add($subtitulo)

$lblVersao = New-Object Windows.Forms.Label
$lblVersao.Text = "v$versaoTela"
$lblVersao.Font = New-Object Drawing.Font("Consolas", 9)
$lblVersao.ForeColor = [Drawing.Color]::FromArgb(232, 244, 255)
$lblVersao.Location = New-Object Drawing.Point(736, 24)
$lblVersao.Size = New-Object Drawing.Size(60, 20)
$lblVersao.TextAlign = [Drawing.ContentAlignment]::MiddleRight
$lblVersao.Parent = $header
$lblVersao.BackColor = [Drawing.Color]::Transparent
$header.Controls.Add($lblVersao)

# --------------------------------------------------------------------------- #
# Destino
# --------------------------------------------------------------------------- #
$lblDestino = New-Object Windows.Forms.Label
$lblDestino.Text = "Pasta de instalacao"
$lblDestino.Font = New-Object Drawing.Font("Segoe UI", 9, [Drawing.FontStyle]::Bold)
$lblDestino.ForeColor = $corTexto
$lblDestino.Location = New-Object Drawing.Point(28, 130)
$lblDestino.Size = New-Object Drawing.Size(240, 20)
$form.Controls.Add($lblDestino)

$txtDestino = New-Object Windows.Forms.TextBox
$txtDestino.Text = $Destino
$txtDestino.Location = New-Object Drawing.Point(28, 154)
$txtDestino.Size = New-Object Drawing.Size(672, 26)
$txtDestino.BackColor = $corCampo
$txtDestino.ForeColor = $corTexto
$txtDestino.BorderStyle = "FixedSingle"
$form.Controls.Add($txtDestino)

$btnProcurar = New-Object Windows.Forms.Button
$btnProcurar.Text = "Procurar"
$btnProcurar.Location = New-Object Drawing.Point(712, 152)
$btnProcurar.Size = New-Object Drawing.Size(80, 30)
$btnProcurar.BackColor = $corFundo
$btnProcurar.ForeColor = $corTexto
$btnProcurar.FlatStyle = "Flat"
$btnProcurar.FlatAppearance.BorderColor = $corLinha
$btnProcurar.Add_Click({
    $dialogo = New-Object Windows.Forms.FolderBrowserDialog
    $dialogo.Description = "Escolha a pasta de instalacao"
    if ($dialogo.ShowDialog() -eq "OK") { $txtDestino.Text = $dialogo.SelectedPath }
})
$form.Controls.Add($btnProcurar)

# --------------------------------------------------------------------------- #
# Opcoes
# --------------------------------------------------------------------------- #
$grupo = New-Object Windows.Forms.GroupBox
$grupo.Text = " Opcoes "
$grupo.Font = New-Object Drawing.Font("Segoe UI", 9, [Drawing.FontStyle]::Bold)
$grupo.ForeColor = $corTexto
$grupo.Location = New-Object Drawing.Point(28, 194)
$grupo.Size = New-Object Drawing.Size(764, 96)
$grupo.BackColor = $corFundo
$form.Controls.Add($grupo)

$chkAtalhos = New-Object Windows.Forms.CheckBox
$chkAtalhos.Text = "Criar atalhos e iniciar com o Windows"
$chkAtalhos.Checked = $true
$chkAtalhos.Location = New-Object Drawing.Point(16, 24)
$chkAtalhos.Size = New-Object Drawing.Size(340, 24)
$chkAtalhos.BackColor = $corFundo
$grupo.Controls.Add($chkAtalhos)

$chkIniciar = New-Object Windows.Forms.CheckBox
$chkIniciar.Text = "Iniciar o Climo ao terminar"
$chkIniciar.Checked = $true
$chkIniciar.Location = New-Object Drawing.Point(16, 54)
$chkIniciar.Size = New-Object Drawing.Size(340, 24)
$chkIniciar.BackColor = $corFundo
$grupo.Controls.Add($chkIniciar)

$chkOllama = New-Object Windows.Forms.CheckBox
$chkOllama.Text = "Verificar modelos locais (Ollama)"
$chkOllama.Checked = $true
$chkOllama.Location = New-Object Drawing.Point(382, 24)
$chkOllama.Size = New-Object Drawing.Size(340, 24)
$chkOllama.BackColor = $corFundo
$grupo.Controls.Add($chkOllama)

$chkBaixar = New-Object Windows.Forms.CheckBox
$chkBaixar.Text = "Baixar modelo que faltar (~5 GB)"
$chkBaixar.Checked = $false
$chkBaixar.Location = New-Object Drawing.Point(382, 54)
$chkBaixar.Size = New-Object Drawing.Size(340, 24)
$chkBaixar.BackColor = $corFundo
$grupo.Controls.Add($chkBaixar)

# --------------------------------------------------------------------------- #
# Chave da API
# --------------------------------------------------------------------------- #
$lblChave = New-Object Windows.Forms.Label
$lblChave.Text = "Chave da API DeepSeek (opcional; da para editar depois no .env)"
$lblChave.Font = New-Object Drawing.Font("Segoe UI", 9, [Drawing.FontStyle]::Bold)
$lblChave.ForeColor = $corTexto
$lblChave.Location = New-Object Drawing.Point(28, 302)
$lblChave.Size = New-Object Drawing.Size(640, 20)
$form.Controls.Add($lblChave)

$txtChave = New-Object Windows.Forms.TextBox
$txtChave.Location = New-Object Drawing.Point(28, 326)
$txtChave.Size = New-Object Drawing.Size(672, 26)
$txtChave.UseSystemPasswordChar = $true
$txtChave.BackColor = $corCampo
$txtChave.ForeColor = $corTexto
$txtChave.BorderStyle = "FixedSingle"
$form.Controls.Add($txtChave)

$linkChave = New-Object Windows.Forms.LinkLabel
$linkChave.Text = "obter chave"
$linkChave.Location = New-Object Drawing.Point(712, 330)
$linkChave.Size = New-Object Drawing.Size(80, 20)
$linkChave.LinkColor = $corAccent
$linkChave.ActiveLinkColor = $corAccentHover
$linkChave.Add_Click({ Start-Process "https://platform.deepseek.com/api_keys" })
$form.Controls.Add($linkChave)

# --------------------------------------------------------------------------- #
# Acoes
# --------------------------------------------------------------------------- #
$btnInstalar = New-Object Windows.Forms.Button
$btnInstalar.Text = "INSTALAR"
$btnInstalar.Location = New-Object Drawing.Point(28, 372)
$btnInstalar.Size = New-Object Drawing.Size(210, 48)
$btnInstalar.BackColor = $corAccent
$btnInstalar.ForeColor = [Drawing.Color]::White
$btnInstalar.FlatStyle = "Flat"
$btnInstalar.FlatAppearance.BorderSize = 0
$btnInstalar.FlatAppearance.MouseOverBackColor = $corAccentHover
$btnInstalar.FlatAppearance.MouseDownBackColor = [Drawing.Color]::FromArgb(3, 53, 192)
$btnInstalar.Font = New-Object Drawing.Font("Segoe UI", 11, [Drawing.FontStyle]::Bold)
Aplicar-Arredondado $btnInstalar 24
$form.Controls.Add($btnInstalar)

$btnAbrir = New-Object Windows.Forms.Button
$btnAbrir.Text = "Abrir Climo"
$btnAbrir.Location = New-Object Drawing.Point(250, 372)
$btnAbrir.Size = New-Object Drawing.Size(170, 48)
$btnAbrir.Enabled = $false
$btnAbrir.Visible = $false
$btnAbrir.BackColor = $corFundo
$btnAbrir.ForeColor = $corTexto
$btnAbrir.FlatStyle = "Flat"
$btnAbrir.FlatAppearance.BorderColor = $corAccent
$btnAbrir.Font = New-Object Drawing.Font("Segoe UI", 10, [Drawing.FontStyle]::Bold)
$form.Controls.Add($btnAbrir)

$progresso = New-Object Windows.Forms.ProgressBar
$progresso.Location = New-Object Drawing.Point(440, 388)
$progresso.Size = New-Object Drawing.Size(352, 18)
$form.Controls.Add($progresso)

$log = New-Object Windows.Forms.TextBox
$log.Location = New-Object Drawing.Point(28, 436)
$log.Size = New-Object Drawing.Size(764, 208)
$log.Multiline = $true
$log.ReadOnly = $true
$log.ScrollBars = "Vertical"
$log.Font = New-Object Drawing.Font("Consolas", 9)
$log.BackColor = [Drawing.Color]::FromArgb(248, 250, 254)
$log.ForeColor = $corTexto
$log.BorderStyle = "FixedSingle"
$form.Controls.Add($log)

# --------------------------------------------------------------------------- #
# Rodape
# --------------------------------------------------------------------------- #
$linhaRodape = New-Object Windows.Forms.Panel
$linhaRodape.Location = New-Object Drawing.Point(28, 662)
$linhaRodape.Size = New-Object Drawing.Size(764, 1)
$linhaRodape.BackColor = $corLinha
$form.Controls.Add($linhaRodape)

$rodapeFornecedor = New-Object Windows.Forms.Label
$rodapeFornecedor.Text = "Fornecedor: $fornecedor  |  CNPJ $cnpj"
$rodapeFornecedor.Font = New-Object Drawing.Font("Segoe UI", 8)
$rodapeFornecedor.ForeColor = $corMuted
$rodapeFornecedor.Location = New-Object Drawing.Point(28, 674)
$rodapeFornecedor.Size = New-Object Drawing.Size(520, 18)
$form.Controls.Add($rodapeFornecedor)

$rodapeContato = New-Object Windows.Forms.Label
$rodapeContato.Text = "Contato: $contato"
$rodapeContato.Font = New-Object Drawing.Font("Segoe UI", 8)
$rodapeContato.ForeColor = $corMuted
$rodapeContato.Location = New-Object Drawing.Point(28, 698)
$rodapeContato.Size = New-Object Drawing.Size(360, 18)
$form.Controls.Add($rodapeContato)

$rodapeGitHub = New-Object Windows.Forms.LinkLabel
$rodapeGitHub.Text = "GitHub: @Isaque-Medeiros"
$rodapeGitHub.Font = New-Object Drawing.Font("Segoe UI", 8)
$rodapeGitHub.LinkColor = $corAccent
$rodapeGitHub.ActiveLinkColor = $corAccentHover
$rodapeGitHub.Location = New-Object Drawing.Point(560, 698)
$rodapeGitHub.Size = New-Object Drawing.Size(232, 18)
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

# --------------------------------------------------------------------------- #
# Fluxo de instalacao
# --------------------------------------------------------------------------- #
$script:instalou = $false

$btnInstalar.Add_Click({
    $btnInstalar.Enabled = $false
    $txtDestino.Enabled = $false
    $log.Clear()
    $destinoEscolhido = $txtDestino.Text.Trim()

    try {
        Escrever-Log "== Climo =="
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
        Escrever-Log "Atalho 'Climo' na Area de Trabalho."
        if ($chkIniciar.Checked) {
            Escrever-Log "Iniciando o Climo..."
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
