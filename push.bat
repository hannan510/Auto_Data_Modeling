@echo off
REM ============================================================================
REM  push.bat - Commit + push the data_modeler project (or generated artifacts)
REM             to a GitHub remote.
REM
REM  Usage:
REM    push.bat                                 (uses defaults below)
REM    push.bat "my commit message"             (overrides commit message)
REM    push.bat "msg" feature-branch            (overrides branch too)
REM    push.bat "msg" main https://github.com/USER/REPO.git
REM
REM  By default it pushes the entire project folder (this script's directory).
REM  To push only the latest generated model, set MODE=artifacts below.
REM ============================================================================

setlocal EnableDelayedExpansion

REM ---- defaults (edit if you want different baseline values) ----------------
set "REMOTE=https://github.com/hannan510/Auto_Data_Modeling.git"
set "BRANCH=main"
set "MSG=Update data model"
set "MODE=project"
set "AUTHOR_NAME=Hannan"
set "AUTHOR_EMAIL=hannan510@users.noreply.github.com"

REM ---- positional args override defaults -----------------------------------
if not "%~1"=="" set "MSG=%~1"
if not "%~2"=="" set "BRANCH=%~2"
if not "%~3"=="" set "REMOTE=%~3"

REM ---- locate the directory to push ----------------------------------------
set "PROJECT_DIR=%~dp0"
if "%PROJECT_DIR:~-1%"=="\" set "PROJECT_DIR=%PROJECT_DIR:~0,-1%"

if /I "%MODE%"=="artifacts" (
  REM Pick the most-recently-modified subfolder under generated\
  set "WORK="
  for /f "delims=" %%D in ('dir /b /ad /o-d "%PROJECT_DIR%\generated" 2^>nul') do (
    if not defined WORK set "WORK=%PROJECT_DIR%\generated\%%D"
  )
  if not defined WORK (
    echo [push.bat] No generated\ folder found - run the app once to create a model first.
    exit /b 1
  )
) else (
  set "WORK=%PROJECT_DIR%"
)

echo.
echo === push.bat ===
echo  Project dir : %PROJECT_DIR%
echo  Push target : %WORK%
echo  Remote URL  : %REMOTE%
echo  Branch      : %BRANCH%
echo  Commit msg  : %MSG%
echo.

REM ---- preflight: git on PATH ---------------------------------------------
where git >nul 2>&1
if errorlevel 1 (
  echo [push.bat] ERROR: 'git' is not on PATH. Install Git for Windows and retry.
  exit /b 1
)

cd /d "%WORK%" || exit /b 1

REM ---- init repo if needed -------------------------------------------------
if not exist ".git" (
  echo [push.bat] Initializing new git repo on branch %BRANCH%...
  git init -b "%BRANCH%" >nul || git init >nul
)

REM ---- identity (only sets locally - won't override your global config) ---
git config user.name  >nul 2>&1 || git config user.name  "%AUTHOR_NAME%"
git config user.email >nul 2>&1 || git config user.email "%AUTHOR_EMAIL%"

REM ---- write a .gitignore for the project mode so we don't commit junk ----
if /I "%MODE%"=="project" (
  if not exist ".gitignore" (
    > .gitignore echo __pycache__/
    >> .gitignore echo *.pyc
    >> .gitignore echo generated/
    >> .gitignore echo sample_data/sample*.db*
    >> .gitignore echo .venv/
    >> .gitignore echo .env
  )
)

REM ---- stage + commit ------------------------------------------------------
git add -A
git commit --allow-empty -m "%MSG%"
if errorlevel 1 (
  echo [push.bat] git commit failed - see message above.
  exit /b 1
)

REM ---- branch -------------------------------------------------------------
for /f "delims=" %%B in ('git rev-parse --abbrev-ref HEAD') do set "CURRENT=%%B"
if /I not "%CURRENT%"=="%BRANCH%" git branch -M "%BRANCH%"

REM ---- remote --------------------------------------------------------------
git remote get-url origin >nul 2>&1
if errorlevel 1 (
  git remote add origin "%REMOTE%"
) else (
  git remote set-url origin "%REMOTE%"
)

REM ---- push ---------------------------------------------------------------
echo.
echo [push.bat] git push -u origin %BRANCH%
git push -u origin "%BRANCH%"
if errorlevel 1 (
  echo.
  echo [push.bat] Push failed. Common causes:
  echo   * Remote already has commits ahead of yours: try a new branch -
  echo       push.bat "%MSG%" model-update-%date:~-4%%date:~3,2%%date:~0,2%
  echo   * Auth: GitHub credential manager will prompt on first push.
  echo     If that pops up, log in then re-run this script.
  exit /b 1
)

echo.
echo [push.bat] Done. View it at: %REMOTE%
endlocal
