; Nobatçy installer. One setup, three ways to install:
;   Single PC : engine + console on this computer
;   Server    : engine + console, stations on the network may connect
;   Station   : console only, connects to a server
#define AppVersion GetEnv("FR_VERSION")
#if AppVersion == ""
  #define AppVersion "0.6.2"
#endif
; Build inputs (set by CI). FR_NVIDIA_DIR switches to the NVIDIA build: CUDA, cuDNN and TensorRT are added.
#define EngineDir GetEnv("FR_ENGINE_DIR")
#if EngineDir == ""
  #define EngineDir "..\dist\fr-engine"
#endif
#define OutDir GetEnv("FR_OUT_DIR")
#if OutDir == ""
  #define OutDir "..\dist-installer"
#endif
#define NvDir GetEnv("FR_NVIDIA_DIR")
#if NvDir != ""
  #define Flavor "-NVIDIA"
#else
  #define Flavor ""
#endif

[Setup]
AppId={{8C1F4B0E-6A55-4E0B-9E0C-FA3E5C0D7A11}
AppName=Nobatçy
AppVersion={#AppVersion}
AppPublisher=Nobatçy
DefaultDirName={autopf}\Nobatcy
DefaultGroupName=Nobatçy
UsePreviousGroup=no
DisableProgramGroupPage=yes
OutputDir={#OutDir}
OutputBaseFilename=Nobatcy-Setup{#Flavor}-{#AppVersion}
SetupIconFile=..\console\src-tauri\icons\icon.ico
UninstallDisplayIcon={app}\console\face-recognition-console.exe
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
PrivilegesRequired=admin
WizardStyle=modern
CloseApplications=no
#if NvDir != ""
; The NVIDIA libraries are several gigabytes: split the setup into parts that fit a download (keep them together).
DiskSpanning=yes
DiskSliceSize=1900000000
Compression=lzma2/normal
SolidCompression=no
LZMAUseSeparateProcess=yes
LZMANumBlockThreads=4
#else
Compression=lzma2/max
SolidCompression=yes
#endif

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "tr"; MessagesFile: "compiler:Languages\Turkish.isl"

[Messages]
; The Turkish translation shipped with the installer builder says "Sonraki" here although the button reads "Kur".
tr.ReadyLabel2a=Kuruluma başlamak için Kur üzerine, ayarları gözden geçirip değiştirmek için Önceki üzerine tıklayın.
tr.ReadyLabel2b=Kuruluma başlamak için Kur üzerine tıklayın.

[CustomMessages]
en.TypeSingle=Single PC (engine and console on this computer)
en.TypeServer=Server (engine and console; stations connect over the network)
en.TypeStation=Station (console only; connects to a server)
en.ServerTitle=Server
en.ServerSub=Which server does this station connect to?
en.ServerText=Enter the address of the computer the engine runs on. This station will then trust that server's certificate, so the connection is encrypted (HTTPS). You can leave this empty and do it later from the Start menu.
en.ServerLabel=Server address (for example 192.168.1.10):
en.Certificate=Preparing the encrypted connection...
en.TrustShortcut=Trust a server certificate
en.CompConsole=Console (the user interface)
en.CompEngine=Engine (cameras, recognition, database)
en.CompLan=Accept stations from the network (opens port 8750)
en.Models=Installing AI models...
en.Service=Starting the engine...
en.NoNvidia=No NVIDIA driver was found on this computer. This setup is for NVIDIA graphics cards; use the standard setup otherwise. Continue anyway?
en.WebView=Installing the browser component (WebView2)...
en.Runtime=Installing the Microsoft C++ runtime...
ru.TypeSingle=Один ПК (движок и консоль на этом компьютере)
ru.TypeServer=Сервер (движок и консоль; станции подключаются по сети)
ru.TypeStation=Станция (только консоль; подключается к серверу)
ru.ServerTitle=Сервер
ru.ServerSub=К какому серверу подключается эта станция?
ru.ServerText=Введите адрес компьютера, на котором работает движок. Станция будет доверять сертификату этого сервера, и соединение будет зашифровано (HTTPS). Поле можно оставить пустым и сделать это позже из меню «Пуск».
ru.ServerLabel=Адрес сервера (например 192.168.1.10):
ru.Certificate=Подготовка зашифрованного соединения...
ru.TrustShortcut=Доверять сертификату сервера
ru.CompConsole=Консоль (интерфейс)
ru.CompEngine=Движок (камеры, распознавание, база данных)
ru.CompLan=Принимать станции из сети (открывает порт 8750)
ru.Models=Установка моделей ИИ...
ru.Service=Запуск движка...
ru.NoNvidia=Драйвер NVIDIA на этом компьютере не найден. Эта установка предназначена для видеокарт NVIDIA; иначе используйте обычную установку. Продолжить?
ru.WebView=Установка компонента WebView2...
ru.Runtime=Установка среды выполнения Microsoft C++...
tr.TypeSingle=Tek PC (motor ve konsol bu bilgisayarda)
tr.TypeServer=Sunucu (motor ve konsol; istasyonlar ağdan bağlanır)
tr.TypeStation=İstasyon (yalnızca konsol; sunucuya bağlanır)
tr.ServerTitle=Sunucu
tr.ServerSub=Bu istasyon hangi sunucuya bağlanacak?
tr.ServerText=Motorun çalıştığı bilgisayarın adresini girin. Bu istasyon o sunucunun sertifikasına güvenecek ve bağlantı şifreli (HTTPS) olacak. Boş bırakıp daha sonra Başlat menüsünden de yapabilirsiniz.
tr.ServerLabel=Sunucu adresi (örneğin 192.168.1.10):
tr.Certificate=Şifreli bağlantı hazırlanıyor...
tr.TrustShortcut=Sunucu sertifikasına güven
tr.CompConsole=Konsol (arayüz)
tr.CompEngine=Motor (kameralar, tanıma, veritabanı)
tr.CompLan=Ağdaki istasyonları kabul et (8750 portunu açar)
tr.Models=Yapay zekâ modelleri kuruluyor...
tr.Service=Motor başlatılıyor...
tr.NoNvidia=Bu bilgisayarda NVIDIA sürücüsü bulunamadı. Bu kurulum NVIDIA ekran kartları içindir; aksi halde standart kurulumu kullanın. Yine de devam edilsin mi?
tr.WebView=Tarayıcı bileşeni (WebView2) kuruluyor...
tr.Runtime=Microsoft C++ çalışma zamanı kuruluyor...

[Types]
Name: "single"; Description: "{cm:TypeSingle}"
Name: "server"; Description: "{cm:TypeServer}"
Name: "station"; Description: "{cm:TypeStation}"

[Components]
Name: "console"; Description: "{cm:CompConsole}"; Types: single server station; Flags: fixed
Name: "engine"; Description: "{cm:CompEngine}"; Types: single server; Flags: fixed
Name: "engine\lan"; Description: "{cm:CompLan}"; Types: server; Flags: fixed

[Dirs]
Name: "{commonappdata}\FaceRecognition"; Permissions: users-modify; Components: engine

[Files]
Source: "..\console\src-tauri\target\release\face-recognition-console.exe"; DestDir: "{app}\console"; Components: console; Flags: ignoreversion
Source: "{#EngineDir}\*"; DestDir: "{app}\engine"; Components: engine; Flags: ignoreversion recursesubdirs createallsubdirs
#if NvDir != ""
Source: "{#NvDir}\*.dll"; DestDir: "{app}\engine\nvidia"; Components: engine; Flags: ignoreversion
#endif
#ifexist "MicrosoftEdgeWebview2Setup.exe"
Source: "MicrosoftEdgeWebview2Setup.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall; Check: not WebView2Installed
#endif
#ifexist "vc_redist.x64.exe"
Source: "vc_redist.x64.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall; Components: engine
#endif
Source: "service.ps1"; DestDir: "{app}"; Components: engine; Flags: ignoreversion
Source: "trust-server.ps1"; DestDir: "{app}"; Components: console; Flags: ignoreversion

[Icons]
Name: "{group}\Nobatçy"; Filename: "{app}\console\face-recognition-console.exe"
Name: "{autodesktop}\Nobatçy"; Filename: "{app}\console\face-recognition-console.exe"
; A station trusts its server's certificate once (HTTPS).
Name: "{group}\{cm:TrustShortcut}"; Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\trust-server.ps1"""; Comment: "{cm:TrustShortcut}"

[InstallDelete]
; Files from an older version must not linger next to the new ones.
Type: filesandordirs; Name: "{app}\engine\_internal"
Type: filesandordirs; Name: "{app}\engine\nvidia"
; Up to 0.5 the program was called "Face Recognition": its shortcuts give way to the Nobatçy ones.
Type: files; Name: "{autodesktop}\Face Recognition.lnk"
Type: filesandordirs; Name: "{autoprograms}\Face Recognition"

[Run]
#ifexist "vc_redist.x64.exe"
; The engine's libraries (and the NVIDIA ones in particular) need the current Microsoft C++ runtime.
Filename: "{tmp}\vc_redist.x64.exe"; Parameters: "/install /quiet /norestart"; StatusMsg: "{cm:Runtime}"; Flags: waituntilterminated; Components: engine
#endif
#ifexist "MicrosoftEdgeWebview2Setup.exe"
Filename: "{tmp}\MicrosoftEdgeWebview2Setup.exe"; Parameters: "/silent /install"; StatusMsg: "{cm:WebView}"; Flags: waituntilterminated; Check: not WebView2Installed
#endif
; The models are too large for the installer: put the models archive next to this setup file.
; Names: fr-models.zip, and for the Ultra profile fr-models-ultra.zip (release "AI models").
Filename: "{app}\engine\fr-engine.exe"; Parameters: "import-models ""{src}\fr-models.zip"""; StatusMsg: "{cm:Models}"; Flags: runhidden waituntilterminated; Components: engine; Check: FileExists(ExpandConstant('{src}\fr-models.zip'))
Filename: "{app}\engine\fr-engine.exe"; Parameters: "import-models ""{src}\fr-models-ultra.zip"""; StatusMsg: "{cm:Models}"; Flags: runhidden waituntilterminated; Components: engine; Check: FileExists(ExpandConstant('{src}\fr-models-ultra.zip'))
; HTTPS: the engine makes its certificate now and this computer is told to trust it, so the console
; connects without warnings. The data folder must stay writable for the engine (it renews the certificate).
Filename: "{app}\engine\fr-engine.exe"; Parameters: "tls-init --trust"; StatusMsg: "{cm:Certificate}"; Flags: runhidden waituntilterminated; Components: engine
Filename: "{sys}\icacls.exe"; Parameters: """{commonappdata}\FaceRecognition"" /grant *S-1-5-32-545:(OI)(CI)M /T /C /Q"; Flags: runhidden waituntilterminated; Components: engine
; A station: trust the server whose address was entered in the wizard.
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\trust-server.ps1"" -Server ""{code:ServerAddress}"" -Quiet"; StatusMsg: "{cm:Certificate}"; Flags: runhidden waituntilterminated; Check: HasServerAddress
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\service.ps1"" -Action install -Mode server -Exe ""{app}\engine\fr-engine.exe"""; StatusMsg: "{cm:Service}"; Flags: runhidden waituntilterminated; Components: engine\lan
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\service.ps1"" -Action install -Mode single -Exe ""{app}\engine\fr-engine.exe"""; StatusMsg: "{cm:Service}"; Flags: runhidden waituntilterminated; Components: engine and not engine\lan
Filename: "{app}\console\face-recognition-console.exe"; Description: "{cm:LaunchProgram,Nobatçy}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\engine\fr-engine.exe"; Parameters: "tls-untrust"; Flags: runhidden waituntilterminated; RunOnceId: "UntrustEngine"; Components: engine
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\service.ps1"" -Action remove"; Flags: runhidden waituntilterminated; RunOnceId: "RemoveEngine"; Components: engine

[Code]
var
  ServerPage: TInputQueryWizardPage;

procedure InitializeWizard;
begin
  { A station is asked for its server, so that it can trust the server's certificate (HTTPS). }
  ServerPage := CreateInputQueryPage(wpSelectComponents, ExpandConstant('{cm:ServerTitle}'),
    ExpandConstant('{cm:ServerSub}'), ExpandConstant('{cm:ServerText}'));
  ServerPage.Add(ExpandConstant('{cm:ServerLabel}'), False);
  ServerPage.Values[0] := ExpandConstant('{param:SERVER|}');
end;

function IsStation: Boolean;
begin
  Result := not WizardIsComponentSelected('engine');
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = ServerPage.ID) and not IsStation;
end;

function ServerAddress(Param: String): String;
begin
  Result := Trim(ServerPage.Values[0]);
end;

function HasServerAddress: Boolean;
begin
  Result := IsStation and (Trim(ServerPage.Values[0]) <> '');
end;

function WebView2Installed: Boolean;
var
  v: String;
begin
  Result :=
    (RegQueryStringValue(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', v) and (v <> '') and (v <> '0.0.0.0')) or
    (RegQueryStringValue(HKLM, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', v) and (v <> '') and (v <> '0.0.0.0')) or
    (RegQueryStringValue(HKCU, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', v) and (v <> '') and (v <> '0.0.0.0'));
end;

#if NvDir != ""
function InitializeSetup: Boolean;
begin
  Result := True;
  if not FileExists(ExpandConstant('{sys}\nvidia-smi.exe')) and not FileExists(ExpandConstant('{sys}\nvcuda.dll')) then
    Result := SuppressibleMsgBox(CustomMessage('NoNvidia'), mbConfirmation, MB_YESNO, IDYES) = IDYES;
end;
#endif

// An upgrade must not find the engine running: stop it (and keep Windows from restarting it) before files are copied.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  rc: Integer;
begin
  Exec(ExpandConstant('{sys}\schtasks.exe'), '/Change /TN FaceRecognitionEngine /DISABLE', '', SW_HIDE, ewWaitUntilTerminated, rc);
  Exec(ExpandConstant('{sys}\schtasks.exe'), '/End /TN FaceRecognitionEngine', '', SW_HIDE, ewWaitUntilTerminated, rc);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM fr-engine.exe', '', SW_HIDE, ewWaitUntilTerminated, rc);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM fr-engine-cli.exe', '', SW_HIDE, ewWaitUntilTerminated, rc);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM face-recognition-console.exe', '', SW_HIDE, ewWaitUntilTerminated, rc);
  Sleep(1000);
  Result := '';
end;
