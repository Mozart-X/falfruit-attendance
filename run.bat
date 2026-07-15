@echo off
REM ============================================================
REM  Branch Attendance - start the server on this PC
REM  Double-click this file. Close the window to stop the server.
REM ============================================================
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo Python was not found. Install it from python.org and re-run.
    pause
    exit /b 1
)

REM make sure the database schema is up to date (safe to re-run)
python manage.py migrate --noinput
if errorlevel 1 (
    echo.
    echo migrate failed - read the error above.
    pause
    exit /b 1
)

echo.
echo  ------------------------------------------------------------
echo   On this PC:            http://localhost:8000
echo   Phones on same WiFi:   http://THIS-PC-IP:8000  (IPv4 below)
ipconfig | findstr /i "IPv4"
echo  ------------------------------------------------------------
echo   NOTE: phone GPS only works over HTTPS. Over plain http the
echo   punch is still recorded but marked "far from branch".
echo   For real GPS use your Cloudflare tunnel (see README).
echo  ------------------------------------------------------------
echo.

python manage.py runserver 0.0.0.0:8000
pause
