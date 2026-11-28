@echo off
title Nova AI — Standalone EXE Builder
cd /d "%~dp0"

echo ==========================================
echo   1. Activating Virtual Environment...
echo ==========================================
if exist ".venv\Scripts\activate.bat" (
    call .venv\Scripts\activate.bat
)

echo.
echo ==========================================
echo   2. Installing Pillow & PyInstaller...
echo ==========================================
python -m pip install --quiet --upgrade pillow pyinstaller

echo.
echo ==========================================
echo   3. Generating assets\nova.ico...
echo ==========================================
python -c "import os; from PIL import Image; src = 'assets/nova_icon.png' if os.path.exists('assets/nova_icon.png') else 'assets/nova.png'; Image.open(src).save('assets/nova.ico', format='ICO', sizes=[(256,256),(128,128),(64,64),(32,32),(16,16)]); print('Created assets/nova.ico from', src)"

if not exist "assets\nova.ico" (
    echo [ERROR] Could not create assets\nova.ico. Make sure assets\nova_icon.png or assets\nova.png exists.
    pause
    exit /b 1
)

echo.
echo ==========================================
echo   4. Building Silent Standalone Nova.exe...
echo ==========================================
python -m PyInstaller --onefile --noconsole --clean --name "Nova" --icon="assets/nova.ico" --add-data "assets;assets" web_nova.py

if not exist "dist\Nova.exe" (
    echo [ERROR] Build failed. Check the messages above.
    pause
    exit /b 1
)

echo.
echo ==========================================
echo   5. Copying .env to dist\ (if present)...
echo ==========================================
if exist ".env" (
    copy /Y ".env" "dist\.env" >nul
)

echo.
echo ==========================================
echo   BUILD COMPLETE!
echo   Your app is ready at: dist\Nova.exe
echo ==========================================
explorer "dist"
pause