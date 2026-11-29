@echo off
chcp 65001 >nul
set "PROJECT_DIR=F:\Python\HarnessEngineering\CommonProject"
set "FRONTEND_DIR=%PROJECT_DIR%\frontend\Desktop\HarnessDesktop"

echo 💎 Starting Harness Backend...
start "Backend" cmd /k "cd /d "%PROJECT_DIR%" && call .venv\Scripts\activate && python main.py"

echo 🪟 Starting Harness Desktop...
start "Frontend" cmd /k "cd /d "%FRONTEND_DIR%" && npm run dev"

echo ✅ All servers are running.
exit