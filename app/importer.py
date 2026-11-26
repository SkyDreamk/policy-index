"""Import pipeline: parse -> metadata -> chunk -> embed -> store."""
import hashlib
import shutil
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import config, db, search
from .chunker import chunk_document
from .embedder import EmbeddingError, get_embedder
from .metadata import extract_metadata
from .parsers import ParseError, parse_file

JOBS: dict[str, dict] = {}
_pool = ThreadPoolExecutor(max_workers=1)  # one writer at a time
_lock = threading.Lock()


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def import_one(path: Path, display_name: str, overwrite: bool, progress=lambda s: None) -> dict:
    """Returns {status, message, doc_id, chunks}. status: imported|reimported|duplicate|failed."""
    res = {"name": display_name, "status": "failed", "message": "", "doc_id": None, "chunks": 0}
    if path.suffix.lower() not in config.ALLOWED_EXT:
        res["message"] = f"不支持的文件类型 {path.suffix}"
        return res
    fh = _sha256(path)
    con = db.connect()
    try:
        old = con.execute("SELECT * FROM documents WHERE file_hash=?", (fh,)).fetchone()
        if old and not overwrite:
            res.update(status="duplicate", doc_id=old["id"],
                       message=f"该文件已导入（《{old['title']}》，导入于 {old['imported_at']}），未重复建索引；如需覆盖请选择“重新导入”")
            return res

        progress("解析")
        lines = parse_file(path)
        meta = extract_metadata([t for t, _ in lines], Path(display_name).stem)
        if old:  # keep manually edited metadata over re-extracted values
            for k in ("title", "doc_no", "issuer", "issue_date"):
                if old[k]:
                    meta[k] = old[k]
        progress("分块")
        chunks = chunk_document(lines, is_pdf=path.suffix.lower() == ".pdf")
        if not chunks:
            raise ParseError("未切分出任何条款块")
        progress(f"向量化 {len(chunks)} 块")
        emb_in = [(c.heading + "\n" if c.heading else "") + c.text for c in chunks]
        vecs = np.asarray(get_embedder().embed(emb_in), dtype=np.float32)
        vecs /= np.linalg.norm(vecs, axis=1, keepdims=True).clip(min=1e-9)

        progress("入库")
        config.ensure_dirs()
        stored = fh + path.suffix.lower()
        shutil.copyfile(path, config.DOCS_DIR / stored)
        with con:
            if old:
                db.delete_document(con, old["id"])
            cur = con.execute(
                "INSERT INTO documents(title,doc_no,issuer,issue_date,source_path,file_hash,stored_name)"
                " VALUES(?,?,?,?,?,?,?)",
                (meta["title"], meta["doc_no"], meta["issuer"], meta["issue_date"], display_name, fh, stored))
            doc_id = cur.lastrowid
            for c, v in zip(chunks, vecs):
                cc = con.execute(
                    "INSERT INTO chunks(doc_id,seq,clause_no,heading,text,embedding,page_no,char_start,char_end)"
                    " VALUES(?,?,?,?,?,?,?,?,?)",
                    (doc_id, c.seq, c.clause_no, c.heading, c.text, v.tobytes(), c.page_no, c.char_start, c.char_end))
                con.execute("INSERT INTO chunks_fts(rowid,text) VALUES(?,?)", (cc.lastrowid, db.fts_text(c.text)))
        search.invalidate()
        res.update(status="reimported" if old else "imported", doc_id=doc_id, chunks=len(chunks),
                   message=f"{len(chunks)} 个条款块")
    except (ParseError, EmbeddingError) as e:
        res["message"] = str(e)
    except Exception as e:  # noqa: BLE001
        res["message"] = f"{type(e).__name__}: {e}"
    finally:
        con.close()
    return res


def _run_job(job: dict, items: list[tuple[Path, str]], overwrite: bool, cleanup: bool) -> None:
    job["status"] = "running"
    for path, name in items:
        entry = {"name": name, "status": "processing", "message": "", "chunks": 0, "stage": "排队"}
        job["files"].append(entry)

        def prog(stage, e=entry):
            e["stage"] = stage

        r = import_one(path, name, overwrite, prog)
        entry.update(r)
        entry["stage"] = "完成"
        job["done"] += 1
        if cleanup:
            path.unlink(missing_ok=True)
    fs = job["files"]
    job["summary"] = {
        "files_ok": sum(f["status"] in ("imported", "reimported") for f in fs),
        "chunks": sum(f["chunks"] for f in fs),
        "duplicates": sum(f["status"] == "duplicate" for f in fs),
        "failed": sum(f["status"] == "failed" for f in fs),
    }
    job["status"] = "done"


def submit(items: list[tuple[Path, str]], overwrite: bool, cleanup: bool = False) -> str:
    jid = uuid.uuid4().hex[:12]
    job = {"id": jid, "status": "queued", "total": len(items), "done": 0, "files": [], "summary": None}
    JOBS[jid] = job
    _pool.submit(_run_job, job, items, overwrite, cleanup)
    return jid


def collect_folder(folder: str, recursive: bool = True) -> list[tuple[Path, str]]:
    root = Path(folder).expanduser()
    if not root.is_dir():
        raise ValueError(f"文件夹不存在: {folder}")
    it = root.rglob("*") if recursive else root.glob("*")
    files = sorted(p for p in it if p.is_file() and p.suffix.lower() in config.ALLOWED_EXT
                   and not p.name.startswith("."))
    return [(p, str(p)) for p in files]
