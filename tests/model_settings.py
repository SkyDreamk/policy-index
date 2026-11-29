"""Acceptance for page-selectable models. Runs the app as a real server on a spare port with a
throw-away data dir (never ./data, never 8765). Needs local Ollama with bge-m3 + a Q&A model, plus one
extra installed name for each kind to switch to (argument 1: Q&A alias, argument 2: embedding alias;
create them with `ollama cp`).
Run: .venv/bin/python -W ignore tests/model_settings.py <qa-alias> <embed-alias> [port]"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QA2, EMB2 = sys.argv[1], sys.argv[2]
PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 8766
SKIP_ASK = "--no-ask" in sys.argv  # skip the slow real generation when Ollama is saturated
assert PORT != 8765, "refusing to use the live port"
tmp = Path(tempfile.mkdtemp(prefix="pi-models-"))
DATA = tmp / "data"
subprocess.run([sys.executable, str(ROOT / "tests/make_fixtures.py"), str(tmp / "fx")], check=True, capture_output=True)
BASE = f"http://127.0.0.1:{PORT}"
env = {**os.environ, "POLICY_INDEX_DATA": str(DATA), "POLICY_INDEX_PORT": str(PORT)}
for k in ("POLICY_INDEX_QA_MODEL", "POLICY_INDEX_EMBED_MODEL"):
    env.pop(k, None)
results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print(("PASS" if cond else "FAIL"), name, detail)


def call(method, path, body=None, raw=None, headers=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    h = headers or ({"Content-Type": "application/json"} if body is not None else {})
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=900) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def start():
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(PORT),
                          "--log-level", "warning"], cwd=ROOT, env=env, stdout=open(tmp / "server.log", "a"), stderr=subprocess.STDOUT)
    for _ in range(100):
        try:
            call("GET", "/api/stats")
            return p
        except OSError:
            time.sleep(0.2)
    raise SystemExit("server did not start")


def wait(jid):
    while True:
        s, j = call("GET", "/api/jobs/" + jid)
        if j["status"] == "done":
            return j
        time.sleep(0.3)


def settings_row(k):
    con = sqlite3.connect(DATA / "index.sqlite3")
    r = con.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone()
    con.close()
    return r[0] if r else None


srv = start()
try:
    # import fixtures with the default models
    boundary = "xBOUNDARYx"
    parts = []
    for f in sorted((tmp / "fx").iterdir()):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="{f.name}"\r\n'
                     f'Content-Type: application/octet-stream\r\n\r\n'.encode() + f.read_bytes() + b"\r\n")
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="overwrite"\r\n\r\nfalse\r\n--{boundary}--\r\n'.encode())
    s, r = call("POST", "/api/import", raw=b"".join(parts), headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    j = wait(r["job_id"])
    n_chunks = call("GET", "/api/stats")[1]["chunks"]
    check("0 夹具导入", j["summary"]["files_ok"] == 6 and n_chunks > 0, f"{n_chunks} 块")

    s, m = call("GET", "/api/models")
    check("4a GET /api/models 含已安装模型(去重排序)与当前选中", s == 200 and m["models"] == sorted(set(m["models"]))
          and QA2 in " ".join(m["models"]) and EMB2 in " ".join(m["models"]) and m["qa_model"] and m["embed_model"], str(m))
    s, st0 = call("GET", "/api/settings/models")
    check("4b GET /api/settings/models 默认来源=配置文件默认值", st0["qa_model_source"] == "配置文件默认值"
          and st0["embed_model_source"] == "配置文件默认值" and st0["qa"]["ok"], str(st0))
    default_qa = st0["qa_model"]

    # a. switch Q&A model, ask, answer uses the new model
    s, r = call("POST", "/api/settings/models", {"qa_model": QA2})
    s2, st = call("GET", "/api/settings/models")
    check("a1 切换问答模型立即生效(设置接口)", s == 200 and r["job_id"] is None and st["qa_model"].startswith(QA2)
          and st["qa_model_source"] == "页面设置", str(st))
    if SKIP_ASK:
        print("SKIP a2 真实提问（--no-ask）")
    else:
        s, ans = call("POST", "/api/ask", {"question": "占用国家一级公益林地能不能批准"})
        check("a2 提问时走的是新选的问答模型", s == 200 and ans["model"].startswith(QA2) and ans["model"] != default_qa,
              f"model={ans.get('model')} found={ans.get('found')}")
    check("a3 问答模型设置写入数据库", (settings_row("qa_model") or "").startswith(QA2))

    # c. not installed -> 400, nothing changes
    before = call("GET", "/api/settings/models")[1]
    s, r = call("POST", "/api/settings/models", {"qa_model": "no-such-model:1b"})
    s_e, r_e = call("POST", "/api/settings/models", {"embed_model": "no-such-embed"})
    after = call("GET", "/api/settings/models")[1]
    check("c 未安装模型名返回 400+中文提示且设置不变", s == 400 and s_e == 400 and "未安装" in r["detail"]
          and "未安装" in r_e["detail"] and before == after and settings_row("embed_model") is None, r["detail"])
    s, r = call("POST", "/api/settings/models", {})
    check("c2 两项都不给返回 400", s == 400, r["detail"])

    # d. same embed model -> no job
    cur_emb = call("GET", "/api/models")[1]["embed_model"]
    s, r = call("POST", "/api/settings/models", {"embed_model": cur_emb})
    check("d 向量模型切到相同值不启动重建任务", s == 200 and r["job_id"] is None and not r["settings"]["rebuilding"]
          and settings_row("embed_model") is None, str(r["job_id"]))

    # b. switch embed model: rebuild, guards, recall after, persistence after restart
    q = "林地征占用审批条件"
    s, base_hits = call("GET", "/api/search?q=" + urllib.request.quote(q))
    s, r = call("POST", "/api/settings/models", {"embed_model": EMB2})
    jid = r["job_id"]
    check("b1 切换向量模型返回 job id", s == 200 and jid, str(r))
    guards = []
    for _ in range(40):  # probe guards while the job runs (it can be short on a small corpus)
        sj = call("GET", "/api/jobs/" + jid)[1]
        if sj["status"] == "done":
            break
        guards.append((call("GET", "/api/search?q=x")[0], call("POST", "/api/ask", {"question": "x"})[0],
                       call("POST", "/api/import-folder", {"path": str(tmp / "fx")})[0],
                       call("POST", "/api/settings/models", {"embed_model": EMB2})[0]))
        time.sleep(0.15)
    done = wait(jid)
    check("b2 重建期间 search/ask=503、import-folder=409、再次切换=409", guards and all(g == (503, 503, 409, 409) for g in guards),
          f"{len(guards)} 次探测 {guards[:1]}")
    check("b3 重建任务跑完且汇总成功", done["summary"]["ok"] and done["done"] == done["total"] == n_chunks, str(done["summary"]))
    s, st = call("GET", "/api/settings/models")
    check("b4 设置切到新向量模型", st["embed_model"].startswith(EMB2) and st["embed_model_source"] == "页面设置"
          and not st["rebuilding"], str(st))
    s, hl = call("GET", "/api/health")
    check("b5 /api/health 报当前生效的向量模型", hl["model"].startswith(EMB2) and hl["embedding_ok"], str(hl["model"]))
    s, hits = call("GET", "/api/search?q=" + urllib.request.quote(q))
    top = [x["clause_no"] for x in hits["results"][:3]]
    check("b6 重建后搜索仍能召回(第十一条在前3，且含语义路)", "第十一条" in top and any("语义" in x["via"] for x in hits["results"][:3]),
          f"{top} via={[x['via'] for x in hits['results'][:3]]}")
    check("b7 重建后导入恢复可用", call("POST", "/api/import-folder", {"path": str(tmp / "fx")})[0] == 200)
    time.sleep(0.5)
    con = sqlite3.connect(DATA / "index.sqlite3")
    leftover = con.execute("SELECT name FROM sqlite_master WHERE name='chunks_reindex'").fetchone()
    con.close()
    check("b8 暂存表已清理", leftover is None)

    # persistence after restart
    srv.terminate(); srv.wait(10)
    srv = start()
    s, st = call("GET", "/api/settings/models")
    s2, hits = call("GET", "/api/search?q=" + urllib.request.quote(q))
    check("b9 应用重启后两项设置仍保留", st["qa_model"].startswith(QA2) and st["embed_model"].startswith(EMB2)
          and "第十一条" in [x["clause_no"] for x in hits["results"][:3]], f"{st['qa_model']} / {st['embed_model']}")

finally:
    srv.terminate()
    try:
        srv.wait(10)
    except Exception:
        srv.kill()

bad = [r for r in results if not r[1]]
print(f"\n{len(results) - len(bad)}/{len(results)} 通过", "" if not bad else "失败: " + ", ".join(r[0] for r in bad))
sys.exit(1 if bad else 0)
