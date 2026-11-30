"""Extract text lines from PDF / DOCX / TXT / MD. Text-layer only, no OCR."""
import re
from pathlib import Path

# (text, page_no or None)
Line = tuple[str, "int | None"]


class ParseError(RuntimeError):
    pass


def _clean(s: str) -> str:
    s = s.replace("　", " ").replace("\xa0", " ").replace("\r", "")
    return re.sub(r"[ \t]+", " ", s).strip()


def _row_text(cells: list[str]) -> str:
    """One table row as a pipe line. A row whose cells are all the same (a title spanning the whole
    width) is not a row of fields: it comes out as a plain line."""
    if cells and len(set(cells)) == 1:
        return cells[0]
    return " | ".join(cells)


def _pdf_table_rows(tab) -> list[str]:
    """Rows of a PyMuPDF table as pipe lines. A cell covered by a merge repeats the text of the merged
    cell in every column/row it spans, so each line is as wide as the table (same as the DOCX output)."""
    data = tab.extract()
    rows = tab.rows
    full = next((r for r in rows if all(c is not None for c in r.cells)), None)
    cols = [(c[0], c[2]) for c in full.cells] if full is not None else []
    boxes = [(c, data[i][j]) for i, r in enumerate(rows) for j, c in enumerate(r.cells) if c is not None]
    out = []
    for i, row in enumerate(data):
        cells = []
        for j, v in enumerate(row):
            if v is None and j < len(cols):
                cx, cy = (cols[j][0] + cols[j][1]) / 2, (rows[i].bbox[1] + rows[i].bbox[3]) / 2
                v = next((t for b, t in boxes if b[0] <= cx <= b[2] and b[1] <= cy <= b[3]), "")
            cells.append(_clean((v or "").replace("\n", " ")))
        if sum(1 for c in cells if c) == 0:
            continue
        out.append(_row_text(cells))
    return out


def _pdf_page(page) -> list[str]:
    """Text lines of a page in reading order, with ruled tables pulled out as pipe rows."""
    import pymupdf
    tables = []
    for tab in page.find_tables().tables:
        if tab.row_count >= 2 and tab.col_count >= 2:
            tables.append((pymupdf.Rect(tab.bbox), _pdf_table_rows(tab)))
    out: list[str] = []
    pending = sorted(tables, key=lambda t: t[0].y0)

    def flush(upto: "float | None"):
        while pending and (upto is None or pending[0][0].y0 <= upto):
            out.extend(pending.pop(0)[1])

    for blk in page.get_text("dict")["blocks"]:
        if blk.get("type") != 0:
            continue
        for ln in blk["lines"]:
            x0, y0, x1, y1 = ln["bbox"]
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            if any(r.x0 - 1 <= cx <= r.x1 + 1 and r.y0 - 1 <= cy <= r.y1 + 1 for r, _ in tables):
                continue  # this line is a table cell, it comes out with its table
            flush(cy)
            out.append("".join(sp["text"] for sp in ln["spans"]))
    flush(None)
    return out


def _pdf(path: Path) -> list[Line]:
    import pymupdf
    lines: list[Line] = []
    with pymupdf.open(path) as doc:
        for i, page in enumerate(doc, start=1):
            for raw in _pdf_page(page):
                t = _clean(raw)
                if not t or re.fullmatch(r"[-—– ]*\d+[-—– ]*", t):  # bare page numbers
                    continue
                lines.append((t, i))
    return lines


def _docx(path: Path) -> list[Line]:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    d = docx.Document(str(path))
    lines: list[Line] = []
    for child in d.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            t = _clean(Paragraph(child, d).text)
            if t:
                lines.append((t, None))
        elif tag == "tbl":
            for row in Table(child, d).rows:
                # row.cells repeats a merged cell in every grid column it covers
                cells = [_clean(c.text.replace("\n", " ")) for c in row.cells]
                if any(cells):
                    lines.append((_row_text(cells), None))
    return lines


def _text(path: Path) -> list[Line]:
    data = path.read_bytes()
    for enc in ("utf-8-sig", "gb18030"):
        try:
            s = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        s = data.decode("utf-8", "replace")
    lines = [(_clean(x), None) for x in s.split("\n")]
    return [(t, p) for t, p in lines if t]


def parse_file(path: Path) -> list[Line]:
    ext = path.suffix.lower()
    try:
        if ext == ".pdf":
            lines = _pdf(path)
        elif ext == ".docx":
            lines = _docx(path)
        elif ext in (".txt", ".md"):
            lines = _text(path)
        else:
            raise ParseError(f"不支持的文件类型: {ext}")
    except ParseError:
        raise
    except Exception as e:  # noqa: BLE001
        raise ParseError(f"解析失败: {e}") from e
    if not lines:
        raise ParseError("未提取到文本（可能是扫描件，v1 不支持 OCR）")
    return lines
