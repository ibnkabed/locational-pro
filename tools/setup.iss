; Locational Pro installer (Inno Setup 6). Built by tools/build.py, which passes AppVersion, SourceDir,
; OutputDir and IconFile. Installs for the current user only: no administrator rights needed.
#define AppName "Locational Pro"
#define AppExe "LocationalPro.exe"

[Setup]
AppId={{8C5B1E7A-3F2D-4A9C-B6E1-5D7F0A2C4E91}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=IbnKabed
AppCopyright=Copyright (c) 2026 IbnKabed
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=LocationalPro-Setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
AppMutex=IbnKabed.LocationalPro
CloseApplications=force
LicenseFile={#SourceDir}\NOTICE.txt
VersionInfoVersion={#AppVersion}.0
VersionInfoCompany=IbnKabed
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} Setup

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; Parameters: "--show"; AppUserModelID: "IbnKabed.LocationalPro"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Parameters: "--show"; Tasks: desktopicon; AppUserModelID: "IbnKabed.LocationalPro"

[Run]
Filename: "{app}\{#AppExe}"; Parameters: "--show"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM {#AppExe}"; Flags: runhidden; RunOnceId: "StopApp"

[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\{#AppName}"
