; Zgent Windows 安装包（Inno Setup 6.6+）
;
; 由 build_windows.py --installer 调用，先产出 dist\Zgent\ 再编译本脚本：
;   ISCC.exe /DAppVersion=0.5.0 installer\zgent.iss
;
; 几个刻意的选择：
;   · PrivilegesRequired=lowest -> 装到 %LOCALAPPDATA%\Programs\Zgent。
;     自动更新是原地替换整个程序目录，Program Files 不可写会让自更新直接失败。
;   · WizardStyle=modern dark 与桌面端深色界面一致，配套 assets 里的美术资源。
;   · 卸载项与 unins000.* 会被自更新脚本保留（见 zgent/updater.py 的 APPLY_SCRIPT）。
;   · 用户数据在 %LOCALAPPDATA%\Zgent，卸载时不动，重装后账户与工作区还在。

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

#define AppName "Zgent"
#define AppExeName "Zgent.exe"
#define AppPublisher "Zgent"
#define AppUrl "https://github.com/jhaoz833/Zgent"

[Setup]
AppId={{B6C4C126-6F2E-4A7D-9C39-7A1F0E2D53A1}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppUrl}
AppSupportURL={#AppUrl}
AppUpdatesURL={#AppUrl}/releases
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableWelcomePage=no
OutputDir=..\dist
OutputBaseFilename=Zgent-{#AppVersion}-win-x64-setup
SetupIconFile=..\zgent\web\icon.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern dark
WizardImageFile=assets\wizard-large.bmp
WizardSmallImageFile=assets\wizard-small.bmp
CloseApplications=yes
RestartApplications=no
SetupLogging=yes
VersionInfoDescription={#AppName} 安装程序
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersion}
VersionInfoCompany={#AppPublisher}

[Languages]
; 官方 Inno Setup 不自带中文，isl 随仓库一起分发（UTF-8，无 BOM）。
Name: "chs"; MessagesFile: "languages\ChineseSimplified.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\Zgent\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\使用说明.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Comment: "{#AppName} {#AppVersion}"
Name: "{autoprograms}\卸载 {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
