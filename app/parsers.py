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


def _pdf(path: Path) -> list[Line]:
    import pymupdf
    lines: list[Line] = []
    with pymupdf.open(path) as doc:
        for i, page in enumerate(doc, start=1):
            for raw in page.get_text("text").split("\n"):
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
                cells = []
                for c in row.cells:
                    ct = _clean(c.text)
                    if ct and ct not in cells:
                        cells.append(ct)
                if cells:
                    lines.append((" | ".join(cells), None))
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
