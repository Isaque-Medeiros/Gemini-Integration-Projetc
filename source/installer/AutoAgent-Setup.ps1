<#
.SYNOPSIS
    Instalador grafico moderno do Climo 3.3.0 (tela unica simples para leigos).

.DESCRIPTION
    Coleta pasta de destino, provedor de IA (Gemini, DeepSeek ou Ollama),
    modo de acesso pelo celular (PC/Tailscale ou Wi-Fi) e token da Central Web,
    chamando por baixo installer\Instalar.ps1.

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

$Raiz = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }
$Instalador = Join-Path $Raiz "installer\Instalar.ps1"
if (-not (Test-Path $Instalador)) {
    $Instalador = Join-Path $Raiz "Instalar.ps1"
}
$RaizApp = if (Test-Path (Join-Path $Raiz "autoagent\config.py")) { $Raiz } else { Split-Path -Parent (Split-Path -Parent $Instalador) }

if (-not $Destino) {
    if ($env:LOCALAPPDATA) { $Destino = Join-Path $env:LOCALAPPDATA "Climo" }
    else { $Destino = Join-Path $env:USERPROFILE "Climo" }
}

function Set-EnvValue([string]$Content, [string]$Key, [string]$Value) {
    $pattern = "(?m)^" + [regex]::Escape($Key) + "=.*$"
    $line = "$Key=$Value"
    if ($Content -match $pattern) {
        return [regex]::Replace($Content, $pattern, $line)
    }
    return ($Content.TrimEnd() + "`r`n" + $line + "`r`n")
}

function New-RandomToken {
    $bytes = New-Object byte[] 24
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $b64 = [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
    return $b64
}

function Get-LocalLanIP {
    $fallback = "127.0.0.1"
    try {
        $candidatos = New-Object System.Collections.Generic.List[string]
        foreach ($nic in [System.Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
            if ($nic.OperationalStatus -ne [System.Net.NetworkInformation.OperationalStatus]::Up) { continue }
            if ($nic.NetworkInterfaceType -eq [System.Net.NetworkInformation.NetworkInterfaceType]::Loopback) { continue }
            $props = $nic.GetIPProperties()
            foreach ($ua in $props.UnicastAddresses) {
                if ($ua.Address.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetwork) {
                    $ip = $ua.Address.ToString()
                    if ($ip -and -not $ip.StartsWith("127.") -and -not $ip.StartsWith("169.254.")) {
                        [void]$candidatos.Add($ip)
                    }
                }
            }
        }
        foreach ($c in $candidatos) {
            if ($c.StartsWith("192.168.") -or $c.StartsWith("10.")) { return $c }
        }
        if ($candidatos.Count -gt 0) { return $candidatos[0] }
    } catch { }
    return $fallback
}

function Get-ReadyLink([bool]$ModoWifi, [string]$Token) {
    $hostIp = if ($ModoWifi) { Get-LocalLanIP } else { "127.0.0.1" }
    $baseUrl = "http://${hostIp}:8787/"
    if ($Token) {
        return ($baseUrl + "?token=" + [Uri]::EscapeDataString($Token))
    }
    return $baseUrl
}

# --------------------------------------------------------------------------- #
# Modo silencioso (testes / automacao)
# --------------------------------------------------------------------------- #
if ($SemTela) {
    Write-Host "[setup] instalando em $Destino"
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $Instalador -Destino $Destino
    $envFile = Join-Path $Destino ".env"
    if (Test-Path $envFile) {
        $conteudo = Get-Content $envFile -Raw
        if ($ChaveApi) {
            if ($ChaveApi.StartsWith("AIza")) {
                $conteudo = Set-EnvValue $conteudo "GEMINI_API_KEY" $ChaveApi
                $conteudo = Set-EnvValue $conteudo "DEFAULT_MODEL" "gemini-flash"
            } else {
                $conteudo = Set-EnvValue $conteudo "DEEPSEEK_API_KEY" $ChaveApi
            }
        }
        $conteudo = Set-EnvValue $conteudo "INBOX_ENABLED" "true"
        if ($conteudo -notmatch "(?m)^INBOX_TOKEN=.+") {
            $conteudo = Set-EnvValue $conteudo "INBOX_TOKEN" (New-RandomToken)
        }
        Set-Content -Path $envFile -Value $conteudo -Encoding UTF8 -NoNewline
    }
    Write-Host "[setup] concluido"
    exit 0
}

# --------------------------------------------------------------------------- #
# Interface Grafica Moderna (WinForms com paineis limpos e tema oficial)
# --------------------------------------------------------------------------- #
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()

$fornecedor = "Isaque de Medeiros Pinto"
$cnpj = "69.410.752/0001-27"
$githubPerfil = "https://github.com/Isaque-Medeiros"
$contato = "medeirosisaque765@gmail.com"
$versaoTela = "3.3.0"
$iconeSetup = Join-Path $PSScriptRoot "Climo.ico"
$logoSetup = Join-Path $PSScriptRoot "Climo-logo.png"

$corCanvas = [Drawing.Color]::FromArgb(244, 247, 252)
$corSurface = [Drawing.Color]::FromArgb(255, 255, 255)
$corTexto = [Drawing.Color]::FromArgb(11, 27, 51)
$corMuted = [Drawing.Color]::FromArgb(90, 107, 133)
$corLinha = [Drawing.Color]::FromArgb(228, 234, 243)
$corAccent = [Drawing.Color]::FromArgb(10, 92, 255)
$corAccentHover = [Drawing.Color]::FromArgb(0, 71, 224)
$corCampo = [Drawing.Color]::FromArgb(248, 250, 255)

$form = New-Object Windows.Forms.Form
$form.Text = "Climo $versaoTela - Instalador Oficial"
$form.ClientSize = New-Object Drawing.Size(848, 790)
$form.StartPosition = "CenterScreen"
$form.FormBorderStyle = "FixedSingle"
$form.MaximizeBox = $false
$form.BackColor = $corCanvas
$form.ForeColor = $corTexto

if (Test-Path $iconeSetup) {
    try { $form.Icon = [Drawing.Icon]::new($iconeSetup, 64, 64) } catch { }
}

function Add-CardBorder($panel) {
    $panel.Add_Paint({
        param($sender, $e)
        $pen = New-Object Drawing.Pen($corLinha, 1)
        $e.Graphics.DrawRectangle($pen, 0, 0, $sender.Width - 1, $sender.Height - 1)
        $pen.Dispose()
    })
}

# --------------------------------------------------------------------------- #
# Cabecalho limpo azul Climo
# --------------------------------------------------------------------------- #
$header = New-Object Windows.Forms.Panel
$header.Location = New-Object Drawing.Point(0, 0)
$header.Size = New-Object Drawing.Size(848, 84)
$header.Add_Paint({
    $rect = New-Object Drawing.Rectangle(0, 0, $header.Width, $header.Height)
    $brush = New-Object System.Drawing.Drawing2D.LinearGradientBrush(
        $rect, $corAccent, [Drawing.Color]::FromArgb(0, 71, 224), [single]25
    )
    $_.Graphics.FillRectangle($brush, $rect)
    $brush.Dispose()
})
$form.Controls.Add($header)

if (Test-Path $logoSetup) {
    try {
        $logo = New-Object Windows.Forms.PictureBox
        $logo.Image = [Drawing.Image]::FromFile($logoSetup)
        $logo.Location = New-Object Drawing.Point(28, 17)
        $logo.Size = New-Object Drawing.Size(48, 48)
        $logo.SizeMode = [Windows.Forms.PictureBoxSizeMode]::Zoom
        $logo.BackColor = [Drawing.Color]::Transparent
        $header.Controls.Add($logo)
    } catch { }
}

$titulo = New-Object Windows.Forms.Label
$titulo.Text = "Climo."
$titulo.Font = New-Object Drawing.Font("Segoe UI", 19, [Drawing.FontStyle]::Bold)
$titulo.ForeColor = [Drawing.Color]::White
$titulo.Location = New-Object Drawing.Point(90, 14)
$titulo.Size = New-Object Drawing.Size(220, 34)
$titulo.BackColor = [Drawing.Color]::Transparent
$header.Controls.Add($titulo)

$subtitulo = New-Object Windows.Forms.Label
$subtitulo.Text = "Assistente para Windows - controle seu computador pelo PC ou pelo celular."
$subtitulo.Font = New-Object Drawing.Font("Segoe UI", 9.5)
$subtitulo.ForeColor = [Drawing.Color]::FromArgb(228, 240, 255)
$subtitulo.Location = New-Object Drawing.Point(92, 48)
$subtitulo.Size = New-Object Drawing.Size(600, 22)
$subtitulo.BackColor = [Drawing.Color]::Transparent
$header.Controls.Add($subtitulo)

$lblVersao = New-Object Windows.Forms.Label
$lblVersao.Text = "v$versaoTela"
$lblVersao.Font = New-Object Drawing.Font("Consolas", 10, [Drawing.FontStyle]::Bold)
$lblVersao.ForeColor = [Drawing.Color]::White
$lblVersao.Location = New-Object Drawing.Point(716, 26)
$lblVersao.Size = New-Object Drawing.Size(104, 24)
$lblVersao.TextAlign = [Drawing.ContentAlignment]::MiddleRight
$lblVersao.BackColor = [Drawing.Color]::Transparent
$header.Controls.Add($lblVersao)

# --------------------------------------------------------------------------- #
# Painel 1: Pasta de instalacao & Atalhos
# --------------------------------------------------------------------------- #
$cardDestino = New-Object Windows.Forms.Panel
$cardDestino.Location = New-Object Drawing.Point(28, 98)
$cardDestino.Size = New-Object Drawing.Size(792, 118)
$cardDestino.BackColor = $corSurface
Add-CardBorder $cardDestino
$form.Controls.Add($cardDestino)

$lblDestino = New-Object Windows.Forms.Label
$lblDestino.Text = "01. Onde instalar (nao precisa senha de administrador)"
$lblDestino.Font = New-Object Drawing.Font("Segoe UI", 9.5, [Drawing.FontStyle]::Bold)
$lblDestino.ForeColor = $corTexto
$lblDestino.Location = New-Object Drawing.Point(18, 12)
$lblDestino.Size = New-Object Drawing.Size(560, 22)
$cardDestino.Controls.Add($lblDestino)

$txtDestino = New-Object Windows.Forms.TextBox
$txtDestino.Text = $Destino
$txtDestino.Font = New-Object Drawing.Font("Consolas", 9.5)
$txtDestino.Location = New-Object Drawing.Point(18, 40)
$txtDestino.Size = New-Object Drawing.Size(650, 26)
$txtDestino.BackColor = $corCampo
$txtDestino.ForeColor = $corTexto
$txtDestino.BorderStyle = "FixedSingle"
$cardDestino.Controls.Add($txtDestino)

$btnProcurar = New-Object Windows.Forms.Button
$btnProcurar.Text = "Procurar"
$btnProcurar.Location = New-Object Drawing.Point(678, 39)
$btnProcurar.Size = New-Object Drawing.Size(96, 28)
$btnProcurar.BackColor = $corSurface
$btnProcurar.ForeColor = $corTexto
$btnProcurar.FlatStyle = "Flat"
$btnProcurar.FlatAppearance.BorderColor = $corLinha
$btnProcurar.Font = New-Object Drawing.Font("Segoe UI", 9)
$btnProcurar.Add_Click({
    $dialogo = New-Object Windows.Forms.FolderBrowserDialog
    $dialogo.Description = "Escolha a pasta de instalacao do Climo"
    if ($dialogo.ShowDialog() -eq "OK") { $txtDestino.Text = $dialogo.SelectedPath }
})
$cardDestino.Controls.Add($btnProcurar)

$chkAtalhos = New-Object Windows.Forms.CheckBox
$chkAtalhos.Text = "Criar atalho na Area de Trabalho e abrir ao ligar o Windows"
$chkAtalhos.Checked = $true
$chkAtalhos.Font = New-Object Drawing.Font("Segoe UI", 9)
$chkAtalhos.Location = New-Object Drawing.Point(18, 80)
$chkAtalhos.Size = New-Object Drawing.Size(410, 24)
$cardDestino.Controls.Add($chkAtalhos)

$chkIniciar = New-Object Windows.Forms.CheckBox
$chkIniciar.Text = "Abrir o Climo assim que concluir"
$chkIniciar.Checked = $true
$chkIniciar.Font = New-Object Drawing.Font("Segoe UI", 9)
$chkIniciar.Location = New-Object Drawing.Point(446, 80)
$chkIniciar.Size = New-Object Drawing.Size(320, 24)
$cardDestino.Controls.Add($chkIniciar)

# --------------------------------------------------------------------------- #
# Painel 2: Escolher Inteligencia Artificial
# --------------------------------------------------------------------------- #
$cardIA = New-Object Windows.Forms.Panel
$cardIA.Location = New-Object Drawing.Point(28, 228)
$cardIA.Size = New-Object Drawing.Size(792, 146)
$cardIA.BackColor = $corSurface
Add-CardBorder $cardIA
$form.Controls.Add($cardIA)

$lblConfig = New-Object Windows.Forms.Label
$lblConfig.Text = "02. Escolher Inteligencia Artificial (pode mudar depois dentro do app)"
$lblConfig.Font = New-Object Drawing.Font("Segoe UI", 9.5, [Drawing.FontStyle]::Bold)
$lblConfig.ForeColor = $corTexto
$lblConfig.Location = New-Object Drawing.Point(18, 12)
$lblConfig.Size = New-Object Drawing.Size(640, 22)
$cardIA.Controls.Add($lblConfig)

$lblProvedor = New-Object Windows.Forms.Label
$lblProvedor.Text = "IA Principal:"
$lblProvedor.Font = New-Object Drawing.Font("Segoe UI", 9)
$lblProvedor.ForeColor = $corMuted
$lblProvedor.Location = New-Object Drawing.Point(18, 44)
$lblProvedor.Size = New-Object Drawing.Size(86, 22)
$cardIA.Controls.Add($lblProvedor)

$cmbProvedor = New-Object Windows.Forms.ComboBox
$cmbProvedor.DropDownStyle = "DropDownList"
$cmbProvedor.Font = New-Object Drawing.Font("Segoe UI", 9)
[void]$cmbProvedor.Items.Add("Google Gemini - Recomendado (enxerga tela e desenha)")
[void]$cmbProvedor.Items.Add("DeepSeek API - Economico para texto e codigo")
[void]$cmbProvedor.Items.Add("Ollama Offline - Gratis sem internet")
$cmbProvedor.SelectedIndex = 0
$cmbProvedor.Location = New-Object Drawing.Point(108, 41)
$cmbProvedor.Size = New-Object Drawing.Size(344, 26)
$cardIA.Controls.Add($cmbProvedor)

$lblChave = New-Object Windows.Forms.Label
$lblChave.Text = "Chave:"
$lblChave.Font = New-Object Drawing.Font("Segoe UI", 9)
$lblChave.ForeColor = $corMuted
$lblChave.Location = New-Object Drawing.Point(464, 44)
$lblChave.Size = New-Object Drawing.Size(48, 22)
$cardIA.Controls.Add($lblChave)

$txtChave = New-Object Windows.Forms.TextBox
$txtChave.Location = New-Object Drawing.Point(514, 41)
$txtChave.Size = New-Object Drawing.Size(134, 26)
$txtChave.UseSystemPasswordChar = $true
$txtChave.BackColor = $corCampo
$txtChave.ForeColor = $corTexto
$txtChave.BorderStyle = "FixedSingle"
$cardIA.Controls.Add($txtChave)

$btnColarChave = New-Object Windows.Forms.Button
$btnColarChave.Text = "Colar"
$btnColarChave.Location = New-Object Drawing.Point(654, 40)
$btnColarChave.Size = New-Object Drawing.Size(56, 28)
$btnColarChave.BackColor = $corSurface
$btnColarChave.ForeColor = $corAccent
$btnColarChave.FlatStyle = "Flat"
$btnColarChave.FlatAppearance.BorderColor = $corLinha
$btnColarChave.Font = New-Object Drawing.Font("Segoe UI", 8.5, [Drawing.FontStyle]::Bold)
$btnColarChave.Add_Click({
    try {
        $clip = [Windows.Forms.Clipboard]::GetText()
        if ($clip) {
            $txtChave.Text = $clip.Trim()
            $btnColarChave.Text = "Ok!"
        }
    } catch { }
})
$cardIA.Controls.Add($btnColarChave)

$btnVerChave = New-Object Windows.Forms.Button
$btnVerChave.Text = "Ver"
$btnVerChave.Location = New-Object Drawing.Point(716, 40)
$btnVerChave.Size = New-Object Drawing.Size(58, 28)
$btnVerChave.BackColor = $corSurface
$btnVerChave.ForeColor = $corTexto
$btnVerChave.FlatStyle = "Flat"
$btnVerChave.FlatAppearance.BorderColor = $corLinha
$btnVerChave.Font = New-Object Drawing.Font("Segoe UI", 8.5)
$btnVerChave.Add_Click({
    $txtChave.UseSystemPasswordChar = -not $txtChave.UseSystemPasswordChar
    $btnVerChave.Text = if ($txtChave.UseSystemPasswordChar) { "Ver" } else { "Ocultar" }
})
$cardIA.Controls.Add($btnVerChave)

$lblDicaChave = New-Object Windows.Forms.Label
$lblDicaChave.Text = "Pode deixar a chave em branco agora e colar depois dentro da Central Web."
$lblDicaChave.Font = New-Object Drawing.Font("Segoe UI", 8.5)
$lblDicaChave.ForeColor = $corMuted
$lblDicaChave.Location = New-Object Drawing.Point(18, 76)
$lblDicaChave.Size = New-Object Drawing.Size(530, 20)
$cardIA.Controls.Add($lblDicaChave)

$linkChave = New-Object Windows.Forms.LinkLabel
$linkChave.Text = "Obter chave Gemini gratis ->"
$linkChave.Location = New-Object Drawing.Point(564, 76)
$linkChave.Size = New-Object Drawing.Size(210, 20)
$linkChave.TextAlign = [Drawing.ContentAlignment]::MiddleRight
$linkChave.LinkColor = $corAccent
$linkChave.Add_Click({
    if ($cmbProvedor.SelectedIndex -eq 1) {
        Start-Process "https://platform.deepseek.com/api_keys"
    } elseif ($cmbProvedor.SelectedIndex -eq 2) {
        Start-Process "https://ollama.com/download"
    } else {
        Start-Process "https://aistudio.google.com/apikey"
    }
})
$cardIA.Controls.Add($linkChave)

$chkOllama = New-Object Windows.Forms.CheckBox
$chkOllama.Text = "Detectar modelos locais no PC (Ollama)"
$chkOllama.Checked = $true
$chkOllama.Font = New-Object Drawing.Font("Segoe UI", 9)
$chkOllama.Location = New-Object Drawing.Point(18, 108)
$chkOllama.Size = New-Object Drawing.Size(360, 24)
$cardIA.Controls.Add($chkOllama)

$chkBaixar = New-Object Windows.Forms.CheckBox
$chkBaixar.Text = "Baixar modelo offline gemma4 (~5 GB) se ausente"
$chkBaixar.Checked = $false
$chkBaixar.Font = New-Object Drawing.Font("Segoe UI", 9)
$chkBaixar.Location = New-Object Drawing.Point(406, 108)
$chkBaixar.Size = New-Object Drawing.Size(368, 24)
$cardIA.Controls.Add($chkBaixar)

$cmbProvedor.Add_SelectedIndexChanged({
    if ($cmbProvedor.SelectedIndex -eq 1) {
        $linkChave.Text = "Obter chave DeepSeek ->"
        $txtChave.Enabled = $true
        $btnColarChave.Enabled = $true
    } elseif ($cmbProvedor.SelectedIndex -eq 2) {
        $linkChave.Text = "Baixar Ollama gratis ->"
        $txtChave.Enabled = $false
        $btnColarChave.Enabled = $false
    } else {
        $linkChave.Text = "Obter chave Gemini gratis ->"
        $txtChave.Enabled = $true
        $btnColarChave.Enabled = $true
    }
})

# --------------------------------------------------------------------------- #
# Painel 3: Usar pelo Celular e Navegador
# --------------------------------------------------------------------------- #
$cardCelular = New-Object Windows.Forms.Panel
$cardCelular.Location = New-Object Drawing.Point(28, 386)
$cardCelular.Size = New-Object Drawing.Size(792, 134)
$cardCelular.BackColor = $corSurface
Add-CardBorder $cardCelular
$form.Controls.Add($cardCelular)

$lblCelular = New-Object Windows.Forms.Label
$lblCelular.Text = "03. Usar pelo Celular e Navegador"
$lblCelular.Font = New-Object Drawing.Font("Segoe UI", 9.5, [Drawing.FontStyle]::Bold)
$lblCelular.ForeColor = $corTexto
$lblCelular.Location = New-Object Drawing.Point(18, 12)
$lblCelular.Size = New-Object Drawing.Size(360, 22)
$cardCelular.Controls.Add($lblCelular)

$chkCentral = New-Object Windows.Forms.CheckBox
$chkCentral.Text = "Ativar Central Web e controle pelo celular (porta 8787)"
$chkCentral.Checked = $true
$chkCentral.Font = New-Object Drawing.Font("Segoe UI", 9)
$chkCentral.Location = New-Object Drawing.Point(390, 12)
$chkCentral.Size = New-Object Drawing.Size(386, 24)
$cardCelular.Controls.Add($chkCentral)

$lblRede = New-Object Windows.Forms.Label
$lblRede.Text = "Onde acessar:"
$lblRede.Font = New-Object Drawing.Font("Segoe UI", 9)
$lblRede.ForeColor = $corMuted
$lblRede.Location = New-Object Drawing.Point(18, 48)
$lblRede.Size = New-Object Drawing.Size(96, 22)
$cardCelular.Controls.Add($lblRede)

$cmbRede = New-Object Windows.Forms.ComboBox
$cmbRede.DropDownStyle = "DropDownList"
$cmbRede.Font = New-Object Drawing.Font("Segoe UI", 9)
[void]$cmbRede.Items.Add("Somente neste PC ou via Tailscale / Tunel (Mais seguro)")
[void]$cmbRede.Items.Add("Mesma rede Wi-Fi de casa / escritorio (Abre pelo IP do PC)")
$cmbRede.SelectedIndex = 0
$cmbRede.Location = New-Object Drawing.Point(122, 45)
$cmbRede.Size = New-Object Drawing.Size(652, 26)
$cardCelular.Controls.Add($cmbRede)

$lblToken = New-Object Windows.Forms.Label
$lblToken.Text = "Codigo acesso:"
$lblToken.Font = New-Object Drawing.Font("Segoe UI", 9)
$lblToken.ForeColor = $corMuted
$lblToken.Location = New-Object Drawing.Point(18, 89)
$lblToken.Size = New-Object Drawing.Size(98, 22)
$cardCelular.Controls.Add($lblToken)

$txtToken = New-Object Windows.Forms.TextBox
$txtToken.Text = (New-RandomToken)
$txtToken.Font = New-Object Drawing.Font("Consolas", 9)
$txtToken.Location = New-Object Drawing.Point(122, 86)
$txtToken.Size = New-Object Drawing.Size(408, 26)
$txtToken.BackColor = $corCampo
$txtToken.ForeColor = $corTexto
$txtToken.BorderStyle = "FixedSingle"
$cardCelular.Controls.Add($txtToken)

$btnGerarToken = New-Object Windows.Forms.Button
$btnGerarToken.Text = "Gerar novo"
$btnGerarToken.Location = New-Object Drawing.Point(538, 85)
$btnGerarToken.Size = New-Object Drawing.Size(92, 28)
$btnGerarToken.BackColor = $corSurface
$btnGerarToken.FlatStyle = "Flat"
$btnGerarToken.FlatAppearance.BorderColor = $corLinha
$btnGerarToken.Font = New-Object Drawing.Font("Segoe UI", 8.5)
$btnGerarToken.Add_Click({
    $txtToken.Text = (New-RandomToken)
    $btnCopiarLink.Text = "Copiar link pronto"
})
$cardCelular.Controls.Add($btnGerarToken)

$btnCopiarLink = New-Object Windows.Forms.Button
$btnCopiarLink.Text = "Copiar link pronto"
$btnCopiarLink.Location = New-Object Drawing.Point(638, 85)
$btnCopiarLink.Size = New-Object Drawing.Size(136, 28)
$btnCopiarLink.BackColor = $corCampo
$btnCopiarLink.ForeColor = $corAccent
$btnCopiarLink.FlatStyle = "Flat"
$btnCopiarLink.FlatAppearance.BorderColor = $corAccent
$btnCopiarLink.Font = New-Object Drawing.Font("Segoe UI", 8.5, [Drawing.FontStyle]::Bold)
$btnCopiarLink.Add_Click({
    $tok = $txtToken.Text.Trim()
    if (-not $tok) { $tok = New-RandomToken; $txtToken.Text = $tok }
    $modoWifi = ($cmbRede.SelectedIndex -eq 1)
    $urlPronta = Get-ReadyLink -ModoWifi $modoWifi -Token $tok
    try {
        [Windows.Forms.Clipboard]::SetText($urlPronta)
        $btnCopiarLink.Text = "Link copiado!"
    } catch { }
})
$cardCelular.Controls.Add($btnCopiarLink)

# --------------------------------------------------------------------------- #
# Acoes e Progresso
# --------------------------------------------------------------------------- #
$btnInstalar = New-Object Windows.Forms.Button
$btnInstalar.Text = "INSTALAR CLIMO 3.3.0"
$btnInstalar.Location = New-Object Drawing.Point(28, 534)
$btnInstalar.Size = New-Object Drawing.Size(224, 42)
$btnInstalar.BackColor = $corAccent
$btnInstalar.ForeColor = [Drawing.Color]::White
$btnInstalar.FlatStyle = "Flat"
$btnInstalar.FlatAppearance.BorderSize = 0
$btnInstalar.FlatAppearance.MouseOverBackColor = $corAccentHover
$btnInstalar.Font = New-Object Drawing.Font("Segoe UI", 10, [Drawing.FontStyle]::Bold)
$form.Controls.Add($btnInstalar)

$btnAbrir = New-Object Windows.Forms.Button
$btnAbrir.Text = "Abrir Climo"
$btnAbrir.Location = New-Object Drawing.Point(262, 534)
$btnAbrir.Size = New-Object Drawing.Size(134, 42)
$btnAbrir.Enabled = $false
$btnAbrir.Visible = $false
$btnAbrir.BackColor = $corSurface
$btnAbrir.ForeColor = $corTexto
$btnAbrir.FlatStyle = "Flat"
$btnAbrir.FlatAppearance.BorderColor = $corAccent
$btnAbrir.Font = New-Object Drawing.Font("Segoe UI", 9.5, [Drawing.FontStyle]::Bold)
$form.Controls.Add($btnAbrir)

$btnAbrirCentral = New-Object Windows.Forms.Button
$btnAbrirCentral.Text = "Abrir no Navegador"
$btnAbrirCentral.Location = New-Object Drawing.Point(404, 534)
$btnAbrirCentral.Size = New-Object Drawing.Size(166, 42)
$btnAbrirCentral.Enabled = $false
$btnAbrirCentral.Visible = $false
$btnAbrirCentral.BackColor = $corSurface
$btnAbrirCentral.ForeColor = $corAccent
$btnAbrirCentral.FlatStyle = "Flat"
$btnAbrirCentral.FlatAppearance.BorderColor = $corAccent
$btnAbrirCentral.Font = New-Object Drawing.Font("Segoe UI", 9.5, [Drawing.FontStyle]::Bold)
$form.Controls.Add($btnAbrirCentral)

$progresso = New-Object Windows.Forms.ProgressBar
$progresso.Location = New-Object Drawing.Point(582, 546)
$progresso.Size = New-Object Drawing.Size(238, 18)
$form.Controls.Add($progresso)

$log = New-Object Windows.Forms.TextBox
$log.Location = New-Object Drawing.Point(28, 588)
$log.Size = New-Object Drawing.Size(792, 148)
$log.Multiline = $true
$log.ReadOnly = $true
$log.ScrollBars = "Vertical"
$log.Font = New-Object Drawing.Font("Consolas", 9)
$log.BackColor = $corSurface
$log.ForeColor = $corTexto
$log.BorderStyle = "FixedSingle"
$form.Controls.Add($log)

# --------------------------------------------------------------------------- #
# Rodape
# --------------------------------------------------------------------------- #
$linhaRodape = New-Object Windows.Forms.Panel
$linhaRodape.Location = New-Object Drawing.Point(28, 748)
$linhaRodape.Size = New-Object Drawing.Size(792, 1)
$linhaRodape.BackColor = $corLinha
$form.Controls.Add($linhaRodape)

$rodapeFornecedor = New-Object Windows.Forms.Label
$rodapeFornecedor.Text = "Fornecedor: $fornecedor  |  CNPJ $cnpj  |  Contato: $contato"
$rodapeFornecedor.Font = New-Object Drawing.Font("Segoe UI", 8.5)
$rodapeFornecedor.ForeColor = $corMuted
$rodapeFornecedor.Location = New-Object Drawing.Point(28, 758)
$rodapeFornecedor.Size = New-Object Drawing.Size(600, 20)
$form.Controls.Add($rodapeFornecedor)

$rodapeGitHub = New-Object Windows.Forms.LinkLabel
$rodapeGitHub.Text = "GitHub: @Isaque-Medeiros"
$rodapeGitHub.Font = New-Object Drawing.Font("Segoe UI", 8.5)
$rodapeGitHub.LinkColor = $corAccent
$rodapeGitHub.Location = New-Object Drawing.Point(640, 758)
$rodapeGitHub.Size = New-Object Drawing.Size(180, 20)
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

$btnInstalar.Add_Click({
    $btnInstalar.Enabled = $false
    $txtDestino.Enabled = $false
    $log.Clear()
    $destinoEscolhido = $txtDestino.Text.Trim()

    try {
        Escrever-Log "== Climo v$versaoTela =="
        Escrever-Log "Destino: $destinoEscolhido"
        Definir-Progresso 5

        if (-not (Test-Path (Join-Path $RaizApp "autoagent\config.py"))) {
            Escrever-Log "[ERRO] pacote incompleto: nao encontrei autoagent\config.py"
            return
        }
        Definir-Progresso 15

        Escrever-Log "Copiando arquivos e Central Web..."
        $argumentos = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$Instalador`"", "-Destino", "`"$destinoEscolhido`"")
        if (-not $chkAtalhos.Checked) { $argumentos += @("-SemAtalhos", "-SemRegistro") }
        $saida = & powershell.exe @argumentos 2>&1
        foreach ($linha in $saida) { Escrever-Log "  $linha" }
        Definir-Progresso 55

        $envFile = Join-Path $destinoEscolhido ".env"
        $modoWifi = ($cmbRede.SelectedIndex -eq 1)
        $inboxHost = if ($modoWifi) { "0.0.0.0" } else { "127.0.0.1" }

        if (Test-Path $envFile) {
            $conteudo = Get-Content $envFile -Raw
            $modeloPadrao = switch ($cmbProvedor.SelectedIndex) {
                0 { "gemini-flash" }
                1 { "deepseek-api" }
                default { "gemma4-local" }
            }
            $conteudo = Set-EnvValue $conteudo "DEFAULT_MODEL" $modeloPadrao

            $chave = $txtChave.Text.Trim()
            if ($chave -and ($cmbProvedor.SelectedIndex -ne 2)) {
                $varChave = if ($cmbProvedor.SelectedIndex -eq 0) { "GEMINI_API_KEY" } else { "DEEPSEEK_API_KEY" }
                $conteudo = Set-EnvValue $conteudo $varChave $chave
                Escrever-Log "Chave $varChave salva no .env (IA padrao: $modeloPadrao)."
            } else {
                Escrever-Log "IA padrao configurada: $modeloPadrao (chave pode ser colada na Central Web)."
            }

            if ($chkCentral.Checked) {
                $tok = $txtToken.Text.Trim()
                if (-not $tok) { $tok = New-RandomToken; $txtToken.Text = $tok }
                $conteudo = Set-EnvValue $conteudo "INBOX_ENABLED" "true"
                $conteudo = Set-EnvValue $conteudo "INBOX_HOST" $inboxHost
                $conteudo = Set-EnvValue $conteudo "INBOX_PORT" "8787"
                $conteudo = Set-EnvValue $conteudo "INBOX_TOKEN" $tok

                if ($modoWifi) {
                    $ipLan = Get-LocalLanIP
                    Escrever-Log "Central Web liberada para rede Wi-Fi ($inboxHost:8787)."
                    Escrever-Log "Abra no celular: http://${ipLan}:8787/?token=$tok"
                    try {
                        & netsh advfirewall firewall delete rule name="Climo Central Web 8787" 2>$null | Out-Null
                        & netsh advfirewall firewall add rule name="Climo Central Web 8787" dir=in action=allow protocol=TCP localport=8787 2>$null | Out-Null
                    } catch {
                        Escrever-Log "  [dica] se o celular nao abrir no Wi-Fi, libere a porta 8787 no Firewall do Windows."
                    }
                } else {
                    Escrever-Log "Central Web em modo privado (127.0.0.1:8787) - ideal para Tailscale ou Tunel."
                }
            } else {
                $conteudo = Set-EnvValue $conteudo "INBOX_ENABLED" "false"
            }

            Set-Content -Path $envFile -Value $conteudo -Encoding UTF8 -NoNewline
        }
        Definir-Progresso 70

        if ($chkOllama.Checked) {
            Escrever-Log "Verificando Ollama..."
            $ollamaExe = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
            if (-not (Test-Path $ollamaExe)) {
                $comando = Get-Command ollama -ErrorAction SilentlyContinue
                if ($comando) { $ollamaExe = $comando.Source }
            }
            if (-not (Test-Path $ollamaExe)) {
                Escrever-Log "[aviso] Ollama nao encontrado - usando IA em nuvem."
            } else {
                try {
                    $modelos = (& $ollamaExe list) 2>&1
                    foreach ($m in $modelos) { if ($m) { Escrever-Log "  $m" } }
                    $temGemma = ($modelos -join "`n") -match "gemma4"
                    if (-not $temGemma -and $chkBaixar.Checked) {
                        Escrever-Log "  baixando gemma4:e4b-it-qat..."
                        & $ollamaExe pull gemma4:e4b-it-qat 2>&1 | ForEach-Object { Escrever-Log "    $_" }
                    }
                } catch {
                    Escrever-Log "  [aviso] falha ao consultar Ollama: $($_.Exception.Message)"
                }
            }
        }
        Definir-Progresso 92

        $btnAbrir.Visible = $true
        $btnAbrir.Enabled = $true
        $btnAbrir.Tag = $destinoEscolhido

        if ($chkCentral.Checked) {
            $btnAbrirCentral.Visible = $true
            $btnAbrirCentral.Enabled = $true
            $btnAbrirCentral.Tag = $txtToken.Text.Trim()
        }

        Definir-Progresso 100
        Escrever-Log ""
        Escrever-Log "== INSTALACAO CONCLUIDA =="
        Escrever-Log "Pasta: $destinoEscolhido"
        if ($chkIniciar.Checked) {
            Escrever-Log "Iniciando Climo..."
            Start-Process -FilePath (Join-Path $destinoEscolhido "AutoAgent.bat") -WorkingDirectory $destinoEscolhido -WindowStyle Hidden
        }
    } catch {
        Escrever-Log ""
        Escrever-Log "[ERRO] $($_.Exception.Message)"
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

$btnAbrirCentral.Add_Click({
    $tok = $btnAbrirCentral.Tag
    if ($tok) {
        Start-Process ("http://127.0.0.1:8787/?token=" + [Uri]::EscapeDataString($tok))
    } else {
        Start-Process "http://127.0.0.1:8787/"
    }
})

[void]$form.ShowDialog()
