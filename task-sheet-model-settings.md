# 任务单：页面自适应模型配置

## 目标

把模型选择从 config.env 改成页面自选。页面新增“模型设置”区，两个下拉框（问答模型、向量模型），选项是本机 Ollama 已安装的模型（调 `/api/tags` 现查）。选完即生效，不用改配置文件、不用重启应用。

## 现状（已核实的代码事实）

- 问答模型：`app/qa.py` 的 `pick_model()` 每次提问时现查 `/api/tags`，按 `config.QA_MODEL`（环境变量 `POLICY_INDEX_QA_MODEL`，可为空）或 `QA_MODEL_CANDIDATES`（Qwen 3b → Qwen 7b → DeepSeek 1.5b → 7b）挑第一个已拉取的；`_chat(model, ...)` 按传入的模型名调用。
- 向量模型：`app/embedder.py` 的 `get_embedder()` 是单例，用 `config.EMBED_MODEL`（环境变量 `POLICY_INDEX_EMBED_MODEL`，默认 bge-m3）创建；导入时向量化 chunk、搜索时向量化查询都走它。
- 数据库：`app/db.py`，`CREATE TABLE IF NOT EXISTS documents / chunks`，SQLite。
- 前端：单页 `app/static/index.html`，由 `/` 返回；后端 FastAPI，`app/main.py`；任务系统：`POST /api/import-folder` 返回 job id，`GET /api/jobs/{jid}` 轮询。
- 健康接口：`GET /api/health` 返回向量模型名与问答状态（`qa.qa_status()`）。

## 已定方案（不留开放问题）

### 1. 存储：数据库 settings 表，不动 config.env

- 新增表 `settings (key TEXT PRIMARY KEY, value TEXT)`，`CREATE TABLE IF NOT EXISTS`，与现有表同文件同库。
- 两个键：`qa_model`、`embed_model`。值为空（无记录）时回落到 config.env / 代码默认值（问答：`QA_MODEL` 环境变量→候选列表；向量：`EMBED_MODEL`，默认 bge-m3）。
- config.env 里的值继续作为默认值，优先级：数据库设置 > 环境变量 > 代码默认。

### 2. 问答模型：运行时设置，立即生效

- `pick_model()` 改为先读数据库 `qa_model`（若有值且已安装则用它）；否则沿用现有逻辑（环境变量→候选列表）。
- 换问答模型不需要重启、不需要重建索引、不影响已导数据。

### 3. 向量模型：换模型必须重建索引

- 向量是按模型算的，换模型后旧向量失效。切换向量模型时，页面先弹确认框，写明“将对全部已导入文件重新向量化（直接用库里已存的 chunk 文本重算，不用重新上传文件），期间搜索与问答暂停，导入暂不可用”。
- 确认后，后端启动重建索引任务（复用现有 job 系统：`POST /api/reindex` 返回 job id，`GET /api/jobs/{jid}` 轮询），逐批用新模型重算全部 chunk 的向量并写回数据库；重算完成后再把 `embed_model` 设置值切到新模型，并重建 `get_embedder()` 单例（加一个 `reset_embedder()`，下次调用时按新设置创建）。
- 重建索引期间：`/api/search` 与 `/api/ask` 返回 503 并附中文提示“正在重建索引，请稍候”；`/api/import` 与 `/api/import-folder` 返回 409 同样提示。重建失败时设置值保持旧模型不变，job 汇总里写明失败原因，已重算的 chunk 保持新向量（下次重建会继续覆盖，不会混用——因为搜索在重建期间是关闭的）。

### 4. 新增接口

- `GET /api/models`：返回本机 Ollama `/api/tags` 的模型名列表（去重、按名字排序），以及当前选中的问答模型与向量模型。
- `GET /api/settings/models`：返回 `{qa_model, embed_model, qa_model_source, embed_model_source}`（source 标明来自“页面设置”还是“配置文件默认值”），以及问答就绪状态（复用 `qa_status()`）。
- `POST /api/settings/models`：入参 `{qa_model?, embed_model?}`（至少一个）。先调 `/api/tags` 校验传入的模型名确实已安装，未安装返回 400 并附中文提示。只改问答模型时立即生效并返回当前设置；改向量模型且与当前值不同时，按第 3 条启动重建索引任务，返回 job id；改向量模型但与当前值相同时直接返回成功、不启动任务。

### 5. 页面

- 在 `app/static/index.html` 顶部状态区附近新增“模型设置”区：两个下拉框（问答模型、向量模型），选项来自 `GET /api/models`；下方一行状态文字，显示当前生效的模型与问答就绪情况（问答模型未拉取时显示中文提示）。
- 问答模型下拉框改动后直接保存（调 `POST /api/settings/models`），成功后状态行更新。
- 向量模型下拉框改动后先弹确认框（文案见第 3 条），确认后提交并显示重建进度（轮询 job），进度完成前搜索框与问答框置灰并显示“正在重建索引”。
- `GET /api/health` 返回的模型名改为当前生效值（数据库设置优先），不再只返回 config 值。

### 6. 验收

- 现有 `tests/acceptance.py` 必须全过（`.venv/bin/python -W ignore tests/acceptance.py`）。
- 新验收（用测试数据验证，不动真实数据）：
  a. 在页面上切换问答模型，提一个问题，确认回答走的是新选的模型（看后端日志或 `/api/settings/models` 返回的生效值）。
  b. 切换向量模型，确认弹出确认框、重建任务跑完、搜索在重建后仍能召回，设置在应用重启后仍保留。
  c. 传入一个未安装的模型名，确认返回 400 中文提示且设置不变。
  d. 切换向量模型到相同值，确认不启动重建任务。

## 范围

- 只做本任务单的功能。不改切分、分类、问答逻辑、导入流程、打包配置。
- 不改 `config.example.env` 以外的文档；`README.md` 的模型配置一节同步更新（说明页面可自选、config.env 作默认值、换向量模型会重建索引）。

## 重要约束（正在进行的导入，不要打断）

- **本机 `~/workspace/policy-index/` 的应用正在 8765 端口运行，另有导入任务在跑。不要 kill、不要重启这个应用进程，不要对 `~/workspace/policy-index/data/`（真实索引库）做任何操作。**
- 开发与验收一律用应用的独立副本：复制一份代码到临时目录，用独立的数据目录与不同端口（例如 8766）启动，导入少量测试文件做验证。验收通过后只提交代码改动，不启动、不部署真实应用。
- 不要提及任何地理位置信息。
