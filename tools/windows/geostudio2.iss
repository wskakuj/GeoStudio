#define MyAppName "GeoStudio 2.0"
#define MyAppVersion "2.0.149"
#define MyAppExe "GeoStudio2.exe"

[Setup]
SetupIconFile=..\..\geostudio.ico
AppId={{A755B3EB-320E-4139-8A44-FA5FB6912C9A}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=GeoStudio
DefaultDirName={localappdata}\Programs\GeoStudio2
DefaultGroupName=GeoStudio 2.0
UsePreviousAppDir=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\dist\installer
OutputBaseFilename=GeoStudio2-Setup-2.0.149-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#MyAppExe}
SetupLogging=yes
ChangesAssociations=yes
CloseApplications=yes
RestartApplications=no
VersionInfoVersion=2.0.149.0

[Files]
Source: "..\..\dist\GeoStudio2\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Registry]
; Register an app-specific ProgID and the Open With entry for the current user.
; Never overwrite Windows UserChoice or another application's existing default.
Root: HKCU; Subkey: "Software\Classes\GeoStudio2.MAP"; ValueType: string; ValueName: ""; ValueData: "Mapa GEO-MAP (GeoStudio)"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\GeoStudio2.MAP\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExe}"",0"
Root: HKCU; Subkey: "Software\Classes\GeoStudio2.MAP\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExe}"" ""%1"""
Root: HKCU; Subkey: "Software\Classes\.map"; ValueType: string; ValueName: ""; ValueData: "GeoStudio2.MAP"; Flags: createvalueifdoesntexist; Check: MapHasNoAssociation
Root: HKCU; Subkey: "Software\Classes\.map\OpenWithProgids"; ValueType: string; ValueName: "GeoStudio2.MAP"; ValueData: ""; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\Applications\GeoStudio2.exe"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "GeoStudio 2.0"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\Applications\GeoStudio2.exe\SupportedTypes"; ValueType: string; ValueName: ".map"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\Applications\GeoStudio2.exe\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExe}"" ""%1"""
Root: HKCU; Subkey: "Software\GeoStudio2\Capabilities"; ValueType: string; ValueName: "ApplicationName"; ValueData: "GeoStudio 2.0"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\GeoStudio2\Capabilities"; ValueType: string; ValueName: "ApplicationDescription"; ValueData: "Edytor map GEO-MAP"
Root: HKCU; Subkey: "Software\GeoStudio2\Capabilities\FileAssociations"; ValueType: string; ValueName: ".map"; ValueData: "GeoStudio2.MAP"
Root: HKCU; Subkey: "Software\RegisteredApplications"; ValueType: string; ValueName: "GeoStudio 2.0"; ValueData: "Software\GeoStudio2\Capabilities"; Flags: uninsdeletevalue

[Icons]
Name: "{autoprograms}\GeoStudio 2.0 (Preview)"; Filename: "{app}\{#MyAppExe}"
Name: "{autodesktop}\GeoStudio 2.0"; Filename: "{app}\{#MyAppExe}"; IconFilename: "{app}\{#MyAppExe}"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Utwórz skrót na pulpicie"; Flags: unchecked

[Run]
Filename: "{app}\{#MyAppExe}"; Description: "Uruchom GeoStudio 2.0"; Flags: nowait postinstall skipifsilent

[Code]
function MapHasNoAssociation(): Boolean;
var
  Existing: String;
begin
  Result := False;
  if RegValueExists(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\.map\UserChoice', 'ProgId') then
    Exit;
  if RegQueryStringValue(HKCR, '.map', '', Existing) and (Existing <> '') then
    Exit;
  Result := True;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Existing: String;
begin
  if CurUninstallStep = usUninstall then begin
    { Only remove our own fallback association, not the user's later choice. }
    if RegQueryStringValue(HKCU, 'Software\Classes\.map', '', Existing) and (Existing = 'GeoStudio2.MAP') then
      RegDeleteValue(HKCU, 'Software\Classes\.map', '');
  end;
end;

function InitializeSetup(): Boolean;
begin
  Result := True;
  if not IsWin64 then begin
    MsgBox('GeoStudio 2.0 wymaga 64-bitowego systemu Windows.', mbCriticalError, MB_OK);
    Result := False;
  end;
end;
