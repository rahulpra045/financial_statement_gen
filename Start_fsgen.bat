@echo off
cd /d "%~dp0"
where pythonw >nul 2>nul && (start "" pythonw run.py gui) || (start "" py run.py gui)
