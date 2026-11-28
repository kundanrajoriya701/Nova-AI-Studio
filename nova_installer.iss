[Setup]
AppName=Nova AI Studio
AppVersion=1.0
AppPublisher=Kundan Rajoriya
DefaultDirName={autopf}\Nova AI Studio
DefaultGroupName=Nova AI Studio
UninstallDisplayIcon={app}\Nova.exe
SetupIconFile=assets\nova.ico
OutputDir=installer_output
OutputBaseFilename=Nova_Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &Desktop shortcut"; GroupDescription: "Additional icons:"

[Files]
Source: "dist\Nova.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Nova AI Studio"; Filename: "{app}\Nova.exe"
Name: "{group}\Uninstall Nova AI Studio"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Nova AI Studio"; Filename: "{app}\Nova.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Nova.exe"; Description: "Launch Nova AI Studio"; Flags: nowait postinstall skipifsilent