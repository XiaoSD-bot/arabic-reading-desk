#define AppName "阿语阅读台"
#define AppVersion "1.2.0"
#define AppExe "ArabicReadingDesk.exe"

[Setup]
AppId={{A3D68E4F-2C4F-4D7A-9E6B-5A1B53C9B6F1}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=XiaoSD-bot
AppComments=本地阿拉伯语阅读、语境查词、生词高亮与间隔复习
VersionInfoVersion=1.2.0.0
VersionInfoProductName={#AppName}
VersionInfoProductVersion=1.2.0
DefaultDirName={localappdata}\Programs\ArabicReadingDesk
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\release
OutputBaseFilename=阿语阅读台-1.2.0-win64-Setup
SetupIconFile=..\assets\nur.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=no
RestartApplications=no
SetupLogging=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "快捷方式："

[Files]
Source: "..\dist\ArabicReadingDesk\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; IconFilename: "{app}\{#AppExe}"; Tasks: desktopicon
Name: "{autostartmenu}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; IconFilename: "{app}\{#AppExe}"
Name: "{autostartmenu}\卸载 {#AppName}"; Filename: "{uninstallexe}"

[Run]
Filename: "{app}\{#AppExe}"; Description: "启动 {#AppName}"; Flags: nowait postinstall skipifsilent

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  // Upgrading replaces the running application's EXE. End any previous
  // installed instance first instead of letting Restart Manager prompt and
  // risk DeleteFile error 5 (access denied).
  Exec(
    ExpandConstant('{sys}\taskkill.exe'),
    '/F /IM ArabicReadingDesk.exe /T',
    '',
    SW_HIDE,
    ewWaitUntilTerminated,
    ResultCode
  );
  Sleep(800);
  Result := '';
end;
