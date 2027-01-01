; The release build supplies pinned values from the already-verified payload.
#ifndef PayloadSha
  #error "Build this script with packaging/release_build.py"
#endif

[Setup]
AppId={{E43B65E4-8639-47A6-B919-9B0B15F4AB28}
AppName=SPAS
AppVersion={#ReleaseTag}
AppVerName=SPAS {#ReleaseTag}
AppPublisher=SPAS
AppPublisherURL={#ProjectURL}
AppSupportURL={#ProjectURL}/issues
DefaultDirName={localappdata}\Programs\SPAS
DefaultGroupName=SPAS
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
MinVersion=10.0.19045
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
SetupMutex=Local\SpaceAsh.SPAS.Setup
AppMutex=Local\SpaceAsh.SPAS.Active
CloseApplications=no
RestartApplications=no
AllowNetworkDrive=no
AllowRootDirectory=no
WizardStyle=modern
Compression=lzma2
SolidCompression=yes
ArchiveExtraction=enhanced
OutputBaseFilename={#InstallerName}
SetupIconFile=..\src\spas\resources\spas.ico
VersionInfoVersion={#FileVersion}
VersionInfoProductName=SPAS
VersionInfoProductTextVersion={#ReleaseTag}
UninstallDisplayIcon={code:PayloadExe}
UninstallFilesDir={app}\uninstall

[Languages]
Name: "chinesesimp"; MessagesFile: "ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
chinesesimp.DesktopLink=创建桌面快捷方式
english.DesktopLink=Create a desktop shortcut
chinesesimp.Launch=启动 SPAS
english.Launch=Start SPAS
chinesesimp.Guide=查看使用说明（下次启动时打开应用内教程）
english.Guide=Open the in-app tutorial on next launch

[Tasks]
Name: "desktopicon"; Description: "{cm:DesktopLink}"; Flags: unchecked

[Files]
Source: "{tmp}\{#PayloadName}"; DestDir: "{code:PayloadDirectory}"; ExternalSize: {#PayloadBytes}; Flags: external extractarchive ignoreversion recursesubdirs; BeforeInstall: ConfirmNotRunning; AfterInstall: VerifyInstalledExe

[Registry]
Root: HKCU; Subkey: "Software\SpaceAsh\SPAS"; ValueType: string; ValueName: "InstallRoot"; ValueData: "{app}"; Flags: uninsdeletevalue uninsdeletekeyifempty

[Icons]
Name: "{autoprograms}\SPAS"; Filename: "{code:PayloadExe}"; WorkingDir: "{code:PayloadDirectory}\SPAS"; IconFilename: "{code:PayloadExe}"
Name: "{autodesktop}\SPAS"; Filename: "{code:PayloadExe}"; WorkingDir: "{code:PayloadDirectory}\SPAS"; IconFilename: "{code:PayloadExe}"; Tasks: desktopicon

[Run]
Filename: "{code:PayloadExe}"; Parameters: "--prepare-tutorial"; Description: "{cm:Guide}"; Flags: runhidden waituntilterminated postinstall skipifsilent unchecked
Filename: "{code:PayloadExe}"; WorkingDir: "{code:PayloadDirectory}\SPAS"; Description: "{cm:Launch}"; Flags: nowait postinstall skipifsilent unchecked

[Code]
const
  PayloadURL = '{#PayloadURL}';
  PayloadName = '{#PayloadName}';
  PayloadHash = '{#PayloadSha}';
  PayloadBytes = {#PayloadBytes};
  DownloadMB = {#DownloadMB};
  InstallMB = {#InstallMB};
  ExeHash = '{#ExeSha}';
  InstallKey = 'Software\SpaceAsh\SPAS';

var
  DownloadPage: TDownloadWizardPage;
  VersionDirectory: String;

function OpenProcess(Access: Cardinal; InheritHandle: Boolean; ProcessID: Cardinal): THandle;
  external 'OpenProcess@kernel32.dll stdcall';
function QueryFullProcessImageName(Process: THandle; Flags: Cardinal; Name: String; var Size: Cardinal): Boolean;
  external 'QueryFullProcessImageNameW@kernel32.dll stdcall';
function CloseHandle(Handle: THandle): Boolean;
  external 'CloseHandle@kernel32.dll stdcall';
function GetFileAttributes(Name: String): Cardinal;
  external 'GetFileAttributesW@kernel32.dll stdcall';

function Tr(Chinese, English: String): String;
begin
  if ActiveLanguage = 'chinesesimp' then Result := Chinese else Result := English;
end;

function OfflineHelp: String;
begin
  Result := #13#10 + Tr(
    '可将同版本的完整 7z 放在安装器旁重新运行，校验通过即可离线安装。',
    'For offline setup, put the matching complete 7z next to this installer and run it again.');
end;

function RunningSPAS: Boolean;
var
  LockLines: TArrayOfString;
  Pid: Integer;
  Handle: THandle;
  Executable: String;
  Size: Cardinal;
begin
  Result := CheckForMutexes('Local\SpaceAsh.SPAS.Active');
  if Result then exit;
  { Qt's instance lock also lets setup detect portable RC.2 without signalling it. }
  if not LoadStringsFromFile(ExpandConstant('{localappdata}\SilverPalaceAutoSubtitle\panel.lock'), LockLines) then exit;
  if GetArrayLength(LockLines) = 0 then exit;
  Pid := StrToIntDef(Trim(LockLines[0]), 0);
  if Pid <= 0 then exit;
  Handle := OpenProcess($1000, False, Cardinal(Pid));
  if Handle = 0 then exit;
  try
    Size := 1024;
    SetLength(Executable, Size);
    if QueryFullProcessImageName(Handle, 0, Executable, Size) then begin
      SetLength(Executable, Size);
      Result := CompareText(ExtractFileName(Executable), 'SPAS.exe') = 0;
    end;
  finally
    CloseHandle(Handle);
  end;
end;

function RunningMessage: String;
begin
  Result := Tr('SPAS 正在运行。请从面板或通知区选择“完全退出”，然后重试。',
    'SPAS is running. Exit it from the panel or notification area, then retry.');
end;

procedure ConfirmNotRunning;
begin
  if RunningSPAS then RaiseException(RunningMessage);
end;

function PayloadDirectory(Param: String): String;
begin
  Result := VersionDirectory;
end;

function PayloadExe(Param: String): String;
begin
  Result := AddBackslash(VersionDirectory) + 'SPAS\SPAS.exe';
end;

function IsReparsePoint(Path: String): Boolean;
var
  Attributes: Cardinal;
begin
  Attributes := GetFileAttributes(Path);
  Result := (Attributes <> $FFFFFFFF) and ((Attributes and $400) <> 0);
end;

function DestinationAllowed(Path: String): Boolean;
var
  DataPath, Candidate: String;
begin
  DataPath := AnsiLowercase(AddBackslash(ExpandConstant('{localappdata}\SilverPalaceAutoSubtitle')));
  Candidate := AnsiLowercase(AddBackslash(RemoveBackslashUnlessRoot(ExpandFileName(Path))));
  Result := (Pos(DataPath, Candidate) <> 1)
    and not IsReparsePoint(Path)
    and not IsReparsePoint(AddBackslash(Path) + 'versions');
end;

function AvailableDisk(Path: String; Needed: Cardinal): Boolean;
var
  Free, Total: Cardinal;
begin
  Result := GetSpaceOnDisk(AddBackslash(ExtractFileDrive(Path)), True, Free, Total)
    and (Free >= Needed);
end;

function ValidArchive(Path: String): Boolean;
var
  Size: Int64;
begin
  Result := False;
  if FileSize64(Path, Size) and (Size = PayloadBytes) then
    Result := CompareText(GetSHA256OfFile(Path), PayloadHash) = 0;
end;

function DownloadVerified: String;
var
  Retry: Boolean;
  ErrorDetails: String;
begin
  repeat
    Retry := False;
    Result := '';
    try
      DownloadPage.Clear;
      DownloadPage.Add(PayloadURL, PayloadName, PayloadHash);
      DownloadPage.Show;
      try
        DownloadPage.Download;
      finally
        DownloadPage.Hide;
      end;
    except
      if DownloadPage.AbortedByUser then
        Result := Tr('下载已取消。', 'Download cancelled.') + OfflineHelp
      else begin
        ErrorDetails := GetExceptionMessage;
        Result := Tr('从 GitHub 下载 SPAS 程序包失败，请检查网络连接后重试。',
          'Could not download the SPAS package from GitHub. Check your internet connection and retry.') + #13#10 +
          ErrorDetails;
        if Pos('404 ', ErrorDetails) > 0 then
          Result := Result + #13#10 + Tr('请确认对应版本的 7z 已作为公开 Release 附件上传。',
            'Make sure the matching 7z is attached to the public GitHub release.');
        Result := Result + OfflineHelp;
        if not WizardSilent then
          Retry := SuppressibleMsgBox(Result, mbError, MB_RETRYCANCEL, IDCANCEL) = IDRETRY;
      end;
    end;
  until not Retry;
end;

procedure InitializeWizard;
begin
  DownloadPage := CreateDownloadPage(
    Tr('正在从 GitHub 下载 SPAS 程序包', 'Downloading the SPAS package from GitHub'),
    Tr('下载完成后将校验文件，再开始安装。', 'Setup will verify the downloaded file before installing.'), nil);
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfo, MemoDirInfo, MemoTypeInfo,
  MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
var
  Source: String;
begin
  if FileExists(AddBackslash(ExpandConstant('{src}')) + PayloadName) then
    Source := Tr('同目录程序包，验证后离线安装', 'Adjacent archive, verified offline')
  else
    Source := Tr('将从 GitHub 下载同版 SPAS 程序包',
      'Setup will download the matching SPAS package from GitHub') + NewLine + PayloadURL;
  Result := MemoDirInfo + NewLine + NewLine + MemoTasksInfo + NewLine + NewLine +
    Tr('来源  ', 'Source  ') + Source + NewLine +
    Tr('完整程序包  ', 'Complete archive  ') + IntToStr(DownloadMB) + ' MiB' + NewLine +
    Tr('安装目录所需空间  ', 'Required install volume space  ') + IntToStr(InstallMB) + ' MiB' + NewLine +
    Tr('临时卷另需  ', 'Additional free space on temporary volume  ') + IntToStr(DownloadMB + 16) + ' MiB';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Root, Parent, LocalPackage, Archive: String;
  Attempt, Needed: Integer;
begin
  Result := '';
  Root := ExpandConstant('{app}');
  if not DestinationAllowed(Root) then begin
    Result := Tr('请选择普通本地目录，避开 SPAS 用户数据目录和目录链接。',
      'Choose a normal local directory outside the SPAS data directory and directory links.');
    exit;
  end;
  if RunningSPAS then begin
    Result := RunningMessage;
    exit;
  end;
  Needed := InstallMB;
  if CompareText(ExtractFileDrive(Root), ExtractFileDrive(ExpandConstant('{tmp}'))) = 0 then
    Needed := Needed + DownloadMB + 16;
  if not AvailableDisk(Root, Needed) or
     not AvailableDisk(ExpandConstant('{tmp}'), DownloadMB + 16) then begin
    Result := Tr('可用磁盘空间不足。请释放空间或选择其他安装目录。',
      'Not enough disk space. Free space or select another installation directory.');
    exit;
  end;
  Parent := AddBackslash(Root) + 'versions\{#ReleaseTag}';
  VersionDirectory := Parent;
  Attempt := 1;
  while DirExists(VersionDirectory) or FileExists(VersionDirectory) do begin
    VersionDirectory := Parent + '-' + IntToStr(Attempt);
    Attempt := Attempt + 1;
  end;

  LocalPackage := AddBackslash(ExpandConstant('{src}')) + PayloadName;
  Archive := AddBackslash(ExpandConstant('{tmp}')) + PayloadName;
  try
    if FileExists(LocalPackage) then begin
      if not CopyFile(LocalPackage, Archive, False) then begin
        Result := Tr('无法复制旁边的 7z，请检查临时卷空间与权限。',
          'Cannot copy the adjacent 7z. Check temporary disk space and permissions.') + OfflineHelp;
        exit;
      end;
    end else begin
      Result := DownloadVerified;
      if Result <> '' then exit;
    end;
    if not ValidArchive(Archive) then begin
      Result := Tr('程序包长度或 SHA-256 不符。请重新取得与安装器同版本的文件。',
        'The archive length or SHA-256 did not match. Obtain a fresh matching archive.') + OfflineHelp;
      exit;
    end;
  except
    if DownloadPage.AbortedByUser then
      Result := Tr('下载已取消。返回后可以重新开始。', 'Download cancelled. Go back to retry.') + OfflineHelp
    else
      Result := Tr('无法下载或校验程序包。检查网络、磁盘空间和文件版本后重试。',
        'Could not download or verify the archive. Check the network, disk space and file version.') + #13#10 +
        GetExceptionMessage + OfflineHelp;
    exit;
  end;
  if RunningSPAS then Result := RunningMessage;
end;

procedure VerifyInstalledExe;
begin
  if not FileExists(PayloadExe('')) or
    (CompareText(GetSHA256OfFile(PayloadExe('')), ExeHash) <> 0) then
    RaiseException(Tr('解压后的程序校验失败。旧版入口和用户数据未切换。',
      'The extracted executable failed verification. Existing entry points and data were not switched.'));
end;

function InitializeUninstall: Boolean;
var
  ActiveRoot: String;
begin
  Result := not RunningSPAS;
  if not Result then begin
    SuppressibleMsgBox(RunningMessage, mbError, MB_OK, IDOK);
    exit;
  end;
  if RegQueryStringValue(HKCU, InstallKey, 'InstallRoot', ActiveRoot) then
    Result := CompareText(ActiveRoot, ExpandConstant('{app}')) = 0;
  if not Result then
    SuppressibleMsgBox(Tr('此处是旧安装位置。请使用 Windows 设置中的当前 SPAS 卸载项。',
      'This installation was superseded. Use the current SPAS entry in Windows Settings.'),
      mbError, MB_OK, IDOK);
end;
