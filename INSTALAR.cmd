@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
title Instalar o Voz Local
cd /d "%~dp0"
rem Os caminhos com acento só voltam certos do Python em UTF-8.
set "PYTHONUTF8=1"
rem Procurar o Python não pode baixar nada antes de a pessoa aceitar.
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"

if not exist "%~dp0instalador\instalar.py" (
  echo Falta extrair os arquivos.
  echo.
  echo Feche esta janela, clique com o botão direito no arquivo .zip, escolha "Extrair tudo"
  echo e abra o INSTALAR.cmd de dentro da pasta extraída.
  echo.
  pause
  exit /b 1
)

call :achar
if defined PY goto instalar

echo O Voz Local precisa do Python, um programa gratuito que não achei neste computador.
echo.
where winget >nul 2>nul
if errorlevel 1 goto na_mao
echo Posso instalar o Python 3.13 agora, com o instalador de aplicativos do Windows (winget).
echo São cerca de 30 MB, vindos de python.org, só para o seu usuário e sem senha de administrador.
echo.
choice /c SN /n /m "Instalar o Python? [S/N] "
if errorlevel 2 goto na_mao
echo.
call winget install --id Python.Python.3.13 --exact --source winget --scope user
call :achar
if defined PY goto instalar
echo.
echo O Python não ficou pronto.

:na_mao
echo.
echo Para continuar, instale o Python 3.13 de 64 bits por esta página:
echo   https://www.python.org/downloads/windows/
echo Depois abra o INSTALAR.cmd de novo.
echo.
if "%~1"=="" pause
exit /b 1

:instalar
"%PY%" "%~dp0instalador\instalar.py" %*
set "CODIGO=%ERRORLEVEL%"
echo.
if "%~1"=="" pause
exit /b %CODIGO%

:achar
set "PY="
for %%V in (3.13 3.12 3.14 3.11) do if not defined PY call :lancador %%V
for %%V in (313 312 314 311) do (
  if not defined PY call :testar "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
  if not defined PY call :testar "%ProgramFiles%\Python%%V\python.exe"
)
if not defined PY for /f "delims=" %%P in ('where python 2^>nul') do if not defined PY call :testar "%%P"
exit /b 0

:lancador
for /f "delims=" %%P in ('py -%1 -c "import sys;print(sys.executable)" 2^>nul') do if not defined PY call :testar "%%P"
exit /b 0

rem Serve: 3.11 a 3.14, 64 bits, com venv e pip. O da Microsoft Store grava em pasta escondida e fica fora.
:testar
if not exist "%~1" exit /b 0
"%~1" -c "import sys,struct,venv,ensurepip;sys.exit(not((3,11)<=sys.version_info[:2]<=(3,14) and struct.calcsize('P')==8 and 'windowsapps' not in sys.base_prefix.lower()))" >nul 2>nul
if not errorlevel 1 set "PY=%~1"
exit /b 0
