import shutil
import uuid
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, db, importer, models, qa, search
from . import setup as setup_mod
from .doctype import DOC_TYPES, TYPE_LABELS
from .embedder import get_embedder


STATIC = Path(__file__).parent / "static"
app = FastAPI(title="政策文件索引库", docs_url=None, redoc_url=None)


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
    return {"embedding_ok": ok, "message": msg, "model": models.embed_model()[0], "ollama_url": config.OLLAMA_URL,
            "qa": qa.qa_status()}


def _no_rebuild(code: int) -> None:
    if models.rebuilding():
        raise HTTPException(code, models.REBUILD_MSG)


@app.get("/api/models")
def list_models():
    snap = models.snapshot()
    try:
        names, msg = models.installed(), ""
    except qa.QAError as e:
        names, msg = [], str(e)
    em = models.find_installed(snap["embed_model"], names) or snap["embed_model"]
    qm = (models.find_installed(snap["qa_model"], names) or snap["qa_model"]) if snap["qa_model"] else ""
    return {"models": names, "qa_model": qm, "embed_model": em, "message": msg}


@app.get("/api/settings/models")
def get_model_settings():
    return models.snapshot()


class ModelSettingsReq(BaseModel):
    qa_model: str | None = None
    embed_model: str | None = None


@app.post("/api/settings/models")
def set_model_settings(req: ModelSettingsReq):
    want_qa, want_emb = (req.qa_model or "").strip(), (req.embed_model or "").strip()
    if not want_qa and not want_emb:
        raise HTTPException(400, "请至少指定一个模型（qa_model 或 embed_model）")
    try:
        names = models.installed()
    except qa.QAError as e:
        raise HTTPException(503, str(e))
    qa_real = models.find_installed(want_qa, names) if want_qa else None
    emb_real = models.find_installed(want_emb, names) if want_emb else None
    for want, real in ((want_qa, qa_real), (want_emb, emb_real)):
        if want and not real:
            raise HTTPException(400, f"本机 Ollama 未安装模型 {want}，请先 `ollama pull {want}`；设置未改动")
    emb_changed = bool(emb_real) and not models.same(emb_real, models.embed_model()[0])
    if emb_changed:
        _no_rebuild(409)
    if qa_real:
        db.set_setting("qa_model", qa_real)
    out = {"ok": True, "job_id": None}
    if emb_changed:
        try:
            out["job_id"] = models.start_reindex(emb_real)
        except models.Busy as e:
            raise HTTPException(409, str(e))
    out["settings"] = models.snapshot()
    return out


@app.get("/api/setup/status")
def setup_status():
    return setup_mod.status()


@app.post("/api/setup/download-db")
def setup_download_db():
    _no_rebuild(409)
    try:
        return setup_mod.start_download_db()
    except setup_mod.Busy as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


class PullReq(BaseModel):
    model: str


@app.post("/api/setup/pull-model")
def setup_pull_model(req: PullReq):
    if req.model not in config.PULL_WHITELIST:
        raise HTTPException(400, f"不支持拉取该模型：{req.model}")
    _no_rebuild(409)
    try:
        return setup_mod.start_pull_model(req.model)
    except setup_mod.Busy as e:
        raise HTTPException(409, str(e))


@app.get("/api/doc-types")
def doc_types():
    return [{"value": t, "label": TYPE_LABELS[t]} for t in DOC_TYPES]


def _check_type(t: "str | None") -> "str | None":
    if t in (None, "", "all"):
        return None
    if t not in DOC_TYPES:
        raise HTTPException(400, f"未知文件类型: {t}")
    return t


@app.get("/api/stats")
def stats():
    con = db.connect()
    try:
        return {
            "documents": con.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
            "chunks": con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0],
            "by_type": {r["doc_type"]: {"label": TYPE_LABELS.get(r["doc_type"], r["doc_type"]),
                                        "documents": r["n"], "chunks": r["c"]}
                        for r in con.execute(
                            "SELECT d.doc_type, COUNT(*) AS n, "
                            "(SELECT COUNT(*) FROM chunks c WHERE c.doc_type=d.doc_type) AS c "
                            "FROM documents d GROUP BY d.doc_type")},
        }
    finally:
        con.close()


@app.post("/api/import")
async def import_upload(files: list[UploadFile] = File(...), overwrite: bool = Form(False)):
    _no_rebuild(409)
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
    _no_rebuild(409)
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
            "SELECT d.id,d.title,d.doc_no,d.issuer,d.issue_date,d.source_path,d.imported_at,d.doc_type,"
            "(SELECT COUNT(*) FROM chunks c WHERE c.doc_id=d.id) AS chunk_count "
            "FROM documents d ORDER BY d.id DESC").fetchall()
        return [{**dict(r), "doc_type_label": TYPE_LABELS.get(r["doc_type"], r["doc_type"])} for r in rows]
    finally:
        con.close()


class RechunkReq(BaseModel):
    doc_type: str | None = None  # empty = re-detect from content


@app.post("/api/documents/{doc_id}/rechunk")
def rechunk_document(doc_id: int, req: RechunkReq | None = None):
    _no_rebuild(409)
    t = _check_type(req.doc_type if req else None)
    r = importer.rechunk(doc_id, t)
    if r["status"] == "failed":
        raise HTTPException(400, r["message"])
    return r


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
def do_search(q: str, top: int = config.TOP_K, doc_type: str = "all"):
    _no_rebuild(503)
    t = _check_type(doc_type)
    con = db.connect()
    try:
        return search.search(con, q, max(1, min(top, 50)), t)
    finally:
        con.close()


class AskReq(BaseModel):
    question: str
    doc_type: str | None = None


@app.post("/api/ask")
def ask(req: AskReq):
    _no_rebuild(503)
    t = _check_type(req.doc_type)
    con = db.connect()
    try:
        return qa.ask(con, req.question, t)
    except qa.QAError as e:
        raise HTTPException(503, str(e))
    finally:
        con.close()


@app.get("/api/chunks/{chunk_id}")
def chunk_detail(chunk_id: int):
    con = db.connect()
    try:
        r = con.execute("SELECT c.id, c.doc_id, c.seq, c.clause_no, c.text, c.doc_type, d.title "
                        "FROM chunks c JOIN documents d ON d.id=c.doc_id WHERE c.id=?", (chunk_id,)).fetchone()
        if not r:
            raise HTTPException(404, "块不存在")
        return {**dict(r), "doc_type_label": TYPE_LABELS.get(r["doc_type"], r["doc_type"])}
    finally:
        con.close()


@app.get("/api/chunks/{chunk_id}/context")
def chunk_context(chunk_id: int, n: int = 2):
    con = db.connect()
    try:
        return search.context(con, chunk_id, max(0, min(n, 5)))
    finally:
        con.close()


@app.get("/api/chunks/{chunk_id}/document")
def chunk_document(chunk_id: int):
    con = db.connect()
    try:
        r = search.full_document(con, chunk_id)
        if r is None:
            raise HTTPException(404, "块不存在")
        return r
    finally:
        con.close()


app.mount("/static", StaticFiles(directory=STATIC), name="static")
