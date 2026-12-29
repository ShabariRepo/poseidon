; Inno Setup script for the Windows installer. release.yml runs:
;   iscc /DAppVersion=0.16.0 /DSourceDir=dist\Poseidon /DOutputName=Poseidon-Setup-windows-x86_64 packaging\windows\poseidon.iss
; Installs for the current user only (no admin prompt) into
; %LOCALAPPDATA%\Programs\Poseidon, with a Start menu entry and an uninstaller.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\..\dist\Poseidon"
#endif
#ifndef OutputName
  #define OutputName "Poseidon-Setup"
#endif

[Setup]
AppId={{6C5B0E7E-3F0B-4C9E-9B0B-5F0D3E7A4D11}
AppName=Poseidon
AppVersion={#AppVersion}
AppPublisher=Bonito AI Labs
AppPublisherURL=https://github.com/ShabariRepo/poseidon
DefaultDirName={localappdata}\Programs\Poseidon
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\..\dist
OutputBaseFilename={#OutputName}
SetupIconFile=poseidon.ico
UninstallDisplayIcon={app}\Poseidon.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Put a Poseidon icon on the desktop"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Poseidon"; Filename: "{app}\Poseidon.exe"
Name: "{autodesktop}\Poseidon"; Filename: "{app}\Poseidon.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Poseidon.exe"; Description: "Open Poseidon now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/IM Poseidon.exe /F"; Flags: runhidden; RunOnceId: "StopPoseidon"
