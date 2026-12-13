; ── DeskPilot Windows installer ──────────────────────────────────────────────
; Built by build_installer.py, which passes:
;     /DAppVersion=1.1.62  /DDistDir=<...>\dist\DeskPilot  /DOutDir=<...>\output
; Hand-editing is fine too - run:  ISCC.exe DeskPilot.iss
;
; Install type: per-user by default (PrivilegesRequiredOverridesAllowed) - the app
; keeps its settings/chats in %LOCALAPPDATA%\DeskpilotWeb, so no admin rights are
; needed and a double-click installs with no UAC prompt. Choosing "Install for all
; users" from the prompt elevates and uses Program Files instead.

#define MyAppName      "Deskpilot"
#define MyAppPublisher "Deskpilot"
#define MyAppURL       "https://github.com/shuhdonk/deskpilot"
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef DistDir
  #define DistDir "dist\DeskPilot"
#endif
#ifndef OutDir
  #define OutDir "output"
#endif

[Setup]
AppId={{8F4C2D71-9E3A-4C6B-8A55-5E1B0C7A3D90}
AppName={#MyAppName}
AppVersion={#AppVersion}
AppVerName={#MyAppName} {#AppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}

DefaultDirName={autopf}\Deskpilot
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
DisableWelcomePage=no
UninstallDisplayName={#MyAppName}
UninstallDisplayIcon={app}\DeskPilot.exe
OutputDir={#OutDir}
OutputBaseFilename=DeskPilot-Setup-{#AppVersion}
SetupIconFile={#DistDir}\app_icon.ico
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

; No admin required unless the user explicitly picks the all-users page.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
UsedUserAreasWarning=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; \
  GroupDescription: "Additional icons:"; Flags: unchecked
Name: "launchatlogon"; Description: "Start DeskPilot automatically when I sign in"; \
  GroupDescription: "Startup:"; Flags: unchecked

[Files]
; Everything PyInstaller produced, including the staged node\ folder and the
; icon/notes copied next to the exe. recursesubdirs keeps _internal\ intact.
Source: "{#DistDir}\DeskPilot.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#DistDir}\_internal\*"; DestDir: "{app}\_internal"; \
  Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#DistDir}\app_icon.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#DistDir}\OPTIONAL_EXTRAS.txt"; DestDir: "{app}"; Flags: ignoreversion
; Bundled Node is optional (build with --skip-node to omit it). Only installed if
; present - the Files entry is skipped rather than failing the build.
Source: "{#DistDir}\node\*"; DestDir: "{app}\node"; \
  Flags: ignoreversion recursesubdirs createallsubdirs skipifsourcedoesntexist

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\DeskPilot.exe"; IconFilename: "{app}\app_icon.ico"
Name: "{group}\Optional extras - read me"; Filename: "{app}\OPTIONAL_EXTRAS.txt"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\DeskPilot.exe"; \
  IconFilename: "{app}\app_icon.ico"; Tasks: desktopicon

[Registry]
; "Start at sign-in" is opt-in via the Tasks page. HKCU, so it needs no admin and
; uninstall removes it again.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; \
  ValueType: string; ValueName: "Deskpilot"; ValueData: """{app}\DeskPilot.exe"""; \
  Flags: uninsdeletevalue; Tasks: launchatlogon

[Run]
Filename: "{app}\DeskPilot.exe"; \
  Description: "Launch DeskPilot"; Flags: nowait postinstall skipifsilent
; ⚠ shellexec is REQUIRED here, not optional. [Run] calls CreateProcess by default,
; and CreateProcess can only launch executables - pointing it at a .txt fails with
; "CreateProcess failed; code 193. %1 is not a valid Win32 application" (the file is
; not a bad file; the API is the wrong one). shellexec routes it through ShellExecute,
; which honours the .txt association and opens it in Notepad. The [Icons] entry for the
; same file needs no flag because shortcuts always go through ShellExecute.
Filename: "{app}\OPTIONAL_EXTRAS.txt"; \
  Description: "Open the optional-extras guide (voice, GPU, images)"; \
  Flags: shellexec nowait postinstall skipifsilent unchecked

[UninstallDelete]
; Never remove user data: settings, chats, downloaded models and generated images
; all live in %LOCALAPPDATA%\DeskpilotWeb, which is deliberately NOT touched here.
Type: filesandordirs; Name: "{localappdata}\Deskpilot\scratch_*"

[Code]
// ── Finish-page text: what is installed, and what is still optional ─────────
// The user asked for the last screen to explain the missing large files without
// implying they are required. Wording mirrors OPTIONAL_EXTRAS.txt.
//
// This REPLACES the stock "Install has completed" sentence. FinishedLabel is
// re-written by Inno late in the install, so the assignment must happen in
// CurPageChanged(wpFinished) - setting it in InitializeWizard gets overwritten.
// Do NOT create a new page from inside CurPageChanged: Inno builds its wizard
// pages up front, so CreateInputNonePage here would abort the installer.
procedure CurPageChanged(CurPageID: Integer);
var
  Msg: string;
begin
  if CurPageID = wpFinished then
  begin
    Msg :=
      'DeskPilot is installed and ready to use.' + #13#10 + #13#10 +

      'First: open Settings and point DeskPilot at a model - it does not bundle' + #13#10 +
      'one. Any OpenAI-compatible server works (llama.cpp, LM Studio, Ollama, or a' + #13#10 +
      'hosted API key).' + #13#10 + #13#10 +

      'These extras are all OPTIONAL - the app works without them, each one just' + #13#10 +
      'unlocks one more feature:' + #13#10 + #13#10 +

      '  * Voice output      - add kokoro-v1.0.int8.onnx + voices-v1.0.bin to' + #13#10 +
      '                        %LOCALAPPDATA%\DeskpilotWeb\kokoro_models  (~115 MB)' + #13#10 +
      '  * GPU dictation     - NVIDIA cuBLAS (~736 MB); without it the mic still' + #13#10 +
      '                        works, on the CPU' + #13#10 +
      '  * Whisper models    - fetched automatically the first time you press the' + #13#10 +
      '                        mic; nothing to do unless you are offline' + #13#10 +
      '  * Image generation  - the ai-imagegen folder (~43 GB, large GPU); far too' + #13#10 +
      '                        big to ship here' + #13#10 + #13#10 +

      'Node.js is included, so MCP servers launched with "npx" work immediately.' + #13#10 +
      'Your settings and chat history live in %LOCALAPPDATA%\DeskpilotWeb and are' + #13#10 +
      'never deleted by uninstalling.';

    WizardForm.FinishedLabel.Caption := Msg;
  end;
end;
