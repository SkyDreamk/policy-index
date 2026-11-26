# 实现报告：本地政策文件索引库 v1

## 做了什么
按 `task-sheet-policy-index-v1.md` 实现了本地 Web 应用（FastAPI + SQLite/FTS5 + 本机 Ollama bge-m3）：导入（上传/文件夹，hash 判重，重新导入）、混合检索（向量 + FTS5，RRF 合并，Top 10）、溯源（文件/文号/条款号/页码/字符区间）、上下文展开、文档管理（列表、删除、元数据补填）、库统计、元数据自动提取。只返回原文，无生成。

## 环境动作
- VM 上原无 Ollama：装了 zstd（apt）和 Ollama 0.40.18（官方脚本），拉取了 `bge-m3`（1.2 GB）。
- 安装脚本启用的 systemd 服务我已停用并 disable：该服务进程没有出口代理，拉模型失败；我改为手动 `ollama serve`（环境变量里带代理，仅在进程内，未落盘）。**所以 VM 重启后需手动重新 `ollama serve`**，或在 README 说明下自行重新 enable 服务（enable 后若要联网拉新模型仍需代理）。已拉的模型在本地，不影响使用。
- 项目依赖在 `~/workspace/policy-index/.venv`。

## 文件
`run.sh`、`requirements.txt`、`config.example.env`、`README.md`、`app/{main,config,embedder,parsers,metadata,chunker,db,importer,search}.py`、`app/static/index.html`、`tests/make_fixtures.py`、`tests/acceptance.py`、`impl-report-v1.md`。

## 验收结果（`tests/acceptance.py`，临时数据目录，17/17 通过）
| 任务单项 | 结果 |
|---|---|
| 1 单命令启动、浏览器能开搜索页 | 通过。`./run.sh` 启动后 `/` 返回 200，监听 127.0.0.1:8765，`/api/health` 显示 bge-m3 就绪 |
| 2 导入 3 文件（PDF+DOCX+TXT），统计正确，重复有提示 | 通过：3 文件 / 15 块，统计与各文档块数之和一致；重复导入返回“已导入…未重复建索引”，统计不变；“重新导入”覆盖后统计不变 |
| 3 自然语言“林地征占用审批条件” | 通过：第 1 名即林地管理办法.pdf 第十一条（审批条件），带文号 测试政发〔2023〕15号、条款号、第 2 页、字符区间；返回文本与源文件逐字一致 |
| 4 关键词走 FTS5 | 通过：“公益林”FTS5 单独命中第十二条，结果标注“关键词” |
| 5 删除后不再出现 | 通过：删除 PDF 后两种搜索都不再出现其条款，条款/向量/FTS 行均清除（文件 2、块 8） |
| 6 无云端、无 Key | 通过：代码中无外部 URL（仅 localhost），无 Key 字样；embedding 只调 127.0.0.1:11434 |

## 已知局限 / 说明
- 测试文件是我虚构的样例（标注“测试样例”），不是真实法规；真实扫描件无 OCR，会报错。
- 只用 3 个小文件验证；真实大批量文件的元数据提取（发文单位、标题）和 PDF 断行合并规则可能需要按实际样本调整，提不准时可在界面手改。
- 向量检索对所有条款做内存内积，几万块以内无压力。
- 浏览器界面未做真机/截图验收，只验证了 API 与页面可打开；前端交互建议 eno 点一遍。
