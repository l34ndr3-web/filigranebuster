; Script Inno Setup — genere un installateur Windows classique (setup.exe)
; pour filigranebuster : raccourcis Menu Demarrer / Bureau, desinstalleur
; propre visible dans "Applications installees", pas besoin de droits
; administrateur (installation dans le profil utilisateur).
;
; Compile automatiquement par build.bat (etape 5/5). Pour compiler a la
; main : ouvrez ce fichier avec Inno Setup Compiler (gratuit,
; https://jrsoftware.org/isdl.php) puis Build > Compile (ou F9).

#define MyAppName "filigranebuster"
#define MyAppVersion "1.0"
#define MyAppExeName "filigranebuster-gui.exe"

[Setup]
AppId={{53A8FCE2-B8C9-4AB8-A26B-C321967EF2E5}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
DefaultDirName={localappdata}\Programs\filigranebuster
DefaultGroupName=filigranebuster
DisableProgramGroupPage=yes
; Installation dans le profil utilisateur : pas besoin d'etre administrateur,
; pas de fenetre de controle de compte utilisateur (UAC) a l'installation.
PrivilegesRequired=lowest
OutputDir=installer_output
OutputBaseFilename=filigranebuster_Setup
Compression=lzma2
SolidCompression=yes
UninstallDisplayIcon={app}\{#MyAppExeName}
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[Tasks]
Name: "desktopicon"; Description: "Creer un raccourci sur le Bureau"; GroupDescription: "Raccourcis supplementaires :"

[Files]
Source: "dist\filigranebuster-gui\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "dist\filigranebuster.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "README.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\filigranebuster"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\Desinstaller filigranebuster"; Filename: "{uninstallexe}"
Name: "{autodesktop}\filigranebuster"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Lancer filigranebuster"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Nettoie aussi le fichier journal genere a l'usage, que l'installateur
; n'a pas lui-meme depose (sinon Inno Setup le laisserait apres desinstall).
Type: files; Name: "{app}\filigranebuster.log"
