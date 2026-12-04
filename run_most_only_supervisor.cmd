@echo off
cd /d "%~dp0"
if not exist logs mkdir logs
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" supervise_most_only.py >> logs\most_only_supervisor_stdout.log 2>> logs\most_only_supervisor_stderr.log
) else (
    py supervise_most_only.py >> logs\most_only_supervisor_stdout.log 2>> logs\most_only_supervisor_stderr.log
)
