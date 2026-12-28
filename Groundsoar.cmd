@echo off
rem Starts Groundsoar. Uses Windows short paths, so it works from very long folder names too.
setlocal
for %%I in ("%~dp0.") do set "HERE=%%~sI"
cd /d "%HERE%"
if not exist "%HERE%\.venv\Scripts\pythonw.exe" (
  echo Setting up Groundsoar for the first time...
  py -3 -m venv "%HERE%\.venv" || goto fail
  "%HERE%\.venv\Scripts\python.exe" -m pip install --quiet -r "%HERE%\requirements.txt" || goto fail
)
set "CSC=%SystemRoot%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if not exist "%HERE%\Groundsoar.exe" if exist "%CSC%" (
  "%CSC%" /nologo /target:winexe /win32icon:launcher\Groundsoar.ico /r:System.Windows.Forms.dll /out:Groundsoar.exe launcher\Groundsoar.cs
)
start "" "%HERE%\.venv\Scripts\pythonw.exe" -m groundsoar
exit /b 0
:fail
echo Setup didn't finish. The message above says why.
pause
exit /b 1
