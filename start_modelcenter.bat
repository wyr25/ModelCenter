@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "URL=http://127.0.0.1:8000"
set "PY=.venv\Scripts\python.exe"
set "VBS=scripts\start_modelcenter_background.vbs"

rem 服务已在运行：直接打开网页
call :is_up
if not errorlevel 1 (
    start "" "%URL%"
    exit /b 0
)

rem 后台守护模式（由 VBS / 开机自启调用）：不打开浏览器，持续守护服务
if /i "%~1"=="--background" goto :background

rem 双击模式：准备好环境，后台启动服务，等就绪后再打开浏览器
if not exist "%PY%" (
    echo [1/3] 创建虚拟环境并安装依赖，请稍候...
    python -m venv .venv || goto :fail
    "%PY%" -m pip install -r requirements.txt || goto :fail
)

if not exist ".env" (
    "%PY%" scripts\init_env.py || goto :fail
    echo.
    echo 已生成 .env，请填入 DEEPSEEK_API_KEY、GLM_API_KEY 后重新运行。
    notepad .env
    pause
    exit /b 1
)

wscript //nologo "%VBS%"
call :wait_up 30
if errorlevel 1 goto :fail
start "" "%URL%"
exit /b 0

:background
if not exist "%PY%" exit /b 1
if not exist ".env" exit /b 1
call :is_up
if not errorlevel 1 exit /b 0
if not exist "logs" mkdir "logs"
echo [%date% %time%] server start >> "logs\server.log"
:run
"%PY%" -m app.seed >> "logs\server.log" 2>&1
"%PY%" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 >> "logs\server.log" 2>&1
rem 服务异常退出后 3 秒自动重启
ping -n 4 127.0.0.1 >nul
goto :run

:is_up
curl.exe -s -f --max-time 2 "%URL%/healthz" >nul 2>&1
if errorlevel 1 exit /b 1
exit /b 0

:wait_up
set /a "N=%~1"
:wait_loop
call :is_up
if not errorlevel 1 exit /b 0
set /a N-=1
if %N% leq 0 exit /b 1
ping -n 2 127.0.0.1 >nul
goto :wait_loop

:fail
echo.
echo 启动失败，请查看 logs\server.log 后重试。
pause
exit /b 1
