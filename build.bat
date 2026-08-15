@echo off
setlocal

set "SCRIPT_DIR=%~dp0"
cd /d "%SCRIPT_DIR%"

echo === filigranebuster build ===

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] python not found on PATH.
    exit /b 1
)

echo.
echo [1/5] Installing dependencies...
python -m pip install --quiet -r requirements.txt pyinstaller
if errorlevel 1 goto :fail

echo.
echo [2/5] Cleaning previous build...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist filigranebuster.spec del /q filigranebuster.spec
if exist filigranebuster-gui.spec del /q filigranebuster-gui.spec

echo.
echo [3/5] Building filigranebuster.exe (command line) with PyInstaller...
python -m PyInstaller --onefile --name filigranebuster remove_watermark.py
if errorlevel 1 goto :fail

echo.
echo [4/5] Building filigranebuster-gui.exe (interface graphique) with PyInstaller...
REM --onedir + --windowed : demarrage plus fiable qu'en --onefile pour une
REM appli webview, et pas de console qui s'ouvre derriere la fenetre.
REM --add-data embarque le dossier webui/ (HTML/CSS/JS) a cote de l'exe.
python -m PyInstaller --onedir --windowed --name filigranebuster-gui ^
    --add-data "webui;webui" ^
    gui.py
if errorlevel 1 goto :fail

echo.
echo [5/5] Preparation de l'installateur Windows (Inno Setup)...
REM Inno Setup est l'outil standard, gratuit, pour construire un vrai
REM installateur Windows (setup.exe avec raccourcis + desinstalleur propre).
REM Recherche d'une installation existante, sinon telechargement et
REM installation silencieuse (dans le profil utilisateur, sans droits
REM administrateur ni fenetre de controle de compte).
set "ISCC="
if exist "%LocalAppData%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LocalAppData%\Programs\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"

if defined ISCC (
    echo   Inno Setup trouve : %ISCC%
) else (
    echo   Inno Setup non trouve -^> telechargement et installation silencieuse
    echo   ^(dans votre profil utilisateur, pas besoin de droits administrateur^)...
    powershell -NoProfile -Command "try { Invoke-WebRequest -Uri 'https://github.com/jrsoftware/issrc/releases/download/is-6_7_3/innosetup-6.7.3.exe' -OutFile innosetup_dl.exe -UseBasicParsing } catch { Write-Host $_.Exception.Message; exit 1 }"
    if exist innosetup_dl.exe (
        innosetup_dl.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CURRENTUSER /DIR="%LocalAppData%\Programs\Inno Setup 6"
        del innosetup_dl.exe >nul 2>nul
        if exist "%LocalAppData%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LocalAppData%\Programs\Inno Setup 6\ISCC.exe"
    )
)

if defined ISCC (
    "%ISCC%" installer.iss
    if errorlevel 1 (
        echo   [AVERTISSEMENT] La compilation de l'installateur a echoue.
        echo   Les executables restent utilisables tels quels dans dist\,
        echo   seul l'installateur .exe n'a pas pu etre genere.
    ) else (
        echo   Installateur pret : installer_output\filigranebuster_Setup.exe
    )
) else (
    echo   [AVERTISSEMENT] Impossible d'installer Inno Setup automatiquement
    echo   ^(pas d'acces Internet, pare-feu, ou telechargement bloque^).
    echo   Les executables restent utilisables tels quels dans dist\. Pour
    echo   obtenir un installateur, telechargez Inno Setup manuellement
    echo   depuis https://jrsoftware.org/isdl.php, installez-le, puis
    echo   relancez ce script.
)

echo.
echo === Build succeeded ===
echo   CLI         : dist\filigranebuster.exe
echo   GUI         : dist\filigranebuster-gui\filigranebuster-gui.exe
if exist "installer_output\filigranebuster_Setup.exe" echo   Installateur : installer_output\filigranebuster_Setup.exe
exit /b 0

:fail
echo.
echo [ERROR] Build failed.
exit /b 1
