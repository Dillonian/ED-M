@echo off
setlocal
cd /d "%~dp0"
title Building ED-M

where python >nul 2>nul
if errorlevel 1 (
  echo Python was not found. Install Python 3.10 - 3.12 from python.org
  echo and tick "Add python.exe to PATH" during setup, then run this again.
  pause
  exit /b 1
)

echo Installing build requirements...
python -m pip install --upgrade pip
python -m pip install customtkinter pillow "pynput>=1.8.0" pyinstaller
if errorlevel 1 goto :fail

echo Building ED-M.exe...
python -m PyInstaller --noconfirm --clean --onefile --windowed --name ED-M ^
  --icon icon.ico --add-data "icon.ico;." --collect-all customtkinter ^
  --hidden-import pynput.keyboard._win32 --hidden-import pynput.mouse._win32 ^
  --hidden-import PIL._tkinter_finder ^
  ED-M.py
if errorlevel 1 goto :fail

echo.
echo Done! Your app is here:  %~dp0dist\ED-M.exe
echo Send that single file to your friends.
pause
exit /b 0

:fail
echo.
echo Something went wrong - scroll up to see the error.
pause
exit /b 1
