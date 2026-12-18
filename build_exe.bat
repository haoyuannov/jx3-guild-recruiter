@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo [ERROR] .venv not found. Run the app once first or create the venv.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check pyinstaller
if errorlevel 1 (
  echo [ERROR] Failed to install PyInstaller.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onefile --windowed --name "帮会收人助手" --add-data "app/ui/assets;app/ui/assets" --collect-all rapidocr_onnxruntime --collect-all onnxruntime --collect-all cv2 --hidden-import pyclipper --hidden-import shapely --hidden-import yaml run_app.py
if errorlevel 1 (
  echo [ERROR] Build failed.
  pause
  exit /b 1
)
echo Build finished: dist\帮会收人助手.exe
pause
