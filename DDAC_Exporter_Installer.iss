; ============================================================
; DDAC_Exporter_Installer.iss
;
; Inno Setup script dat van de met PyInstaller gebouwde .exe een
; echte Windows-installer maakt: installeert naar C:\Program Files,
; met Startmenu-snelkoppeling, optioneel bureaublad-icoon en een
; uninstaller in "Apps en onderdelen".
;
; Voor installatie in Program Files is administratorrechten nodig
; (UAC-melding bij het starten van de installer). Het programma zelf
; hoeft NIET als administrator te draaien: instellingen en
; exportbestanden staan in Documenten\DDAC Exporter, dat voor een
; gewone gebruiker altijd beschrijfbaar is. Bij verwijderen blijft die
; map (en dus je instellingen en exports) bewust bestaan.
;
; GEBRUIK (eenmalig, op je eigen Windows-pc):
;   1. Zet in dezelfde map:
;        - ddac_exporter.py
;        - build_ddac_exe.bat
;        - DDAC_Exporter_Installer.iss (dit bestand)
;        - DDAC_Exporter.ico            (optioneel, eigen icoon)
;        - DDAC_Exporter_Manual.pdf     (optioneel, handleiding)
;   2. Draai build_ddac_exe.bat  ->  maakt dist\DDAC_Exporter.exe
;   3. Installeer Inno Setup (gratis): https://jrsoftware.org/isdl.php
;   4. Dubbelklik dit .iss-bestand (opent in de Inno Setup Compiler)
;   5. Klik op "Compile" (Ctrl+F9)
;   6. DDAC_Exporter_Setup.exe staat dan in de map "Output" naast dit
;      script. Dat is het bestand dat je aan anderen geeft.
;
; LICENSE.txt (MIT) wordt in de installer getoond en meegeinstalleerd.
; Het icoon en de handleiding zijn optioneel: ontbreekt het bestand
; bij het compileren, dan wordt het automatisch overgeslagen.
;
; Pas MyAppVersion hieronder aan als APP_VERSION in ddac_exporter.py
; verandert, en herhaal stap 2, 5 en 6 na elke codewijziging.
; ============================================================

#define MyAppName "DDAC Exporter"
#define MyAppVersion "2026.11-8"
#define MyAppPublisher "Gert de Haan"
#define MyAppExeName "DDAC_Exporter.exe"
#define MyAppIcon "DDAC_Exporter.ico"
#define MyAppManual "DDAC_Exporter_Manual.pdf"

[Setup]
AppId={{E827A372-B107-44EF-885D-C412262EA572}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=Output
OutputBaseFilename=DDAC_Exporter_Setup
Compression=lzma
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#MyAppExeName}
; MIT-licentie tonen tijdens de installatie (alleen lezen, "Volgende")
#ifexist "LICENSE.txt"
InfoBeforeFile=LICENSE.txt
#endif
#ifexist "DDAC_Exporter.ico"
SetupIconFile={#MyAppIcon}
#endif

[Languages]
Name: "dutch"; MessagesFile: "compiler:Languages\Dutch.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Snelkoppeling op het &bureaublad maken"; GroupDescription: "Extra snelkoppelingen:"

[Files]
Source: "dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
#ifexist "LICENSE.txt"
Source: "LICENSE.txt"; DestDir: "{app}"; Flags: ignoreversion
#endif
; Het .ico-bestand wordt meegeinstalleerd zodat de snelkoppelingen er
; rechtstreeks naar kunnen verwijzen (los van het icoon in de .exe).
#ifexist "DDAC_Exporter.ico"
Source: "{#MyAppIcon}"; DestDir: "{app}"; Flags: ignoreversion
#endif
#ifexist "DDAC_Exporter_Manual.pdf"
Source: "{#MyAppManual}"; DestDir: "{app}"; Flags: ignoreversion
#endif

[Icons]
#ifexist "DDAC_Exporter.ico"
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppIcon}"
#else
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
#endif
#ifexist "DDAC_Exporter_Manual.pdf"
Name: "{group}\{#MyAppName} handleiding"; Filename: "{app}\{#MyAppManual}"
#endif
Name: "{group}\{#MyAppName} verwijderen"; Filename: "{uninstallexe}"
#ifexist "DDAC_Exporter.ico"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppIcon}"; Tasks: desktopicon
#else
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
#endif

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{#MyAppName} nu starten"; Flags: nowait postinstall skipifsilent
#ifexist "DDAC_Exporter_Manual.pdf"
Filename: "{app}\{#MyAppManual}"; Description: "Handleiding bekijken"; Flags: postinstall shellexec unchecked skipifsilent
#endif
