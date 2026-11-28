@echo off
rem Purpose: run frozen synthetic evaluation; --real explicitly enables paid model calls.
rem Input: root .venv, optional local .env and CLI arguments. Output: ignored runtime report.
setlocal
pushd "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run setup-env.cmd first.
  popd
  exit /b 1
)
".venv\Scripts\python.exe" -m support_agent.evaluation %*
set "taskExit=%errorlevel%"
popd
exit /b %taskExit%
