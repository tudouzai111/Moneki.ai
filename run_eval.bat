@echo off
REM Run the public eval against a locally running service.
REM
REM Usage:
REM   run_eval.bat
REM   run_eval.bat --only retrieval
REM   run_eval.bat --base-url http://localhost:8011
REM
REM The report is written to ..\eval-report (outside the repo).
REM
REM Start the service first:
REM   cd starter
REM   .venv\Scripts\python.exe -m kbqa.server
REM
REM This file must stay ASCII-only and use CRLF line endings.
REM cmd.exe reads it with the system code page (936 on Chinese Windows),
REM so UTF-8 Chinese here turns into mojibake and even REM lines get
REM executed as commands. Caret line continuation is also unreliable
REM without CRLF, so the python call below is kept on a single line.
REM
REM Set NO_PAUSE=1 to skip the final pause.

setlocal
set "ROOT=%~dp0"
set "PY=%ROOT%starter\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
if "%BASE_URL%"=="" set "BASE_URL=http://localhost:8000"

"%PY%" "%ROOT%eval\run_eval.py" --base-url "%BASE_URL%" --questions "%ROOT%eval\public_questions.jsonl" --out "%ROOT%..\eval-report" %*
set "EXITCODE=%ERRORLEVEL%"

echo.
if %EXITCODE% NEQ 0 (
    echo run_eval.py exited with code %EXITCODE%.
    echo If every question reports a connection failure, the service is not running:
    echo     cd /d "%ROOT%starter"
    echo     .venv\Scripts\python.exe -m kbqa.server
) else (
    echo Report written to: %ROOT%..\eval-report\report.md
)

if "%NO_PAUSE%"=="" (
    echo.
    pause
)

endlocal & exit /b %EXITCODE%
