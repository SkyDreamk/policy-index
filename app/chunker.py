"""Split a policy document into clause-level chunks with provenance metadata."""
import re
from dataclasses import dataclass

from . import config

NUMS = r"[一二三四五六七八九十百千零〇\d]+"
ARTICLE_RE = re.compile(rf"^(第{NUMS}条)")
CHAPTER_RE = re.compile(rf"^(第{NUMS}[章节编篇])\s*(.*)")
SECTION_RE = re.compile(r"^([一二三四五六七八九十]+、)")
SUB_RE = re.compile(r"^([（(][一二三四五六七八九十]+[）)])")
SENT_END = "。；！？;!?"


@dataclass
class Chunk:
    seq: int
    clause_no: str
    heading: str
    text: str
    page_no: "int | None"
    char_start: int
    char_end: int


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


def _split_long(text: str, base: int) -> list[tuple[str, int]]:
    """Split an oversize clause at 款/sentence boundaries with a small overlap."""
    mx, ov = config.MAX_CHUNK_CHARS, config.CHUNK_OVERLAP
    if len(text) <= mx:
        return [(text, base)]
    # units: sub-items （一）… or sentences
    units, cur = [], 0
    cuts = [m.start() for m in re.finditer(r"(?<=[。；！？])", text)]
    for c in cuts + [len(text)]:
        if c > cur:
            units.append((cur, c))
            cur = c
    pieces, start, end = [], None, None
    for a, b in units:
        if start is None:
            start, end = a, b
        elif b - start <= mx:
            end = b
        else:
            pieces.append((start, end))
            start, end = a, b
    if start is not None:
        pieces.append((start, end))
    out = []
    for i, (a, b) in enumerate(pieces):
        a2 = max(0, a - ov) if i > 0 else a
        # hard-cut any unit that alone exceeds the limit
        while b - a2 > mx * 1.5:
            out.append((text[a2:a2 + mx], base + a2))
            a2 = a2 + mx - ov
        out.append((text[a2:b], base + a2))
    return out


def chunk_document(lines: list[tuple[str, "int | None"]], is_pdf: bool = False) -> list[Chunk]:
    paras = _paragraphs(lines, is_pdf)
    # offsets within the normalized full text ("\n"-joined paragraphs)
    offs, pos = [], 0
    for t, _ in paras:
        offs.append(pos)
        pos += len(t) + 1

    n_art = sum(1 for t, _ in paras if ARTICLE_RE.match(t))
    n_sec = sum(1 for t, _ in paras if SECTION_RE.match(t))
    primary = ARTICLE_RE if n_art >= 2 else SECTION_RE if n_sec >= 2 else None

    # group paragraphs into raw clauses: (clause_no, heading, [paras], page, start)
    groups: list[dict] = []
    chapter = ""
    cur = None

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
    for g in groups:
        text = "\n".join(g["paras"])
        if not g["clause_no"] and len(text) < 30 and len(groups) > 1:
            continue  # tiny front-matter fragment
        for piece, start in _split_long(text, g["start"]):
            chunks.append(Chunk(len(chunks), g["clause_no"], g["heading"], piece, g["page"],
                                start, start + len(piece)))
    return chunks
