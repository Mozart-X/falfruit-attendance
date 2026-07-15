@echo off
REM ============================================================
REM  Branch Attendance - server + HTTPS link for phones
REM
REM  Phones only allow GPS and "install as app" over HTTPS.
REM  This starts the server AND a free Cloudflare tunnel, then
REM  prints an https://xxxx.trycloudflare.com address - open THAT
REM  on the phones. Close this window to stop everything.
REM ============================================================
cd /d "%~dp0"

REM use the cloudflared.exe sitting next to this file, or one on PATH
set CLOUDFLARED=%~dp0cloudflared.exe
if not exist "%CLOUDFLARED%" (
    where cloudflared >nul 2>nul
    if errorlevel 1 (
        echo cloudflared.exe not found next to this file and not installed.
        echo Download it from:
        echo   https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe
        echo and save it in this folder as cloudflared.exe, then re-run.
        pause
        exit /b 1
    )
    set CLOUDFLARED=cloudflared
)

REM start the Django server in its own window (reuses run.bat)
start "attendance-server" /min cmd /c run.bat

REM give it a moment to come up
timeout /t 5 /nobreak >nul

echo.
echo  Look below for the https://....trycloudflare.com line -
echo  that is the address phones should open (and install from).
echo.
"%CLOUDFLARED%" tunnel --url http://localhost:8000
pause
