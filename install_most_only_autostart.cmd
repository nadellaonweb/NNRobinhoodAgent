@echo off
cd /d "%~dp0"
set TASK_NAME=MOST Only Paper Agent Supervisor
set TASK_SCRIPT=%CD%\run_most_only_supervisor.cmd

echo Installing scheduled task: %TASK_NAME%
echo Script: %TASK_SCRIPT%
echo.

schtasks /Create /F /TN "%TASK_NAME%" /TR "\"%TASK_SCRIPT%\"" /SC MINUTE /MO 5 /ST 00:00 /ET 23:55

echo.
echo Task installed. It checks every 5 minutes all day.
echo The Python supervisor uses Eastern market time internally and blocks duplicate instances.
pause
