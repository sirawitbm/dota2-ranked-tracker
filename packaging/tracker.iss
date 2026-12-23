#define AppName "Dota Rank Tracker"
[Setup]
AppId={{7016D983-B134-4983-9A29-39C72D032AFC}
AppName={#AppName}
AppVersion={#TrackerVersion}
DefaultDirName={localappdata}\Programs\Dota2RankedTracker
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
OutputDir=..\dist
OutputBaseFilename=DotaRankTrackerSetup
SetupIconFile=..\icon.ico
UninstallDisplayIcon={app}\DotaRankTracker.exe
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
AppMutex=Local\DotaRankTracker
[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked
[Files]
Source: "..\dist\DotaRankTracker.exe"; DestDir: "{app}"; Flags: ignoreversion
[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\DotaRankTracker.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\DotaRankTracker.exe"; Tasks: desktopicon
[Registry]
Root: HKCU; Subkey: "Software\Dota2RankedTracker"; ValueType: string; ValueName: "InstallDir"; ValueData: "{app}"; Flags: uninsdeletevalue uninsdeletekeyifempty
[Run]
Filename: "{app}\DotaRankTracker.exe"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
[Code]
procedure CurStepChanged(Step: TSetupStep);
var Value: String;
begin
  if (Step = ssPostInstall) and RegQueryStringValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'DotaRankTracker', Value) then
    RegWriteStringValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'DotaRankTracker', '"' + ExpandConstant('{app}\DotaRankTracker.exe') + '"');
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
var Value: String;
begin
  if (Step = usUninstall) and RegQueryStringValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'DotaRankTracker', Value) then
    if CompareText(Value, '"' + ExpandConstant('{app}\DotaRankTracker.exe') + '"') = 0 then
      RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'DotaRankTracker');
end;
