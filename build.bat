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
echo [1/4] Installing dependencies...
python -m pip install --quiet -r requirements.txt pyinstaller
if errorlevel 1 goto :fail

echo.
echo [2/4] Cleaning previous build...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist filigranebuster.spec del /q filigranebuster.spec
if exist filigranebuster-gui.spec del /q filigranebuster-gui.spec

echo.
echo [3/4] Building filigranebuster.exe (command line) with PyInstaller...
python -m PyInstaller --onefile --name filigranebuster remove_watermark.py
if errorlevel 1 goto :fail

echo.
echo [4/4] Building filigranebuster-gui.exe (interface graphique) with PyInstaller...
REM --onedir + --windowed : demarrage plus fiable qu'en --onefile pour une
REM appli webview, et pas de console qui s'ouvre derriere la fenetre.
REM --add-data embarque le dossier webui/ (HTML/CSS/JS) a cote de l'exe.
python -m PyInstaller --onedir --windowed --name filigranebuster-gui ^
    --add-data "webui;webui" ^
    gui.py
if errorlevel 1 goto :fail

echo.
echo === Build succeeded ===
echo   CLI : dist\filigranebuster.exe
echo   GUI : dist\filigranebuster-gui\filigranebuster-gui.exe
exit /b 0

:fail
echo.
echo [ERROR] Build failed.
exit /b 1
