任务：把政策索引库（policy-index）的六类文档分类改一版。只改 /home/hatch/workspace/policy-index 这棵树，不要动别的项目，不要部署、不要发版。

已定口径（用户 2026-11-26 定，不用再问）：
六类改成：法条法规（law）、政策条例（policy）、管理办法（measure）、通知文件（notice）、司法解释（interp，按条切分）、表格（table）。原第六类“政策解答”（code 为 qa，一问一答对切分）废止，不再存在。
问答召回权重：五个正文类（law、policy、measure、notice、interp）权重相等，表格只按字段精确匹配。

要改的文件（先读透再动手）：
1. app/doctype.py：DOC_TYPES 元组把 qa 换成 interp；TYPE_LABELS 里 qa“政策解答”换成 interp“司法解释”；classify() 里两处 return "qa" 的问答检测分支删掉，改为司法解释检测——按内容特征识别，发行/标题含最高人民法院、最高人民检察院、司法解释、法释字样的、且有第 X 条结构的，判为 interp。注意：司法解释有第 X 条结构，走条切分。
2. app/chunker.py：模块 docstring 里 qa 那行删掉、加上 interp 按条切分；删掉 _chunk_qa 函数；chunk_document 里删掉 qa 分支，interp 并进条切分那一路（与 law、policy、measure 同走 _chunk_clauses）。_paragraphs 里 Q_MARK_RE、A_MARK_RE、NUM_Q_RE 三个问答正则只在 qa 场景用得上，确认无用后一并清理，确认有用就保留并在注释里写明为什么。
3. app/qa.py：第 21 行注释与第 22 行 TYPE_WEIGHT：删掉 qa 的 1.3 加权，五个正文类一律 1.0；表格的字段精确匹配逻辑不动。
4. tests/acceptance.py：第 60 行期望分类表里“林地使用政策解答.docx”: "qa" 必须改掉（该文件不再是 qa，改成它在新规则下实际应得的类型，或换成一个司法解释的 fixture）；第 134 行引用该文件的问答用例同步改。验收测试必须全过才算完。

约束：
不要动问答模型本身（那是另一个待定决策，不在这次任务里）。
不要改数据库里已有文件的 doc_type（v1 旧文件保持 notice，不重切、不重向量化）。
不要提及任何地理位置信息。
改完跑一遍验收测试（tests/acceptance.py，需要 Ollama 与 bge-m3 在跑；如果环境没起，先按 run.sh 与 README 把 Ollama 与应用拉起来再跑。注意：VM 重启会清掉 Ollama 二进制，模型还在 ~/.ollama 里；二进制恢复用 tar -I zstd -xf /home/hatch/ollama-linux-amd64.tar.zst -C /usr/local（注意是 -I zstd 不是 -xzf），再手动起 ollama serve（带代理环境变量，systemd 服务没有出口代理、不要用它），然后进 ~/workspace/policy-index 跑 ./run.sh）。汇报改了哪些文件、分类规则现在怎么判、验收结果。
