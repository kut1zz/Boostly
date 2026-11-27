@echo off
setlocal
cd /d "%~dp0"
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install pyinstaller
REM Optional NVIDIA sensor support: python -m pip install nvidia-ml-py
set GPUFLAG=
python -c "import pynvml" >nul 2>&1 && set GPUFLAG=--hidden-import pynvml
python -m PyInstaller --noconfirm --clean --windowed --onefile --name Boostly --icon "assets\boostly.ico" --add-data "assets\boostly-icon.png;assets" --add-data "assets\boostly.ico;assets" %GPUFLAG% main.py
if errorlevel 1 (
  echo Build failed. Review the error above.
  pause
  exit /b 1
)
echo.
echo Build complete: dist\Boostly.exe
pause
