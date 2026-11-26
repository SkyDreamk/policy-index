import shutil
import uuid
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, db, importer, search
from .embedder import get_embedder

STATIC = Path(__file__).parent / "static"
app = FastAPI(title="本地政策文件索引库", docs_url=None, redoc_url=None)


@app.on_event("startup")
def _startup():
    config.ensure_dirs()
    db.init_db()


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
def health():
    ok, msg = get_embedder().check()
    return {"embedding_ok": ok, "message": msg, "model": config.EMBED_MODEL, "ollama_url": config.OLLAMA_URL}


@app.get("/api/stats")
def stats():
    con = db.connect()
    try:
        return {
            "documents": con.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
            "chunks": con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0],
        }
    finally:
        con.close()


@app.post("/api/import")
async def import_upload(files: list[UploadFile] = File(...), overwrite: bool = Form(False)):
    items = []
    for f in files:
        name = Path(f.filename or "file").name
        if Path(name).suffix.lower() not in config.ALLOWED_EXT:
            items.append(None)
            continue
        tmp = config.UPLOAD_TMP_DIR / f"{uuid.uuid4().hex}_{name}"
        config.ensure_dirs()
        with open(tmp, "wb") as out:
            shutil.copyfileobj(f.file, out)
        items.append((tmp, name))
    ok = [i for i in items if i]
    if not ok:
        raise HTTPException(400, "没有可导入的文件（支持 PDF、DOCX、TXT、MD）")
    jid = importer.submit(ok, overwrite, cleanup=True)
    return {"job_id": jid, "skipped_unsupported": items.count(None)}


class FolderReq(BaseModel):
    path: str
    recursive: bool = True
    overwrite: bool = False


@app.post("/api/import-folder")
def import_folder(req: FolderReq):
    try:
        items = importer.collect_folder(req.path, req.recursive)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not items:
        raise HTTPException(400, "该文件夹下没有 PDF/DOCX/TXT/MD 文件")
    return {"job_id": importer.submit(items, req.overwrite), "total": len(items)}


@app.get("/api/jobs/{jid}")
def job(jid: str):
    j = importer.JOBS.get(jid)
    if not j:
        raise HTTPException(404, "任务不存在")
    return j


@app.get("/api/documents")
def documents():
    con = db.connect()
    try:
        rows = con.execute(
            "SELECT d.id,d.title,d.doc_no,d.issuer,d.issue_date,d.source_path,d.imported_at,"
            "(SELECT COUNT(*) FROM chunks c WHERE c.doc_id=d.id) AS chunk_count "
            "FROM documents d ORDER BY d.id DESC").fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


class DocPatch(BaseModel):
    title: str | None = None
    doc_no: str | None = None
    issuer: str | None = None
    issue_date: str | None = None


@app.patch("/api/documents/{doc_id}")
def patch_document(doc_id: int, p: DocPatch):
    fields = {k: v.strip() for k, v in p.model_dump().items() if v is not None}
    if "title" in fields and not fields["title"]:
        raise HTTPException(400, "标题不能为空")
    con = db.connect()
    try:
        if not con.execute("SELECT 1 FROM documents WHERE id=?", (doc_id,)).fetchone():
            raise HTTPException(404, "文档不存在")
        if fields:
            with con:
                con.execute(f"UPDATE documents SET {','.join(k + '=?' for k in fields)} WHERE id=?",
                            (*fields.values(), doc_id))
        return {"ok": True}
    finally:
        con.close()


@app.delete("/api/documents/{doc_id}")
def delete_document(doc_id: int):
    con = db.connect()
    try:
        row = con.execute("SELECT stored_name FROM documents WHERE id=?", (doc_id,)).fetchone()
        if not row:
            raise HTTPException(404, "文档不存在")
        with con:
            db.delete_document(con, doc_id)
        search.invalidate()
        (config.DOCS_DIR / row["stored_name"]).unlink(missing_ok=True)
        return {"ok": True}
    finally:
        con.close()


@app.get("/api/documents/{doc_id}/file")
def document_file(doc_id: int):
    con = db.connect()
    try:
        row = con.execute("SELECT stored_name, source_path FROM documents WHERE id=?", (doc_id,)).fetchone()
    finally:
        con.close()
    if not row or not (config.DOCS_DIR / row["stored_name"]).exists():
        raise HTTPException(404, "原文件不存在")
    return FileResponse(config.DOCS_DIR / row["stored_name"], filename=Path(row["source_path"]).name)


@app.get("/api/search")
def do_search(q: str, top: int = config.TOP_K):
    con = db.connect()
    try:
        return search.search(con, q, max(1, min(top, 50)))
    finally:
        con.close()


@app.get("/api/chunks/{chunk_id}/context")
def chunk_context(chunk_id: int, n: int = 2):
    con = db.connect()
    try:
        return search.context(con, chunk_id, max(0, min(n, 5)))
    finally:
        con.close()


app.mount("/static", StaticFiles(directory=STATIC), name="static")
