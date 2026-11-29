@echo off
chcp 65001 >nul
setlocal

echo ============================================================
echo  Ollama 模型自动下载
echo  将下载：
echo    1. bge-m3（向量/检索模型，约 1.2 GB，与政策库向量配对，必须装）
echo    2. qwen3-embedding:0.6b（向量/检索模型，约 1.2 GB，备用）
echo    3. huihui_ai/qwen2.5-abliterate:7b（问答模型，约 4.7 GB）
echo ============================================================
echo.

REM 检查 ollama 是否已安装
where ollama >nul 2>&1
if %errorlevel% neq 0 (
    echo [错误] 未找到 ollama 命令。请先安装 Ollama for Windows。
    echo 下载地址：https://ollama.com/download/windows
    echo 安装完成后，再双击运行本脚本。
    pause
    exit /b 1
)
echo 已找到 ollama。
echo.

REM 检查 Ollama 服务是否在运行，未运行则启动
curl -s http://127.0.0.1:11434/api/tags >nul 2>&1
if %errorlevel% equ 0 goto :server_running
echo Ollama 服务未运行，正在后台启动...
start /min "" ollama serve
echo 等待 Ollama 服务启动...
:waitloop
timeout /t 2 /nobreak >nul
curl -s http://127.0.0.1:11434/api/tags >nul 2>&1
if %errorlevel% neq 0 goto waitloop
echo Ollama 服务已启动。
goto :server_done
:server_running
echo Ollama 服务已在运行。
:server_done
echo.

echo ------------------------------------------------------------
echo 正在下载 bge-m3（与政策库向量配对，必须装）...
echo ------------------------------------------------------------
ollama pull bge-m3
if %errorlevel% neq 0 (
    echo [警告] bge-m3 下载失败，请检查网络后重新运行本脚本。
) else (
    echo bge-m3 下载完成。
)
echo.

echo ------------------------------------------------------------
echo 正在下载 qwen3-embedding:0.6b ...
echo ------------------------------------------------------------
ollama pull qwen3-embedding:0.6b
if %errorlevel% neq 0 (
    echo [警告] qwen3-embedding:0.6b 下载失败，请检查网络后重新运行本脚本。
) else (
    echo qwen3-embedding:0.6b 下载完成。
)
echo.

echo ------------------------------------------------------------
echo 正在下载 huihui_ai/qwen2.5-abliterate:7b ...
echo ------------------------------------------------------------
ollama pull huihui_ai/qwen2.5-abliterate:7b
if %errorlevel% neq 0 (
    echo [警告] huihui_ai/qwen2.5-abliterate:7b 下载失败，请检查网络后重新运行本脚本。
) else (
    echo huihui_ai/qwen2.5-abliterate:7b 下载完成。
)
echo.

echo ============================================================
echo  已安装的模型：
ollama list
echo ============================================================
echo.
echo 全部完成。按任意键退出。
pause >nul
endlocal
