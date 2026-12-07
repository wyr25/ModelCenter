@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] 创建虚拟环境...
    python -m venv .venv
    .venv\Scripts\python.exe -m pip install -r requirements.txt
)

if not exist ".env" (
    .venv\Scripts\python.exe scripts\init_env.py
    if errorlevel 1 exit /b 1
    echo.
    echo 已生成 .env（SECRET_KEY 已自动随机生成），请填入 DEEPSEEK_API_KEY、GLM_API_KEY，再重新运行。
    notepad .env
    pause
    exit /b 1
)

echo [2/3] 初始化数据库...
.venv\Scripts\python.exe -m app.seed

echo [3/3] 启动服务：http://127.0.0.1:8000
start "" cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:8000"
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

pause
