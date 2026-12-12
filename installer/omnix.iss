; Omnix Windows installer (Inno Setup 6.3+), EDW-40.
;
; Built by .github/workflows/release.yml after PyInstaller, which passes:
;   ISCC /DAppVersion=<__version__> /DVersionLabel=<label> /DSourceDir=<abs path to dist\Omnix>
;        /O<output dir> installer\omnix.iss
; and produces Omnix-<label>-windows-x64-setup.exe next to the portable zip.
;
; Per-user install ONLY (no admin prompt): Omnix goes to
; %LOCALAPPDATA%\Programs\Omnix and registers its uninstaller under HKCU, so it
; appears in Settings > Apps.
;
; Uninstall removes only {app}. User data (settings, profiles, knowledge packs,
; logs) lives in %USERPROFILE%\.gaming_ai_assistant, outside {app}, and is
; deliberately left alone so reinstalling or upgrading keeps it. Do not add an
; [UninstallDelete] entry for it.

#ifndef AppVersion
  #error Pass the app version: /DAppVersion=<__version__>
#endif
#ifndef VersionLabel
  #error Pass the release label: /DVersionLabel=<label>
#endif
#ifndef SourceDir
  #error Pass the PyInstaller output folder: /DSourceDir=<abs path to dist\Omnix>
#endif

#define AppName "Omnix"
#define AppExeName "Omnix.exe"

[Setup]
; Fixed forever: Windows uses AppId to find an existing install to upgrade and
; to name the uninstall registry key. Never change or regenerate it.
AppId={{D7FFA3B6-5431-4067-8F5F-B49DC2FDD850}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#VersionLabel}
AppPublisher=shingoku2
AppPublisherURL=https://github.com/shingoku2/Omnix-All-knowing-gaming-companion
AppSupportURL=https://github.com/shingoku2/Omnix-All-knowing-gaming-companion/issues
AppUpdatesURL=https://github.com/shingoku2/Omnix-All-knowing-gaming-companion/releases
; Per-user only, on purpose: do not add PrivilegesRequiredOverridesAllowed.
; In frozen builds Config.save_to_env() (src/omnix/config.py) writes .env next
; to sys.executable, i.e. into {app}, and the Settings dialog calls it with no
; fallback. An all-users install in Program Files is read-only for the user, so
; saving settings would fail. With PrivilegesRequired=lowest, {autopf} is the
; user-writable %LOCALAPPDATA%\Programs.
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Paths below are relative to this script's folder (installer\).
SetupIconFile=..\assets\icons\omnix.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName}
LicenseFile=..\LICENSE
OutputBaseFilename=Omnix-{#VersionLabel}-windows-x64-setup
WizardStyle=modern
Compression=lzma2
SolidCompression=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
