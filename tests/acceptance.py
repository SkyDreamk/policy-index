"""Acceptance test against a throw-away data dir (does not touch ./data).
Needs local Ollama + bge-m3 (+ a Qwen/DeepSeek model for the Q&A part).
Run: .venv/bin/python -W ignore tests/acceptance.py"""
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp(prefix="pi-accept-"))
os.environ["POLICY_INDEX_DATA"] = str(tmp / "data")
sys.path.insert(0, str(ROOT))
subprocess.run([sys.executable, str(ROOT / "tests/make_fixtures.py"), str(tmp / "fx")], check=True, capture_output=True)

# record every outgoing socket connection: the whole run must only talk to localhost
_connects = []
_orig_connect = socket.socket.connect


def _spy(self, addr):
    _connects.append(addr)
    return _orig_connect(self, addr)


socket.socket.connect = _spy

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print(("PASS" if cond else "FAIL"), name, detail)


def wait(c, jid):
    while True:
        j = c.get(f"/api/jobs/{jid}").json()
        if j["status"] == "done":
            return j
        time.sleep(0.3)


def bigrams(s):
    s = re.sub(r"[^一-鿿0-9A-Za-z]", "", s)
    return {s[i:i + 2] for i in range(len(s) - 1)}


fx = sorted((tmp / "fx").iterdir())
EXPECT_TYPE = {"森林保护法.txt": "law", "安全生产规定.txt": "policy", "林地管理办法.pdf": "measure",
               "湿地保护通知.docx": "notice", "林地纠纷司法解释.txt": "interp", "林业收费标准表.docx": "table"}
with TestClient(app) as c:
    check("1 首页可打开", c.get("/").status_code == 200 and "政策文件索引库" in c.get("/").text)
    h = c.get("/api/health").json()
    check("0a Ollama+bge-m3 就绪", h["embedding_ok"], h["message"])
    check("0b 问答模型就绪(本地 Ollama)", h["qa"]["ok"], h["qa"].get("model") or h["qa"].get("message"))

    files = [("files", (f.name, f.read_bytes())) for f in fx]
    j = wait(c, c.post("/api/import", files=files, data={"overwrite": "false"}).json()["job_id"])
    st = c.get("/api/stats").json()
    check("2a 导入 6 个文件(PDF/DOCX/TXT 各类型)", j["summary"]["files_ok"] == 6, str(j["summary"]["by_type"]))
    docs = c.get("/api/documents").json()
    check("2b 统计数字正确", st["documents"] == 6 and st["chunks"] == j["summary"]["chunks"] == sum(
        d["chunk_count"] for d in docs), str(st["by_type"]))
    j2 = wait(c, c.post("/api/import", files=files[:1], data={"overwrite": "false"}).json()["job_id"])
    check("2c 重复导入有提示且不重复建索引", j2["files"][0]["status"] == "duplicate" and c.get("/api/stats").json() == st,
          j2["files"][0]["message"])
    j3 = wait(c, c.post("/api/import", files=files[:1], data={"overwrite": "true"}).json()["job_id"])
    check("2d 重新导入覆盖旧索引", j3["files"][0]["status"] == "reimported" and c.get("/api/stats").json() == st)
    docs = c.get("/api/documents").json()  # re-import gives the document a new id

    # ---- v2-1: type detection, shown in the import result and stored on documents + chunks
    got = {f["name"]: f["doc_type"] for f in j["files"]}
    check("7a 导入结果标出每个文件的类型且判断正确", got == EXPECT_TYPE, str(got))
    check("7b 导入结果给出各类型文件数与块数", set(j["summary"]["by_type"]) == set(EXPECT_TYPE.values())
          and all(v["files"] == 1 and v["chunks"] >= 1 for v in j["summary"]["by_type"].values()),
          str({k: (v["files"], v["chunks"]) for k, v in j["summary"]["by_type"].items()}))
    con = sqlite3.connect(tmp / "data" / "index.sqlite3")
    bad = con.execute("SELECT COUNT(*) FROM chunks c JOIN documents d ON d.id=c.doc_id WHERE c.doc_type<>d.doc_type").fetchone()[0]
    check("7c chunks.doc_type 与所属文档一致", bad == 0)
    by_name = {d["source_path"]: d for d in docs}

    def chunks_of(name):
        return con.execute("SELECT clause_no,text,meta FROM chunks WHERE doc_id=? ORDER BY seq",
                           (by_name[name]["id"],)).fetchall()

    # ---- v2-2: per-type chunking rules
    ip = chunks_of("林地纠纷司法解释.txt")
    ip_arts = [(cn, t) for cn, t, _ in ip if cn]
    long_pieces = [t for cn, t in ip_arts if cn == "第四条"]
    check("8a 司法解释：按条切分，每块块首保留条款编号", len({cn for cn, _ in ip_arts}) == 4
          and all(t.startswith(cn) for cn, t in ip_arts), f"{len(ip_arts)} 个条款块")
    check("8b 司法解释：超长条款按语义断句且续块块首仍带条款编号", len(long_pieces) >= 2
          and all(t.startswith("第四条") for t in long_pieces) and all(len(t) <= 900 for t in long_pieces),
          f"{len(long_pieces)} 块, 长度 {[len(t) for t in long_pieces]}")
    tb = chunks_of("林业收费标准表.docx")
    names = ["林木种子生产经营许可证工本费", "育苗许可证工本费", "林木采伐许可证工本费",
             "森林植被恢复费（乔木林地）", "森林植被恢复费（灌木林地）", "野生动物驯养繁殖许可证工本费"]
    check("8c 表格：一行一块、同一行字段不拆散、字段名与值对应",
          len(tb) == 6 and all(f"项目名称：{n}" in t and "收费标准：" in t and "计量单位：" in t for n, (_, t, _) in zip(names, tb)),
          f"{len(tb)} 块")
    metas = [json.loads(m) for _, _, m in tb]
    check("8d 表格块元数据记下项目名与价格项", all(m["items"] == [n] and m["prices"] for n, m in zip(names, metas)),
          str(metas[3]))
    for nm, label in (("森林保护法.txt", "law"), ("安全生产规定.txt", "policy"), ("林地管理办法.pdf", "measure")):
        cs = chunks_of(nm)
        arts = [(cn, t) for cn, t, _ in cs if cn]
        check(f"8e {label}：每块块首保留条款编号，条款完整",
              arts and all(t.startswith(cn) for cn, t in arts) and
              all(re.match(r"^第.+条", t) for _, t in arts), f"{len(arts)} 个条款块")
    law = chunks_of("森林保护法.txt")
    art18 = [t for cn, t, _ in law if cn == "第十八条"]
    check("8f 法条超长(>900字)时按语义断句，续块块首仍带条款编号",
          len(art18) >= 2 and art18[0].startswith("第十八条") and all(t.startswith("第十八条") for t in art18)
          and all(len(t) <= 900 for t in art18), f"{len(art18)} 块 {[len(t) for t in art18]}")
    nt = chunks_of("湿地保护通知.docx")
    check("8g 通知文件：按段落(一、二、三、)切分，每块以完整句结尾",
          len(nt) >= 3 and all(t.rstrip()[-1] in "。；！？）" or re.search(r"\d日$", t.rstrip()) or "厅" in t.rstrip()[-8:] for _, t, _ in nt)
          and any(re.search(r"(^|\n)一、", t) for _, t, _ in nt), f"{len(nt)} 块")

    # ---- v2-4: search with type display + filter; target in top-3 for >= 5 of 6
    cases = [("law", "自然保护区核心区能不能砍树", "森林保护法.txt", "第十五条"),
             ("policy", "发生生产安全事故后多长时间内要报告", "安全生产规定.txt", "第三条"),
             ("measure", "林地征占用审批条件", "林地管理办法.pdf", "第十一条"),
             ("notice", "湿地占用要怎么落实占补平衡", "湿地保护通知.docx", "一、"),
             ("interp", "临时占用林地未经批准怎么处理", "林地纠纷司法解释.txt", "第二条"),
             ("table", "育苗许可证工本费多少钱", "林业收费标准表.docx", "第2行")]
    hits = 0
    for t, q, src, cl in cases:
        r = c.get("/api/search", params={"q": q}).json()["results"]
        hit = any(x["source_file"] == src and x["clause_no"] == cl for x in r[:3])
        hits += hit
        print("   ", "命中" if hit else "未命中", t, q, [(x["doc_type"], x["clause_no"]) for x in r[:3]])
    check("9a 6 个问题目标块进前 3 的不少于 5 个", hits >= 5, f"{hits}/6")
    ok_filter = True
    for t, q, *_ in cases:
        rr = c.get("/api/search", params={"q": q, "doc_type": t}).json()["results"]
        ok_filter &= bool(rr) and all(x["doc_type"] == t for x in rr)
    check("9b 类型筛选后结果只含该类型(6 类)", ok_filter)
    r = c.get("/api/search", params={"q": "林地"}).json()["results"]
    check("9c 搜索结果显示类型标签", r and all(x["doc_type_label"] for x in r), str({x["doc_type_label"] for x in r}))

    # ---- v1 regression
    r = c.get("/api/search", params={"q": "林地征占用审批条件"}).json()["results"]
    top = r[0] if r else {}
    check("3a 自然语言检索命中林地办法", top.get("title", "").startswith("测试省林地管理办法"), top.get("clause_no", ""))
    check("3b 第十一条在前 3", any(x["clause_no"] == "第十一条" for x in r[:3]), str([x["clause_no"] for x in r[:5]]))
    check("3c 标明文件/文号/条款号/位置", all(top.get(k) not in (None, "") for k in
          ("source_file", "doc_no", "clause_no", "char_start", "title")), f'{top.get("source_file")} {top.get("doc_no")} {top.get("clause_no")} p{top.get("page_no")}')
    from app.parsers import parse_file  # noqa: E402
    orig = "\n".join(t for t, _ in parse_file(next(f for f in fx if f.name == top["source_file"])))
    check("3d 返回的是原文条款(与源文件文本逐字一致)", top["text"].replace("\n", "") in orig.replace("\n", ""))
    ctx = c.get(f"/api/chunks/{top['chunk_id']}/context").json()
    check("3e 上下文含前后相邻条款", len(ctx) >= 3 and any(x["current"] for x in ctx))

    k = c.get("/api/search", params={"q": "公益林"}).json()["results"]
    from app import db as _db, search as _search  # noqa: E402
    con0 = _db.connect()
    fts_only = _search._fts_search(con0, "公益林", 10)
    con0.close()
    check("4 关键词经 FTS5 命中", fts_only and k and k[0]["clause_no"] == "第十二条" and "关键词" in k[0]["via"]
          and "<mark>" in k[0]["snippet_html"], f"fts rowids={fts_only} top={k[0]['clause_no'] if k else None}")

    # ---- v2-5: AI Q&A (local model only)
    qa_cases = [("占用国家一级公益林地能不能批准", "第十二条", True),
                ("临时占用林地未经批准怎么处理", "第二条", True),
                ("湿地生态补偿资金的发放标准是多少元", None, False)]
    for q, clause, has_answer in qa_cases:
        t0 = time.time()
        r = c.post("/api/ask", json={"question": q}).json()
        dt = time.time() - t0
        print("   Q:", q, f"({dt:.0f}s, model={r.get('model')})\n   A:", r.get("answer"))
        if has_answer:
            items = r["items"]
            ok_fmt = r["found"] and items and all(re.match(r"^根据《.+》.+：.+", x["text"]) for x in items)
            ok_src = True
            for x in items:
                ck = c.get(f"/api/chunks/{x['chunk_id']}").json()
                ok_src &= (x["title"] == ck["title"] and re.sub(r"\s", "", x["quote"]) in re.sub(r"\s", "", ck["text"]))
                cov = len(bigrams(x["conclusion"]) & bigrams(ck["text"])) / max(1, len(bigrams(x["conclusion"])))
                ok_src &= cov >= 0.6
                print("      出处", x["title"], x["clause"], f"结论词覆盖率={cov:.2f}")
            check(f"10 问答[{q}] 每条结论带出处(标题+条款号)且出处与原文一致", ok_fmt and ok_src and any(x["clause"] == clause for x in items))
        else:
            check(f"10 问答[{q}] 无答案时明确说找不到相关规定、不编造", not r["found"] and not r["items"]
                  and "找不到相关规定" in r["answer"])
    check("10d 问答不写库(统计不变)", c.get("/api/stats").json()["chunks"] == st["chunks"])

    # ---- delete
    pdf = next(d for d in c.get("/api/documents").json() if d["title"].startswith("测试省林地"))
    check("5a 删除文件", c.delete(f"/api/documents/{pdf['id']}").status_code == 200)
    after = c.get("/api/search", params={"q": "林地征占用审批条件"}).json()["results"]
    after2 = c.get("/api/search", params={"q": "公益林"}).json()["results"]
    check("5b 删除后条款不再出现", all(x["doc_id"] != pdf["id"] for x in after + after2),
          str(c.get("/api/stats").json()["documents"]))
    con = __import__("app.db", fromlist=["x"]).connect()
    check("5c 向量/FTS 一并删除", con.execute("SELECT COUNT(*) FROM chunks WHERE doc_id=?", (pdf["id"],)).fetchone()[0] == 0
          and con.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0] == con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0])

    # ---- manual re-chunk: v1-style notice data -> new rules only on request
    tdoc = next(d for d in c.get("/api/documents").json() if d["doc_type"] == "table")
    rc = c.post(f"/api/documents/{tdoc['id']}/rechunk", json={"doc_type": "notice"}).json()
    check("11a 手动重新切分可指定类型", rc["doc_type"] == "notice" and rc["status"] == "reimported", rc["message"])
    tdoc = next(d for d in c.get("/api/documents").json() if d["source_path"] == "林业收费标准表.docx")
    rc = c.post(f"/api/documents/{tdoc['id']}/rechunk", json={}).json()
    check("11b 重新切分留空=按内容重新判断", rc["doc_type"] == "table", rc["message"])

# ---- 12 legacy v1 database: migrated in place, all notice, chunks and vectors untouched
leg = tmp / "legacy"
leg.mkdir()
v1 = sqlite3.connect(leg / "v1.sqlite3")
v1.executescript("""
CREATE TABLE documents (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, doc_no TEXT NOT NULL DEFAULT '',
 issuer TEXT NOT NULL DEFAULT '', issue_date TEXT NOT NULL DEFAULT '', source_path TEXT NOT NULL DEFAULT '',
 file_hash TEXT NOT NULL UNIQUE, stored_name TEXT NOT NULL DEFAULT '', imported_at TEXT NOT NULL DEFAULT (datetime('now','localtime')));
CREATE TABLE chunks (id INTEGER PRIMARY KEY AUTOINCREMENT, doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
 seq INTEGER NOT NULL, clause_no TEXT NOT NULL DEFAULT '', heading TEXT NOT NULL DEFAULT '', text TEXT NOT NULL, embedding BLOB NOT NULL,
 page_no INTEGER, char_start INTEGER NOT NULL DEFAULT 0, char_end INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')));
INSERT INTO documents(title,file_hash) VALUES('旧文件','abc');
INSERT INTO chunks(doc_id,seq,clause_no,text,embedding) VALUES(1,0,'第一条','第一条 旧数据', x'0000803f');
""")
v1.commit()
v1.close()
from app import config as _cfg, db as _db2  # noqa: E402
_cfg.DB_PATH = leg / "v1.sqlite3"
_db2.init_db()
m = sqlite3.connect(leg / "v1.sqlite3")
check("12 旧库升级：documents/chunks 加 doc_type，旧数据全为 notice，块与向量不动",
      m.execute("SELECT doc_type FROM documents").fetchall() == [("notice",)]
      and m.execute("SELECT doc_type, text, hex(embedding) FROM chunks").fetchall() == [("notice", "第一条 旧数据", "0000803F")])

# 6 static audit: no cloud endpoints / keys; runtime: only loopback connections
src = "".join(p.read_text(errors="ignore") for p in (ROOT / "app").rglob("*") if p.suffix in (".py", ".html"))
urls = set(re.findall(r"https?://[^\s\"'<>)]+", src))
# v2.2: the only sanctioned non-local addresses are the configurable default DB download URL (config.py)
# and the Ollama download page link (setup.py); neither is ever called with user data.
ALLOWED_EXTERNAL = {"https://github.com/SkyDreamk/policy-index/releases/latest/download/index.sqlite3",
                    "https://ollama.com/download"}
bad = [u for u in urls if not re.match(r"https?://(127\.0\.0\.1|localhost)", u) and u not in ALLOWED_EXTERNAL]
check("6a 代码中无外部 URL", not bad, str(bad))
check("6b 代码中无 Key", not re.search(r"(api[_-]?key|secret|bearer|sk-[A-Za-z0-9]{10,})", src, re.I))
remote = sorted({str(a) for a in _connects if not (isinstance(a, tuple) and a[0] in ("127.0.0.1", "::1", "localhost"))})
check("6c 运行期所有网络连接都是本机回环(无云端调用)", _connects and not remote,
      f"{len(_connects)} 次连接, 非本机: {remote}")
print(f"\n{sum(ok for _, ok, _ in results)}/{len(results)} passed")
sys.exit(0 if all(ok for _, ok, _ in results) else 1)
