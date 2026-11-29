"""Split a policy document into chunks with provenance metadata.
The splitting rule depends on the document type (see doctype.py):
  law/policy/measure/interp  one 第X条 per chunk, clause number kept at the head of every piece
  notice              semantic paragraphs / sections, split at sentence ends
  table               one row per chunk, a row's fields are never separated"""
import json
import re
from dataclasses import dataclass

from . import config
from .doctype import ARTICLE_RE, MD_SEP_RE, is_pipe_row, table_cells

NUMS = r"[一二三四五六七八九十百千零〇\d]+"
CHAPTER_RE = re.compile(rf"^(第{NUMS}[章节编篇])\s*(.*)")
SECTION_RE = re.compile(r"^([一二三四五六七八九十]+、)")
SUB_RE = re.compile(r"^([（(][一二三四五六七八九十]+[）)])")
SENT_END = "。；！？;!?"
PRICE_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:元|万元|%|％|折)(?:\s*/\s*[^\s，。；,;]{1,6})?")


@dataclass
class Chunk:
    seq: int
    clause_no: str
    heading: str
    text: str
    page_no: "int | None"
    char_start: int
    char_end: int
    meta: str = ""  # JSON; table chunks record item names and price items


def _paragraphs(lines: list[tuple[str, "int | None"]], is_pdf: bool):
    """Merge hard-wrapped PDF lines into paragraphs; keep txt/docx lines as-is."""
    paras: list[list] = []  # [text, page]
    for text, page in lines:
        starts_heading = bool(ARTICLE_RE.match(text) or CHAPTER_RE.match(text)
                              or SECTION_RE.match(text) or SUB_RE.match(text))
        if is_pdf and paras and not starts_heading:
            prev = paras[-1][0]
            if len(prev) >= 20 and prev[-1] not in SENT_END:
                paras[-1][0] = prev + text
                continue
        paras.append([text, page])
    return [(t, p) for t, p in paras]


def _spans(text: str, limit: int) -> list[tuple[int, int]]:
    """Cut an oversize text at sentence ends into spans of at most ~limit chars;
    every span after the first starts CHUNK_OVERLAP chars early."""
    ov = config.CHUNK_OVERLAP
    if len(text) <= limit:
        return [(0, len(text))]
    units, cur = [], 0
    for c in [m.start() for m in re.finditer(r"(?<=[。；！？])", text)] + [len(text)]:
        if c > cur:
            units.append((cur, c))
            cur = c
    pieces, start, end = [], None, None
    for a, b in units:
        if start is None:
            start, end = a, b
        elif b - start <= limit:
            end = b
        else:
            pieces.append((start, end))
            start, end = a, b
    if start is not None:
        pieces.append((start, end))
    out = []
    for i, (a, b) in enumerate(pieces):
        a2 = max(0, a - ov) if i > 0 else a
        while b - a2 > limit * 1.5:  # a single sentence far over the limit: only then cut hard
            out.append((a2, a2 + limit))
            a2 = a2 + limit - ov
        out.append((a2, b))
    return out


def _offsets(paras):
    offs, pos = [], 0
    for t, _ in paras:
        offs.append(pos)
        pos += len(t) + 1
    return offs


def _add(chunks: list[Chunk], clause_no, heading, text, page, start, end, meta=""):
    chunks.append(Chunk(len(chunks), clause_no, heading, text, page, start, end, meta))


# ---------------------------------------------------------------- law / policy / measure / interp
def _chunk_clauses(paras, offs) -> list[Chunk]:
    n_art = sum(1 for t, _ in paras if ARTICLE_RE.match(t))
    n_sec = sum(1 for t, _ in paras if SECTION_RE.match(t))
    primary = ARTICLE_RE if n_art >= 2 else SECTION_RE if n_sec >= 2 else None

    groups: list[dict] = []
    chapter, cur = "", None

    def close():
        nonlocal cur
        if cur and cur["paras"]:
            groups.append(cur)
        cur = None

    for (t, page), off in zip(paras, offs):
        cm = CHAPTER_RE.match(t)
        if cm and len(t) <= 40:
            close()
            chapter = t
            continue
        pm = primary.match(t) if primary else None
        if pm:
            close()
            cur = {"clause_no": pm.group(1), "heading": chapter, "paras": [t], "page": page, "start": off}
        else:
            if cur is None:
                cur = {"clause_no": "", "heading": chapter or "", "paras": [], "page": page, "start": off}
            elif primary is None and cur["clause_no"] == "" and sum(len(x) for x in cur["paras"]) >= 500:
                close()
                cur = {"clause_no": "", "heading": chapter or "", "paras": [], "page": page, "start": off}
            cur["paras"].append(t)
    close()

    chunks: list[Chunk] = []
    mx = config.MAX_CHUNK_CHARS
    for g in groups:
        text = "\n".join(g["paras"])
        if not g["clause_no"] and len(text) < 30 and len(groups) > 1:
            continue  # tiny front-matter fragment
        cn = g["clause_no"]
        cont = f"{cn}（续）" if cn else ""
        for i, (a, b) in enumerate(_spans(text, mx - len(cont))):
            piece = text[a:b]
            if i > 0 and cont:  # clause number stays at the head of every continuation piece
                piece = cont + "\n" + piece
            _add(chunks, cn, g["heading"], piece, g["page"], g["start"] + a, g["start"] + b)
    return chunks


# ---------------------------------------------------------------- notice
def _chunk_notice(paras, offs) -> list[Chunk]:
    """Sections (一、 / 第X章) are the natural unit; headless text is packed paragraph by paragraph.
    Front matter (title, 文号, addressee) joins the first section, the signature joins the last."""
    mx = config.MAX_CHUNK_CHARS
    sec_n = sum(1 for t, _ in paras if SECTION_RE.match(t) or CHAPTER_RE.match(t))
    units: list[dict] = []  # {paras:[(text,page,off)], head:str}
    cur = None
    for (t, page), off in zip(paras, offs):
        is_head = sec_n >= 2 and (SECTION_RE.match(t) or (CHAPTER_RE.match(t) and len(t) <= 40))
        if is_head or cur is None:
            cur = {"items": [], "page": page}
            units.append(cur)
        cur["items"].append((t, page, off))

    if sec_n < 2:  # no section headings: pack paragraphs up to ~2/3 of the limit
        units, soft = [], mx * 2 // 3
        for (t, page), off in zip(paras, offs):
            if units and sum(len(x[0]) + 1 for x in units[-1]["items"]) + len(t) <= soft:
                units[-1]["items"].append((t, page, off))
            else:
                units.append({"items": [(t, page, off)], "page": page})

    def ulen(u):
        return sum(len(x[0]) + 1 for x in u["items"])

    # fold front matter (before the first section heading) and tiny units into the next one
    def is_head(u):
        return bool(SECTION_RE.match(u["items"][0][0]) or CHAPTER_RE.match(u["items"][0][0]))

    merged: list[dict] = []
    front = sec_n >= 2 and bool(units) and not is_head(units[0])
    for i, u in enumerate(units):
        fold = (i == 1 and front) or (merged and ulen(merged[-1]) < 40)
        if merged and fold and ulen(merged[-1]) + ulen(u) <= mx:
            merged[-1]["items"].extend(u["items"])
        else:
            merged.append(u)
    if len(merged) > 1 and ulen(merged[-1]) < 40 and ulen(merged[-2]) + ulen(merged[-1]) <= mx:
        merged[-2]["items"].extend(merged[-1]["items"])
        merged.pop()

    chunks: list[Chunk] = []
    for u in merged:
        text = "\n".join(x[0] for x in u["items"])
        start = u["items"][0][2]
        sm = next((m for m in (SECTION_RE.match(x[0]) or CHAPTER_RE.match(x[0]) for x in u["items"]) if m), None)
        for a, b in _spans(text, mx):
            _add(chunks, sm.group(1) if sm else "", "", text[a:b], u["page"], start + a, start + b)
    return chunks


# ---------------------------------------------------------------- table
def _chunk_table(paras, offs) -> list[Chunk]:
    """One chunk per row, rendered 字段名：值；… so every value keeps its field name.
    The first row of a block is the header (field names). A row longer than the limit is
    cut by field groups, each group led by the row's first field (the item name)."""
    mx = config.MAX_CHUNK_CHARS
    chunks: list[Chunk] = []
    header: "list[str] | None" = None
    heading, row_no, prev_pipe = "", 0, False
    for (t, page), off in zip(paras, offs):
        if not is_pipe_row(t):
            heading = t if len(t) <= 60 else heading  # title / section line above the rows
            prev_pipe = False
            continue
        if MD_SEP_RE.match(t):
            continue
        cells = table_cells(t)
        if not prev_pipe or header is None:
            header, prev_pipe, row_no = [c or f"列{i + 1}" for i, c in enumerate(cells)], True, 0
            continue  # header row of a new table block
        prev_pipe = True
        row_no += 1
        pairs = [(header[i] if i < len(header) else f"列{i + 1}", c) for i, c in enumerate(cells) if c]
        if not pairs:
            continue
        rendered = [f"{k}：{v}" for k, v in pairs]
        prefix = (heading + "\n") if heading else ""
        groups, cur = [], []
        for r in rendered:
            if cur and len("；".join(cur)) + len(r) + 1 + len(prefix) > mx:
                groups.append(cur)
                cur = [rendered[0]] if len(rendered) > 1 else []  # item name leads every group
            cur.append(r)
        groups.append(cur)
        item = pairs[0][1]
        prices = list(dict.fromkeys(m.group(0).replace(" ", "") for _, v in pairs for m in PRICE_RE.finditer(v)))
        for gi, grp in enumerate(groups):
            body = "；".join(grp)
            meta = json.dumps({"items": [item], "prices": prices, "row": row_no}, ensure_ascii=False)
            _add(chunks, f"第{row_no}行", heading, body, page, off, off + len(t), meta)
    return chunks


def chunk_document(lines: list[tuple[str, "int | None"]], is_pdf: bool = False,
                   doc_type: str = "notice") -> list[Chunk]:
    paras = _paragraphs(lines, is_pdf)
    offs = _offsets(paras)
    if doc_type in ("law", "policy", "measure", "interp"):
        return _chunk_clauses(paras, offs)
    if doc_type == "table":
        return _chunk_table(paras, offs)
    return _chunk_notice(paras, offs)
