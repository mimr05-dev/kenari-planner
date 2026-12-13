@echo off
rem Starts the planner backend (FastAPI) on http://127.0.0.1:8000. Needs the simulator running.
rem Add --no-ai to run with the rules reader only.
cd /d "%~dp0"
set PYTHONPATH=src
python -m kplan.cli serve %*
