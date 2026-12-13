@echo off
rem Starts the factory simulator on http://localhost:8090 (practice mode, manual clock).
rem Usage: start_simulator.bat [scenario file]   e.g. start_simulator.bat practice2.json
set SCN=%1
if "%SCN%"=="" set SCN=practice1.json
set SCENARIO=scenarios\%SCN%
set ALLOW_RESET=1
set MODE=manual
cd /d "%~dp0factory-sim"
python app\server.py
