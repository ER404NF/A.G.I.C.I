; Installer of the A.G.I.C.I. Windows app (Inno Setup 6.3 or later).
;
;   ISCC.exe /DAppVersion=0.1.0 /DStage=<folder from build.ps1> /DOutput=<folder> packaging\agici.iss
;
; Program files go to %LOCALAPPDATA%\Programs\AGICI and are replaced as a whole on every update.
; The user's data is in %LOCALAPPDATA%\AGICI. Setup never touches it; the uninstaller asks first.

#ifndef AppVersion
  #error "Pass the version: /DAppVersion=0.1.0"
#endif
#ifndef Stage
  #error "Pass the folder made by build.ps1: /DStage=..."
#endif
#ifndef Output
  #define Output "..\dist"
#endif

#define AppName "A.G.I.C.I."
#define AppUrl "https://github.com/ER404NF/A.G.I.C.I"
#define Python "{app}\runtime\python\python.exe"
#define PythonNoConsole "{app}\runtime\python\pythonw.exe"

[Setup]
; Never change AppId: it is how an update finds the installed version.
AppId={{B7C0B1E4-6E0B-4C57-9B0C-3D1D5D0A6F21}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion} (beta)
AppPublisher=ER404NF
AppPublisherURL={#AppUrl}
AppSupportURL={#AppUrl}/issues
AppUpdatesURL={#AppUrl}/releases/latest
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} Setup
; per user: no administrator prompt
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\AGICI
DisableDirPage=yes
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Windows 10 version 1809
MinVersion=10.0.17763
LicenseFile={#Stage}\LICENSE
InfoBeforeFile=before-install.txt
SetupIconFile=icon\agici.ico
UninstallDisplayIcon={app}\agici.ico
UninstallDisplayName={#AppName}
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
LZMAUseSeparateProcess=yes
OutputDir={#Output}
OutputBaseFilename=AGICI-Setup-{#AppVersion}
; room for the database that the first start creates
ExtraDiskSpaceRequired=314572800
; PrepareToInstall below stops the app in its own way, so that its database is closed properly
CloseApplications=no
RestartApplications=no
SetupLogging=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; Flags: unchecked

[InstallDelete]
; an update replaces the program folders as a whole, so no file of an older version stays behind
Type: filesandordirs; Name: "{app}\runtime"
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\licenses"

[Files]
Source: "{#Stage}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{#PythonNoConsole}"; Parameters: "-I -m agici_desktop"; WorkingDir: "{app}"; IconFilename: "{app}\agici.ico"; Comment: "Market research and virtual money on your own computer"
Name: "{autoprograms}\Reset {#AppName} password"; Filename: "{#PythonNoConsole}"; Parameters: "-I -m agici_desktop --reset-password"; WorkingDir: "{app}"; IconFilename: "{app}\agici.ico"; Comment: "Choose a new password for your sign-in in the app"
Name: "{autodesktop}\{#AppName}"; Filename: "{#PythonNoConsole}"; Parameters: "-I -m agici_desktop"; WorkingDir: "{app}"; IconFilename: "{app}\agici.ico"; Tasks: desktopicon

[Run]
Filename: "{#PythonNoConsole}"; Parameters: "-I -m agici_desktop"; WorkingDir: "{app}"; Description: "Start {#AppName} now"; Flags: postinstall nowait skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\runtime"
Type: filesandordirs; Name: "{app}\app"
Type: filesandordirs; Name: "{app}\licenses"

[Code]
const
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{B7C0B1E4-6E0B-4C57-9B0C-3D1D5D0A6F21}_is1';

// Windows refuses to open a program file for writing while that program runs.
function IsRunning(const FileName: String): Boolean;
var
  Stream: TFileStream;
begin
  Result := False;
  if not FileExists(FileName) then
    Exit;
  try
    Stream := TFileStream.Create(FileName, $0012);  // read and write, shared with nobody
    Stream.Free;
  except
    Result := True;
  end;
end;

// Stops a running copy and waits until its database is closed. True when nothing runs any more.
// A damaged installation cannot answer --quit. If nothing of it runs, it can still be repaired or removed.
function StopApp: Boolean;
var
  Python: String;
  ExitCode: Integer;
begin
  Result := True;
  Python := ExpandConstant('{#Python}');
  if FileExists(Python) then
    Result := Exec(Python, '-I -m agici_desktop --quit', '', SW_HIDE, ewWaitUntilTerminated, ExitCode)
      and (ExitCode = 0);
  if not Result then
    Result := not IsRunning(Python) and not IsRunning(ExpandConstant('{#PythonNoConsole}'))
      and not IsRunning(ExpandConstant('{app}\runtime\pgsql\bin\postgres.exe'));
end;

// An older app cannot read the database of a newer one, so going back is refused.
function InitializeSetup: Boolean;
var
  Installed: String;
  InstalledNumber, NewNumber: Int64;
begin
  Result := True;
  if RegQueryStringValue(HKEY_CURRENT_USER, UninstallKey, 'DisplayVersion', Installed) then
    if StrToVersion(Installed + '.0', InstalledNumber) and StrToVersion('{#AppVersion}.0', NewNumber) then
      if ComparePackedVersion(InstalledNumber, NewNumber) > 0 then
      begin
        SuppressibleMsgBox('A newer version (' + Installed + ') is already installed. ' +
          'This older version cannot use its data. Nothing was changed.', mbError, MB_OK, IDOK);
        Result := False;
      end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if not StopApp then
    Result := 'A.G.I.C.I. is still running and could not be closed. Close its window, wait a few ' +
      'seconds and start this installer again. Your data was not changed.';
end;

// The user's data stays unless the user says otherwise. A silent uninstall always keeps it.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Data: String;
begin
  // the first step after the user confirmed, before anything is removed
  if (CurUninstallStep = usAppMutexCheck) and not StopApp then
  begin
    if not UninstallSilent then
      MsgBox('A.G.I.C.I. is still running and could not be closed. Close its window, wait a few ' +
        'seconds and try again. Nothing was removed.', mbError, MB_OK);
    Abort;
  end;
  if (CurUninstallStep <> usPostUninstall) or UninstallSilent then
    Exit;
  Data := ExpandConstant('{localappdata}\AGICI');
  if not DirExists(Data) then
    Exit;
  if MsgBox('The app was removed. Do you also want to delete your data?' + #13#10#13#10 +
    'This is your sign-in, virtual wallets, notes, saved keys, price history and backups in:' + #13#10 +
    Data + #13#10#13#10 +
    'Choose No to keep it for a later installation. Deleted data cannot be brought back.',
    mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
    if not DelTree(Data, True, True, True) then
      MsgBox('Some files could not be deleted. You can delete this folder yourself:' + #13#10 + Data,
        mbInformation, MB_OK);
end;
