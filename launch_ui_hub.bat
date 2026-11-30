@echo off
setlocal
cd /d "%~dp0"
title Game UI Preview Hub ^& Studio Backend (Port 17890)

set "UICREATOR_DIR=%~dp0"
if "%UICREATOR_DIR:~-1%"=="\" set "UICREATOR_DIR=%UICREATOR_DIR:~0,-1%"
set "SCRIPT=%UICREATOR_DIR%\.agents\skills\game-ui-preview\scripts\slice_sprites.py"

set "PRINT_CONFIG=0"
set "CHECK_ONLY=0"
set "NO_PAUSE=0"
for %%A in (%*) do (
  if /i "%%~A"=="--print-config" set "PRINT_CONFIG=1"
  if /i "%%~A"=="--check-only" set "CHECK_ONLY=1"
  if /i "%%~A"=="--no-pause" set "NO_PAUSE=1"
)

set "PROJECT_ROOT="
set "IS_CRAFTLAND=0"
set "IS_SUBMODULE=0"

rem 1. Detect host Craftland Studio project (1 to 3 directories up from UICreator)
for %%D in (".." "..\.." "..\..\..") do (
  if not defined PROJECT_ROOT (
    if exist "%%~fD\main.gproj" (
      set "PROJECT_ROOT=%%~fD"
      set "IS_CRAFTLAND=1"
      set "IS_SUBMODULE=1"
    ) else if exist "%%~fD\Assets" if exist "%%~fD\ProjectSettings" (
      set "PROJECT_ROOT=%%~fD"
      set "IS_CRAFTLAND=1"
      set "IS_SUBMODULE=1"
    )
  )
)

rem 2. Detect generic (non-Craftland) host project when installed as a git submodule
if not defined PROJECT_ROOT (
  for %%D in (".." "..\.." "..\..\..") do (
    if not defined PROJECT_ROOT (
      if exist "%%~fD\.gitmodules" (
        set "PROJECT_ROOT=%%~fD"
        set "IS_SUBMODULE=1"
      )
    )
  )
)

set "EXTRA_INPUT=%UICREATOR_DIR%\assets\WorkshopIconLibrary"

if "%IS_CRAFTLAND%"=="1" goto :mode_craftland
if "%IS_SUBMODULE%"=="1" goto :mode_submodule
goto :mode_standalone

:mode_craftland
cd /d "%PROJECT_ROOT%"
set "CATALOG_DIR=%PROJECT_ROOT%\Tools\ui-previews\_catalog"
set "HUB_URL=http://127.0.0.1:17890/Tools/ui-previews/index.html"
set "SPRITE_INPUT=%EXTRA_INPUT%"
if exist "%PROJECT_ROOT%\Assets" set "SPRITE_INPUT=%PROJECT_ROOT%\Assets"
if exist "%PROJECT_ROOT%\Assets\Sprites" set "SPRITE_INPUT=%PROJECT_ROOT%\Assets\Sprites"
set "MODE_LABEL=Craftland Submodule - %PROJECT_ROOT%"
goto :after_mode

:mode_submodule
cd /d "%PROJECT_ROOT%"
set "CATALOG_DIR=%PROJECT_ROOT%\previews\_catalog"
set "HUB_URL=http://127.0.0.1:17890/previews/index.html"
if exist "%PROJECT_ROOT%\Tools\ui-previews" set "CATALOG_DIR=%PROJECT_ROOT%\Tools\ui-previews\_catalog"
if exist "%PROJECT_ROOT%\Tools\ui-previews" set "HUB_URL=http://127.0.0.1:17890/Tools/ui-previews/index.html"
set "SPRITE_INPUT=%PROJECT_ROOT%\Sprite sheets"
set "MODE_LABEL=Host Project Submodule - %PROJECT_ROOT%"
goto :after_mode

:mode_standalone
set "PROJECT_ROOT=%UICREATOR_DIR%"
set "CATALOG_DIR=%UICREATOR_DIR%\previews\_catalog"
set "HUB_URL=http://127.0.0.1:17890/previews/index.html"
set "SPRITE_INPUT=%UICREATOR_DIR%\Sprite sheets"
set "MODE_LABEL=Standalone UICreator"
goto :after_mode

:after_mode
if "%PRINT_CONFIG%"=="1" goto :print_config

call :preflight
if errorlevel 1 goto :preflight_fail
if "%CHECK_ONLY%"=="1" (
  echo [PREFLIGHT OK] Submodule and runtime dependencies are ready ^(%MODE_LABEL%^).
  exit /b 0
)

echo ============================================================================
echo   Game UI Preview Hub ^& Studio Backend Server
echo   Mode: %MODE_LABEL%
echo   URL : %HUB_URL%
echo ============================================================================
echo.
echo Syncing UI Gallery and starting local backend server on port 17890...
echo (Keep this window open while editing or exporting UIs. Press Ctrl+C to stop.)
echo.

if "%IS_CRAFTLAND%"=="1" goto :launch_craftland
call :run_py --project-root "%PROJECT_ROOT%" --input "%SPRITE_INPUT%" --extra-input "%EXTRA_INPUT%" --output "%CATALOG_DIR%" --serve --port 17890 --open
goto :check_exit

:launch_craftland
call :run_py --craftland-assets --project-root "%PROJECT_ROOT%" --input "%SPRITE_INPUT%" --extra-input "%EXTRA_INPUT%" --output "%CATALOG_DIR%" --serve --port 17890 --open
goto :check_exit

:check_exit
if errorlevel 1 (
  echo.
  echo [ERROR] Server exited with an error. Run setup_uicreator.bat to verify dependencies.
  if "%NO_PAUSE%"=="0" pause
  exit /b 1
)
exit /b 0

:preflight_fail
if "%NO_PAUSE%"=="0" pause
exit /b 1

:preflight
rem 1. Verify UICreator core files (and auto-init submodule if incomplete)
call :check_core_files
if not errorlevel 1 goto :core_files_ok

if not "%IS_SUBMODULE%"=="1" goto :missing_script
echo [SETUP] Submodule files are incomplete; trying git submodule update --init --recursive...
call :find_git
if defined GIT_EXE (
  "%GIT_EXE%" -C "%PROJECT_ROOT%" submodule update --init --recursive
)
call :check_core_files
if not errorlevel 1 goto :core_files_ok
goto :missing_script

:core_files_ok
if "%IS_SUBMODULE%"=="1" call :check_submodule_registration

rem 2. Verify Playwright in UICreator\node_modules (required for verify_ui.mjs & Export .ui)
call :find_node
if not defined NODE_EXE (
  echo [WARN] Node.js not found. Preview Hub works, but verify_ui.mjs and Export .ui require Node.js.
  echo        Run setup_uicreator.bat to install prerequisites.
  goto :check_py_preflight
)

if not exist "%UICREATOR_DIR%\package.json" goto :check_py_preflight
if exist "%UICREATOR_DIR%\node_modules\playwright" goto :check_py_preflight
if "%CHECK_ONLY%"=="1" (
  echo [ERROR] Playwright is not installed in "%UICREATOR_DIR%\node_modules\playwright".
  echo         Run: setup_uicreator.bat --auto --no-pause
  exit /b 1
)
echo [SETUP] Playwright is not installed in UICreator yet. Running npm install...
call :find_npm
if defined NPM_CMD (
  pushd "%UICREATOR_DIR%"
  call "%NPM_CMD%" install --no-audit --no-fund --no-package-lock
  popd
) else (
  echo [WARN] npm.cmd not found; run "npm install" inside "%UICREATOR_DIR%" for Export .ui / QA.
)
if not exist "%UICREATOR_DIR%\node_modules\playwright" (
  echo [WARN] Playwright install did not complete; Export .ui and verify_ui.mjs may fail until npm install succeeds.
)

:check_py_preflight
call :check_py_available
if errorlevel 1 (
  echo [ERROR] No working Python 3 + Pillow installation or uv runner was found.
  echo         Run setup_uicreator.bat --auto --no-pause ^(or install uv / pip install pillow^).
  exit /b 1
)
exit /b 0

:check_core_files
if not exist "%SCRIPT%" exit /b 1
if not exist "%UICREATOR_DIR%\.agents\skills\game-ui-preview\templates\pixel-ui-kit.js" exit /b 1
if not exist "%UICREATOR_DIR%\.agents\skills\game-ui-preview\templates\gallery-hub.html" exit /b 1
if not exist "%EXTRA_INPUT%\BG_black.png" exit /b 1
exit /b 0

:check_submodule_registration
set "SUBMOD_OK=1"
if not exist "%UICREATOR_DIR%\.git" set "SUBMOD_OK=0"
if not exist "%PROJECT_ROOT%\.gitmodules" set "SUBMOD_OK=0"
if "%SUBMOD_OK%"=="0" goto :warn_unregistered
call set "SUBMOD_REL=%%UICREATOR_DIR:%PROJECT_ROOT%\=%%"
set "SUBMOD_FWD=%SUBMOD_REL:\=/%"
findstr /i /c:"%SUBMOD_FWD%" "%PROJECT_ROOT%\.gitmodules" >nul 2>&1
if not errorlevel 1 exit /b 0
findstr /i /c:"%SUBMOD_REL%" "%PROJECT_ROOT%\.gitmodules" >nul 2>&1
if not errorlevel 1 exit /b 0

:warn_unregistered
echo [WARN] UICreator is running inside "%PROJECT_ROOT%", but submodule metadata (.git/.gitmodules) is missing or unregistered.
echo        Recommended setup: git submodule add https://github.com/lephongnguyenctv-ship-it/UICreator.git Tools/UICreator
exit /b 0

:print_config
echo MODE=%MODE_LABEL%
echo IS_CRAFTLAND=%IS_CRAFTLAND%
echo IS_SUBMODULE=%IS_SUBMODULE%
echo PROJECT_ROOT=%PROJECT_ROOT%
echo CATALOG_DIR=%CATALOG_DIR%
echo SPRITE_INPUT=%SPRITE_INPUT%
echo EXTRA_INPUT=%EXTRA_INPUT%
echo HUB_URL=%HUB_URL%
exit /b 0

:find_git
set "GIT_EXE="
for /f "delims=" %%G in ('where git 2^>nul') do (
  if not defined GIT_EXE set "GIT_EXE=%%~fG"
)
if defined GIT_EXE exit /b 0
if exist "C:\Program Files\Git\cmd\git.exe" set "GIT_EXE=C:\Program Files\Git\cmd\git.exe"
if defined GIT_EXE exit /b 0
if exist "C:\Program Files (x86)\Git\cmd\git.exe" set "GIT_EXE=C:\Program Files (x86)\Git\cmd\git.exe"
if defined GIT_EXE exit /b 0
if exist "%LOCALAPPDATA%\Programs\Git\cmd\git.exe" set "GIT_EXE=%LOCALAPPDATA%\Programs\Git\cmd\git.exe"
if defined GIT_EXE exit /b 0
for /f "delims=" %%D in ('dir /b /ad /on "%LOCALAPPDATA%\GitHubDesktop\app-*" 2^>nul') do (
  if exist "%LOCALAPPDATA%\GitHubDesktop\%%D\resources\app\git\cmd\git.exe" (
    set "GIT_EXE=%LOCALAPPDATA%\GitHubDesktop\%%D\resources\app\git\cmd\git.exe"
  )
)
exit /b 0

:find_node
set "NODE_EXE="
for /f "delims=" %%N in ('where node 2^>nul') do (
  if not defined NODE_EXE set "NODE_EXE=%%~fN"
)
if defined NODE_EXE exit /b 0
if exist "C:\Program Files\nodejs\node.exe" set "NODE_EXE=C:\Program Files\nodejs\node.exe"
if defined NODE_EXE exit /b 0
if exist "%LOCALAPPDATA%\Programs\nodejs\node.exe" set "NODE_EXE=%LOCALAPPDATA%\Programs\nodejs\node.exe"
exit /b 0

:find_npm
set "NPM_CMD="
for /f "delims=" %%M in ('where npm.cmd 2^>nul') do (
  if not defined NPM_CMD set "NPM_CMD=%%~fM"
)
if defined NPM_CMD exit /b 0
if exist "C:\Program Files\nodejs\npm.cmd" set "NPM_CMD=C:\Program Files\nodejs\npm.cmd"
if defined NPM_CMD exit /b 0
if exist "%LOCALAPPDATA%\Programs\nodejs\npm.cmd" set "NPM_CMD=%LOCALAPPDATA%\Programs\nodejs\npm.cmd"
exit /b 0

:check_py_available
where uv >nul 2>&1
if not errorlevel 1 exit /b 0
if exist "%USERPROFILE%\.local\bin\uv.exe" exit /b 0
python -c "import PIL" >nul 2>&1
if not errorlevel 1 exit /b 0
py -3 -c "import PIL" >nul 2>&1
if not errorlevel 1 exit /b 0
exit /b 1

:run_py
where uv >nul 2>&1
if not errorlevel 1 (
  uv run --with pillow "%SCRIPT%" %*
  exit /b %errorlevel%
)

if exist "%USERPROFILE%\.local\bin\uv.exe" (
  "%USERPROFILE%\.local\bin\uv.exe" run --with pillow "%SCRIPT%" %*
  exit /b %errorlevel%
)

python -c "import PIL" >nul 2>&1
if not errorlevel 1 (
  python "%SCRIPT%" %*
  exit /b %errorlevel%
)

py -3 -c "import PIL" >nul 2>&1
if not errorlevel 1 (
  py -3 "%SCRIPT%" %*
  exit /b %errorlevel%
)

echo [ERROR] No working Python 3 + Pillow installation or uv runner was found.
echo Install uv or Python 3 with Pillow: pip install pillow
exit /b 1

:missing_script
echo [ERROR] UICreator submodule files are missing or uninitialized under:
echo   %UICREATOR_DIR%
echo Run from your project root:
echo   git submodule update --init --recursive
exit /b 1
