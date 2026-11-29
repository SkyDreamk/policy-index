"""Environment check and one-click downloads (database file, Ollama models).

Jobs reuse importer.JOBS and importer._pool, so GET /api/jobs/{id} polling is unchanged. One setup job
at a time; a database replacement is refused while a re-index is running."""
import hashlib
import json
import os
import shutil
import sqlite3
import threading
import urllib.error
import urllib.request
import uuid

from . import config, db, embedder, importer, models, qa, search

OLLAMA_DOWNLOAD_URL = "https://ollama.com/download"
_state = {"job": None}
_lock = threading.Lock()


class Busy(RuntimeError):
    pass


def _db_stats() -> "tuple[int, int] | None":
    """(documents, chunks) or None when the database file does not exist."""
    if not config.DB_PATH.exists():
        return None
    con = db.connect()
    try:
        return (con.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
                con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0])
    except sqlite3.DatabaseError:
        return None
    finally:
        con.close()


def _check(cid, name, required, status, detail, action=None) -> dict:
    return {"id": cid, "name": name, "required": required, "status": status, "detail": detail, "action": action}


def status() -> dict:
    checks = []
    st = _db_stats()
    checks.append(_check("app", "应用服务", True, "ok",
                         f"文件 {st[0]} 个 · 块 {st[1]} 个" if st else "文件 0 个 · 块 0 个"))
    if st and st[0] > 0:
        checks.append(_check("db", "数据库", True, "ok", f"已就绪（{st[0]} 个文件）"))
    else:
        checks.append(_check("db", "数据库", True, "fail", "未下载数据库，可下载官方库或自行导入文件建库",
                             {"kind": "download-db"}))
    try:
        names, up = models.installed(), True
    except qa.QAError:
        names, up = [], False
    checks.append(_check("ollama", "Ollama 服务", True, "ok" if up else "fail",
                         "运行中" if up else "未检测到 Ollama",
                         None if up else {"kind": "open-url", "url": OLLAMA_DOWNLOAD_URL}))

    def model_check(cid, name, model, required, detail_ok, detail_fail):
        if models.find_installed(model, names):
            return _check(cid, name, required, "ok", detail_ok)
        return _check(cid, name, required, "fail" if required else "optional", detail_fail,
                      {"kind": "pull-model", "model": model} if up or required else None)

    checks.append(model_check("embed", "向量模型 bge-m3", "bge-m3", True, "已安装", "与官方库向量配对，必须装"))
    qm = models.qa_model(names)[0] or config.QA_MODEL_CANDIDATES[0]
    checks.append(model_check("qa", "问答模型", qm, True, qm, f"未安装 {qm}"))
    checks.append(model_check("embed2", f"备用向量模型 {config.OPTIONAL_EMBED_MODEL}", config.OPTIONAL_EMBED_MODEL,
                              False, "已安装", "未安装（可选）"))
    try:
        free = shutil.disk_usage(config.DATA_DIR if config.DATA_DIR.exists() else config.DATA_DIR.parent).free
    except OSError:
        free = None
    low = free is not None and free < config.MIN_FREE_BYTES
    checks.append(_check("disk", "磁盘空间", False, "warn" if low else "ok",
                         "剩余空间不足 8GB，下载数据库与模型可能不够用" if low
                         else (f"剩余 {free / 1024 ** 3:.1f} GB" if free is not None else "无法读取")))
    bad = sum(1 for c in checks if c["required"] and c["status"] != "ok")
    return {"overall": "ok" if not bad else "issues", "issues": bad, "checks": checks}


def _new_job(kind: str, name: str, total: int, extra: dict) -> "tuple[dict, dict]":
    with _lock:
        if _state["job"] and importer.JOBS.get(_state["job"], {}).get("status") != "done":
            raise Busy("已有下载任务正在进行，请等它完成")
        if models.rebuilding():
            raise Busy(models.REBUILD_MSG)
        jid = uuid.uuid4().hex[:12]
        entry = {"name": name, "status": "processing", "message": "", "chunks": 0, "stage": "排队"}
        job = {"id": jid, "kind": kind, "status": "queued", "total": total, "done": 0, "files": [entry],
               "summary": None, **extra}
        importer.JOBS[jid] = job
        _state["job"] = jid
    return job, entry


def _finish(job: dict, entry: dict, ok: bool, message: str, summary: dict) -> None:
    entry.update(status="imported" if ok else "failed", message=message, stage="完成" if ok else "失败")
    job["summary"] = {"ok": ok, "message": message, **summary}
    job["status"] = "done"


# ---- database download ----
def _sha_from_url(url: str) -> "str | None":
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            tok = r.read(4096).decode("utf-8", "replace").split()
        if tok and len(tok[0]) == 64 and all(c in "0123456789abcdefABCDEF" for c in tok[0]):
            return tok[0].lower()
    except Exception:  # noqa: BLE001
        pass
    return None


def start_download_db() -> dict:
    if not config.POLICY_INDEX_DB_URL:
        raise ValueError("未配置下载地址")
    job, entry = _new_job("setup-db", "index.sqlite3", 1, {})
    importer._pool.submit(_run_download, job, entry)
    return {"job_id": job["id"], "total": 1}


def _run_download(job: dict, entry: dict) -> None:
    job["status"] = "running"
    tmp = config.UPLOAD_TMP_DIR / "index.sqlite3.download"
    try:
        with importer._lock:
            _download(job, entry, tmp)
    except Exception as e:  # noqa: BLE001
        _finish(job, entry, False, f"下载失败，当前数据库未改动：{type(e).__name__}: {e}",
                {"documents": 0, "chunks": 0, "replaced_old": False})
    finally:
        tmp.unlink(missing_ok=True)
        job["done"] = 1
        with _lock:
            _state["job"] = None


def _fetch_into(url: str, h, f, entry: dict, label: str) -> "tuple[int, int]":
    """Stream one URL into open file f, updating hash h. Returns (bytes, Content-Length)."""
    with urllib.request.urlopen(url, timeout=60) as r:
        length = int(r.headers.get("Content-Length") or 0)
        got = 0
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            f.write(b)
            h.update(b)
            got += len(b)
            entry["stage"] = (f"下载中 {label} {got * 100 // length}%" if length
                              else f"下载中 {label} {got >> 20} MB")
        return got, length


def _download(job: dict, entry: dict, tmp) -> None:
    config.ensure_dirs()
    entry["stage"] = "获取校验文件"
    want = _sha_from_url(config.POLICY_INDEX_DB_SHA_URL)
    h, got, warn = hashlib.sha256(), 0, ""
    entry["stage"] = "下载中"
    base = config.POLICY_INDEX_DB_URL
    total_len = 0
    with open(tmp, "wb") as f:
        # Multi-part release: index.sqlite3.part1, .part2, ... until a part 404s.
        # The 273 MB database exceeds single-file upload limits, so the release
        # publishes it in ~90 MB parts; a release without parts falls back to
        # the single whole file.
        part = 1
        while True:
            try:
                g, ln = _fetch_into(f"{base}.part{part}", h, f, entry, f"分片 {part}")
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
                if part == 1:
                    g, ln = _fetch_into(base, h, f, entry, "文件")
                    got += g
                    total_len = ln
                break
            got += g
            total_len += ln
            part += 1
    if want:
        if h.hexdigest() != want:
            raise RuntimeError("sha256 校验不一致，已拒绝该文件")
    elif total_len:
        if got != total_len:
            raise RuntimeError(f"文件大小与 Content-Length 不符（{got}/{total_len}）")
        warn = "（未取到 .sha256，仅核对了文件大小）"
    else:
        warn = "（未取到 .sha256 且无文件长度，未做完整性校验）"
    entry["stage"] = "校验数据库"
    try:
        con = sqlite3.connect(tmp)
        try:
            docs = con.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            chunks = con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        finally:
            con.close()
    except sqlite3.DatabaseError as e:
        raise RuntimeError(f"下载的文件不是有效的索引库：{e}") from e
    entry["stage"] = "替换数据库"
    had_old = config.DB_PATH.exists()
    if had_old:  # fold the WAL into the old file so the backup is complete
        try:
            old = sqlite3.connect(config.DB_PATH, timeout=30)
            old.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            old.close()
        except sqlite3.DatabaseError:
            pass
        bak = config.DB_PATH.with_name(config.DB_PATH.name + ".bak")
        os.replace(config.DB_PATH, bak)
    for ext in ("-wal", "-shm"):  # stale sidecars would corrupt the new file
        config.DB_PATH.with_name(config.DB_PATH.name + ext).unlink(missing_ok=True)
    os.replace(tmp, config.DB_PATH)
    db.init_db()
    embedder.reset_embedder()
    search.invalidate()
    entry["chunks"] = chunks
    _finish(job, entry, True, f"已下载并替换：{docs} 个文件、{chunks} 个块" + warn,
            {"documents": docs, "chunks": chunks, "replaced_old": had_old})


# ---- Ollama model pull ----
def start_pull_model(model: str) -> dict:
    job, entry = _new_job("setup-pull", model, 0, {"model": model})
    importer._pool.submit(_run_pull, job, entry, model)
    return {"job_id": job["id"]}


def _run_pull(job: dict, entry: dict, model: str) -> None:
    job["status"] = "running"
    try:
        _pull(job, entry, model)
    except Exception as e:  # noqa: BLE001
        _finish(job, entry, False, f"拉取失败：Ollama 不可达或出错（{type(e).__name__}: {e}）", {"model": model})
    finally:
        with _lock:
            _state["job"] = None


def _pull(job: dict, entry: dict, model: str) -> None:
    req = urllib.request.Request(config.OLLAMA_URL + "/api/pull",
                                 data=json.dumps({"name": model, "stream": True}).encode(),
                                 headers={"Content-Type": "application/json"})
    entry["stage"] = "连接 Ollama"
    with embedder._opener.open(req, timeout=300) as r:
        for line in r:
            if not line.strip():
                continue
            ev = json.loads(line)
            if ev.get("error"):
                raise RuntimeError(ev["error"])
            if ev.get("total"):
                job["total"], job["done"] = ev["total"], ev.get("completed", 0)
                entry["stage"] = f"{ev.get('status', '下载中')} {job['done'] * 100 // job['total']}%"
            else:
                entry["stage"] = ev.get("status", "")
            if ev.get("status") == "success":
                break
    job["done"] = job["total"]
    _finish(job, entry, True, f"{model} 已就绪", {"model": model})
