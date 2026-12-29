@echo off
setlocal
rem Do not import packages or a Python home from another installation.
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
set "UV_NO_CONFIG=1"
set "UV_LINK_MODE=copy"
cd /d "%~dp0"
title SING2MV installer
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
set "LOGDIR=%LOCAL_ROOT%\logs"
rem Keep every cache and temp file inside the runtime folder (not on C:).
set "UV_CACHE_DIR=%RT%\cache\uv"
set "UV_PYTHON_INSTALL_DIR=%RT%\python"
set "UV_PYTHON_BIN_DIR=%RT%\python\bin"
set "UV_TOOL_DIR=%RT%\uv-tools"
set "PIP_CACHE_DIR=%RT%\cache\pip"
set "HOME=%RT%\cache\profile"
set "USERPROFILE=%HOME%"
set "APPDATA=%HOME%\Roaming"
set "LOCALAPPDATA=%HOME%\Local"
set "UV_TOOL_BIN_DIR=%RT%\uv-tools\bin"
set "XDG_CACHE_HOME=%RT%\cache"
if not exist "%APPDATA%" mkdir "%APPDATA%"
if not exist "%LOCALAPPDATA%" mkdir "%LOCALAPPDATA%"
set "UV_NO_PROGRESS="
set "UV_MANAGED_PYTHON=1"
for %%D in ("%RT%" "%RT%\tmp" "%RT%\uv" "%RT%\cache" "%LOGDIR%") do if not exist "%%~D" mkdir "%%~D"

echo ================================================================
echo  SING2MV installer
echo  Folder: %ROOT%
if /i "%LOCAL_ROOT%"=="%ROOT%" (
  echo  Everything is installed inside this folder.
) else (
  echo  OneDrive detected: runtime, downloadable models and logs go to:
  echo    %LOCAL_ROOT%
)
echo  The first run downloads about 10 GB and can take a long time.
echo  If it stops (for example the network drops), just run it again.
echo ================================================================

rem Measure the Windows volume for this run only, before bootstrapping uv.
set "SING2MV_SYSTEM_FREE_BEFORE="
for /f %%B in ('powershell.exe -NoProfile -NonInteractive -Command "try { $system = $env:SystemRoot; if (-not $system) { $system = $env:WINDIR }; (Get-Item -LiteralPath $system -ErrorAction Stop).PSDrive.Free } catch {}"') do set "SING2MV_SYSTEM_FREE_BEFORE=%%B"

if exist "%RT%\uv\uv.exe" goto have_uv
echo Downloading uv (Python manager)...
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%ROOT%\installer\bootstrap_uv.ps1" -Runtime "%RT%"
if errorlevel 1 goto fail_uv
:have_uv

rem Full version (same as "python" in installer\manifest.json): an environment made from "3.12" points at
rem uv's cpython-3.12-... junction, which OneDrive cannot sync; "3.12.16" points at the real folder.
set "PYVER=3.12.16"
echo Installing Python %PYVER% (inside this folder)...
"%RT%\uv\uv.exe" python install %PYVER% --no-bin --no-registry
if errorlevel 1 goto fail
"%RT%\python\cpython-%PYVER%-windows-x86_64-none\python.exe" -I -S -B "%ROOT%\installer\venv_home.py" "%RT%"
if errorlevel 1 goto fail

if exist "%RT%\envs\server\Scripts\python.exe" goto have_server
"%RT%\uv\uv.exe" venv "%RT%\envs\server" --python %PYVER% --seed --relocatable
if errorlevel 1 goto fail
:have_server
"%RT%\uv\uv.exe" pip install --python "%RT%\envs\server\Scripts\python.exe" -r "%ROOT%\installer\requirements\server.lock.txt"
if errorlevel 1 goto fail

"%RT%\envs\server\Scripts\python.exe" "%ROOT%\installer\install.py" %*
if errorlevel 1 goto fail_quiet
echo.
echo Done. Double-click start.bat to open SING2MV.
pause
exit /b 0

:fail_uv
echo ERROR: could not download uv. Check the internet connection, then run install.bat again.
pause
exit /b 1
:fail
echo ERROR: installation step failed. See the messages above and %LOGDIR%\install.log.
echo Run install.bat again after fixing the problem; finished steps are skipped.
:fail_quiet
pause
exit /b 1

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
