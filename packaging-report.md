# 封装报告（v1 封装步骤）

## 新增/改动
- `launcher.py`：启动器。读 exe 旁可选 `config.env`；在后台线程起 uvicorn；轮询 `/api/stats`（走库、不依赖 Ollama）至就绪（最长 60s）再开窗口；优先 pywebview 原生窗口，导入失败/无运行时则 `webbrowser.open`；端口已有实例则直接打开。`POLICY_INDEX_NO_WINDOW=1` 供冒烟测试。
- `policy-index.spec`：单文件、入口 launcher、带 `app/static`，uvicorn 子模块与 pywebview（若已装）作为 hiddenimports；Windows 下无控制台。
- `build.bat`（Windows，建 `.venv-build`、装依赖、PyInstaller）、`build.sh`（Linux 验证）、`requirements-build.txt`（加 pyinstaller、pywebview）。
- `.github/workflows/build-windows.yml`：windows-latest，Python 3.12，装依赖，PyInstaller，exe 冒烟测试（无窗口启动并确认 READY），上传 artifact `policy-index-windows`；触发为手动或 `v*` 标签。
- `app/config.py`：打包后（frozen）BASE_DIR 取 exe 所在目录，数据不落到临时解包目录；非打包行为不变。
- `README.md` 新增第 8 节（打包方法、exe 工作方式、Ollama 需单独装并拉 bge-m3）。

## 验证结果
- Linux PyInstaller 构建：成功（spec 无错）。
- 打包后二进制冒烟：无窗口模式输出 `READY`、退出正常，数据目录建在指定位置；真实运行 `/`、`/static/index.html` 均 200，`/api/health` 正常；无 pywebview 时正确回退到浏览器。
- 源码验收 `tests/acceptance.py`：17/17 通过（config 改动后）。
- 工作流 YAML：PyYAML 解析通过（结构层面，未用 actionlint）。

## 未验证 / 局限
- pywebview 原生窗口路径未实测（VM 无 GUI/webview 运行时，Linux 构建也未装 pywebview）。
- Windows 的 spec 行为（windowed、WebView2、hiddenimports 是否足够）和工作流本身都没在 Windows 上跑过。
- 已清理 build/、dist/、.venv-build/ 产物。

## 要产出 Windows exe 还差什么
1. 把项目放进 GitHub 仓库并推送（本次按要求没建仓库、没推送）。
2. 在 Actions 手动运行 `build-windows`（或打 `v*` 标签），从 artifact 下载 `policy-index.exe`；失败则按日志补 hiddenimports。
3. 或：在 Windows 机器上直接运行 `build.bat`。
4. 在 Windows 上实测：Ollama + `bge-m3` 已就绪，双击 exe，确认原生窗口/浏览器回退、导入与搜索。
