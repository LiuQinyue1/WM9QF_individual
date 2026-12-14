@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0.." || exit /b 1
set "VENV=.venv\Scripts\python.exe"
set "PYTHONHOME="
set "PYTHONPATH="
if exist "%VENV%" goto verify
if exist ".venv\" (
  echo Existing .venv is incomplete. Keep it aside and retry in a clean folder.
  goto failed
)
echo Creating a local Python environment...
py -3 -I -c "import sys;sys.exit(sys.version_info < (3,11))" >nul 2>&1
if not errorlevel 1 (
  py -3 -I -m venv .venv
  goto verify
)
for %%V in (314 313 312 311) do (
  if exist "%USERPROFILE%\AppData\Local\Programs\Python\Python%%V\python.exe" (
    "%USERPROFILE%\AppData\Local\Programs\Python\Python%%V\python.exe" -I -m venv .venv
    goto verify
  )
)
python -I -c "import sys;sys.exit(sys.version_info < (3,11))" >nul 2>&1
if errorlevel 1 (
  echo Install Python 3.11 to 3.14 with pip and venv, then run this file again.
  goto failed
)
python -I -m venv .venv

:verify
"%VENV%" -I -c "import sys;sys.exit(sys.version_info < (3,11) or sys.prefix == sys.base_prefix)"
if errorlevel 1 (
  echo Cannot run the project environment. Extract the ZIP to a writable local directory.
  goto failed
)
"%VENV%" -I -B -c "import django, cryptography, asgiref, sqlparse, tzdata; v=tuple(map(int,cryptography.__version__.split('.')[:3])); assert django.get_version()=='5.2.20' and (46,0,5)<=v<(51,)" >nul 2>&1
if errorlevel 1 (
  echo Installing the required packages in .venv...
  "%VENV%" -I -m pip install --disable-pip-version-check -r requirements.txt
  if errorlevel 1 goto failed
)
"%VENV%" -B -u -X utf8 local_setup.py %*
set "rc=%errorlevel%"
popd
exit /b %rc%
:failed
popd
exit /b 1
