@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "INTERPRETER=py"
set "OPTIONS=-3"
py -3 -c "import sys;sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 goto ready

set "OPTIONS="
set "INTERPRETER=%ProgramData%\anaconda3\python.exe"
if not exist "%INTERPRETER%" goto try_path
"%INTERPRETER%" -c "import sys;sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 goto ready

:try_path
set "INTERPRETER=python"
python -c "import sys;sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 goto ready
echo Python 3.10 or newer is required. Install Python and add it to PATH.
set "RETURN_CODE=1"
goto finish

:ready
if /I "%~1"=="--verify" goto verify
set "ACTION=--open"
if /I "%~1"=="--reset-admin" set "ACTION=--reset-admin"
if /I "%~1"=="--no-open" set "ACTION="
"%INTERPRETER%" %OPTIONS% -B server.py %ACTION%
set "RETURN_CODE=%ERRORLEVEL%"
goto finish

:verify
"%INTERPRETER%" %OPTIONS% -B -m unittest discover -v
set "RETURN_CODE=%ERRORLEVEL%"
if not "%RETURN_CODE%"=="0" goto finish
"%INTERPRETER%" %OPTIONS% -B -c "import pipeline;data=pipeline.benchmarks();r=data['retrieval'];q=data['quality'];print('Retrieval Hit@3:',r['hits'],'/',r['cases'],'  Baseline:',r['baseline'],'/',r['cases']);print('Structure checks:',q['tp']+q['tn'],'/',q['cases']);print('Offline fixtures only. No external model API called.')"
set "RETURN_CODE=%ERRORLEVEL%"

:finish
popd
pause
exit /b %RETURN_CODE%
