; Inno Setup 6 script for the Fotolote installer (per user, no administrator).
;   ISCC /DAppVersion=0.1.0 packaging\fotolote.iss
; Optional: /DBuildDir=<folder with the PyInstaller output> /DInstallerOutDir=<where the .exe goes>.
; Silent install (used by the updater and by the build test):
;   Fotolote-Setup-0.1.0.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART [/UPDATE=1]
; Silent uninstall that also erases the data: unins000.exe /VERYSILENT /DELETEDATA=1

#ifndef AppVersion
  #error Pass the version: ISCC /DAppVersion=X.Y.Z packaging\fotolote.iss
#endif
#ifndef BuildDir
  #define BuildDir "..\dist\Fotolote"
#endif
#ifndef InstallerOutDir
  #define InstallerOutDir "..\dist\installer"
#endif
#define AppName "Fotolote"
#define AppExe "Fotolote.exe"
; Same name the program creates at start (fotolote/launcher.py MUTEX_NAME).
#define MutexName "FotoloteInstanceMutex"

[Setup]
; Fixed identity: never change it, or Windows will treat a new install as another program.
AppId={{6F3C2A1E-8B54-4D7A-9E10-F07010A1B2C3}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Fotolote
DefaultDirName={localappdata}\Programs\Fotolote
DefaultGroupName=Fotolote
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#InstallerOutDir}
OutputBaseFilename=Fotolote-Setup-{#AppVersion}
SetupIconFile=fotolote.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; The program closes itself (see [Code]); the Restart Manager does not know a windowless server.
CloseApplications=no
RestartApplications=no

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "Criar um atalho na Área de Trabalho"; GroupDescription: "Atalhos:"

[Files]
Source: "{#BuildDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Fotolote"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"
Name: "{autodesktop}\Fotolote"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon

[InstallDelete]
; The previous version's bundled libraries: files that a new version no longer ships must not stay.
Type: filesandordirs; Name: "{app}\_internal"

[Run]
; Interactive install: offer to open the program at the end.
Filename: "{app}\{#AppExe}"; Description: "Abrir o Fotolote agora"; Flags: nowait postinstall skipifsilent runasoriginaluser
; Install started by the updater (/UPDATE=1): open the program again by itself.
Filename: "{app}\{#AppExe}"; Flags: nowait runasoriginaluser; Check: IsUpdateRun

[Code]
function IsUpdateRun(): Boolean;
begin
  Result := ExpandConstant('{param:UPDATE|0}') = '1';
end;

function ProgramIsOpen(): Boolean;
begin
  Result := CheckForMutexes('{#MutexName}');
end;

{ Waits for the program to leave by itself; True when it is gone. }
function WaitForProgramToLeave(Milliseconds: Integer): Boolean;
var
  Waited: Integer;
begin
  Waited := 0;
  while ProgramIsOpen() and (Waited < Milliseconds) do
  begin
    Sleep(500);
    Waited := Waited + 500;
  end;
  Result := not ProgramIsOpen();
end;

{ Last resort, only after the person agreed. No /T: this installer is a child of the program
  when it was started by the updater, and must not be killed with it. }
function ForceStopProgram(): Boolean;
var
  Code: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM {#AppExe}', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Result := WaitForProgramToLeave(5000);
end;

{ True when the program is closed. Silent runs (the updater) wait and then GIVE UP: they never
  kill a program that may be writing photos. Interactive runs ask to close it and retry. }
function EnsureProgramIsClosed(Silent: Boolean; Action: String): Boolean;
begin
  Result := not ProgramIsOpen();
  if Result then
    Exit;
  if Silent then
  begin
    Result := WaitForProgramToLeave(20000);
    Exit;
  end;
  while ProgramIsOpen() do
  begin
    if MsgBox('O Fotolote está aberto. Feche-o e clique em Repetir.' + #13#10 +
              'Se houver uma gravação em andamento, espere ela terminar antes.',
              mbError, MB_RETRYCANCEL) = IDRETRY then
      WaitForProgramToLeave(3000)
    else
    begin
      if MsgBox('Não consegui fechar o Fotolote para ' + Action + '.' + #13#10#13#10 +
                'Forçar o fechamento agora? Uma gravação em andamento pode ser interrompida.',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        ForceStopProgram();
      Result := not ProgramIsOpen();
      Exit;
    end;
  end;
  Result := True;
end;

function InitializeSetup(): Boolean;
begin
  Result := EnsureProgramIsClosed(WizardSilent(), 'instalar');
end;

function InitializeUninstall(): Boolean;
begin
  Result := EnsureProgramIsClosed(UninstallSilent(), 'desinstalar');
end;

{ Data (trials, adjustments, previews, logs) lives in %LOCALAPPDATA%\Fotolote. Default: keep it. }
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
  Erase: Boolean;
begin
  if CurUninstallStep <> usPostUninstall then
    Exit;
  DataDir := ExpandConstant('{localappdata}\Fotolote');
  if not DirExists(DataDir) then
    Exit;
  if UninstallSilent() then
    Erase := ExpandConstant('{param:DELETEDATA|0}') = '1'
  else
    Erase := MsgBox('Apagar também seus ensaios, ajustes e prévias guardados neste computador?' + #13#10#13#10 +
                    'Suas fotos originais NÃO são apagadas. Se você não tem certeza, escolha Não: ' +
                    'os dados ficam guardados para uma futura instalação.',
                    mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
  if Erase then
    DelTree(DataDir, True, True, True);
end;
