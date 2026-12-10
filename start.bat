@echo off
title Token Governor v2
color 0A

set "ROOT_DIR=%~dp0"
set "VENV=%~dp0.venv"
set "DASHBOARD_DIR=%~dp0dashboard"

echo.
echo  Token Governor v2.0.0 - Enterprise Token Governance
echo  =====================================================
echo.

echo  [1/4] Checking Python...
python --version >nul 2>&1
if errorlevel 1 (
    echo  ERROR: Python not found. Install from python.org
    pause & exit /b 1
)
echo  Python OK.

echo  [2/4] Setting up Python backend...
if not exist "%VENV%" python -m venv "%VENV%"
"%VENV%\Scripts\python.exe" -m pip install --upgrade pip --quiet 2>nul
"%VENV%\Scripts\pip.exe" install -e "%ROOT_DIR%." --quiet
echo  Python packages ready.

echo  [3/4] Setting up React frontend...
if not exist "%DASHBOARD_DIR%\node_modules" (
    echo  Installing npm packages ^(first run only^)...
    cd /d "%DASHBOARD_DIR%"
    call npm install --silent
    cd /d "%ROOT_DIR%"
)
echo  Frontend ready.

echo  [4/4] Launching...
echo.
echo  =====================================================
echo    UI  : http://localhost:5173   ^<-- open this
echo    API : http://localhost:7788   ^(backend^)
echo  =====================================================
echo.

REM Start Python backend in its own window
start "Token Governor Backend" cmd /k "title Token Governor Backend && color 0B && echo  Backend starting on port 7788... && "%VENV%\Scripts\python.exe" -m token_governor dashboard"

REM Wait for backend to be ready
timeout /t 3 /nobreak >nul

REM Start Vite dev server in its own window
start "Token Governor UI" cmd /k "title Token Governor UI && color 0A && cd /d "%DASHBOARD_DIR%" && npm run dev"

REM Wait for Vite to start
timeout /t 4 /nobreak >nul

REM Open browser
start http://localhost:5173

echo  Both servers launched!
echo.
echo  To seed demo data, open a new terminal and run:
echo    python benchmark_suite.py
echo    python test_tcg_live.py
echo.
echo  Close the two server windows to stop Token Governor.
echo  Press any key to close this launcher.
pause >nul
