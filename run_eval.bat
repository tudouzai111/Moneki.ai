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

endlocal
