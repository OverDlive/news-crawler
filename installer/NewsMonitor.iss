#ifndef AppVersion
  #define AppVersion "1.1.16"
#endif
#define AppExeSHA256 GetSHA256OfFile("..\dist\NewsMonitor.exe")
[Setup]
#ifdef SmokeTest
AppId=NewsMonitor-InstallerSmokeTest
Uninstallable=no
OutputDir=..\tmp\installer-smoke
OutputBaseFilename=NewsMonitor-Setup-Smoke
#else
AppId={{A9B11F14-790C-435B-ABD8-2305E212F621}
OutputDir=..\dist
OutputBaseFilename=NewsMonitor-Setup-{#AppVersion}
#endif
AppName=News Monitor
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\NewsMonitor
DefaultGroupName=News Monitor
PrivilegesRequired=lowest
DisableDirPage=no
DisableProgramGroupPage=yes
LicenseFile=usage-terms.txt
SetupIconFile=..\assets\news-monitor.ico
UninstallDisplayIcon={app}\NewsMonitor.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
CloseApplications=yes
RestartApplications=no
AppMutex=Local\NewsMonitor.InstalledApp

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Tasks]
Name: "desktopicon"; Description: "바탕화면 바로가기 만들기"; Flags: checkedonce

[Files]
Source: "..\dist\NewsMonitor.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\NewsMonitor.exe.sha256"; DestDir: "{app}"; Flags: ignoreversion
Source: "usage-terms.txt"; DestDir: "{app}"

[Icons]
#ifndef SmokeTest
Name: "{userprograms}\News Monitor"; Filename: "{app}\NewsMonitor.exe"; WorkingDir: "{app}"
Name: "{userdesktop}\News Monitor"; Filename: "{app}\NewsMonitor.exe"; WorkingDir: "{app}"; Tasks: desktopicon
#endif

[Run]
Filename: "{app}\NewsMonitor.exe"; Description: "News Monitor 실행 (기존 데이터 백업 및 이전)"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: files; Name: "{app}\NewsMonitor.exe.previous"
Type: files; Name: "{app}\migration-source.txt"
Type: files; Name: "{app}\migration-request.txt"

[Code]
var
  LegacyChoice: TInputOptionWizardPage;
  LegacyPage: TInputDirWizardPage;

procedure InitializeWizard;
var Candidate: String;
begin
  LegacyChoice := CreateInputOptionPage(wpSelectDir, '기존 데이터 사용 여부',
    '이번 PC에서 기존 설정을 가져오시겠습니까?',
    '기존 봇 정보와 검색 조건이 있으면 데이터 가져오기를 선택하세요.', True, False);
  LegacyChoice.Add('현재 설치형 데이터를 사용합니다 (처음이면 새 데이터로 시작)');
  LegacyChoice.Add('기존 data 폴더를 가져옵니다 (백업 후 복사)');
  LegacyChoice.SelectedValueIndex := 0;
  LegacyPage := CreateInputDirPage(LegacyChoice.ID, '기존 데이터 가져오기',
    '기존 프로그램을 종료한 후 data 폴더를 확인하세요.',
    '첫 실행 시 선택한 데이터를 사용합니다. 기존 설치형 데이터도 별도로 백업합니다.' + #13#10 +
    '기존 봇 정보와 검색 조건을 유지하려면 settings.json이 있는 data 폴더를 선택하세요.', False, '');
  LegacyPage.Add('기존 data 폴더:');
  Candidate := ExpandConstant('{src}\data');
  if not FileExists(Candidate + '\settings.json') then
    Candidate := ExpandConstant('{src}\..\data');
  if FileExists(Candidate + '\settings.json') then begin
    LegacyPage.Values[0] := Candidate;
    if not DirExists(ExpandConstant('{localappdata}\NewsMonitor\data')) then
      LegacyChoice.SelectedValueIndex := 1;
  end;
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := ((PageID = LegacyChoice.ID) or (PageID = LegacyPage.ID)) and
    WizardSilent;
  if (PageID = LegacyPage.ID) and (LegacyChoice.SelectedValueIndex = 0) then Result := True;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var Probe: String;
begin
  Result := True;
  if CurPageID = wpSelectDir then begin
    Probe := AddBackslash(WizardDirValue) + '.install-write-test';
    if not ForceDirectories(WizardDirValue) or not SaveStringToFile(Probe, 'test', False) then begin
      MsgBox('자동 업데이트를 위해 현재 사용자가 쓸 수 있는 설치 폴더를 선택하세요. 기본 설치 경로를 권장합니다.', mbError, MB_OK);
      Result := False;
    end else DeleteFile(Probe);
  end;
  if CurPageID = LegacyPage.ID then begin
    if LegacyPage.Values[0] <> '' then
      LegacyPage.Values[0] := ExpandFileName(LegacyPage.Values[0]);
    if (LegacyPage.Values[0] = '') or
      not FileExists(AddBackslash(LegacyPage.Values[0]) + 'settings.json') then begin
      MsgBox('settings.json이 있는 기존 data 폴더를 선택하세요.', mbError, MB_OK);
      Result := False;
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Attempt: Integer;
  Verified: Boolean;
  MigrationRequest: String;
begin
  if CurStep = ssPostInstall then begin
    { Older app versions launch as soon as Setup exits. Verify and settle here
      too, so those clients benefit from the installation-side readiness check. }
    Verified := False;
    for Attempt := 1 to 20 do begin
      try
        if CompareText(GetSHA256OfFile(ExpandConstant('{app}\NewsMonitor.exe')), '{#AppExeSHA256}') = 0 then begin
          Sleep(1000);
          if CompareText(GetSHA256OfFile(ExpandConstant('{app}\NewsMonitor.exe')), '{#AppExeSHA256}') = 0 then begin
            Verified := True;
            Break;
          end;
        end;
      except
        Log('Waiting for installed executable to become readable: ' + GetExceptionMessage);
      end;
      Sleep(500);
    end;
    if not Verified then
      RaiseException('설치된 실행 파일을 정상적으로 읽지 못했습니다. 설치 로그를 확인한 뒤 다시 설치하세요.');
    Log('Installed executable SHA256 verified and readable.');
  end;
  if (CurStep = ssPostInstall) and (not WizardSilent) then begin
    MigrationRequest := ExpandConstant('{app}\migration-request.txt');
    if LegacyChoice.SelectedValueIndex = 1 then begin
      if not SaveStringToFile(MigrationRequest, UTF8Encode(LegacyPage.Values[0]), False) then
        RaiseException('기존 데이터 경로를 저장하지 못했습니다.');
    end else if DirExists(ExpandConstant('{localappdata}\NewsMonitor\data')) and
      FileExists(MigrationRequest) and not DeleteFile(MigrationRequest) then
      RaiseException('이전 데이터 가져오기 요청을 취소하지 못했습니다.');
  end;
end;
