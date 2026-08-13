@echo off
setlocal
pushd "%~dp0"

set "PYTHON_EXE="
where py >nul 2>nul
if %errorlevel%==0 set "PYTHON_EXE=py -3"
if not defined PYTHON_EXE if exist "%LocalAppData%\Programs\Python\Python313\python.exe" set "PYTHON_EXE=%LocalAppData%\Programs\Python\Python313\python.exe"
if not defined PYTHON_EXE if exist "%LocalAppData%\Programs\Python\Python312\python.exe" set "PYTHON_EXE=%LocalAppData%\Programs\Python\Python312\python.exe"
if not defined PYTHON_EXE set "PYTHON_EXE=python"

echo Installing build requirements...
%PYTHON_EXE% -m pip install -r requirements.txt -r requirements-build.txt
if errorlevel 1 goto :failed

echo Running automated tests...
%PYTHON_EXE% -m unittest discover -s tests -v
if errorlevel 1 goto :failed

echo Preparing or reusing Taymer icon...
%PYTHON_EXE% tools\prepare_icon.py
if errorlevel 1 goto :failed

echo Building versioned Windows executable...
%PYTHON_EXE% tools\build_exe.py
if errorlevel 1 goto :failed

echo.
echo Build complete. The customer release is in the dist folder.
popd
pause
exit /b 0

:failed
echo.
echo Build failed. Review the error above.
popd
pause
exit /b 1
