@echo off
call "%~dp0start.cmd" --verify
exit /b %ERRORLEVEL%
