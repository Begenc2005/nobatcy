; Face Recognition installer. One setup, three ways to install:
;   Single PC : engine + console on this computer
;   Server    : engine + console, stations on the network may connect
;   Station   : console only, connects to a server
#define AppVersion GetEnv("FR_VERSION")
#if AppVersion == ""
  #define AppVersion "0.1.0"
#endif

[Setup]
AppId={{8C1F4B0E-6A55-4E0B-9E0C-FA3E5C0D7A11}
AppName=Face Recognition
AppVersion={#AppVersion}
AppPublisher=Face Recognition
DefaultDirName={autopf}\Face Recognition
DefaultGroupName=Face Recognition
DisableProgramGroupPage=yes
OutputDir=..\dist-installer
OutputBaseFilename=FaceRecognition-Setup-{#AppVersion}
SetupIconFile=..\console\src-tauri\icons\icon.ico
UninstallDisplayIcon={app}\console\face-recognition-console.exe
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
PrivilegesRequired=admin
WizardStyle=modern

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "tr"; MessagesFile: "compiler:Languages\Turkish.isl"

[CustomMessages]
en.TypeSingle=Single PC (engine and console on this computer)
en.TypeServer=Server (engine and console; stations connect over the network)
en.TypeStation=Station (console only; connects to a server)
en.CompConsole=Console (the user interface)
en.CompEngine=Engine (cameras, recognition, database)
en.CompLan=Accept stations from the network (opens port 8750)
en.Models=Installing AI models...
en.Service=Starting the engine...
ru.TypeSingle=Один ПК (движок и консоль на этом компьютере)
ru.TypeServer=Сервер (движок и консоль; станции подключаются по сети)
ru.TypeStation=Станция (только консоль; подключается к серверу)
ru.CompConsole=Консоль (интерфейс)
ru.CompEngine=Движок (камеры, распознавание, база данных)
ru.CompLan=Принимать станции из сети (открывает порт 8750)
ru.Models=Установка моделей ИИ...
ru.Service=Запуск движка...
tr.TypeSingle=Tek PC (motor ve konsol bu bilgisayarda)
tr.TypeServer=Sunucu (motor ve konsol; istasyonlar ağdan bağlanır)
tr.TypeStation=İstasyon (yalnızca konsol; sunucuya bağlanır)
tr.CompConsole=Konsol (arayüz)
tr.CompEngine=Motor (kameralar, tanıma, veritabanı)
tr.CompLan=Ağdaki istasyonları kabul et (8750 portunu açar)
tr.Models=Yapay zekâ modelleri kuruluyor...
tr.Service=Motor başlatılıyor...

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
Source: "..\dist\fr-engine\*"; DestDir: "{app}\engine"; Components: engine; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "service.ps1"; DestDir: "{app}"; Components: engine; Flags: ignoreversion

[Icons]
Name: "{group}\Face Recognition"; Filename: "{app}\console\face-recognition-console.exe"
Name: "{autodesktop}\Face Recognition"; Filename: "{app}\console\face-recognition-console.exe"

[Run]
; The models are too large for the installer: put the models archive next to this setup file.
; Accepted names: fr-models.zip / sakcy-models.zip, and for Ultra fr-models-ultra.zip / sakcy-models-ultra-addon.zip.
Filename: "{app}\engine\fr-engine.exe"; Parameters: "import-models ""{src}\fr-models.zip"""; StatusMsg: "{cm:Models}"; Flags: runhidden waituntilterminated; Components: engine; Check: FileExists(ExpandConstant('{src}\fr-models.zip'))
Filename: "{app}\engine\fr-engine.exe"; Parameters: "import-models ""{src}\fr-models-ultra.zip"""; StatusMsg: "{cm:Models}"; Flags: runhidden waituntilterminated; Components: engine; Check: FileExists(ExpandConstant('{src}\fr-models-ultra.zip'))
Filename: "{app}\engine\fr-engine.exe"; Parameters: "import-models ""{src}\sakcy-models.zip"""; StatusMsg: "{cm:Models}"; Flags: runhidden waituntilterminated; Components: engine; Check: FileExists(ExpandConstant('{src}\sakcy-models.zip'))
Filename: "{app}\engine\fr-engine.exe"; Parameters: "import-models ""{src}\sakcy-models-ultra-addon.zip"""; StatusMsg: "{cm:Models}"; Flags: runhidden waituntilterminated; Components: engine; Check: FileExists(ExpandConstant('{src}\sakcy-models-ultra-addon.zip'))
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\service.ps1"" -Action install -Mode server -Exe ""{app}\engine\fr-engine.exe"""; StatusMsg: "{cm:Service}"; Flags: runhidden waituntilterminated; Components: engine\lan
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\service.ps1"" -Action install -Mode single -Exe ""{app}\engine\fr-engine.exe"""; StatusMsg: "{cm:Service}"; Flags: runhidden waituntilterminated; Components: engine and not engine\lan
Filename: "{app}\console\face-recognition-console.exe"; Description: "{cm:LaunchProgram,Face Recognition}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\service.ps1"" -Action remove"; Flags: runhidden waituntilterminated; RunOnceId: "RemoveEngine"; Components: engine
