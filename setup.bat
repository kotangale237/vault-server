@echo off
rem First-time setup for a fresh Vault Server install (see README.md).
rem Run it once the database, the Python environment and Backend\.env are in place.
rem It is safe to run again, for example after upgrading: it never touches existing users.
setlocal
cd /d "%~dp0Backend"

if not exist "venv\Scripts\activate.bat" (
  echo The Python environment was not found at Backend\venv. See step 2 in README.md.
  pause
  exit /b 1
)
call "venv\Scripts\activate.bat"

echo.
echo [1/2] Preparing the database...
python manage.py migrate
if errorlevel 1 goto failed

echo.
echo [2/2] Creating the starting admin account (skipped if users already exist)...
python manage.py create_first_admin
if errorlevel 1 goto failed

echo.
echo Setup finished. Start the servers as described in README.md, then sign in.
pause
exit /b 0

:failed
echo.
echo Setup stopped because a step failed. Read the message above, fix it, and run setup.bat again.
pause
exit /b 1
