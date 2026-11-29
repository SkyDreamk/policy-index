# 政策文件索引库 v2

本机运行的政策文件索引库：导入 PDF / DOCX / TXT / MD，**自动判断文件类型（六类）并按类型分规则切分**，用自然语言或关键词检索，返回政策**原文**并标明类型、来源文件、文号、条款号、原文位置；并提供 **AI 问答**（本地 Ollama 的 Qwen 无审查版，只依据召回的政策块，逐条标出处，没有答案就说找不到）。不调用任何云端模型、不使用任何 API Key；文档和向量都留在本机。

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

**AI 问答模型（v2 新增，仅问答用，导入/搜索不需要）**：

```bash
ollama pull huihui_ai/qwen2.5-abliterate:3b     # Qwen 无审查版（abliterated），约 1.9 GB，首选
# 若上面拉取失败，改用本地 DeepSeek 作备用（同样只在本机 Ollama 运行）：
ollama pull deepseek-r1:1.5b
```

应用自动选用第一个已拉取的候选（顺序见 `app/config.py` 的 `QA_MODEL_CANDIDATES`：Qwen 3b → Qwen 7b → DeepSeek 1.5b → 7b），或用 `POLICY_INDEX_QA_MODEL` 指定。机器内存够（≥16 GB）时建议用 `huihui_ai/qwen2.5-abliterate:7b`，判断“有没有答案”更稳。页面顶部会提示问答模型是否就绪。

## 3. 配置

环境变量，可写进 `config.env`（参考 `config.example.env`，`run.sh` 会自动加载）：

| 变量 | 默认 | 说明 |
|---|---|---|
| `POLICY_INDEX_DATA` | `./data` | 数据目录（原文副本、SQLite 库） |
| `POLICY_INDEX_DB_URL` | GitHub Release `latest/download/index.sqlite3` | 一键下载数据库的地址（只认配置，页面不能改） |
| `POLICY_INDEX_DB_SHA_URL` | `<DB_URL>.sha256` | 校验文件，纯文本，第一字段为 sha256 |
| `POLICY_INDEX_HOST` / `POLICY_INDEX_PORT` | `127.0.0.1` / `8765` | 监听地址 |
| `OLLAMA_URL` | `http://127.0.0.1:11434` | 本机 Ollama 地址 |
| `POLICY_INDEX_EMBED_MODEL` | `bge-m3` | embedding 模型名（默认值；页面“模型设置”里选过则以页面为准） |
| `POLICY_INDEX_QA_MODEL` | 空（自动选） | 指定问答模型的完整 Ollama 名（默认值；页面选过则以页面为准） |
| `POLICY_INDEX_QA_TOP_CHUNKS` / `POLICY_INDEX_QA_TIMEOUT` | `6` / `600` | 问答召回块数 / 单次生成超时秒 |
| `POLICY_INDEX_TOP_K` | `10` | 默认返回条数 |
| `POLICY_INDEX_MIN_SIMILARITY` | `0.35` | 向量路候选的最低余弦相似度 |
| `POLICY_INDEX_MAX_CHUNK_CHARS` / `POLICY_INDEX_CHUNK_OVERLAP` | `900` / `60` | 超长条款的切分长度与重叠 |

**页面自选模型**：页面顶部“模型设置”有两个下拉框（问答模型、向量模型），选项是本机 Ollama 已安装的模型（现查 `/api/tags`）。选择结果存在数据库的 `settings` 表里，优先级：页面设置 > config.env 环境变量 > 代码默认；config.env 里的值只作默认值，不用改、也不用重启应用。
- 换问答模型：选完即生效，不影响已导数据。
- 换向量模型：向量按模型计算，换后旧向量失效，所以页面会先弹确认框，确认后用库里已存的 chunk 文本对全部文件重新向量化（不用重新上传），显示进度。期间搜索与问答返回 503、导入返回 409；重算全部成功后才切换设置，失败则保持旧模型和旧向量不变。
- 接口：`GET /api/models`、`GET/POST /api/settings/models`（选未安装的模型返回 400）。

更换 embedding 模型：在 `app/embedder.py` 实现同接口的类（`embed(texts)`、`check()`）并在 `get_embedder` 注册；**换模型后须重建索引**（向量不通用；用页面“模型设置”切换时会自动重建）。

### 页面自选模型与环境检查（v2.2）

- 问答模型、向量模型可直接在主页“模型设置”里选，页面设置优先于配置文件。
- 其下“环境检查”卡片启动即自检 7 项：应用服务、数据库、Ollama、bge-m3、问答模型、备用向量模型（可选）、磁盘空间（<8GB 黄色提示）。必需项全绿显示“全部正常”，否则显示“X 项需要处理”，并在对应行给出按钮：
  - **下载数据库**：从配置的地址下载整库并替换（旧库备份为 `data/index.sqlite3.bak`），校验 `.sha256` 通过才替换，无需重启；
  - **拉取模型**：经本机 Ollama 拉取 bge-m3 / qwen3-embedding:0.6b / 问答模型，显示进度（仅限白名单内模型）；
  - **下载 Ollama**：只打开下载页，Ollama 本体需自行安装。
- 不下载数据库也能用：无库时应用照常启动，用自带的“导入”功能自建索引即可。
- 导入时除文件 hash 去重外，同标题（忽略标点/空白/全角/大小写）、同类型的文件按年份比较：新版替换旧版，旧版被跳过；文号相同或年份相同/缺失时只按 hash 判断。
- 发布前审计：`.venv/bin/python scripts/audit-db-versions.py data/index.sqlite3`，列出同名多版本（只报告，不改库）。

## 4. 导入文件

网页「导入」页：
- **上传**：选一个或多个 PDF/DOCX/TXT/MD，点“开始导入”，页面显示进度和结果（每个文件的类型、成功 X 个文件、Y 个块，以及本次各类型的文件数与块数）。
- **文件夹批量**：填本机文件夹绝对路径（可含子文件夹）。
- **判重**：按文件 SHA-256。重复导入同一文件会提示并跳过；勾选“重新导入”则覆盖旧索引（手动补填过的元数据会保留）。
- **元数据**：自动从文件头提取文号、发文单位、发文日期、标题，提不到的留空；在「文档管理」页点“编辑元数据”手动补填（不需要重新向量化）。
- 只支持有文本层的 PDF/Word，扫描件（无 OCR）会报“未提取到文本”。

### 文件类型与切分规则（v2）

导入时按**内容特征**（不看文件名）判断类型，存入 `documents.doc_type` / `chunks.doc_type`，导入结果里标出类型；无法明确归类的按 `notice`。

| 类型 | 判断依据 | 切分规则 |
|---|---|---|
| `law` 法条法规 | 有“第X条”结构，标题为“…法/法律/法规”（或首条“制定本法”） | 一条一块，块首保留条款编号；条款 >900 字按句断开，续块以“第X条（续）”开头，重叠 60 字 |
| `policy` 政策条例 | 有“第X条”结构，标题为“…条例/规定/决定/意见…”（有条款结构但无类型词时也归此类） | 同上 |
| `measure` 管理办法 | 有“第X条”结构，标题为“…办法/细则/规则” | 同上 |
| `notice` 通知文件 | 其余（默认）；通知、通告、函等成段公文 | 按“一、/第X章”段落切；前言并入第一段、落款并入末段；无小标题则按段落打包（约 600 字）；过长按句断开 |
| `interp` 司法解释 | 有 ≥2 个“第X条”，且文件头部（前 12 行）含“最高人民法院/最高人民检察院/司法解释/法释” | 一条一块；超长条款按句断开，条款编号保留在每一块开头 |
| `table` 表格 | ≥3 行以“|”分隔（DOCX 表格自动转成此形式）且占多数 | 一行一块，渲染成“字段名：值；…”，同一行字段不拆；超宽行按字段分组，每组带项目名；块元数据（`chunks.meta`）记项目名与价格项 |

已有的 v1 数据升级时全部标为 `notice`，**不重新切分、不重新向量化**；只有新导入、或在「文档管理」点“重新切分”的文件才走新规则（重新切分会重新向量化，可手动指定类型，留空则按内容判断）。

## 5. 使用

- **搜索**：输入问题或关键词，混合检索（语义向量 + FTS5 关键词，RRF 合并）取 Top 10。每条显示条款原文片段（命中词高亮）、来源文件、文号、条款号、发文单位、发文日期、相似度、原文位置（页码/块序号/字符区间），可“展开上下文”看前后各 2 条，也可下载原文件。
- **类型显示与筛选**：每条结果标出类型（法条法规/政策条例/管理办法/通知文件/司法解释/表格）；搜索框旁的下拉可筛选类型（默认全部）。排序逻辑不变。
- **AI 问答**：输入问题，点搜索框旁的“AI 问答”（可同时选类型范围）。流程：混合检索召回相关块（按类型加权：法条法规/政策条例/管理办法/通知文件/司法解释一律 ×1.0；表格仅当问题含该行项目名/价格项时 ×1.5、否则 ×0.6）→ 本地模型只能从这些块里挑出回答问题的原文句子 → 程序拼成“根据《文件标题》第X条：原文句子”逐条列出。每条出处点击可跳到下方对应的召回块。没有依据时固定回答“根据现有政策文件找不到相关规定。”。问答不写库。
  - 防编造机制（程序侧强制，不靠模型自觉）：①结论文字一律用原文逐字句子，不用模型改写（改写会把“方可”变成“即可”）；②引文在召回块里找不到则丢弃，出处以实际包含该引文的块为准；③引文与问题缺少共同关键词则丢弃；④再由同一本地模型复核“是否直接回答了问题”；⑤全部被丢弃就回答“找不到”。
  - 局限：3B 小模型的“是否答到点上”判断不完美，找不到答案的问题偶尔仍可能列出主题相关但没回答问题的原文句子，换 7B 模型更稳；CPU 上单次问答约 1–2 分钟。
- **文档管理**：列表（标题、文号、导入时间、类型、块数），可“重新切分”（重新判断/指定类型并重新向量化）、可删除（连同块、向量、FTS 行、原文副本）；右上角显示文件数与块总数。

## 6. 目录结构

```
run.sh  requirements.txt  config.example.env  README.md
app/
  main.py       FastAPI 路由
  config.py     配置
  embedder.py   Ollama embedding 提供方（可替换）
  parsers.py    PDF(PyMuPDF) / DOCX(python-docx) / TXT·MD 解析
  metadata.py   文号/发文单位/日期/标题提取
  doctype.py    六类文件类型识别（内容特征，默认 notice）
  chunker.py    按类型分规则切块（条款 / 段落 / 问答对 / 表格行）
  qa.py         AI 问答：类型加权召回 + 本地模型挑引文 + 出处校验
  db.py         SQLite 表结构 + FTS5
  importer.py   导入流水线与后台任务
  search.py     混合检索、高亮、上下文
  static/index.html  前端
tests/
  make_fixtures.py  生成 6 个测试文件（每类 1 份，PDF/DOCX/TXT，内容为虚构）
  acceptance.py     验收脚本（使用临时数据目录，不动 ./data）
  legacy_check.py   v1 旧库升级前后检索结果对比（在旧库副本上跑）
data/               运行后生成：index.sqlite3、docs/（原文副本）
```

## 7. 技术说明

- 存储：SQLite。`documents`、`chunks`（向量以 float32 BLOB 存储，导入时已归一化，检索时 numpy 内积）、FTS5 虚表 `chunks_fts`（rowid = chunks.id）。`chunks` 比任务单多了 `seq`（文内顺序，用于取上下文）、`char_start/char_end`（原文位置）；`documents` 多了 `stored_name`。v2 新增 `documents.doc_type`、`chunks.doc_type`、`chunks.meta`（旧库启动时自动 `ALTER TABLE` 加列，默认 `notice`）。
- 中文 FTS：中文无空格，FTS 表里每个汉字以空格隔开，查询时拆成二字短语（bigram）做 OR，用 bm25 排序；高亮在 Python 端完成。
- 验收：`.venv/bin/python -W ignore tests/acceptance.py`（需要 Ollama、bge-m3 与问答模型在线；含 3 次本地问答，约 5–8 分钟）。

## 8. 封装成独立软件（Windows exe）

用 PyInstaller 把应用 + 启动器（`launcher.py`）打成单个 `policy-index.exe`，双击即用。

**在 Windows 上打包**（需已装 Python 3.12，一次即可）：

```bat
build.bat
```

产物 `dist\policy-index.exe`。也可以不在本机打：把仓库放到 GitHub，在 Actions 里运行 `build-windows` 工作流（`.github/workflows/build-windows.yml`，windows-latest），从 artifact `policy-index-windows` 下载 exe。Linux 上 `./build.sh` 只用来验证打包流程（产物是 Linux 可执行文件，不是 exe）。

**exe 怎么工作**：双击后启动器在本机起内置服务（默认 127.0.0.1:8765），轮询 `/api/stats` 直到服务就绪，再打开应用窗口——优先 pywebview 原生窗口（用系统 WebView2），不可用时自动打开默认浏览器到应用页。关闭窗口即退出；浏览器模式下关闭控制台/Ctrl+C 退出。数据（`data\`）和可选的 `config.env`（格式同 `config.example.env`）放在 exe 同目录。若端口上已有实例在运行，则直接打开它。

**Ollama 必须单独安装并运行**（不打进包里）：先在 Windows 装 Ollama（https://ollama.com/download）并启动，再执行 `ollama pull bge-m3`，然后才打开 exe。Ollama 未运行时页面顶部会提示，搜索退化为关键词，导入会报错。

**数据库下载**：环境检查区的“下载数据库”默认从 `https://github.com/SkyDreamk/policy-index/releases/latest/download/index.sqlite3` 下载，并先取同目录 `index.sqlite3.sha256`，边下边算 sha256，不一致则拒绝、旧库不动；取不到 `.sha256` 时退化为只核对 Content-Length。**分片**：库文件 273MB 超过单文件上传上限，release 里改传分片 `index.sqlite3.part1`、`part2`…（每片 90MB），程序按顺序下载各片拼成整库再校验；没有分片的 release 自动走回单文件。发布 release 时请同时上传各分片和 `.sha256`（`split -b 90000000 -d -a 1 --numeric-suffixes=1 index.sqlite3 index.sqlite3.part`；`sha256sum index.sqlite3 > index.sqlite3.sha256`）。
