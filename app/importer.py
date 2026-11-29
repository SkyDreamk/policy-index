"""Import pipeline: parse -> metadata -> chunk -> embed -> store."""
import hashlib
import re
import shutil
import threading
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import config, db, search
from .chunker import chunk_document
from .doctype import DEFAULT_TYPE, DOC_TYPES, TYPE_LABELS, classify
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


def norm_title(t: str) -> str:
    """Match key part: NFKC (full->half width), lower-case, all whitespace/punctuation removed."""
    t = unicodedata.normalize("NFKC", t or "").lower()
    return "".join(ch for ch in t if unicodedata.category(ch)[0] not in "PZC")


_DOCNO_YEAR = re.compile(r"[〔\[［(（【]\s*((?:19|20)\d{2})\s*[〕\]］)）】]")
_ANY_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")


def extract_year(issue_date: str, doc_no: str, title: str) -> "int | None":
    """Revision year: issue_date -> 〔YYYY〕 in the document number -> first 4-digit year in the title."""
    m = _ANY_YEAR.match(unicodedata.normalize("NFKC", issue_date or "").strip())
    if m:
        return int(m.group(1))
    m = _DOCNO_YEAR.search(unicodedata.normalize("NFKC", doc_no or ""))
    if m:
        return int(m.group(1))
    m = _ANY_YEAR.search(unicodedata.normalize("NFKC", title or ""))
    return int(m.group(1)) if m else None


def _same_doc_no(a: str, b: str) -> bool:
    a, b = re.sub(r"\s+", "", unicodedata.normalize("NFKC", a or "")), re.sub(r"\s+", "", unicodedata.normalize("NFKC", b or ""))
    return bool(a) and a == b


def find_versions(con, meta: dict, dtype: str, exclude_id: "int | None") -> dict:
    """Compare the incoming file with same-title/same-type documents already in the library.
    Returns {"newer": row|None (an existing newer version), "older": [rows to replace]}."""
    out = {"newer": None, "older": []}
    key, year = norm_title(meta["title"]), extract_year(meta["issue_date"], meta["doc_no"], meta["title"])
    if not key or year is None:
        return out
    for r in con.execute("SELECT id,title,doc_no,issue_date,stored_name FROM documents WHERE doc_type=?", (dtype,)):
        if r["id"] == exclude_id or norm_title(r["title"]) != key or _same_doc_no(r["doc_no"], meta["doc_no"]):
            continue
        ry = extract_year(r["issue_date"], r["doc_no"], r["title"])
        if ry is None or ry == year:
            continue
        if ry > year:
            if out["newer"] is None or ry > extract_year(out["newer"]["issue_date"], out["newer"]["doc_no"], out["newer"]["title"]):
                out["newer"] = r
        else:
            out["older"].append(r)
    return out


def import_one(path: Path, display_name: str, overwrite: bool, progress=lambda s: None,
               force_type: "str | None" = None, dedupe_title: bool = True) -> dict:
    """Returns {status, message, doc_id, chunks, doc_type}. status: imported|reimported|duplicate|failed.
    force_type: user-chosen type for a manual re-chunk; otherwise the type is detected from content."""
    res = {"name": display_name, "status": "failed", "message": "", "doc_id": None, "chunks": 0,
           "doc_type": "", "doc_type_label": ""}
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
        progress("分类")
        dtype = force_type if force_type in DOC_TYPES else classify([t for t, _ in lines])
        replaced = []
        if dedupe_title:  # same title+type, different revision year: newest wins
            v = find_versions(con, meta, dtype, old["id"] if old else None)
            if v["newer"]:
                n = v["newer"]
                res.update(status="duplicate", doc_id=n["id"], doc_type=dtype, doc_type_label=TYPE_LABELS[dtype],
                           message=f"已有更新版本《{n['title']}》（{extract_year(n['issue_date'], n['doc_no'], n['title'])}），已跳过")
                return res
            replaced = v["older"]
        progress(f"分块（{TYPE_LABELS[dtype]}）")
        chunks = chunk_document(lines, is_pdf=path.suffix.lower() == ".pdf", doc_type=dtype)
        if not chunks:
            raise ParseError("未切分出任何条款块")
        progress(f"向量化 {len(chunks)} 块")
        emb_in = [(c.heading + "\n" if c.heading else "") + c.text for c in chunks]
        vecs = np.asarray(get_embedder().embed(emb_in), dtype=np.float32)
        vecs /= np.linalg.norm(vecs, axis=1, keepdims=True).clip(min=1e-9)

        progress("入库")
        config.ensure_dirs()
        stored = fh + path.suffix.lower()
        dest = config.DOCS_DIR / stored
        if not (dest.exists() and path.resolve() == dest.resolve()):  # re-chunk reads the stored copy
            shutil.copyfile(path, dest)
        with con:
            if old:
                db.delete_document(con, old["id"])
            for r in replaced:
                db.delete_document(con, r["id"])
            cur = con.execute(
                "INSERT INTO documents(title,doc_no,issuer,issue_date,source_path,file_hash,stored_name,doc_type)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (meta["title"], meta["doc_no"], meta["issuer"], meta["issue_date"], display_name, fh, stored, dtype))
            doc_id = cur.lastrowid
            for c, v in zip(chunks, vecs):
                cc = con.execute(
                    "INSERT INTO chunks(doc_id,seq,clause_no,heading,text,embedding,page_no,char_start,char_end,doc_type,meta)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (doc_id, c.seq, c.clause_no, c.heading, c.text, v.tobytes(), c.page_no, c.char_start,
                     c.char_end, dtype, c.meta))
                con.execute("INSERT INTO chunks_fts(rowid,text) VALUES(?,?)", (cc.lastrowid, db.fts_text(c.text)))
        search.invalidate()
        for r in replaced:
            (config.DOCS_DIR / r["stored_name"]).unlink(missing_ok=True)
        res.update(status="reimported" if old else "imported", doc_id=doc_id, chunks=len(chunks),
                   doc_type=dtype, doc_type_label=TYPE_LABELS[dtype], replaced=len(replaced),
                   message=f"类型：{TYPE_LABELS[dtype]}，{len(chunks)} 个块"
                   + "".join(f"；已替换旧版《{r['title']}》（{extract_year(r['issue_date'], r['doc_no'], r['title'])}）"
                             for r in replaced))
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
    by_type: dict[str, dict] = {}
    for f in fs:
        if f["status"] in ("imported", "reimported"):
            b = by_type.setdefault(f["doc_type"], {"label": f["doc_type_label"], "files": 0, "chunks": 0})
            b["files"] += 1
            b["chunks"] += f["chunks"]
    job["summary"] = {
        "by_type": by_type,
        "files_ok": sum(f["status"] in ("imported", "reimported") for f in fs),
        "chunks": sum(f["chunks"] for f in fs),
        "duplicates": sum(f["status"] == "duplicate" for f in fs),
        "replaced": sum(f.get("replaced", 0) for f in fs),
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


def rechunk(doc_id: int, force_type: "str | None" = None) -> dict:
    """Manual 重新切分: re-parse the stored copy, re-detect (or force) the type, re-chunk, re-embed."""
    con = db.connect()
    try:
        row = con.execute("SELECT stored_name, source_path FROM documents WHERE id=?", (doc_id,)).fetchone()
    finally:
        con.close()
    if not row:
        return {"status": "failed", "message": "文档不存在"}
    stored = config.DOCS_DIR / row["stored_name"]
    if not stored.exists():
        return {"status": "failed", "message": "原文件不存在，无法重新切分"}
    with _lock:
        return import_one(stored, row["source_path"], True, force_type=force_type, dedupe_title=False)
