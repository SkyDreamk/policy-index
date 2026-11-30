"""Hybrid retrieval: vector cosine + FTS5 bigram match, merged with RRF.
Returns original clause text only; no generation."""
import html
import re
import threading

import numpy as np

from . import config, db
from .doctype import TYPE_LABELS
from .embedder import EmbeddingError, get_embedder

_CJK_RUN = re.compile(r"[㐀-䶿一-鿿]+")
_WORD = re.compile(r"[A-Za-z0-9]+")
STOP_CHARS = set("的了是在和与及或对于有为被把将其之也就都而及等")
RRF_K = 60

NATIONAL_WORDS = ("全国", "国务院", "中央", "国家", "最高人民")
PROVINCE_WORDS = ("省", "自治区", "兵团")
CITY_WORDS = ("市", "州")
COUNTY_WORDS = ("县", "区", "旗", "盟")

_cache = {"ids": None, "mat": None, "types": None}
_lock = threading.Lock()


def invalidate() -> None:
    with _lock:
        _cache["ids"] = None
        _cache["mat"] = None
        _cache["types"] = None


def _matrix(con):
    with _lock:
        if _cache["mat"] is None:
            rows = con.execute("SELECT id, embedding, doc_type FROM chunks ORDER BY id").fetchall()
            if rows:
                _cache["ids"] = np.array([r["id"] for r in rows], dtype=np.int64)
                _cache["types"] = np.array([r["doc_type"] for r in rows])
                _cache["mat"] = np.vstack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
            else:
                _cache["ids"], _cache["mat"] = np.array([], dtype=np.int64), np.zeros((0, 1), np.float32)
                _cache["types"] = np.array([])
        return _cache["ids"], _cache["mat"], _cache["types"]


def issuer_tier(issuer: str) -> int:
    """0 = national, 1 = province, 2 = city, 3 = county. Empty issuer counts as county; an issuer
    that looks like none of them (e.g. 住房和城乡建设部) is a national ministry. Check order matters:
    national words first (国家市场监督管理总局 has 市), then province (自治区 has 区), city, county."""
    issuer = (issuer or "").strip()
    if not issuer:
        return 3
    if any(w in issuer for w in NATIONAL_WORDS):
        return 0
    if any(w in issuer for w in PROVINCE_WORDS):
        return 1
    if any(w in issuer for w in CITY_WORDS):
        return 2
    if any(w in issuer for w in COUNTY_WORDS):
        return 3
    return 0


def query_terms(q: str) -> tuple[list[str], list[str]]:
    """(cjk bigrams/unigrams, latin words)"""
    grams = []
    for run in _CJK_RUN.findall(q):
        if len(run) == 1:
            if run not in STOP_CHARS:
                grams.append(run)
            continue
        for i in range(len(run) - 1):
            g = run[i:i + 2]
            if g[0] in STOP_CHARS or g[1] in STOP_CHARS:
                continue
            grams.append(g)
    words = [w.lower() for w in _WORD.findall(q)]
    return list(dict.fromkeys(grams)), list(dict.fromkeys(words))


def _fts_query(grams: list[str], words: list[str]) -> str:
    parts = ['"' + " ".join(g) + '"' for g in grams] + ['"' + w + '"' for w in words]
    return " OR ".join(parts)


def _fts_search(con, q: str, limit: int, doc_type: "str | None" = None) -> list[int]:
    grams, words = query_terms(q)
    expr = _fts_query(grams, words)
    if not expr:
        return []
    if doc_type:
        rows = con.execute(
            "SELECT chunks_fts.rowid FROM chunks_fts JOIN chunks c ON c.id=chunks_fts.rowid "
            "WHERE chunks_fts MATCH ? AND c.doc_type=? ORDER BY bm25(chunks_fts) LIMIT ?",
            (expr, doc_type, limit)).fetchall()
    else:
        rows = con.execute(
            "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts) LIMIT ?",
            (expr, limit)).fetchall()
    return [r[0] for r in rows]


def highlight(text: str, q: str, width: int = 320) -> tuple[str, bool]:
    """HTML-escaped snippet with <mark> on matched terms. Returns (html, has_hit)."""
    grams, words = query_terms(q)
    mark = [False] * len(text)
    for g in grams:
        for m in re.finditer(re.escape(g), text):
            for i in range(m.start(), m.end()):
                mark[i] = True
    low = text.lower()
    for w in words:
        for m in re.finditer(re.escape(w), low):
            for i in range(m.start(), m.end()):
                mark[i] = True
    first = next((i for i, v in enumerate(mark) if v), None)
    start = 0
    if first is not None and first > width // 2:
        start = first - width // 4
    end = min(len(text), start + width) if len(text) > width else len(text)
    if len(text) > width and end - start < width:
        start = max(0, end - width)
    out, i = [], start
    while i < end:
        j = i
        while j < end and mark[j] == mark[i]:
            j += 1
        seg = html.escape(text[i:j])
        out.append(f"<mark>{seg}</mark>" if mark[i] else seg)
        i = j
    s = "".join(out)
    return ("…" if start > 0 else "") + s + ("…" if end < len(text) else ""), first is not None


def search(con, q: str, top: int | None = None, doc_type: "str | None" = None) -> dict:
    top = top or config.TOP_K
    q = q.strip()
    warning = ""
    if not q:
        return {"results": [], "warning": ""}

    # FTS path
    fts_ids = _fts_search(con, q, config.CANDIDATES, doc_type)

    # vector path
    cos: dict[int, float] = {}
    vec_ids: list[int] = []
    qv = None
    ids, mat, types = _matrix(con)
    if len(ids):
        try:
            qv = np.asarray(get_embedder().embed([q])[0], dtype=np.float32)
            qv /= max(float(np.linalg.norm(qv)), 1e-9)
            sims = mat @ qv
            if doc_type:  # type filter: other types can never enter the candidate list
                sims = np.where(types == doc_type, sims, -2.0)
            order = [k for k in np.argsort(-sims)[:config.CANDIDATES] if sims[k] > -1.5]
            for k in order:
                cos[int(ids[k])] = float(sims[k])
            vec_ids = [int(ids[k]) for k in order if sims[k] >= config.MIN_SIMILARITY]
        except EmbeddingError as e:
            warning = f"向量检索不可用，已退化为关键词检索：{e}"

    score: dict[int, float] = {}
    for rank, cid in enumerate(vec_ids):
        score[cid] = score.get(cid, 0) + 1 / (RRF_K + rank)
    for rank, cid in enumerate(fts_ids):
        score[cid] = score.get(cid, 0) + 1 / (RRF_K + rank)
    if not score:
        return {"results": [], "warning": warning}
    # national > province > city > county: order ALL candidates by (tier, score), only then cut to the top N
    cand = list(score)
    issuers = {r["id"]: r["issuer"] for r in con.execute(
        "SELECT c.id, d.issuer FROM chunks c JOIN documents d ON d.id=c.doc_id "
        f"WHERE c.id IN ({','.join('?' * len(cand))})", cand)}
    tier = {c: issuer_tier(issuers.get(c, "")) for c in cand}
    ranked = sorted(cand, key=lambda c: (tier[c], -score[c]))[:top]

    qs = ",".join("?" * len(ranked))
    rows = {r["id"]: r for r in con.execute(
        f"SELECT c.*, d.title, d.doc_no, d.issuer, d.issue_date, d.source_path "
        f"FROM chunks c JOIN documents d ON d.id=c.doc_id WHERE c.id IN ({qs})", ranked)}
    fts_set, vec_set = set(fts_ids), set(vec_ids)
    results = []
    for cid in ranked:
        r = rows[cid]
        snip, hit = highlight(r["text"], q)
        sim = cos.get(cid)
        if sim is None and qv is not None:  # keyword-only hit outside vector top-N: compute directly
            try:
                idx = int(np.searchsorted(ids, cid))
                sim = float(mat[idx] @ qv)
            except Exception:  # noqa: BLE001
                sim = None
        results.append({
            "chunk_id": cid, "doc_id": r["doc_id"], "title": r["title"], "doc_no": r["doc_no"],
            "issuer": r["issuer"], "issue_date": r["issue_date"], "source_file": r["source_path"],
            "doc_type": r["doc_type"], "doc_type_label": TYPE_LABELS.get(r["doc_type"], r["doc_type"]),
            "meta": r["meta"], "score": score[cid],
            "clause_no": r["clause_no"], "heading": r["heading"], "page_no": r["page_no"],
            "seq": r["seq"], "char_start": r["char_start"], "char_end": r["char_end"],
            "similarity": None if sim is None else round(sim, 4),
            "via": [n for n, s in (("语义", vec_set), ("关键词", fts_set)) if cid in s],
            "snippet_html": snip, "text": r["text"],
        })
    return {"results": results, "warning": warning}


def context(con, chunk_id: int, n: int = 2) -> list[dict]:
    c = con.execute("SELECT doc_id, seq FROM chunks WHERE id=?", (chunk_id,)).fetchone()
    if not c:
        return []
    rows = con.execute(
        "SELECT id, seq, clause_no, heading, text, page_no, char_start, char_end, doc_type FROM chunks "
        "WHERE doc_id=? AND seq BETWEEN ? AND ? ORDER BY seq", (c["doc_id"], c["seq"] - n, c["seq"] + n)).fetchall()
    return [{**dict(r), "current": r["id"] == chunk_id} for r in rows]


def full_document(con, chunk_id: int) -> "dict | None":
    """Every chunk of the document that holds chunk_id, seq ascending, the given one flagged."""
    d = con.execute(
        "SELECT d.id, d.title, d.doc_no, d.issuer, d.issue_date, d.source_path, d.doc_type "
        "FROM chunks c JOIN documents d ON d.id=c.doc_id WHERE c.id=?", (chunk_id,)).fetchone()
    if not d:
        return None
    rows = con.execute(
        "SELECT id, seq, clause_no, heading, text, page_no, char_start, char_end, doc_type, meta FROM chunks "
        "WHERE doc_id=? ORDER BY seq", (d["id"],)).fetchall()
    return {"doc_id": d["id"], "title": d["title"], "doc_no": d["doc_no"], "issuer": d["issuer"],
            "issue_date": d["issue_date"], "source_file": d["source_path"], "doc_type": d["doc_type"],
            "doc_type_label": TYPE_LABELS.get(d["doc_type"], d["doc_type"]),
            "chunks": [{**dict(r), "current": r["id"] == chunk_id} for r in rows]}
