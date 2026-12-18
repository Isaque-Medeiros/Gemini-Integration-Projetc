; ===========================================================================
;  Climo - instalador classico (Inno Setup 6)
;
;  Requer: winget install --id JRSoftware.InnoSetup
;  Build : installer\build.ps1 -Inno
;
;  Gera dist\Climo-Setup-<versao>.exe. A instalacao vai para
;  %LOCALAPPDATA%\Climo (sem admin) e o ambiente Python e criado no
;  primeiro uso pelo AutoAgent.bat.
;
;  ASCII de proposito: evita problema de codificacao em ambientes antigos.
; ===========================================================================

#ifndef VERSAO
  #define VERSAO "0.0.0"
#endif

#ifndef ORIGEM
  #define ORIGEM ".."
#endif

#define AppNome "Climo"
#define AppEditor "Isaque de Medeiros Pinto"
#define AppCNPJ "69.410.752/0001-27"
#define AppSite "https://isaque-medeiros.github.io/Gemini-Integration-Projetc/"
#define AppGitHub "https://github.com/Isaque-Medeiros/Gemini-Integration-Projetc"
#define AppExe "Climo.exe"

[Setup]
AppId={{7E2A5C64-3B1D-4F58-9E0A-2B6C1D8F4A31}
AppName={#AppNome}
AppVersion={#VERSAO}
AppVerName={#AppNome} {#VERSAO}
AppPublisher={#AppEditor}
AppPublisherURL={#AppSite}
AppSupportURL={#AppGitHub}/issues
AppUpdatesURL={#AppGitHub}
AppCopyright=Copyright (c) 2026 {#AppEditor} - CNPJ {#AppCNPJ}
AppComments=Fornecedor: {#AppEditor} - CNPJ {#AppCNPJ}
AppContact=medeirosisaque765@gmail.com
SetupIconFile=Climo.ico
VersionInfoCompany={#AppEditor}
VersionInfoDescription=Instalador do {#AppNome}
VersionInfoProductName={#AppNome}
VersionInfoProductVersion={#VERSAO}
VersionInfoVersion={#VERSAO}
VersionInfoCopyright=Copyright (c) 2026 {#AppEditor} - CNPJ {#AppCNPJ}
DefaultDirName={localappdata}\Climo
DefaultGroupName={#AppNome}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=Climo-Setup-{#VERSAO}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\installer\Climo.ico
UninstallDisplayName={#AppNome} (Auto Agent)
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "Criar atalho na Area de Trabalho"; GroupDescription: "Atalhos:"
Name: "startupicon"; Description: "Iniciar o Climo junto com o Windows"; GroupDescription: "Atalhos:"

[Files]
Source: "{#ORIGEM}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autodesktop}\Climo"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; IconFilename: "{app}\installer\Climo.ico"; IconIndex: 0; Tasks: desktopicon
Name: "{userstartup}\Climo"; Filename: "{app}\{#AppExe}"; Parameters: "/silent"; WorkingDir: "{app}"; IconFilename: "{app}\installer\Climo.ico"; IconIndex: 0; Tasks: startupicon

[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""{app}\installer\AutoAgent-Setup.ps1"" -Destino ""{app}"""; Description: "Configurar IA e abrir Central do Climo"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#AppExe}"; Description: "Iniciar o Climo em segundo plano"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent unchecked

[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\installer\Desinstalar.ps1"" -Destino ""{app}"" -SemAtalhos -SemRegistro"; Flags: runhidden; RunOnceId: "ParaAutoAgent"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\autoagent"
Type: filesandordirs; Name: "{app}\exemplos"
Type: filesandordirs; Name: "{app}\docs"
Type: filesandordirs; Name: "{app}\installer"
Type: filesandordirs; Name: "{app}\control-ui"
Type: filesandordirs; Name: "{app}\msix"
Type: files; Name: "{app}\cli.py"
Type: files; Name: "{app}\watcher.py"
Type: files; Name: "{app}\inbox_server.py"
Type: files; Name: "{app}\control_server.py"
Type: files; Name: "{app}\desktop_app.py"
Type: files; Name: "{app}\Climo.exe"
Type: files; Name: "{app}\AutoAgent.bat"
Type: files; Name: "{app}\requirements.txt"
Type: files; Name: "{app}\pyproject.toml"
Type: files; Name: "{app}\models_config.py"
Type: files; Name: "{app}\skills_rapidas.py"

[Code]
// Encerra o watcher antes de sobrescrever arquivos (atualizacao em cima da
// instalacao existente falharia com "arquivo em uso").
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  Exec('cmd.exe', '/c taskkill /IM python.exe /F /FI "WINDOWTITLE eq Climo*"',
       '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := '';
end;
