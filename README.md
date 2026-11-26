# 本地政策文件索引库 v1

本机运行的政策文件索引库：导入 PDF / DOCX / TXT / MD，用自然语言或关键词检索，返回**法规条款原文**并标明来源文件、文号、条款号、原文位置。不生成回答、不调用任何云端模型、不使用任何 API Key；文档和向量都留在本机。

## 1. 启动

```bash
cd ~/workspace/policy-index
./run.sh            # 首次会自动建 .venv 并装依赖
# 浏览器打开 http://127.0.0.1:8765
```

默认只监听 127.0.0.1，不对外提供服务。前提：Ollama 已运行且已拉取 `bge-m3`（见下）。

## 2. Ollama 安装与拉模型

Embedding 用本机 Ollama 的 `bge-m3`（中文效果好，文档不出本机）。

```bash
# 安装（Linux，官方脚本；需要 zstd：apt-get install zstd）
curl -fsSL https://ollama.com/install.sh | sh
# 启动服务（装好后通常已由 systemd 启动；否则手动运行）
ollama serve &
# 拉取模型（约 1.2 GB）
ollama pull bge-m3
ollama list        # 应能看到 bge-m3
```

注意：`ollama pull` 由 Ollama 服务进程执行下载。如果机器上网需要走 HTTP 代理，要把 `https_proxy` 设给 **`ollama serve` 进程**（例如 `https_proxy=... ollama serve`），只设给 `ollama pull` 命令无效。凭据请只放环境变量，不要写进文件。

页面顶部会提示 Ollama / 模型是否就绪。Ollama 不可用时：搜索退化为纯关键词（并提示），导入会报错（导入必须生成向量）。

DeepSeek 等对话模型是 v2（AI 问答）的事，v1 不需要。

## 3. 配置

环境变量，可写进 `config.env`（参考 `config.example.env`，`run.sh` 会自动加载）：

| 变量 | 默认 | 说明 |
|---|---|---|
| `POLICY_INDEX_DATA` | `./data` | 数据目录（原文副本、SQLite 库） |
| `POLICY_INDEX_HOST` / `POLICY_INDEX_PORT` | `127.0.0.1` / `8765` | 监听地址 |
| `OLLAMA_URL` | `http://127.0.0.1:11434` | 本机 Ollama 地址 |
| `POLICY_INDEX_EMBED_MODEL` | `bge-m3` | embedding 模型名 |
| `POLICY_INDEX_TOP_K` | `10` | 默认返回条数 |
| `POLICY_INDEX_MIN_SIMILARITY` | `0.35` | 向量路候选的最低余弦相似度 |
| `POLICY_INDEX_MAX_CHUNK_CHARS` / `POLICY_INDEX_CHUNK_OVERLAP` | `900` / `60` | 超长条款的切分长度与重叠 |

更换 embedding 模型：在 `app/embedder.py` 实现同接口的类（`embed(texts)`、`check()`）并在 `get_embedder` 注册；**换模型后须重新导入全部文件**（向量不通用）。

## 4. 导入文件

网页「导入」页：
- **上传**：选一个或多个 PDF/DOCX/TXT/MD，点“开始导入”，页面显示进度和结果（成功 X 个文件、Y 个条款块）。
- **文件夹批量**：填本机文件夹绝对路径（可含子文件夹）。
- **判重**：按文件 SHA-256。重复导入同一文件会提示并跳过；勾选“重新导入”则覆盖旧索引（手动补填过的元数据会保留）。
- **元数据**：自动从文件头提取文号、发文单位、发文日期、标题，提不到的留空；在「文档管理」页点“编辑元数据”手动补填（不需要重新向量化）。
- 只支持有文本层的 PDF/Word，扫描件（无 OCR）会报“未提取到文本”。

## 5. 使用

- **搜索**：输入问题或关键词，混合检索（语义向量 + FTS5 关键词，RRF 合并）取 Top 10。每条显示条款原文片段（命中词高亮）、来源文件、文号、条款号、发文单位、发文日期、相似度、原文位置（页码/块序号/字符区间），可“展开上下文”看前后各 2 条，也可下载原文件。
- **文档管理**：列表（标题、文号、导入时间、条款块数），可删除（连同条款、向量、FTS 行、原文副本）；右上角显示文件数与条款块总数。

## 6. 目录结构

```
run.sh  requirements.txt  config.example.env  README.md
app/
  main.py       FastAPI 路由
  config.py     配置
  embedder.py   Ollama embedding 提供方（可替换）
  parsers.py    PDF(PyMuPDF) / DOCX(python-docx) / TXT·MD 解析
  metadata.py   文号/发文单位/日期/标题提取
  chunker.py    按“第X条 / 一、”切块，识别章标题，超长条款带重叠切分
  db.py         SQLite 表结构 + FTS5
  importer.py   导入流水线与后台任务
  search.py     混合检索、高亮、上下文
  static/index.html  前端
tests/
  make_fixtures.py  生成 3 个测试文件（PDF/DOCX/TXT，内容为虚构）
  acceptance.py     验收脚本（使用临时数据目录，不动 ./data）
data/               运行后生成：index.sqlite3、docs/（原文副本）
```

## 7. 技术说明

- 存储：SQLite。`documents`、`chunks`（向量以 float32 BLOB 存储，导入时已归一化，检索时 numpy 内积）、FTS5 虚表 `chunks_fts`（rowid = chunks.id）。`chunks` 比任务单多了 `seq`（文内顺序，用于取上下文）、`char_start/char_end`（原文位置）；`documents` 多了 `stored_name`。
- 中文 FTS：中文无空格，FTS 表里每个汉字以空格隔开，查询时拆成二字短语（bigram）做 OR，用 bm25 排序；高亮在 Python 端完成。
- 验收：`.venv/bin/python -W ignore tests/acceptance.py`（需要 Ollama 与 bge-m3 在线）。

## 8. 封装成独立软件（Windows exe）

用 PyInstaller 把应用 + 启动器（`launcher.py`）打成单个 `policy-index.exe`，双击即用。

**在 Windows 上打包**（需已装 Python 3.12，一次即可）：

```bat
build.bat
```

产物 `dist\policy-index.exe`。也可以不在本机打：把仓库放到 GitHub，在 Actions 里运行 `build-windows` 工作流（`.github/workflows/build-windows.yml`，windows-latest），从 artifact `policy-index-windows` 下载 exe。Linux 上 `./build.sh` 只用来验证打包流程（产物是 Linux 可执行文件，不是 exe）。

**exe 怎么工作**：双击后启动器在本机起内置服务（默认 127.0.0.1:8765），轮询 `/api/stats` 直到服务就绪，再打开应用窗口——优先 pywebview 原生窗口（用系统 WebView2），不可用时自动打开默认浏览器到应用页。关闭窗口即退出；浏览器模式下关闭控制台/Ctrl+C 退出。数据（`data\`）和可选的 `config.env`（格式同 `config.example.env`）放在 exe 同目录。若端口上已有实例在运行，则直接打开它。

**Ollama 必须单独安装并运行**（不打进包里）：先在 Windows 装 Ollama（https://ollama.com/download）并启动，再执行 `ollama pull bge-m3`，然后才打开 exe。Ollama 未运行时页面顶部会提示，搜索退化为关键词，导入会报错。
