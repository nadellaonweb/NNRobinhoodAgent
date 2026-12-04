@echo off
cd /d "%~dp0"
echo Starting MOST Only Paper Agent Supervisor...
echo Folder: %CD%
echo Time: %DATE% %TIME%
echo.
call run_most_only_supervisor.cmd
echo.
echo MOST Only Paper Agent Supervisor stopped with exit code %ERRORLEVEL%.
echo Time: %DATE% %TIME%
pause
