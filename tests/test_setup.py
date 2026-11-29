"""v2.2 tests: environment check, DB download, model pull, title+year de-duplication.
Uses a throw-away data dir, a fake embedder, and local fake HTTP servers (never ./data, never real Ollama).
Run: .venv/bin/python -W ignore tests/test_setup.py"""
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp(prefix="pi-setup-"))
os.environ["POLICY_INDEX_DATA"] = str(tmp / "data")
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import config, db, importer, models, qa, setup as setup_mod  # noqa: E402
from app.main import app  # noqa: E402

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print(("PASS" if cond else "FAIL"), name, detail)


class FakeEmb:
    def embed(self, texts):
        return [np.random.RandomState(abs(hash(t)) % 2 ** 31).rand(8) + 0.1 for t in texts]


importer.get_embedder = lambda: FakeEmb()

# ---- fake servers ----
STATE = {"tags": ["bge-m3:latest", "huihui_ai/qwen2.5-abliterate:3b"], "files": {}, "pull_error": None}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/api/tags":
            body = json.dumps({"models": [{"name": n} for n in STATE["tags"]]}).encode()
        elif self.path in STATE["files"]:
            body = STATE["files"][self.path]
        else:
            self.send_response(404); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.send_response(200); self.end_headers()
        if STATE["pull_error"]:
            self.wfile.write(json.dumps({"error": STATE["pull_error"]}).encode() + b"\n")
            return
        for ev in ({"status": "pulling manifest"}, {"status": "downloading", "total": 100, "completed": 50},
                   {"status": "success"}):
            self.wfile.write(json.dumps(ev).encode() + b"\n")


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_port}"
DEAD = "http://127.0.0.1:9"  # nothing listens here


def wait(c, jid):
    for _ in range(200):
        j = c.get(f"/api/jobs/{jid}").json()
        if j["status"] == "done":
            return j
        time.sleep(0.1)
    raise AssertionError("job did not finish")


def fixture_db(path: Path, n_docs=2) -> bytes:
    con = sqlite3.connect(path)
    con.executescript(db.SCHEMA)
    for i in range(n_docs):
        con.execute("INSERT INTO documents(title,file_hash) VALUES(?,?)", (f"官方库文件{i}", f"h{i}"))
        con.execute("INSERT INTO chunks(doc_id,seq,text,embedding) VALUES(?,?,?,?)", (i + 1, 0, "条款", b"\0" * 32))
    con.commit(); con.close()
    return path.read_bytes()


def ok_status(c):
    return {x["id"]: x for x in c.get("/api/setup/status").json()["checks"]}


with TestClient(app) as c:
    # ---------- status ----------
    config.OLLAMA_URL = DEAD
    r = c.get("/api/setup/status").json()
    ck = {x["id"]: x for x in r["checks"]}
    check("status 项目顺序固定 7 项", [x["id"] for x in r["checks"]] == ["app", "db", "ollama", "embed", "qa", "embed2", "disk"])
    check("status Ollama 宕机：ollama/模型 fail，DB 空库 fail", ck["ollama"]["status"] == "fail" and ck["ollama"]["detail"] == "未检测到 Ollama"
          and ck["ollama"]["action"]["kind"] == "open-url" and ck["embed"]["status"] == "fail"
          and ck["qa"]["status"] == "fail" and ck["db"]["status"] == "fail" and ck["db"]["action"]["kind"] == "download-db"
          and r["overall"] == "issues" and ck["embed2"]["status"] == "optional")
    config.OLLAMA_URL = BASE
    STATE["tags"] = ["bge-m3:latest", "huihui_ai/qwen2.5-abliterate:3b"]
    # one document so DB is "ok"
    fx = tmp / "fx"; fx.mkdir()

    def mk(name, title, no, date, body="第一条 为加强林地保护管理，制定本办法。\n第二条 本办法适用于全省行政区域。\n"):
        p = fx / name
        p.write_text(f"{title}\n{no}\n{body}{date}\n", encoding="utf-8")
        return p

    def imp(p, overwrite=False):
        return importer.import_one(p, p.name, overwrite)

    r0 = imp(mk("base.txt", "测试省林地管理办法", "测试政发〔2023〕15号", "2023年3月15日"))
    check("基础导入成功", r0["status"] == "imported", str(r0))
    r = c.get("/api/setup/status").json(); ck = {x["id"]: x for x in r["checks"]}
    check("status 必需项全绿 → overall ok（备用模型 optional 不计入）",
          r["overall"] == "ok" and ck["db"]["status"] == "ok" and ck["embed"]["status"] == "ok"
          and ck["qa"]["status"] == "ok" and ck["embed2"]["status"] == "optional" and ck["embed2"]["detail"] == "未安装（可选）", str(r))
    check("status 应用服务 detail 含库统计", "文件 1 个" in ck["app"]["detail"])
    with mock.patch.object(setup_mod.shutil, "disk_usage", return_value=mock.Mock(free=1 << 30)):
        r = c.get("/api/setup/status").json(); ck = {x["id"]: x for x in r["checks"]}
    check("status 磁盘 <8GB → warn，不影响 overall", ck["disk"]["status"] == "warn" and r["overall"] == "ok")
    STATE["tags"] = ["huihui_ai/qwen2.5-abliterate:3b"]
    ck = ok_status(c)
    check("status 缺 bge-m3 → fail + 拉取动作", ck["embed"]["status"] == "fail" and ck["embed"]["action"] == {"kind": "pull-model", "model": "bge-m3"})
    STATE["tags"] = ["bge-m3:latest", "huihui_ai/qwen2.5-abliterate:3b", "qwen3-embedding:0.6b"]
    check("status 备用模型已装 → ok", ok_status(c)["embed2"]["status"] == "ok")

    # ---------- pull-model ----------
    check("pull 白名单外 400", c.post("/api/setup/pull-model", json={"model": "evil/model"}).status_code == 400)
    r = c.post("/api/setup/pull-model", json={"model": "bge-m3"})
    j = wait(c, r.json()["job_id"])
    check("pull 成功（stream 进度）", j["files"][0]["status"] == "imported" and j["done"] == j["total"] == 100, str(j["files"][0]))
    STATE["pull_error"] = "pull model manifest: file does not exist"
    j = wait(c, c.post("/api/setup/pull-model", json={"model": "bge-m3"}).json()["job_id"])
    check("pull Ollama 报错 → job failed 并写明原因", j["files"][0]["status"] == "failed" and "file does not exist" in j["files"][0]["message"])
    STATE["pull_error"] = None
    config.OLLAMA_URL = DEAD
    j = wait(c, c.post("/api/setup/pull-model", json={"model": "bge-m3"}).json()["job_id"])
    check("pull Ollama 宕机 → job failed 并写明原因", j["status"] == "done" and j["files"][0]["status"] == "failed" and "Ollama 不可达" in j["files"][0]["message"], j["files"][0]["message"])
    config.OLLAMA_URL = BASE

    # ---------- download-db ----------
    good = fixture_db(tmp / "official.sqlite3")
    STATE["files"]["/index.sqlite3"] = good
    STATE["files"]["/index.sqlite3.sha256"] = (hashlib.sha256(good).hexdigest() + "  index.sqlite3\n").encode()
    config.POLICY_INDEX_DB_URL, config.POLICY_INDEX_DB_SHA_URL = BASE + "/index.sqlite3", BASE + "/index.sqlite3.sha256"
    old_bytes_docs = c.get("/api/stats").json()["documents"]
    # bad sha first: old DB must be untouched
    STATE["files"]["/bad.sha256"] = b"0" * 64 + b"\n"
    config.POLICY_INDEX_DB_SHA_URL = BASE + "/bad.sha256"
    j = wait(c, c.post("/api/setup/download-db").json()["job_id"])
    check("download sha 不匹配 → 拒绝，旧库原样", j["files"][0]["status"] == "failed" and "sha256" in j["files"][0]["message"]
          and c.get("/api/stats").json()["documents"] == old_bytes_docs and not (config.DATA_DIR / "index.sqlite3.bak").exists()
          and not (config.UPLOAD_TMP_DIR / "index.sqlite3.download").exists())
    config.POLICY_INDEX_DB_SHA_URL = BASE + "/index.sqlite3.sha256"
    j = wait(c, c.post("/api/setup/download-db").json()["job_id"])
    s = j["summary"]
    check("download 成功并替换生效", j["files"][0]["status"] == "imported" and s["ok"] and s["documents"] == 2 and s["replaced_old"] is True
          and c.get("/api/stats").json()["documents"] == 2 and (config.DATA_DIR / "index.sqlite3.bak").exists(), str(s))
    check("download 后无需重启即可导入", imp(mk("after.txt", "测试省湿地保护办法", "测试政发〔2024〕1号", "2024年1月1日"))["status"] == "imported")
    # no .sha256 -> Content-Length fallback
    config.POLICY_INDEX_DB_SHA_URL = BASE + "/missing.sha256"
    j = wait(c, c.post("/api/setup/download-db").json()["job_id"])
    check("download 无 .sha256 → 退化为 Content-Length 校验仍成功", j["files"][0]["status"] == "imported" and "未取到 .sha256" in j["files"][0]["message"])
    # unreachable
    config.POLICY_INDEX_DB_URL = DEAD + "/index.sqlite3"
    before = c.get("/api/stats").json()["documents"]
    j = wait(c, c.post("/api/setup/download-db").json()["job_id"])
    check("download URL 不可达 → job 失败不挂起，旧库不动", j["status"] == "done" and j["files"][0]["status"] == "failed"
          and c.get("/api/stats").json()["documents"] == before)
    # garbage file with matching sha
    junk = b"not a database" * 100
    STATE["files"]["/junk"] = junk
    STATE["files"]["/junk.sha256"] = hashlib.sha256(junk).hexdigest().encode()
    config.POLICY_INDEX_DB_URL, config.POLICY_INDEX_DB_SHA_URL = BASE + "/junk", BASE + "/junk.sha256"
    j = wait(c, c.post("/api/setup/download-db").json()["job_id"])
    check("download 校验过但不是 SQLite → 拒绝，旧库不动", j["files"][0]["status"] == "failed" and c.get("/api/stats").json()["documents"] == before)
    # busy / rebuild
    models._state["job"] = "x"
    check("download 重建中 → 409", c.post("/api/setup/download-db").status_code == 409)
    check("pull 重建中 → 409", c.post("/api/setup/pull-model", json={"model": "bge-m3"}).status_code == 409)
    models._state["job"] = None
    setup_mod._state["job"] = "running-job"; importer.JOBS["running-job"] = {"status": "running"}
    check("已有 setup job 在跑 → 409", c.post("/api/setup/download-db").status_code == 409)
    setup_mod._state["job"] = None

    # ---------- year extraction ----------
    ey = importer.extract_year
    check("年份：issue_date 优先", ey("2024-03-05", "自然资发〔2021〕3号", "某办法2019") == 2024)
    check("年份：文号〔YYYY〕", ey("", "自然资发〔2021〕3号", "某办法2019") == 2021 and ey("", "自然资发[2022]3号", "") == 2022)
    check("年份：标题中的 4 位年份", ey("", "", "2019年度某办法") == 2019 and ey("", "", "某办法（2018修订）") == 2018)
    check("年份：无年份 / 越界年份 / 长数字串", ey("", "", "某办法") is None and ey("", "", "某办法1850") is None and ey("", "", "编号20241234") is None)
    nt = importer.norm_title
    check("标题归一化：全角/标点/空白/大小写", nt(" 《林地 管理办法》（ＡＢＣ）。 ") == nt("林地管理办法(abc)") == "林地管理办法abc")

    # ---------- title+year dedupe (fresh library) ----------
    for p in (config.DB_PATH,):
        p.unlink()
    for ext in ("-wal", "-shm"):
        (config.DATA_DIR / ("index.sqlite3" + ext)).unlink(missing_ok=True)
    db.init_db()

    def docs():
        con = db.connect()
        try:
            return [dict(r) for r in con.execute("SELECT id,title,doc_no,issue_date,stored_name FROM documents ORDER BY id")]
        finally:
            con.close()

    def nchunks(doc_id):
        con = db.connect()
        try:
            return con.execute("SELECT COUNT(*) FROM chunks WHERE doc_id=?", (doc_id,)).fetchone()[0]
        finally:
            con.close()

    a = imp(mk("t-2020.txt", "测试省林地管理办法", "测试政发〔2020〕3号", "2020年3月1日"))
    old_doc = docs()[0]
    n = imp(mk("t-2023.txt", "测试省林地管理办法", "测试政发〔2023〕15号", "2023年3月15日", body="第一条 新版本。\n第二条 新版本适用范围。\n"))
    d = docs()
    check("去重：新版年份更大 → 替换旧版（旧 doc、chunks、存档均删）",
          n["status"] == "imported" and len(d) == 1 and d[0]["doc_no"] == "测试政发〔2023〕15号" and nchunks(old_doc["id"]) == 0
          and not (config.DOCS_DIR / old_doc["stored_name"]).exists() and "已替换旧版《测试省林地管理办法》（2020）" in n["message"] and n["replaced"] == 1, n["message"])
    o = imp(mk("t-2019.txt", "测试省林地管理办法", "测试政发〔2019〕1号", "2019年1月1日", body="第一条 更早版本。\n第二条 范围。\n"))
    check("去重：新文件更旧 → 跳过 duplicate", o["status"] == "duplicate" and "已有更新版本《测试省林地管理办法》（2023），已跳过" in o["message"] and len(docs()) == 1, o["message"])
    s = importer.submit([(fx / "t-2019.txt", "t-2019.txt")], False)
    j = wait(c, s)
    check("去重：job summary duplicates 计数 / replaced 计数", j["summary"]["duplicates"] == 1 and j["summary"]["replaced"] == 0)
    same_no = imp(mk("t-same.txt", "测试省林地管理办法", "测试政发〔2023〕15号", "2023年3月15日", body="第一条 同号不同内容。\n第二条 范围。\n"))
    check("去重：文号相同只走 hash 规则（不同 hash 都保留）", same_no["status"] == "imported" and len(docs()) == 2, same_no["message"])
    # same year, different file -> hash rule: kept
    eq = imp(mk("t-eq.txt", "测试省林地管理办法", "测试政发〔2023〕99号", "2023年8月1日", body="第一条 同年另一版。\n第二条 范围。\n"))
    check("去重：年份相等 → 走 hash 规则（都保留）", eq["status"] == "imported" and len(docs()) == 3)
    # hash identical still duplicate
    check("去重：hash 相同仍 duplicate", imp(fx / "t-eq.txt")["status"] == "duplicate")
    # normalized title: punctuation / full-width / case; and newer replaces ALL older (3 docs with 2023)
    r4 = imp(mk("t-2025.txt", "《测试省林地管理办法》", "测试政发〔2025〕2号", "2025年2月2日", body="第一条 最新版。\n第二条 范围。\n"))
    check("去重：归一化标题（书名号）匹配，多条旧版全部替换", r4["status"] == "imported" and len(docs()) == 1 and r4["replaced"] == 3, r4["message"])
    # english case
    imp(mk("e1.txt", "Forest Land Rules 办法", "", "2021年1月1日"))
    e2 = imp(mk("e2.txt", "forest land rules　办法", "", "2022年1月1日", body="第一条 english case。\n第二条 范围。\n"))
    check("去重：英文大小写不敏感", e2["replaced"] == 1, e2["message"])
    # no year on either side -> hash rule
    imp(mk("n1.txt", "无年份测试办法", "", "", body="第一条 甲。\n第二条 乙。\n"))
    n2 = imp(mk("n2.txt", "无年份测试办法", "", "", body="第一条 丙。\n第二条 丁。\n"))
    check("去重：任一方无年份 → 走 hash 规则（都保留）", n2["status"] == "imported" and sum(1 for x in docs() if x["title"] == "无年份测试办法") == 2)
    # overwrite=True still applies year rule
    ow = imp(mk("t-2019b.txt", "测试省林地管理办法", "测试政发〔2018〕1号", "2018年1月1日", body="第一条 旧。\n第二条 范围。\n"), overwrite=True)
    check("去重：overwrite=True 年份规则照常（旧版仍被跳过）", ow["status"] == "duplicate")
    # rechunk keeps working on a doc even though a same-title doc exists
    did = [x for x in docs() if x["doc_no"] == "测试政发〔2025〕2号"][0]["id"]
    rc = importer.rechunk(did)
    check("rechunk 不受年份规则影响", rc["status"] == "reimported", str(rc))

bad = [r for r in results if not r[1]]
print(f"\n{len(results) - len(bad)}/{len(results)} passed")
sys.exit(1 if bad else 0)
