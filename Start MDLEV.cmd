@echo off
cd /d "%~dp0"
docker compose up -d redis || goto failed
if not exist runtime\keys\.issuer.enc goto failed
if not exist runtime\keys\issuer.pub goto failed
venv\Scripts\python.exe launch.py
if errorlevel 1 goto failed
exit /b
:failed
echo Check Docker Desktop, the Python environment and issuer setup in README.md
pause
