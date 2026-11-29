# 任务单：政策索引库 v2.2 — 程序内环境检查与一键下载（数据库 + Ollama 模型）

## 0. 目标
- 主页新增常驻“环境检查”区：启动即自检，全部必需项正常时显示全绿。
- 一键下载：数据库（整库文件）与 Ollama 模型（bge-m3 / qwen3-embedding:0.6b / 问答模型），带进度与校验。
- 不下载也能用：无数据库时应用照常启动，用户用现有导入功能自建索引。

## 1. 已定口径（不讨论，直接按此实现）
1. 位置：主页新增“设置”页签（导航：搜索 / 导入 / 文档管理 / 设置），模型设置卡片（#msbox）与环境检查卡片（#envbox）都放在设置页签内；搜索页只留搜索框与结果区。**纠正（2026-11-28 用户截图指出）**：原定“不新增页签、所有 Tab 下都可见”是错的——功能模块堆在搜索页上方把搜索压到底部，主次颠倒；已改为独立页签。页签切换沿用现有通用 JS（按 data-t 切 .tab），无需新逻辑。
2. 名称：产品名统一为“政策文件索引库”，不带“本地”二字（2026-11-28 用户定）。改动点：index.html 的 <title> 与 <h1>、main.py 的 FastAPI title、launcher.py 的窗口标题、README.md 标题；历史报告文件（eno-review/impl-report）是 dated 记录，不改。
2. 检查项（7 项，顺序固定）：
   1. 应用服务 — 能调通本接口即正常，detail 显示库统计（文件 X 个 · 块 Y 个）。
   2. 数据库 — DB 文件存在且 documents > 0。不存在或 0 文档 → fail，detail 写“未下载数据库，可下载官方库或自行导入文件建库”，action 为下载数据库。
   3. Ollama 服务 — GET OLLAMA_URL/api/tags 返回 200 视为 ok；连不上 → fail，detail 写“未检测到 Ollama”，action 为打开 https://ollama.com/download（新窗口）。
   4. 向量模型 bge-m3 — 在已装模型列表中 → ok；否则 fail，action 为拉取 bge-m3。detail 注明“与官方库向量配对，必须装”。
   5. 问答模型 — 取当前生效问答模型（models.qa_model() 的返回值）；已装 → ok，detail 显示模型名；未装 → fail，action 为拉取该模型。
   6. 备用向量模型 qwen3-embedding:0.6b — 可选项：已装 → ok；未装 → 状态 optional（灰色，文案“未安装（可选）”），不计入全绿判定，不标红。
   7. 磁盘空间 — DATA_DIR 所在磁盘剩余空间：≥ 8GB → ok；< 8GB → warn（黄色，文案“剩余空间不足 8GB，下载数据库与模型可能不够用”），不标红、不阻塞。
   全绿判定：全部 required 项（1–5）为 ok 即 overall ok；warn 不影响全绿；否则 overall 为 issues，并显示未通过项数。
3. 下载数据库：
   - 接口 POST /api/setup/download-db → {job_id, total: 1}；复用 importer.JOBS 与 _pool，GET /api/jobs/{jid} 轮询不变。
   - 地址只认配置：config.POLICY_INDEX_DB_URL，默认 https://github.com/SkyDreamk/policy-index/releases/latest/download/index.sqlite3；不接受前端传任意 URL。
   - 校验文件：POLICY_INDEX_DB_SHA_URL，默认同目录 index.sqlite3.sha256；先下载 .sha256（纯文本，第一字段为 hex），再流式下载 DB 到 DATA_DIR/tmp/index.sqlite3.download，边下边算 sha256；下完比对：不一致 → job 失败，删除临时文件，旧库不动；.sha256 取不到时退化为只比 Content-Length（取不到长度则只记 warn，不阻塞）。
   - **分片下载（2026-11-28 v2.0.1 补丁）**：库文件 273MB，浏览器文件传入有大小上限（96MB 能传、273MB 被拒），无法直接上传整库到 release。改成分片：release 传 `index.sqlite3.part1`、`part2`…（每片 90MB，`split -b 90000000`），下载时先试 `.part1`，有则按顺序续下各片、遇到 404 即止，拼成整库再做 sha256 校验；`.part1` 就 404 的 release 自动走回单文件整库下载（向后兼容）。
   - 替换：校验通过后，若旧库存在，先把它移到 index.sqlite3.bak（覆盖已有的 .bak）；再把临时文件原子移到 DB_PATH。db.connect() 每次调用新建连接，替换后无需重开连接、无需重启应用。
   - 互斥：重建索引进行中时后端 _no_rebuild(409) 拒绝；已有 setup job 在跑时再调返回 409。
   - job 的 files[0]：{name: "index.sqlite3", status: imported|failed, message, chunks: 导入后块数，stage}；summary：{ok, documents, chunks, replaced_old: true|false}。完成后前端刷新 stats/health/loadModels。
4. 拉取模型：
   - 接口 POST /api/setup/pull-model {model} → {job_id}；同样复用 JOBS/_pool。
   - 白名单（其它一律 400）：bge-m3、qwen3-embedding:0.6b、huihui_ai/qwen2.5-abliterate:3b、huihui_ai/qwen2.5-abliterate:7b、deepseek-r1:1.5b、deepseek-r1:7b。
   - 后端向 OLLAMA_URL/api/pull POST {name: model, stream: true}，把 stream 进度写进 job（done/total 用字节数，stage 显示百分比）；Ollama 不可达 → job 失败并写明原因。
   - 完成后刷新模型设置区（loadModels）。
5. Ollama 本体不自动安装、不自动下载安装包；只给链接与文字指引。
6. 不下载就自建：DB 不存在时应用照常启动、搜索返回空、问答提示无数据；现有导入流程不动。
7. 下载是整库替换（备份旧库），不做合并。
8. 导入时去重（新规则，与 hash 去重并存）：
   - 现有 hash 去重保留（sha256 相同 → duplicate 跳过）。
   - 新增标题+类型匹配：在 import_one 内、hash 检查之后做。归一化标题：去首尾空白、全角转半角、去全部空白与标点（，。、；：·（）《》""''「」『』-—_/. 等），英文部分转小写。匹配键 = 归一化标题 + doc_type。doc_type 取 extract_metadata 后的判定类型（与入库类型一致）。
   - 年份提取（按优先级，取到即停）：issue_date 的年份 → 文号 doc_no 中 〔YYYY〕 的年份 → 标题中第一个 4 位年份（19xx/20xx，限 1900–2099）。都取不到 → 年份为 None。
   - 比较规则（只在匹配键相同且双方都有年份时才比较新旧）：
     * 新文件年份 > 已有 → 替换：删除已有 doc 行及其全部 chunks，并删除 data/docs 下该 doc 的存档副本；再正常导入新文件；job 的该文件 entry message 写“已替换旧版《标题》（YYYY）”，并在 summary 增加 replaced 计数。
     * 新文件年份 < 已有 → 跳过，entry status 为 duplicate，message 写“已有更新版本《标题》（YYYY），已跳过”；summary duplicates 计数照常。
     * 年份相等或任一方无年份 → 走原 hash 规则（相同跳过、不同则都保留）。
     * 文号完全相同（含年份，如 自然资发〔2025〕10号）→ 视为同一文件，只走 hash 规则，不比较新旧。
   - overwrite=true 时：hash 相同仍重导（rechunk 依赖此行为，见 §6；原“hash 相同仍跳过”写法与 rechunk 冲突，已按现有行为纠正）；年份规则在此之上照常执行（新版替换旧版）。
   - 同一标题在库里有多条时：取年份最大的那条比较；替换时只删被比下去的那一条（若多条同名旧版，删掉所有年份小于新文件的）。
9. 发布前审计（发 release 之前做，不在本任务代码里，由 eno 执行；但需提供脚本）：对要发布的 DB 跑标题+年份审计，列出同名多版本清单，只留最新版。脚本放 scripts/audit-db-versions.py，输入 DB 路径，输出每组同名标题的年份与 doc_id、建议保留项。验收时用当前 data/index.sqlite3 跑一遍，把结果附在报告里（只报告、不自动删库——删之前 eno 复核）。
10. 安全：下载地址只认配置；不接受前端传 URL；替换前必须校验通过；一次只跑一个 setup job；重建期间拒绝（409）。

## 2. API 契约
- GET /api/setup/status → {overall: "ok"|"issues", checks: [{id, name, required: bool, status: "ok"|"fail"|"optional"|"warn", detail: str, action: null|{kind: "download-db"|"pull-model"|"open-url", model?: str, url?: str}}]}
- POST /api/setup/download-db → {job_id, total: 1}；失败时 job status 为 done 且 files[0].status 为 failed（不是 HTTP 500 挂起）。
- POST /api/setup/pull-model {model} → {job_id}；model 不在白名单 → 400。
- GET /api/jobs/{jid} 不变。
- GET /api/health 不变；/api/settings/models 不变。

## 3. 前端（app/static/index.html，164 行单页，沿用现有写法）
- #msbox 下新增 #envbox 卡片：标题“环境检查”+“重新检测”按钮+总体横幅（全绿时绿底“全部正常”，否则红字“X 项需要处理”）。
- 每项一行：状态点（● 绿/红/灰/黄）+ 名称 + detail + 操作按钮（下载数据库 / 拉取模型 / 下载 Ollama）。
- JS：loadEnv() 页面加载即跑；下载/拉取复用现有 poll(id)（800ms 轮询 /api/jobs）；完成后调 stats()/health()/loadModels() 刷新；下载数据库前 confirm 提示“将替换当前数据库（旧库备份为 index.sqlite3.bak），确定下载吗？”。
- 沿用现有样式变量与 .ok/.bad/.warn/.card；不引入新框架、不改动其它 Tab。

## 4. 配置与文档
- config.py 新增 POLICY_INDEX_DB_URL / POLICY_INDEX_DB_SHA_URL（默认 latest/download pattern）；config.example.env 同步加两行注释。
- README.md：模型配置一节补充页面自选与环境检查区用法；打包一节补充数据库下载地址默认值与 .sha256 校验。

## 5. 测试（新文件 tests/test_setup.py；复用 tests/make_fixtures.py 的 fixture 做法，不碰 data/ 真库）
- status：Ollama 宕机时 checks 正确（ollama fail、模型 fail、DB 按实际）；全量正常时 overall ok。
- download-db：本地起一个微型 HTTP 服务提供 fixture DB + .sha256，下载成功且替换生效；sha 不匹配时拒绝、旧库原样；URL 不可达时 job 失败不挂起。
- pull-model：白名单外模型 400；Ollama 宕机时 job 失败并写明原因（mock urllib）。
- 去重：同标题不同年份（新换旧、旧跳过、文号相同只走 hash、年份相等走 hash、归一化标题大小写/标点）各一个用例；年份提取单测（issue_date / 文号 / 标题 / 无年份）。
- 回归：tests/acceptance.py 必须全绿；新增测试全部通过。

## 6. 不做
- Ollama 本体自动安装；DB 合并；多库切换；改动导入/搜索/问答现有流程；动 data/ 真实数据；重启线上应用（8765 仍跑旧代码，改完由 eno 重启验收）；推送 GitHub（只改本地文件）。

## 7. 验收标准
- 上面第 5 节测试全过 + acceptance 全绿。
- 浏览器实测：页面环境检查区渲染正常；模拟缺模型时按钮出现、拉取后变绿；下载数据库按钮在未配置地址时显示“未配置下载地址”（默认地址已配则不出现此态）。
- 审计脚本在当前 data/index.sqlite3 上跑通并输出清单（只报告）。
