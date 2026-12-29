@echo off
setlocal
rem Do not import packages or a Python home from another installation.
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
set "UV_NO_CONFIG=1"
set "UV_LINK_MODE=copy"
cd /d "%~dp0"
title SING2MV
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
call :resolve_local_root
set "SING2MV_ROOT=%ROOT%"
set "SING2MV_LOCAL_DIR=%LOCAL_ROOT%"
set "SING2MV_ENGINE_PYTHON="
set "SING2MV_APPLIO_PYTHON="
set "RT=%LOCAL_ROOT%\runtime"
set "TEMP=%RT%\tmp"
set "TMP=%TEMP%"
set "TMPDIR=%TEMP%"
set "PYTHONPYCACHEPREFIX="
set "PYTHONUSERBASE=%RT%\cache\profile\python"
if not exist "%TEMP%" mkdir "%TEMP%"
if exist "%RT%\envs\server\Scripts\python.exe" goto run
echo SING2MV is not installed yet. Double-click install.bat first.
pause
exit /b 1
:run
rem Use the bundled interpreter first, even if a copied venv still points at the old drive.
set "PYVER=3.12.16"
"%RT%\python\cpython-%PYVER%-windows-x86_64-none\python.exe" -I -S -B "%ROOT%\installer\venv_home.py" "%RT%"
if errorlevel 1 (
  echo Cannot locate this installation's Python. Run install.bat to repair it.
  pause
  exit /b 1
)
"%RT%\envs\server\Scripts\python.exe" -m app %*
set "SING2MV_EXIT=%errorlevel%"
if not "%SING2MV_EXIT%"=="0" pause
exit /b %SING2MV_EXIT%

:resolve_local_root
set "LOCAL_ROOT=%ROOT%"
if defined SING2MV_LOCAL_DIR (
  for %%P in ("%SING2MV_LOCAL_DIR%") do set "LOCAL_ROOT=%%~fP"
  goto :strip_local
)
set "PTR_FOUND=0"
if exist "%ROOT%\local_data_dir.txt" for /f "usebackq tokens=* delims=" %%L in ("%ROOT%\local_data_dir.txt") do call :read_ptr "%%L"
if "%PTR_FOUND%"=="1" goto :strip_local
call :check_od "%OneDrive%"
call :check_od "%OneDriveConsumer%"
call :check_od "%OneDriveCommercial%"
:strip_local
if "%LOCAL_ROOT:~-1%"=="\" set "LOCAL_ROOT=%LOCAL_ROOT:~0,-1%"
exit /b 0

:read_ptr
if "%PTR_FOUND%"=="1" exit /b 0
set "PTR=%~1"
if "%PTR%"=="" exit /b 0
if "%PTR:~0,1%"=="#" exit /b 0
for %%P in ("%PTR%") do set "LOCAL_ROOT=%%~fP"
set "PTR_FOUND=1"
exit /b 0

:check_od
if /i not "%LOCAL_ROOT%"=="%ROOT%" exit /b 0
set "OD=%~1"
if "%OD%"=="" exit /b 0
if "%OD:~-1%"=="\" set "OD=%OD:~0,-1%"
if /i "%ROOT%"=="%OD%" goto :in_od
call set "REST=%%ROOT:%OD%\=%%"
if /i "%OD%\%REST%"=="%ROOT%" goto :in_od
exit /b 0
:in_od
for %%P in ("%OD%\..") do set "OD_PARENT=%%~fP"
if "%OD_PARENT:~-1%"=="\" set "OD_PARENT=%OD_PARENT:~0,-1%"
set "LOCAL_ROOT=%OD_PARENT%\SING2MV_runtime"
exit /b 0
