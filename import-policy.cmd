@echo off
rem Purpose: validate and activate a policy bundle using the local Docker maintenance service.
setlocal
pushd "%~dp0"
docker compose -f compose.yaml -f compose.dev.yaml run --rm --no-deps -T migrate python -m support_agent.knowledge.cli %*
set "TASK_EXIT=%ERRORLEVEL%"
popd
exit /b %TASK_EXIT%
