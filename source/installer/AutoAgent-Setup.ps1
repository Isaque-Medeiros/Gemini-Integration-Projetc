<#
.SYNOPSIS
    Instalador grafico moderno WPF do Climo 3.3.0.

.DESCRIPTION
    Interface WPF moderna (Windows 10/11) em 3 etapas: configuracao simples,
    instalacao com preparo automatico do ambiente Python e tela final com links
    prontos para abrir no computador e conectar pelo celular.

    OBS.: Arquivo mantido em ASCII puro de proposito para compatibilidade
    total com PowerShell 5.1 sem BOM.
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

function Find-Python311 {
    foreach ($cand in @("python", "py")) {
        try {
            $argsCheck = if ($cand -eq "py") { @("-3", "-c", "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)") } else { @("-c", "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)") }
            $p = Start-Process -FilePath $cand -ArgumentList $argsCheck -Wait -PassThru -NoNewWindow -ErrorAction Stop
            if ($p.ExitCode -eq 0) { return $cand }
        } catch { }
    }
    return ""
}

function Test-ClimoHealth {
    try {
        $req = [System.Net.HttpWebRequest]::Create("http://127.0.0.1:8787/health")
        $req.Timeout = 1000
        $resp = $req.GetResponse()
        $code = [int]$resp.StatusCode
        $resp.Close()
        return ($code -eq 200)
    } catch {
        return $false
    }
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
# Interface Grafica Moderna WPF (Windows 10 / 11)
# --------------------------------------------------------------------------- #
Add-Type -AssemblyName PresentationFramework
Add-Type -AssemblyName PresentationCore
Add-Type -AssemblyName WindowsBase
Add-Type -AssemblyName System.Windows.Forms

$versaoTela = "3.3.0"
$siteMobileUrl = "https://isaque-medeiros.github.io/Gemini-Integration-Projetc/mobile/"

[xml]$xaml = @"
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Climo $versaoTela - Instalador"
        Width="780" Height="640"
        WindowStartupLocation="CenterScreen"
        WindowStyle="None"
        AllowsTransparency="True"
        Background="Transparent"
        ResizeMode="NoResize"
        FontFamily="Segoe UI">

  <Window.Resources>
    <Style x:Key="CardBorder" TargetType="Border">
      <Setter Property="Background" Value="#FFFFFF"/>
      <Setter Property="BorderBrush" Value="#E4EAF3"/>
      <Setter Property="BorderThickness" Value="1"/>
      <Setter Property="CornerRadius" Value="14"/>
      <Setter Property="Padding" Value="16,13"/>
      <Setter Property="Margin" Value="0,0,0,11"/>
    </Style>

    <Style x:Key="PrimaryBtn" TargetType="Button">
      <Setter Property="Background" Value="#0A5CFF"/>
      <Setter Property="Foreground" Value="#FFFFFF"/>
      <Setter Property="FontWeight" Value="SemiBold"/>
      <Setter Property="FontSize" Value="13.5"/>
      <Setter Property="Padding" Value="20,11"/>
      <Setter Property="Cursor" Value="Hand"/>
      <Setter Property="BorderThickness" Value="0"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="Button">
            <Border x:Name="bg" Background="{TemplateBinding Background}" CornerRadius="11" Padding="{TemplateBinding Padding}">
              <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
            </Border>
            <ControlTemplate.Triggers>
              <Trigger Property="IsMouseOver" Value="True">
                <Setter TargetName="bg" Property="Background" Value="#0047E0"/>
              </Trigger>
              <Trigger Property="IsEnabled" Value="False">
                <Setter TargetName="bg" Property="Opacity" Value="0.55"/>
              </Trigger>
            </ControlTemplate.Triggers>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>

    <Style x:Key="SoftBtn" TargetType="Button">
      <Setter Property="Background" Value="#EEF4FF"/>
      <Setter Property="Foreground" Value="#0A5CFF"/>
      <Setter Property="FontWeight" Value="SemiBold"/>
      <Setter Property="FontSize" Value="12"/>
      <Setter Property="Padding" Value="13,8"/>
      <Setter Property="Cursor" Value="Hand"/>
      <Setter Property="BorderBrush" Value="#DCE8FF"/>
      <Setter Property="BorderThickness" Value="1"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="Button">
            <Border x:Name="bg" Background="{TemplateBinding Background}" BorderBrush="{TemplateBinding BorderBrush}" BorderThickness="{TemplateBinding BorderThickness}" CornerRadius="9" Padding="{TemplateBinding Padding}">
              <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
            </Border>
            <ControlTemplate.Triggers>
              <Trigger Property="IsMouseOver" Value="True">
                <Setter TargetName="bg" Property="Background" Value="#DCE8FF"/>
              </Trigger>
            </ControlTemplate.Triggers>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>

    <Style x:Key="GhostBtn" TargetType="Button">
      <Setter Property="Background" Value="#FFFFFF"/>
      <Setter Property="Foreground" Value="#0B1B33"/>
      <Setter Property="FontWeight" Value="SemiBold"/>
      <Setter Property="FontSize" Value="12"/>
      <Setter Property="Padding" Value="12,7"/>
      <Setter Property="Cursor" Value="Hand"/>
      <Setter Property="BorderBrush" Value="#D3DDED"/>
      <Setter Property="BorderThickness" Value="1"/>
      <Setter Property="Template">
        <Setter.Value>
          <ControlTemplate TargetType="Button">
            <Border x:Name="bg" Background="{TemplateBinding Background}" BorderBrush="{TemplateBinding BorderBrush}" BorderThickness="{TemplateBinding BorderThickness}" CornerRadius="9" Padding="{TemplateBinding Padding}">
              <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
            </Border>
            <ControlTemplate.Triggers>
              <Trigger Property="IsMouseOver" Value="True">
                <Setter TargetName="bg" Property="Background" Value="#F4F7FC"/>
              </Trigger>
            </ControlTemplate.Triggers>
          </ControlTemplate>
        </Setter.Value>
      </Setter>
    </Style>

    <Style x:Key="InputBox" TargetType="TextBox">
      <Setter Property="Background" Value="#F8FAFF"/>
      <Setter Property="Foreground" Value="#0B1B33"/>
      <Setter Property="BorderBrush" Value="#DCE8FF"/>
      <Setter Property="BorderThickness" Value="1"/>
      <Setter Property="Padding" Value="10,7"/>
      <Setter Property="FontSize" Value="12.5"/>
      <Setter Property="VerticalContentAlignment" Value="Center"/>
    </Style>
  </Window.Resources>

  <Border Margin="14" CornerRadius="18" Background="#F4F7FC" BorderBrush="#D3DDED" BorderThickness="1">
    <Border.Effect>
      <DropShadowEffect BlurRadius="22" ShadowDepth="6" Opacity="0.18" Color="#0B1B33"/>
    </Border.Effect>

    <Grid>
      <Grid.RowDefinitions>
        <RowDefinition Height="78"/>
        <RowDefinition Height="*"/>
        <RowDefinition Height="40"/>
      </Grid.RowDefinitions>

      <!-- Cabecalho moderno com Mascote Climo -->
      <Border Grid.Row="0" x:Name="TitleBar" CornerRadius="18,18,0,0" Cursor="Arrow">
        <Border.Background>
          <LinearGradientBrush StartPoint="0,0" EndPoint="1,1">
            <GradientStop Color="#0A5CFF" Offset="0"/>
            <GradientStop Color="#0047E0" Offset="1"/>
          </LinearGradientBrush>
        </Border.Background>
        <Grid Margin="22,0">
          <Grid.ColumnDefinitions>
            <ColumnDefinition Width="Auto"/>
            <ColumnDefinition Width="*"/>
            <ColumnDefinition Width="Auto"/>
          </Grid.ColumnDefinitions>

          <!-- Mascote SVG/XAML -->
          <Border Grid.Column="0" Width="44" Height="44" CornerRadius="13" VerticalAlignment="Center" BorderBrush="#55FFFFFF" BorderThickness="1.2">
            <Border.Background>
              <LinearGradientBrush StartPoint="0,0" EndPoint="1,1">
                <GradientStop Color="#0A5CFF" Offset="0"/>
                <GradientStop Color="#2596FF" Offset="0.55"/>
                <GradientStop Color="#49D6FF" Offset="1"/>
              </LinearGradientBrush>
            </Border.Background>
            <Canvas Width="44" Height="44">
              <Path Data="M33,7 L34.2,9.8 L37,11 L34.2,12.2 L33,15 L31.8,12.2 L29,11 L31.8,9.8 Z" Fill="#FFFFFF"/>
              <Rectangle Canvas.Left="13.5" Canvas.Top="17" Width="4.8" Height="6.5" RadiusX="2.4" RadiusY="2.4" Fill="#FFFFFF"/>
              <Rectangle Canvas.Left="25.5" Canvas.Top="17" Width="4.8" Height="6.5" RadiusX="2.4" RadiusY="2.4" Fill="#FFFFFF"/>
              <Path Data="M16,28.5 C18.5,31.5 25.5,31.5 28,28.5" Stroke="#FFFFFF" StrokeThickness="2.6" StrokeStartLineCap="Round" StrokeEndLineCap="Round"/>
            </Canvas>
          </Border>

          <StackPanel Grid.Column="1" VerticalAlignment="Center" Margin="14,0,0,0">
            <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
              <TextBlock Text="Climo." FontSize="20" FontWeight="Bold" Foreground="#FFFFFF"/>
              <TextBlock x:Name="TxtStepBadge" Text="  -  Configuracao Inicial (v$versaoTela)" FontSize="12" Foreground="#DCE8FF" VerticalAlignment="Center"/>
            </StackPanel>
            <TextBlock Text="Assistente para Windows com Central Web, Voz e Acesso pelo Celular" FontSize="11.5" Foreground="#DCE8FF" Margin="0,1,0,0"/>
          </StackPanel>

          <StackPanel Grid.Column="2" Orientation="Horizontal" VerticalAlignment="Center">
            <Button x:Name="BtnMin" Content="-" Width="32" Height="32" Margin="0,0,6,0" Background="#22FFFFFF" Foreground="#FFFFFF" BorderThickness="0" FontWeight="Bold" FontSize="14" Cursor="Hand"/>
            <Button x:Name="BtnClose" Content="X" Width="32" Height="32" Background="#22FFFFFF" Foreground="#FFFFFF" BorderThickness="0" FontWeight="Bold" FontSize="12" Cursor="Hand"/>
          </StackPanel>
        </Grid>
      </Border>

      <!-- Area principal das 3 etapas -->
      <Grid Grid.Row="1" Margin="22,18,22,10">

        <!-- ETAPA 1: CONFIGURACAO SIMPLES -->
        <StackPanel x:Name="PanelConfig" Visibility="Visible">
          <!-- Card 01 -->
          <Border Style="{StaticResource CardBorder}">
            <StackPanel>
              <TextBlock Text="01. Pasta de instalacao e atalhos (sem senha de administrador)" FontSize="13" FontWeight="Bold" Foreground="#0B1B33" Margin="0,0,0,8"/>
              <Grid>
                <Grid.ColumnDefinitions>
                  <ColumnDefinition Width="*"/>
                  <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>
                <TextBox x:Name="TxtDestino" Style="{StaticResource InputBox}" FontFamily="Consolas" Height="34" Margin="0,0,8,0"/>
                <Button x:Name="BtnProcurar" Grid.Column="1" Content="Procurar" Style="{StaticResource GhostBtn}" Height="34"/>
              </Grid>
              <CheckBox x:Name="ChkAtalhos" IsChecked="True" Content="Criar atalho na Area de Trabalho e abrir junto com o Windows" FontSize="12" Foreground="#5A6B85" Margin="0,9,0,0"/>
            </StackPanel>
          </Border>

          <!-- Card 02 -->
          <Border Style="{StaticResource CardBorder}">
            <StackPanel>
              <Grid Margin="0,0,0,8">
                <TextBlock Text="02. Inteligencia Artificial (pode mudar depois dentro do painel)" FontSize="13" FontWeight="Bold" Foreground="#0B1B33"/>
                <TextBlock HorizontalAlignment="Right" VerticalAlignment="Center">
                  <Hyperlink x:Name="LinkChave" Foreground="#0A5CFF" TextDecorations="None">Obter chave Gemini gratis</Hyperlink>
                </TextBlock>
              </Grid>

              <Grid>
                <Grid.ColumnDefinitions>
                  <ColumnDefinition Width="270"/>
                  <ColumnDefinition Width="*"/>
                  <ColumnDefinition Width="Auto"/>
                  <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>
                <ComboBox x:Name="CmbProvedor" Grid.Column="0" Height="34" FontSize="12" VerticalContentAlignment="Center" Margin="0,0,8,0">
                  <ComboBoxItem Content="Google Gemini (Recomendado - com visao)" IsSelected="True"/>
                  <ComboBoxItem Content="DeepSeek API (Texto e codigo)"/>
                  <ComboBoxItem Content="Ollama Offline (Gratis sem internet)"/>
                </ComboBox>
                <TextBox x:Name="TxtChaveVisivel" Grid.Column="1" Style="{StaticResource InputBox}" Height="34" Margin="0,0,6,0" Visibility="Collapsed"/>
                <PasswordBox x:Name="TxtChave" Grid.Column="1" Background="#F8FAFF" Foreground="#0B1B33" BorderBrush="#DCE8FF" BorderThickness="1" Padding="10,7" FontSize="12.5" Height="34" Margin="0,0,6,0" VerticalContentAlignment="Center"/>
                <Button x:Name="BtnColarChave" Grid.Column="2" Content="Colar" Style="{StaticResource SoftBtn}" Height="34" Margin="0,0,6,0"/>
                <Button x:Name="BtnVerChave" Grid.Column="3" Content="Ver" Style="{StaticResource GhostBtn}" Height="34"/>
              </Grid>

              <TextBlock Text="Dica: pode deixar a chave em branco agora e colar depois na aba Sistema da Central Web." FontSize="11.5" Foreground="#5A6B85" Margin="0,7,0,0"/>
            </StackPanel>
          </Border>

          <!-- Card 03 -->
          <Border Style="{StaticResource CardBorder}">
            <StackPanel>
              <Grid Margin="0,0,0,8">
                <TextBlock Text="03. Central Web &amp; Conexao pelo Celular" FontSize="13" FontWeight="Bold" Foreground="#0B1B33"/>
                <CheckBox x:Name="ChkCentral" IsChecked="True" Content="Ativar Central Web (porta 8787)" HorizontalAlignment="Right" FontSize="12" Foreground="#0B1B33"/>
              </Grid>
              <Grid Margin="0,0,0,8">
                <Grid.ColumnDefinitions>
                  <ColumnDefinition Width="125"/>
                  <ColumnDefinition Width="*"/>
                </Grid.ColumnDefinitions>
                <TextBlock Text="Modo de acesso:" VerticalAlignment="Center" FontSize="12" Foreground="#5A6B85"/>
                <ComboBox x:Name="CmbRede" Grid.Column="1" Height="33" FontSize="12" VerticalContentAlignment="Center">
                  <ComboBoxItem Content="Wi-Fi de casa/escritorio (Abre direto no celular pelo IP da rede)" IsSelected="True"/>
                  <ComboBoxItem Content="Somente neste PC ou via Tailscale / Tunel (127.0.0.1 privado)"/>
                </ComboBox>
              </Grid>
              <Grid>
                <Grid.ColumnDefinitions>
                  <ColumnDefinition Width="125"/>
                  <ColumnDefinition Width="*"/>
                  <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>
                <TextBlock Text="Codigo de acesso:" VerticalAlignment="Center" FontSize="12" Foreground="#5A6B85"/>
                <TextBox x:Name="TxtToken" Grid.Column="1" Style="{StaticResource InputBox}" FontFamily="Consolas" Height="32" Margin="0,0,8,0"/>
                <Button x:Name="BtnGerarToken" Grid.Column="2" Content="Gerar outro" Style="{StaticResource GhostBtn}" Height="32"/>
              </Grid>
            </StackPanel>
          </Border>

          <Grid Margin="0,6,0,0">
            <TextBlock x:Name="TxtAvisoPython" Text="" VerticalAlignment="Center" FontSize="11.5" Foreground="#B45309"/>
            <Button x:Name="BtnInstalar" HorizontalAlignment="Right" Content="Instalar Climo $versaoTela" Style="{StaticResource PrimaryBtn}" MinWidth="230"/>
          </Grid>
        </StackPanel>

        <!-- ETAPA 2: PROGRESSO LIMPO -->
        <Border x:Name="PanelInstalling" Visibility="Collapsed" Style="{StaticResource CardBorder}" VerticalAlignment="Stretch" Margin="0">
          <Grid Margin="10">
            <Grid.RowDefinitions>
              <RowDefinition Height="Auto"/>
              <RowDefinition Height="Auto"/>
              <RowDefinition Height="*"/>
            </Grid.RowDefinitions>

            <StackPanel Grid.Row="0" HorizontalAlignment="Center" Margin="0,28,0,22">
              <Border Width="64" Height="64" CornerRadius="18" HorizontalAlignment="Center" Margin="0,0,0,14">
                <Border.Background>
                  <LinearGradientBrush StartPoint="0,0" EndPoint="1,1">
                    <GradientStop Color="#0A5CFF" Offset="0"/>
                    <GradientStop Color="#2596FF" Offset="0.55"/>
                    <GradientStop Color="#49D6FF" Offset="1"/>
                  </LinearGradientBrush>
                </Border.Background>
                <Canvas Width="64" Height="64">
                  <Path Data="M49,12 L50.5,16 L54,17.5 L50.5,19 L49,23 L47.5,19 L44,17.5 L47.5,16 Z" Fill="#FFFFFF"/>
                  <Rectangle Canvas.Left="20" Canvas.Top="25" Width="6.5" Height="9" RadiusX="3.25" RadiusY="3.25" Fill="#FFFFFF"/>
                  <Rectangle Canvas.Left="37.5" Canvas.Top="25" Width="6.5" Height="9" RadiusX="3.25" RadiusY="3.25" Fill="#FFFFFF"/>
                  <Path Data="M23.5,40.5 C26.5,44.5 37.5,44.5 40.5,40.5" Stroke="#FFFFFF" StrokeThickness="3.6" StrokeStartLineCap="Round" StrokeEndLineCap="Round"/>
                </Canvas>
              </Border>
              <TextBlock x:Name="TxtInstallStatus" Text="Instalando Climo 3.3.0..." FontSize="17" FontWeight="Bold" Foreground="#0B1B33" HorizontalAlignment="Center"/>
              <TextBlock x:Name="TxtInstallSub" Text="Copiando arquivos, Central Web e configurando seu ambiente." FontSize="12.5" Foreground="#5A6B85" HorizontalAlignment="Center" Margin="0,4,0,0"/>
            </StackPanel>

            <StackPanel Grid.Row="1" Margin="32,0,32,14">
              <ProgressBar x:Name="ProgBar" Minimum="0" Maximum="100" Value="10" Height="10" Foreground="#0A5CFF" Background="#DCE8FF" BorderThickness="0"/>
              <Grid Margin="0,6,0,0">
                <TextBlock x:Name="TxtProgPct" Text="10%" FontFamily="Consolas" FontSize="12" FontWeight="Bold" Foreground="#0A5CFF"/>
                <Button x:Name="BtnToggleLog" Content="Ver detalhes tecnicos" HorizontalAlignment="Right" Background="Transparent" BorderThickness="0" Foreground="#5A6B85" FontSize="11.5" Cursor="Hand"/>
              </Grid>
            </StackPanel>

            <TextBox x:Name="TxtLog" Grid.Row="2" Visibility="Collapsed" IsReadOnly="True" TextWrapping="Wrap" VerticalScrollBarVisibility="Auto" FontFamily="Consolas" FontSize="11" Background="#F8FAFF" BorderBrush="#DCE8FF" BorderThickness="1" Padding="10" Foreground="#0B1B33"/>
          </Grid>
        </Border>

        <!-- ETAPA 3: TELA FINAL COM LINKS DO PC E CELULAR -->
        <StackPanel x:Name="PanelDone" Visibility="Collapsed">
          <Border Style="{StaticResource CardBorder}">
            <Grid>
              <Grid.ColumnDefinitions>
                <ColumnDefinition Width="Auto"/>
                <ColumnDefinition Width="*"/>
              </Grid.ColumnDefinitions>
              <Border Width="52" Height="52" CornerRadius="15" Background="#E9FBF3" BorderBrush="#BBF7D0" BorderThickness="1" Margin="0,0,14,0">
                <TextBlock Text="OK" FontWeight="Bold" FontSize="16" Foreground="#16A34A" HorizontalAlignment="Center" VerticalAlignment="Center"/>
              </Border>
              <StackPanel Grid.Column="1" VerticalAlignment="Center">
                <TextBlock x:Name="TxtDoneTitle" Text="Climo instalado e pronto para usar!" FontSize="16" FontWeight="Bold" Foreground="#0B1B33"/>
                <TextBlock x:Name="TxtDoneSub" Text="Clique no botao abaixo para abrir a interface moderna no seu navegador." FontSize="12" Foreground="#5A6B85" Margin="0,3,0,0"/>
              </StackPanel>
            </Grid>
          </Border>

          <Border Style="{StaticResource CardBorder}" Background="#F8FAFF" BorderBrush="#9DC2FF">
            <StackPanel>
              <TextBlock Text="Link pronto para conectar seu Celular" FontSize="13.5" FontWeight="Bold" Foreground="#0B1B33" Margin="0,0,0,4"/>
              <TextBlock Text="Copie o link abaixo e abra no celular, ou abra /mobile/ no navegador do celular e cole este link:" FontSize="12" Foreground="#5A6B85" TextWrapping="Wrap" Margin="0,0,0,10"/>

              <Grid Margin="0,0,0,10">
                <Grid.ColumnDefinitions>
                  <ColumnDefinition Width="*"/>
                  <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>
                <TextBox x:Name="TxtDonePhoneUrl" IsReadOnly="True" Style="{StaticResource InputBox}" Background="#FFFFFF" FontFamily="Consolas" Height="36" Margin="0,0,8,0"/>
                <Button x:Name="BtnCopiarPhoneUrl" Grid.Column="1" Content="Copiar link do celular" Style="{StaticResource SoftBtn}" Height="36"/>
              </Grid>

              <TextBlock x:Name="TxtDonePhoneNote" Text="App instalavel para celular (Android &amp; iOS): $siteMobileUrl" FontSize="11.5" Foreground="#0047E0" TextWrapping="Wrap"/>
            </StackPanel>
          </Border>

          <Border Style="{StaticResource CardBorder}">
            <StackPanel>
              <TextBlock Text="Link da Central no Computador (PC)" FontSize="12.5" FontWeight="Bold" Foreground="#0B1B33" Margin="0,0,0,6"/>
              <Grid>
                <Grid.ColumnDefinitions>
                  <ColumnDefinition Width="*"/>
                  <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>
                <TextBox x:Name="TxtDonePcUrl" IsReadOnly="True" Style="{StaticResource InputBox}" FontFamily="Consolas" Height="34" Margin="0,0,8,0"/>
                <Button x:Name="BtnCopiarPcUrl" Grid.Column="1" Content="Copiar" Style="{StaticResource GhostBtn}" Height="34"/>
              </Grid>
            </StackPanel>
          </Border>

          <Grid Margin="0,8,0,0">
            <Button x:Name="BtnFecharDepois" HorizontalAlignment="Left" Content="Fechar instalador" Style="{StaticResource GhostBtn}" Height="42"/>
            <Button x:Name="BtnAbrirPainel" HorizontalAlignment="Right" Content="Abrir Painel do Climo agora" Style="{StaticResource PrimaryBtn}" MinWidth="250"/>
          </Grid>
        </StackPanel>

      </Grid>

      <!-- Rodape discreto -->
      <Border Grid.Row="2" BorderBrush="#E4EAF3" BorderThickness="0,1,0,0" Margin="22,0">
        <Grid VerticalAlignment="Center">
          <TextBlock Text="Isaque de Medeiros Pinto  -  CNPJ 69.410.752/0001-27" FontSize="11" Foreground="#5A6B85" VerticalAlignment="Center"/>
          <TextBlock HorizontalAlignment="Right" VerticalAlignment="Center" FontSize="11">
            <Hyperlink x:Name="LinkGitHub" Foreground="#0A5CFF" TextDecorations="None">GitHub oficial</Hyperlink>
          </TextBlock>
        </Grid>
      </Border>
    </Grid>
  </Border>
</Window>
"@

$reader = New-Object System.Xml.XmlNodeReader $xaml
$window = [Windows.Markup.XamlReader]::Load($reader)

$TitleBar = $window.FindName("TitleBar")
$BtnMin = $window.FindName("BtnMin")
$BtnClose = $window.FindName("BtnClose")
$TxtStepBadge = $window.FindName("TxtStepBadge")

$PanelConfig = $window.FindName("PanelConfig")
$PanelInstalling = $window.FindName("PanelInstalling")
$PanelDone = $window.FindName("PanelDone")

$TxtDestino = $window.FindName("TxtDestino")
$BtnProcurar = $window.FindName("BtnProcurar")
$ChkAtalhos = $window.FindName("ChkAtalhos")
$CmbProvedor = $window.FindName("CmbProvedor")
$TxtChave = $window.FindName("TxtChave")
$TxtChaveVisivel = $window.FindName("TxtChaveVisivel")
$BtnColarChave = $window.FindName("BtnColarChave")
$BtnVerChave = $window.FindName("BtnVerChave")
$LinkChave = $window.FindName("LinkChave")
$ChkCentral = $window.FindName("ChkCentral")
$CmbRede = $window.FindName("CmbRede")
$TxtToken = $window.FindName("TxtToken")
$BtnGerarToken = $window.FindName("BtnGerarToken")
$TxtAvisoPython = $window.FindName("TxtAvisoPython")
$BtnInstalar = $window.FindName("BtnInstalar")

$TxtInstallStatus = $window.FindName("TxtInstallStatus")
$TxtInstallSub = $window.FindName("TxtInstallSub")
$ProgBar = $window.FindName("ProgBar")
$TxtProgPct = $window.FindName("TxtProgPct")
$BtnToggleLog = $window.FindName("BtnToggleLog")
$TxtLog = $window.FindName("TxtLog")

$TxtDoneTitle = $window.FindName("TxtDoneTitle")
$TxtDoneSub = $window.FindName("TxtDoneSub")
$TxtDonePhoneUrl = $window.FindName("TxtDonePhoneUrl")
$BtnCopiarPhoneUrl = $window.FindName("BtnCopiarPhoneUrl")
$TxtDonePcUrl = $window.FindName("TxtDonePcUrl")
$BtnCopiarPcUrl = $window.FindName("BtnCopiarPcUrl")
$BtnFecharDepois = $window.FindName("BtnFecharDepois")
$BtnAbrirPainel = $window.FindName("BtnAbrirPainel")
$LinkGitHub = $window.FindName("LinkGitHub")

$TxtDestino.Text = $Destino
$TxtToken.Text = (New-RandomToken)
$pyCheck = Find-Python311
if (-not $pyCheck) {
    $TxtAvisoPython.Text = "Aviso: Python 3.11+ nao encontrado no PATH (instale em python.org)."
}

$TitleBar.Add_MouseLeftButtonDown({ $window.DragMove() })
$BtnMin.Add_Click({ $window.WindowState = "Minimized" })
$BtnClose.Add_Click({ $window.Close() })
$LinkGitHub.Add_Click({ Start-Process "https://github.com/Isaque-Medeiros/Gemini-Integration-Projetc" })

$LinkChave.Add_Click({
    if ($CmbProvedor.SelectedIndex -eq 1) {
        Start-Process "https://platform.deepseek.com/api_keys"
    } elseif ($CmbProvedor.SelectedIndex -eq 2) {
        Start-Process "https://ollama.com/download"
    } else {
        Start-Process "https://aistudio.google.com/apikey"
    }
})

$CmbProvedor.Add_SelectionChanged({
    if ($CmbProvedor.SelectedIndex -eq 1) {
        $LinkChave.Inlines.Clear(); [void]$LinkChave.Inlines.Add("Obter chave DeepSeek")
        $TxtChave.IsEnabled = $true; $TxtChaveVisivel.IsEnabled = $true; $BtnColarChave.IsEnabled = $true
    } elseif ($CmbProvedor.SelectedIndex -eq 2) {
        $LinkChave.Inlines.Clear(); [void]$LinkChave.Inlines.Add("Baixar Ollama gratis")
        $TxtChave.IsEnabled = $false; $TxtChaveVisivel.IsEnabled = $false; $BtnColarChave.IsEnabled = $false
    } else {
        $LinkChave.Inlines.Clear(); [void]$LinkChave.Inlines.Add("Obter chave Gemini gratis")
        $TxtChave.IsEnabled = $true; $TxtChaveVisivel.IsEnabled = $true; $BtnColarChave.IsEnabled = $true
    }
})

$BtnProcurar.Add_Click({
    $dialogo = New-Object System.Windows.Forms.FolderBrowserDialog
    $dialogo.Description = "Escolha a pasta de instalacao do Climo"
    if ($dialogo.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
        $TxtDestino.Text = $dialogo.SelectedPath
    }
})

$BtnColarChave.Add_Click({
    try {
        $clip = [Windows.Clipboard]::GetText()
        if ($clip) {
            $limpo = $clip.Trim()
            $TxtChave.Password = $limpo
            $TxtChaveVisivel.Text = $limpo
            $BtnColarChave.Content = "Ok!"
        }
    } catch { }
})

$script:chaveVisivel = $false
$BtnVerChave.Add_Click({
    $script:chaveVisivel = -not $script:chaveVisivel
    if ($script:chaveVisivel) {
        $TxtChaveVisivel.Text = $TxtChave.Password
        $TxtChave.Visibility = "Collapsed"
        $TxtChaveVisivel.Visibility = "Visible"
        $BtnVerChave.Content = "Ocultar"
    } else {
        $TxtChave.Password = $TxtChaveVisivel.Text
        $TxtChaveVisivel.Visibility = "Collapsed"
        $TxtChave.Visibility = "Visible"
        $BtnVerChave.Content = "Ver"
    }
})

$BtnGerarToken.Add_Click({
    $TxtToken.Text = (New-RandomToken)
})

$BtnToggleLog.Add_Click({
    if ($TxtLog.Visibility -eq "Visible") {
        $TxtLog.Visibility = "Collapsed"
        $BtnToggleLog.Content = "Ver detalhes tecnicos"
    } else {
        $TxtLog.Visibility = "Visible"
        $BtnToggleLog.Content = "Ocultar detalhes"
    }
})

function Pump-UI {
    [Windows.Threading.DispatcherFrame]$frame = New-Object Windows.Threading.DispatcherFrame
    $cb = [Windows.Threading.DispatcherOperationCallback]{ param($f) $f.Continue = $false; return $null }
    [Windows.Threading.Dispatcher]::CurrentDispatcher.BeginInvoke([Windows.Threading.DispatcherPriority]::Background, $cb, $frame) | Out-Null
    [Windows.Threading.Dispatcher]::PushFrame($frame)
}

function Add-SetupLog([string]$texto) {
    $TxtLog.AppendText("$texto`r`n")
    $TxtLog.ScrollToEnd()
    Pump-UI
}

function Set-Stage([int]$pct, [string]$status, [string]$sub = "") {
    $ProgBar.Value = [Math]::Max(0, [Math]::Min(100, $pct))
    $TxtProgPct.Text = "$pct%"
    if ($status) { $TxtInstallStatus.Text = $status }
    if ($sub) { $TxtInstallSub.Text = $sub }
    Pump-UI
}

function Invoke-LoggedCommand([string]$FilePath, [string]$Arguments, [string]$WorkDir) {
    $logTmp = Join-Path ([System.IO.Path]::GetTempPath()) ("climo_step_" + [Guid]::NewGuid().ToString("N").Substring(0, 8) + ".log")
    $cmdLine = "/c `"$FilePath`" $Arguments > `"$logTmp`" 2>&1"
    $proc = Start-Process -FilePath "cmd.exe" -ArgumentList $cmdLine -WorkingDirectory $WorkDir -PassThru -WindowStyle Hidden
    $lastCount = 0
    while (-not $proc.HasExited) {
        if (Test-Path $logTmp) {
            try {
                $lines = Get-Content -Path $logTmp -ErrorAction SilentlyContinue
                if ($lines -and $lines.Count -gt $lastCount) {
                    for ($i = $lastCount; $i -lt $lines.Count; $i++) {
                        $TxtLog.AppendText("  $($lines[$i])`r`n")
                    }
                    $TxtLog.ScrollToEnd()
                    $lastCount = $lines.Count
                }
            } catch { }
        }
        Pump-UI
        Start-Sleep -Milliseconds 150
    }
    if (Test-Path $logTmp) {
        try {
            $lines = Get-Content -Path $logTmp -ErrorAction SilentlyContinue
            if ($lines -and $lines.Count -gt $lastCount) {
                for ($i = $lastCount; $i -lt $lines.Count; $i++) {
                    $TxtLog.AppendText("  $($lines[$i])`r`n")
                }
                $TxtLog.ScrollToEnd()
            }
            Remove-Item -Path $logTmp -Force -ErrorAction SilentlyContinue
        } catch { }
    }
    Pump-UI
    return $proc.ExitCode
}

function Stop-ClimoInFolder([string]$Pasta) {
    if (-not (Test-Path $Pasta)) { return }
    try {
        $procs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
            ($_.ExecutablePath -and $_.ExecutablePath.StartsWith($Pasta, [System.StringComparison]::OrdinalIgnoreCase)) -or
            ($_.CommandLine -and $_.CommandLine.IndexOf($Pasta, [System.StringComparison]::OrdinalIgnoreCase) -ge 0 -and $_.Name -match "^(python|pythonw|climo-engine)")
        }
        foreach ($pr in $procs) {
            if ($pr.ProcessId -and $pr.ProcessId -ne $PID) {
                Stop-Process -Id $pr.ProcessId -Force -ErrorAction SilentlyContinue
            }
        }
        Start-Sleep -Milliseconds 350
    } catch { }
}

$script:finalDestino = $Destino
$script:finalPcUrl = "http://127.0.0.1:8787/"
$script:finalPhoneUrl = "http://127.0.0.1:8787/"

$BtnInstalar.Add_Click({
    $PanelConfig.Visibility = "Collapsed"
    $PanelInstalling.Visibility = "Visible"
    $TxtStepBadge.Text = "  -  Instalando Climo $versaoTela"

    $destinoEscolhido = $TxtDestino.Text.Trim()
    $script:finalDestino = $destinoEscolhido

    try {
        Set-Stage 10 "Verificando pacote..." "Conferindo integridade dos arquivos locais."
        Add-SetupLog "Destino: $destinoEscolhido"

        if (-not (Test-Path (Join-Path $RaizApp "autoagent\config.py"))) {
            throw "Pacote incompleto: autoagent\config.py nao encontrado."
        }

        Stop-ClimoInFolder $destinoEscolhido

        Set-Stage 25 "Copiando arquivos e Central Web..." "Instalando motor e interface grafica em %LOCALAPPDATA%."
        $argumentos = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$Instalador`"", "-Destino", "`"$destinoEscolhido`"")
        if (-not $ChkAtalhos.IsChecked) { $argumentos += @("-SemAtalhos", "-SemRegistro") }
        $saida = & powershell.exe @argumentos 2>&1
        foreach ($linha in $saida) { Add-SetupLog "  $linha" }

        Set-Stage 45 "Gravando configuracao de IA e Celular..." "Aplicando chaves e regras de acesso."
        $envFile = Join-Path $destinoEscolhido ".env"
        $modoWifi = ($CmbRede.SelectedIndex -eq 0)
        $inboxHost = if ($modoWifi) { "0.0.0.0" } else { "127.0.0.1" }
        $tok = $TxtToken.Text.Trim()
        if (-not $tok) { $tok = New-RandomToken; $TxtToken.Text = $tok }

        $chaveDigitada = if ($script:chaveVisivel) { $TxtChaveVisivel.Text.Trim() } else { $TxtChave.Password.Trim() }

        if (Test-Path $envFile) {
            $conteudo = Get-Content $envFile -Raw
            $modeloPadrao = switch ($CmbProvedor.SelectedIndex) {
                0 { "gemini-flash" }
                1 { "deepseek-api" }
                default { "gemma4-local" }
            }
            $conteudo = Set-EnvValue $conteudo "DEFAULT_MODEL" $modeloPadrao
            if ($chaveDigitada -and ($CmbProvedor.SelectedIndex -ne 2)) {
                $varChave = if ($CmbProvedor.SelectedIndex -eq 0) { "GEMINI_API_KEY" } else { "DEEPSEEK_API_KEY" }
                $conteudo = Set-EnvValue $conteudo $varChave $chaveDigitada
                Add-SetupLog "Chave $varChave salva."
            }
            if ($ChkCentral.IsChecked) {
                $conteudo = Set-EnvValue $conteudo "INBOX_ENABLED" "true"
                $conteudo = Set-EnvValue $conteudo "INBOX_HOST" $inboxHost
                $conteudo = Set-EnvValue $conteudo "INBOX_PORT" "8787"
                $conteudo = Set-EnvValue $conteudo "INBOX_TOKEN" $tok
                if ($modoWifi) {
                    try {
                        & netsh advfirewall firewall delete rule name="Climo Central Web 8787" 2>$null | Out-Null
                        & netsh advfirewall firewall add rule name="Climo Central Web 8787" dir=in action=allow protocol=TCP localport=8787 2>$null | Out-Null
                    } catch {
                        Add-SetupLog "[aviso] libere a porta 8787 no firewall se usar Wi-Fi."
                    }
                }
            } else {
                $conteudo = Set-EnvValue $conteudo "INBOX_ENABLED" "false"
            }
            Set-Content -Path $envFile -Value $conteudo -Encoding UTF8 -NoNewline
            try { (Get-Item $envFile).LastWriteTime = (Get-Date).AddSeconds(2) } catch { }
        }

        $script:finalPcUrl = "http://127.0.0.1:8787/?token=" + [Uri]::EscapeDataString($tok)
        $script:finalPhoneUrl = Get-ReadyLink -ModoWifi $modoWifi -Token $tok

        # Prepara ambiente Python sem congelar a interface WPF
        $pyExe = Join-Path $destinoEscolhido "venv\Scripts\python.exe"
        $pywExe = Join-Path $destinoEscolhido "venv\Scripts\pythonw.exe"
        $readyFlag = Join-Path $destinoEscolhido "venv\.climo-ready-$versaoTela"
        $pyHost = Find-Python311

        if ($pyHost -and -not (Test-Path $readyFlag)) {
            Set-Stage 60 "Preparando ambiente Python..." "Isso acontece apenas na primeira instalacao (1-3 min)."
            if (-not (Test-Path $pyExe)) {
                $venvCmd = if ($pyHost -eq "py") { "-3 -m venv `"$destinoEscolhido\venv`"" } else { "-m venv `"$destinoEscolhido\venv`"" }
                $rcVenv = Invoke-LoggedCommand -FilePath $pyHost -Arguments $venvCmd -WorkDir $destinoEscolhido
                if ($rcVenv -ne 0) { Add-SetupLog "[aviso] venv retornou codigo $rcVenv." }
            }
            if (Test-Path $pyExe) {
                Set-Stage 72 "Instalando servidor da Central Web..." "Baixando FastAPI, Uvicorn e bandeja do sistema."
                $reqPath = Join-Path $destinoEscolhido "requirements.txt"
                $rcPip = Invoke-LoggedCommand -FilePath $pyExe -Arguments "-m pip install -r `"$reqPath`"" -WorkDir $destinoEscolhido
                if ($rcPip -ne 0) { Add-SetupLog "[aviso] pip install retornou codigo $rcPip." }

                Set-Stage 80 "Instalando OCR offline..." "Configurando leitura de texto na tela."
                [void](Invoke-LoggedCommand -FilePath $pyExe -Arguments "-m pip install --no-deps rapidocr-onnxruntime" -WorkDir $destinoEscolhido)

                Set-Stage 88 "Instalando navegador de automacao..." "Configurando Chromium para tarefas web."
                [void](Invoke-LoggedCommand -FilePath $pyExe -Arguments "-m playwright install chromium" -WorkDir $destinoEscolhido)

                if ($rcPip -eq 0) {
                    New-Item -ItemType File -Path $readyFlag -Force | Out-Null
                }
            }
        }

        Set-Stage 92 "Iniciando Painel do Climo..." "Subindo Central Web na porta 8787 sem janela de terminal."
        if ((Test-Path $pyExe) -and $ChkCentral.IsChecked) {
            $runner = if (Test-Path $pywExe) { $pywExe } else { $pyExe }
            $desktopPy = Join-Path $destinoEscolhido "desktop_app.py"
            if (Test-Path $desktopPy) {
                Start-Process -FilePath $runner -ArgumentList "`"$desktopPy`" --headless --skip-onboarding" -WorkingDirectory $destinoEscolhido
                for ($w = 0; $w -lt 15; $w++) {
                    if (Test-ClimoHealth) { break }
                    Start-Sleep -Milliseconds 500
                    Pump-UI
                }
            }
        }

        Set-Stage 100 "Concluido!" "Painel pronto."
        $TxtDonePcUrl.Text = $script:finalPcUrl
        $TxtDonePhoneUrl.Text = $script:finalPhoneUrl

        if (Test-ClimoHealth) {
            $TxtDoneTitle.Text = "Climo instalado e rodando na porta 8787!"
            $TxtDoneSub.Text = "Seu servidor web ja esta ativo. Clique em Abrir Painel do Climo agora."
        } elseif (-not $pyHost) {
            $TxtDoneTitle.Text = "Arquivos instalados! Falta apenas o Python 3.11+."
            $TxtDoneSub.Text = "Instale Python 3.11+ em python.org (Add Python to PATH) e clique no atalho Climo."
        }

        $PanelInstalling.Visibility = "Collapsed"
        $PanelDone.Visibility = "Visible"
        $TxtStepBadge.Text = "  -  Pronto para usar"
    } catch {
        Add-SetupLog "[ERRO] $($_.Exception.Message)"
        $TxtInstallStatus.Text = "Nao foi possivel concluir a instalacao"
        $TxtInstallSub.Text = $_.Exception.Message
        $TxtLog.Visibility = "Visible"
        $BtnToggleLog.Content = "Detalhes visiveis"
    }
})

$BtnCopiarPhoneUrl.Add_Click({
    try {
        [Windows.Clipboard]::SetText($TxtDonePhoneUrl.Text)
        $BtnCopiarPhoneUrl.Content = "Copiado!"
    } catch { }
})

$BtnCopiarPcUrl.Add_Click({
    try {
        [Windows.Clipboard]::SetText($TxtDonePcUrl.Text)
        $BtnCopiarPcUrl.Content = "Copiado!"
    } catch { }
})

$BtnAbrirPainel.Add_Click({
    $pyExe = Join-Path $script:finalDestino "venv\Scripts\python.exe"
    $pywExe = Join-Path $script:finalDestino "venv\Scripts\pythonw.exe"
    $desktopPy = Join-Path $script:finalDestino "desktop_app.py"
    $climoExe = Join-Path $script:finalDestino "Climo.exe"
    if (Test-ClimoHealth) {
        Start-Process $script:finalPcUrl
    } elseif (Test-Path $climoExe) {
        Start-Process -FilePath $climoExe -WorkingDirectory $script:finalDestino
    } elseif ((Test-Path $pyExe) -and (Test-Path $desktopPy)) {
        $runner = if (Test-Path $pywExe) { $pywExe } else { $pyExe }
        Start-Process -FilePath $runner -ArgumentList "`"$desktopPy`"" -WorkingDirectory $script:finalDestino
    } else {
        $bat = Join-Path $script:finalDestino "AutoAgent.bat"
        if (Test-Path $bat) { Start-Process -FilePath $bat -WorkingDirectory $script:finalDestino }
    }
    $window.Close()
})

$BtnFecharDepois.Add_Click({
    $window.Close()
})

[void]$window.ShowDialog()
