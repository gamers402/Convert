; Inno Setup recipe. Makes dist\Convert-Setup.exe out of dist\Convert
#ifndef Version
  #define Version "1.0.0"
#endif

[Setup]
AppId={{6C0E0B0B-6B0F-4B8E-9C35-2B6B7B6E51C4}
AppName=Convert
AppVersion={#Version}
VersionInfoVersion={#Version}
; Installs just for this user, so Windows doesn't ask for an administrator.
PrivilegesRequired=lowest
DefaultDirName={autopf}\Convert
DisableProgramGroupPage=yes
DisableDirPage=auto
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=..\dist
OutputBaseFilename=Convert-Setup
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\Convert.exe
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
LZMANumBlockThreads=4
CloseApplications=yes

[Tasks]
Name: desktopicon; Description: "Put a shortcut on the desktop"

[InstallDelete]
; Files from an older version must not linger next to new ones.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\Convert\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Convert"; Filename: "{app}\Convert.exe"
Name: "{autodesktop}\Convert"; Filename: "{app}\Convert.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Convert.exe"; Description: "Open Convert"; Flags: nowait postinstall skipifsilent
