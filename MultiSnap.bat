@echo off
setlocal
rem MultiSnap'i bu klasorden penceresiz baslatir.
set "APP=%~dp0"

where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "MultiSnap" /D "%APP%" pythonw "%APP%MultiSnap.pyw" %*
    exit /b 0
)

where pyw >nul 2>nul
if %errorlevel%==0 (
    start "MultiSnap" /D "%APP%" pyw "%APP%MultiSnap.pyw" %*
    exit /b 0
)

echo Python bulunamadi. https://www.python.org adresinden Python 3.10+ kurun
echo ve kurulumda "Add python.exe to PATH" secenegini isaretleyin.
pause
exit /b 1
