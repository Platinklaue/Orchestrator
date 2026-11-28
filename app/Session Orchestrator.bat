@echo off
rem Starts the Orchestrator app (boards + sessions) in its own window. Add --dry-run to never shut the PC down.
start "" pythonw "%~dp0server.py" %*
