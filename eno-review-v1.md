# eno 验收：本地政策文件索引库 v1

日期：2026-11-26（验收时 VM 时间）。实现方：Claude Code。任务单：task-sheet-policy-index-v1.md。

## 结论：通过（Web 应用核心）
Claude 的 17/17 验收（临时数据目录、API 客户端）我逐项在真实数据目录上复核过，全部属实；另补做了浏览器真机点按（Claude 明确说前端未点过）。

## 我实测的结果（真实数据目录 ./data）
- 启动：`./run.sh` 起服务，`/api/health` 200，`embedding_ok: true`，模型 bge-m3，Ollama 127.0.0.1:11434 在线（进程 9647）。
- 导入：文件夹导入 tests/fixtures，3 文件 / 15 块（TXT 4、PDF 7、DOCX 4），统计一致。
- 判重：重复导入同一文件夹，3 个 duplicates、0 新增，统计仍 3/15。
- 语义搜索：“林地征占用审批条件”第 1 名即林地管理办法.pdf 第十一条（审批条件），相似度 0.816，带文号 测试政发〔2023〕15号、条款号、第 2 页、via 语义+关键词。
- 关键词搜索：“公益林”命中 5 条，第 1 名第十二条（via 语义+关键词），FTS5 路径通。
- 主页：GET / 200（9879B）。
- 浏览器点按：Playwright 打开 http://127.0.0.1:8765，标题“本地政策文件索引库”，顶栏“文件 3 个 · 条款块 15 个”；搜索框输入查询回车，第十一条出现，带发文单位、发文日期、相似度、来源文件。
- 无云端：app/*.py 里无外部 URL、无 Key 字样（只剩 127.0.0.1/localhost）。

## 封装进展（2026-11-26 22:14 后）
- 封装文件已齐：launcher.py、policy-index.spec、build.bat、build.sh、requirements-build.txt、.github/workflows/build-windows.yml；Linux PyInstaller 构建验证通过，冒烟测试通过（READY、/ 200、/api/health 正常、无 pywebview 时回退浏览器）；验收 17/17 仍通过；工作流 YAML 结构解析通过。
- **卡住：GitHub 建仓库失败**。Muse 的 GitHub App 没有建仓库权限（403 Resource not accessible by integration），只能操作已安装授权的仓库。需用户在 GitHub 上新建一个空的私有仓库 `policy-index`（SkyDreamk 名下），再由我推送代码并触发 Windows 构建；若 App 未自动获得新仓库权限，需在 GitHub App 设置里把新仓库加进授权范围。
- 备选：用户在 Windows 本机跑 build.bat 自行打包（需先装 Python 3.12 + Ollama + bge-m3）。
- 未验证：pywebview 原生窗口（VM 无 GUI）、Windows 构建本身、hiddenimports 是否够用——都要等第一次 Windows 构建才知道。

## 未做 / 待办
- Windows 打包（exe）未做：任务单要求 v1 包含封装，Claude 只交了 Web 应用。已另派打包任务（PyInstaller + GitHub Actions Windows runner）。
- Ollama 须手动启动：Claude 已停用并 disable 了 Ollama 的 systemd 服务（无出口代理拉模型失败），现在是手动 `ollama serve`；VM 重启后要手动再起。README 已写明。
- 库里现有的 3 个文件是虚构测试样例（已标“测试样例”），用户导入真实文件后可在界面删除它们。
- 真实大批量文件的元数据提取与 PDF 断行合并只在 3 个小样例上验过，按实际样本可能要调。
- 扫描件无 OCR，会报错（v1 范围外，已定）。
