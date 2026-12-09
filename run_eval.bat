@echo off
REM 在仓库根目录跑公开评测。
REM
REM 用法：
REM     run_eval.bat                        全部 22 题
REM     run_eval.bat --only retrieval       只跑检索
REM     run_eval.bat --base-url http://localhost:8011
REM
REM 报告写到仓库外面（..\eval-report），不污染仓库。
REM 服务要先起来：cd starter ^&^& .venv\Scripts\python.exe -m kbqa.server
REM
REM 结尾会停住等按键，免得双击运行完窗口直接关掉。
REM 在脚本里调用、不想等按键的话，前面加 NO_PAUSE=1：
REM     set NO_PAUSE=1
REM     call run_eval.bat

setlocal
set "ROOT=%~dp0"
set "PY=%ROOT%starter\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

if "%BASE_URL%"=="" set "BASE_URL=http://localhost:8000"

"%PY%" "%ROOT%eval\run_eval.py" ^
    --base-url "%BASE_URL%" ^
    --questions "%ROOT%eval\public_questions.jsonl" ^
    --out "%ROOT%..\eval-report" ^
    %*
set "EXITCODE=%ERRORLEVEL%"

echo.
if %EXITCODE% NEQ 0 (
    echo 评测脚本以退出码 %EXITCODE% 结束。
    echo 如果每题都报"请求失败"，多半是服务没起：先在另一个窗口跑
    echo     cd /d "%ROOT%starter" ^&^& .venv\Scripts\python.exe -m kbqa.server
) else (
    echo 报告：%ROOT%..\eval-report\report.md
)

if "%NO_PAUSE%"=="" (
    echo.
    pause
)

endlocal & exit /b %EXITCODE%
