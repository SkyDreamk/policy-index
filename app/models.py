"""Page-selectable models: effective values, installed-model list, and the re-index job that
re-embeds every stored chunk when the embedding model changes.

Re-index writes the new vectors into a staging table first and swaps them into `chunks` in one
transaction together with the `embed_model` setting, so a failed run leaves the old vectors and the
old setting untouched (no mixed-dimension index)."""
import threading
import uuid

import numpy as np

from . import config, db, embedder, importer, qa, search
from .embedder import EmbeddingError, OllamaEmbedder

REBUILD_MSG = "正在重建索引，请稍候"
BATCH = 64

_state = {"job": None}  # id of the running re-index job, None when idle
_state_lock = threading.Lock()


class Busy(RuntimeError):
    pass


def rebuilding() -> bool:
    return _state["job"] is not None


def current_job() -> "str | None":
    return _state["job"]


def installed() -> list[str]:
    """Installed Ollama model names, de-duplicated and sorted. Raises qa.QAError if Ollama is down."""
    return sorted(set(n for n in qa._tags() if n))


def _bare(name: str) -> str:
    return name[:-7] if name.endswith(":latest") else name


def find_installed(name: str, names: list[str]) -> "str | None":
    return next((n for n in names if _bare(n) == _bare(name)), None)


def same(a: str, b: str) -> bool:
    return _bare(a) == _bare(b)


def embed_model() -> tuple[str, str]:
    """(effective embedding model, source label)."""
    v = db.get_setting("embed_model")
    return (v, "页面设置") if v else (config.EMBED_MODEL, "配置文件默认值")


def qa_model(names: "list[str] | None" = None) -> tuple[str, str, dict]:
    """(effective Q&A model, source label, qa_status). Falls back to the configured name when none is usable."""
    st = qa.qa_status()
    chosen = db.get_setting("qa_model")
    if st["ok"]:
        return st["model"], ("页面设置" if chosen and same(chosen, st["model"]) else "配置文件默认值"), st
    return (chosen or config.QA_MODEL), ("页面设置" if chosen else "配置文件默认值"), st


def snapshot() -> dict:
    qm, qs, st = qa_model()
    em, es = embed_model()
    return {"qa_model": qm, "embed_model": em, "qa_model_source": qs, "embed_model_source": es,
            "qa": st, "rebuilding": rebuilding(), "reindex_job_id": current_job()}


def start_reindex(new_model: str) -> str:
    """Start the re-index job for `new_model` (already validated as installed). Raises Busy."""
    with _state_lock:
        if rebuilding():
            raise Busy(REBUILD_MSG)
        if any(j["status"] in ("queued", "running") for j in importer.JOBS.values()):
            raise Busy("有导入任务正在进行，请等它完成后再切换向量模型")
        jid = uuid.uuid4().hex[:12]
        job = {"id": jid, "kind": "reindex", "status": "queued", "total": 0, "done": 0, "files": [],
               "summary": None, "model": new_model}
        importer.JOBS[jid] = job
        _state["job"] = jid
    importer._pool.submit(_run, job, new_model)
    return jid


def _run(job: dict, new_model: str) -> None:
    job["status"] = "running"
    err = ""
    try:
        with importer._lock:
            _reindex(job, new_model)
    except EmbeddingError as e:
        err = str(e)
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"
    job["summary"] = {"ok": not err, "chunks": job["done"], "model": new_model,
                      "error": err or None,
                      "message": (f"向量模型已切换为 {new_model}，共重算 {job['done']} 个块" if not err else
                                  f"重建失败，向量模型保持不变：{err}")}
    with _state_lock:
        _state["job"] = None
    job["status"] = "done"


def _reindex(job: dict, new_model: str) -> None:
    emb = OllamaEmbedder(config.OLLAMA_URL, new_model, config.EMBED_BATCH)
    ok, msg = emb.check()
    if not ok:
        raise EmbeddingError(msg)
    con = db.connect()
    try:
        rows = con.execute("SELECT id, heading, text FROM chunks ORDER BY id").fetchall()
        job["total"] = len(rows)
        with con:
            con.execute("DROP TABLE IF EXISTS chunks_reindex")
            con.execute("CREATE TABLE chunks_reindex (id INTEGER PRIMARY KEY, embedding BLOB NOT NULL)")
        for i in range(0, len(rows), BATCH):
            part = rows[i:i + BATCH]
            vecs = np.asarray(emb.embed([(r["heading"] + "\n" if r["heading"] else "") + r["text"] for r in part]),
                              dtype=np.float32)
            vecs /= np.linalg.norm(vecs, axis=1, keepdims=True).clip(min=1e-9)
            with con:
                con.executemany("INSERT INTO chunks_reindex(id, embedding) VALUES(?,?)",
                                [(r["id"], v.tobytes()) for r, v in zip(part, vecs)])
            job["done"] += len(part)
        with con:  # swap vectors and setting together
            n = con.execute("SELECT COUNT(*) FROM chunks c JOIN chunks_reindex r ON r.id=c.id").fetchone()[0]
            if n != con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]:
                raise RuntimeError("重建期间块数发生变化，已放弃切换")
            con.execute("UPDATE chunks SET embedding=(SELECT embedding FROM chunks_reindex r WHERE r.id=chunks.id)")
            db.set_setting("embed_model", new_model, con)
        embedder.reset_embedder()
        search.invalidate()
    finally:
        try:
            with con:
                con.execute("DROP TABLE IF EXISTS chunks_reindex")
        finally:
            con.close()
