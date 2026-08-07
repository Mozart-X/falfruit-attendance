@echo off
REM One click on the OTHER machine: verify the commits arrived, install, migrate, push.
REM Safe to re-run. Stops at the first failure instead of ploughing on.
setlocal
cd /d "%~dp0"

echo ============================================================
echo  Fal Fruit Attendance - setup and push
echo ============================================================
echo.

if not exist ".git" (
  echo [X] No .git folder here.
  echo     The zip was extracted without it, so there are NO commits to push.
  echo     Re-make the zip with make_transfer_zip.py - do not use Explorer's
  echo     right-click "Compressed folder", it skips hidden folders.
  goto :fail
)

echo [1/4] Commits in this copy:
git log --oneline -3
if errorlevel 1 goto :fail
echo.

for /f "delims=" %%b in ('git rev-parse --abbrev-ref HEAD') do set BRANCH=%%b
echo       Branch: %BRANCH%
echo.

echo [2/4] Installing Python packages...
python -m pip install -q -r requirements.txt
if errorlevel 1 (
  echo [X] pip install failed. Is python on PATH?
  goto :fail
)
echo       done.
echo.

echo [3/4] Applying database migrations...
python manage.py migrate
if errorlevel 1 (
  echo [X] migrate failed - read the error above before pushing.
  goto :fail
)
echo.

echo [4/4] Pushing %BRANCH% to origin...
git push -u origin %BRANCH%
if errorlevel 1 (
  echo.
  echo [X] Push failed. If it says "Repository not found" that is ACCESS, not code:
  echo     the repo is under Mozart-X while this machine's git identity may differ.
  echo     Check with:  git remote -v    and    git config user.name
  echo     Your commits are safe locally either way - nothing was lost.
  goto :fail
)

echo.
echo ============================================================
echo  Done. %BRANCH% is pushed.
echo  Now safe to delete the old folder on the work laptop.
echo  Run the app with:  run.bat      (or run-https.bat for phones)
echo ============================================================
goto :end

:fail
echo.
echo ------------------------------------------------------------
echo  Stopped. Nothing was lost - fix the above and re-run.
echo ------------------------------------------------------------

:end
echo.
pause
endlocal
