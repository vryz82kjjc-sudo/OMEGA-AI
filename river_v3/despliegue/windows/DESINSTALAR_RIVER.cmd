@echo off
rem RIVER: ejecutar con clic derecho -> Ejecutar como administrador
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0instalar_river.ps1" -Desinstalar
