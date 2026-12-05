@echo off
REM ============================================================
REM build_ddac_exe.bat
REM
REM Bouwt een zelfstandige Windows .exe van DDAC Exporter
REM met PyInstaller.
REM
REM GEBRUIK:
REM   1. Zet dit bestand in DEZELFDE map als:
REM        - ddac_exporter.py
REM        - DDAC_Exporter.ico   (optioneel: je eigen icoon)
REM   2. Dubbelklik dit bestand (of start het vanuit een Command Prompt)
REM   3. Wacht tot het klaar is -- dat kan een minuut of twee duren
REM   4. De .exe staat daarna in de map "dist"
REM
REM DDAC Exporter gebruikt alleen de standaardbibliotheek van Python
REM (geen requests, geen tzdata), dus er hoeft alleen PyInstaller
REM geinstalleerd te worden.
REM ============================================================

echo.
echo PyInstaller installeren/bijwerken...
python -m pip install --upgrade pyinstaller
if errorlevel 1 (
    echo.
    echo Installeren is mislukt. Controleer of Python en pip geinstalleerd zijn
    echo en in het PATH staan, en probeer het opnieuw.
    pause
    exit /b 1
)

if not exist "ddac_exporter.py" (
    echo.
    echo FOUT: ddac_exporter.py staat niet in deze map.
    pause
    exit /b 1
)

REM ddac_icon.py bevat het icoon voor het programmavenster/de taakbalk.
REM Staat het niet naast ddac_exporter.py, dan bouwt PyInstaller zonder
REM foutmelding een programma met het standaard icoon -- daarom hier waarschuwen.
if not exist "ddac_icon.py" (
    echo.
    echo ================================================================
    echo WAARSCHUWING: ddac_icon.py staat niet in deze map!
    echo Het programma krijgt dan GEEN eigen icoon in venster en taakbalk.
    echo Zet ddac_icon.py naast ddac_exporter.py en start dit script opnieuw.
    echo ================================================================
    echo.
    pause
)

set ICON_FLAG=
if exist "DDAC_Exporter.ico" (
    set ICON_FLAG=--icon="%CD%\DDAC_Exporter.ico"
) else (
    echo.
    echo LET OP: DDAC_Exporter.ico niet gevonden. De .exe wordt gebouwd met
    echo het standaard icoon. Zet een .ico in deze map en draai dit opnieuw
    echo om een eigen icoon te krijgen.
    echo.
)

REM Oude bouwresten weggooien, anders kan PyInstaller een eerder (bijv.
REM wit) icoon hergebruiken in plaats van het nieuwe.
echo.
echo Oude build-bestanden opruimen...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist DDAC_Exporter.spec del /q DDAC_Exporter.spec

echo.
echo DDAC_Exporter.exe bouwen ...
REM --onefile  : alles in een enkele .exe
REM --windowed : geen zwart consolevenster achter de GUI
REM --clean    : PyInstaller-cache (ook icoon-cache) leegmaken
REM --name     : naam van de .exe
python -m PyInstaller --clean --onefile --windowed %ICON_FLAG% --name DDAC_Exporter ddac_exporter.py

if errorlevel 1 (
    echo.
    echo Bouwen mislukt -- scroll omhoog voor de foutmelding van PyInstaller.
    pause
    exit /b 1
)

echo.
echo ============================================================
echo Klaar! Je programma staat in:
echo   dist\DDAC_Exporter.exe
echo.
echo Volgende stap (installer): open DDAC_Exporter_Installer.iss in
echo Inno Setup en klik op Compile (Ctrl+F9).
echo ============================================================
pause
