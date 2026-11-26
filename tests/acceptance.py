"""Acceptance test against a throw-away data dir (does not touch ./data). Needs local Ollama + bge-m3.
Run: .venv/bin/python -W ignore tests/acceptance.py"""
import os
import re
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


fx = sorted((tmp / "fx").iterdir())
with TestClient(app) as c:
    check("1 首页可打开", c.get("/").status_code == 200 and "政策文件索引库" in c.get("/").text)
    h = c.get("/api/health").json()
    check("0 Ollama+bge-m3 就绪", h["embedding_ok"], h["message"])

    files = [("files", (f.name, f.read_bytes())) for f in fx]
    j = wait(c, c.post("/api/import", files=files, data={"overwrite": "false"}).json()["job_id"])
    st = c.get("/api/stats").json()
    check("2a 导入 3 个文件(PDF/DOCX/TXT)", j["summary"]["files_ok"] == 3, str(j["summary"]))
    check("2b 统计数字正确", st["documents"] == 3 and st["chunks"] == j["summary"]["chunks"] == sum(
        d["chunk_count"] for d in c.get("/api/documents").json()), str(st))
    j2 = wait(c, c.post("/api/import", files=files[:1], data={"overwrite": "false"}).json()["job_id"])
    st2 = c.get("/api/stats").json()
    check("2c 重复导入有提示且不重复建索引", j2["files"][0]["status"] == "duplicate" and st2 == st, j2["files"][0]["message"])
    j3 = wait(c, c.post("/api/import", files=files[:1], data={"overwrite": "true"}).json()["job_id"])
    check("2d 重新导入覆盖旧索引", j3["files"][0]["status"] == "reimported" and c.get("/api/stats").json() == st)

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

    pdf = next(d for d in c.get("/api/documents").json() if d["title"].startswith("测试省林地"))
    check("5a 删除文件", c.delete(f"/api/documents/{pdf['id']}").status_code == 200)
    after = c.get("/api/search", params={"q": "林地征占用审批条件"}).json()["results"]
    after2 = c.get("/api/search", params={"q": "公益林"}).json()["results"]
    check("5b 删除后条款不再出现", all(x["doc_id"] != pdf["id"] for x in after + after2) and not after2,
          str(c.get("/api/stats").json()))
    con = __import__("app.db", fromlist=["x"]).connect()
    check("5c 向量/FTS 一并删除", con.execute("SELECT COUNT(*) FROM chunks WHERE doc_id=?", (pdf["id"],)).fetchone()[0] == 0
          and con.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0] == con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0])

# 6 static audit: no cloud endpoints / keys
src = "".join(p.read_text(errors="ignore") for p in (ROOT / "app").rglob("*") if p.suffix in (".py", ".html"))
urls = set(re.findall(r"https?://[^\s\"'<>)]+", src))
bad = [u for u in urls if not re.match(r"https?://(127\.0\.0\.1|localhost)", u)]
check("6a 代码中无外部 URL", not bad, str(bad))
check("6b 代码中无 Key", not re.search(r"(api[_-]?key|secret|bearer|sk-[A-Za-z0-9]{10,})", src, re.I))
print(f"\n{sum(ok for _, ok, _ in results)}/{len(results)} passed")
sys.exit(0 if all(ok for _, ok, _ in results) else 1)
