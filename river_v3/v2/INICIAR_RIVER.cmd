@echo off
setlocal
cd /d "%~dp0programa" || (echo Extrae todo el ZIP antes de abrir RIVER. & pause & exit /b 1)
if not exist start_panel.py (
    echo Extrae todo el ZIP en una carpeta antes de abrir este archivo.
    pause
    exit /b 1
)
set "RIVER_PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1 && set "RIVER_PY=py -3"
if not defined RIVER_PY (
    for /f "delims=" %%P in ('where python.exe 2^>nul ^| findstr /vi /c:"Microsoft\WindowsApps"') do (
        if not defined RIVER_PY (
            "%%P" -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1 && set RIVER_PY="%%P"
        )
    )
)
if not defined RIVER_PY (
    echo No encuentro Python 3.10 o posterior. Instalalo desde https://www.python.org/downloads/windows/
    echo Durante la instalacion activa Add python.exe to PATH.
    pause
    exit /b 1
)
%RIVER_PY% -u start_panel.py --open --log "%~dp0RIVER_ARRANQUE.log"
set "RIVER_EXIT=%ERRORLEVEL%"
if not "%RIVER_EXIT%"=="0" (
    echo.
    echo El arranque fallo. Envia el archivo "%~dp0RIVER_ARRANQUE.log" para revisar el error.
    pause
)
exit /b %RIVER_EXIT%
