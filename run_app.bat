@echo off
setlocal
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 main.py
) else if exist "%LocalAppData%\Programs\Python\Python313\python.exe" (
  "%LocalAppData%\Programs\Python\Python313\python.exe" main.py
) else if exist "%LocalAppData%\Programs\Python\Python312\python.exe" (
  "%LocalAppData%\Programs\Python\Python312\python.exe" main.py
) else (
  python main.py
)
endlocal
