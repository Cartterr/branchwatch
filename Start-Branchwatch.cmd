@echo off
rem Starts Branchwatch without a console window (or brings it to the front if it is already running).
rem It also registers itself to start with Windows; turn that off in its right-click menu.
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0branchwatch.pyw" %*
