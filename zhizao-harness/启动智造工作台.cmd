@echo off
setlocal
cd /d "%~dp0"
set "PATH=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\node\bin;%PATH%"
where /q codex.exe
if not errorlevel 1 goto run
for /f "delims=" %%D in ('dir /b /ad /o-d "%LOCALAPPDATA%\OpenAI\Codex\bin" 2^>nul') do (
  if exist "%LOCALAPPDATA%\OpenAI\Codex\bin\%%D\codex.exe" (
    set "PATH=%LOCALAPPDATA%\OpenAI\Codex\bin\%%D;%PATH%"
    goto run
  )
)
:run
title Zhizao Workbench
echo Keep this window open while using the workbench.
node tools\m1-workbench.cjs --port 56288 --open
if errorlevel 1 pause
