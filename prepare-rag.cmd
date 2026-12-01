@echo off
rem Purpose: prepare the configured local CPU model and activate its complete hybrid policy index.
setlocal
pushd "%~dp0"
docker compose -f compose.yaml -f compose.dev.yaml run --rm --no-deps -T migrate python -m support_agent.knowledge.cli --mode hybrid %*
set "TASK_EXIT=%ERRORLEVEL%"
popd
exit /b %TASK_EXIT%
