@echo off
setlocal

set "ROOT=%~dp0"
set "BACKEND_DIR=%ROOT%backend"
set "FRONTEND_DIR=%ROOT%frontend"
set "BACKEND_PORT=8000"
set "FRONTEND_URL=http://localhost:3000"

if not exist "%BACKEND_DIR%\run.py" (
  echo Backend entrypoint not found: "%BACKEND_DIR%\run.py"
  pause
  exit /b 1
)

if not exist "%BACKEND_DIR%\venv\Scripts\activate.bat" (
  echo Backend virtual environment not found: "%BACKEND_DIR%\venv"
  echo Create it and install requirements before starting the app.
  pause
  exit /b 1
)

if not exist "%FRONTEND_DIR%\package.json" (
  echo Frontend package.json not found: "%FRONTEND_DIR%\package.json"
  pause
  exit /b 1
)

echo Starting LeadSphere backend on http://127.0.0.1:%BACKEND_PORT%
start "LeadSphere Backend" /D "%BACKEND_DIR%" cmd /k "call venv\Scripts\activate.bat && python run.py --host 127.0.0.1 --port %BACKEND_PORT%"

echo Starting LeadSphere frontend on %FRONTEND_URL%
start "LeadSphere Frontend" /D "%FRONTEND_DIR%" cmd /k "npm run dev -- --host 0.0.0.0"

echo Waiting a few seconds before opening the browser...
timeout /t 5 /nobreak >nul
start "" "%FRONTEND_URL%"

echo.
echo App started. Keep the Backend and Frontend windows open while using it.
echo CSV exports will be written to backend\exports\linkedin_leads.csv
pause
