@echo off
REM Build policy-index.exe on Windows. Output: dist\policy-index.exe
cd /d "%~dp0"
if not exist .venv-build\Scripts\python.exe (
  py -3 -m venv .venv-build || goto :err
)
.venv-build\Scripts\python -m pip install --upgrade pip || goto :err
.venv-build\Scripts\python -m pip install -r requirements-build.txt || goto :err
.venv-build\Scripts\python -m PyInstaller --noconfirm --clean policy-index.spec || goto :err
echo.
echo Built dist\policy-index.exe
echo Ollama must be running separately with bge-m3 pulled.
exit /b 0
:err
echo Build failed.
exit /b 1
