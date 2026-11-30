"""Generate two 管理办法 test documents (DOCX + PDF) that carry an attached 住宿费标准 table with a
two-level header, merged cells and numbers. Content is invented for testing only.
Usage: python tests/make_table_fixtures.py [out_dir]"""
import sys
from pathlib import Path

import docx
import pymupdf

INTRO = """测试省差旅费管理办法（测试样例）
测试财行〔2024〕6号
测试省财政厅
第一条 为规范省级机关差旅住宿费管理，制定本办法。
第二条 住宿费实行标准限额管理，具体标准见附件。
第三条 超出标准的住宿费用，原则上不予报销。""".split("\n")
CAPTION = "附件1 差旅住宿费标准（单位：元/人·天）"
OUTRO = ["第四条 本办法自发布之日起施行。", "测试省财政厅", "2024年5月1日"]

# grid: two header rows + data rows; None = covered by a merge
GRID = [
    ["地区", "城市", "厅局级", None, "处级及以下", None],
    [None, None, "旺季", "淡季", "旺季", "淡季"],
    ["辽宁", "大连", "590", "380", "450", "300"],
    [None, "沈阳", "480", "360", "380", "280"],
    ["北京", "北京", "720", "560", "560", "420"],
]
# merges: (row0, col0, row1, col1) inclusive
MERGES = [(0, 0, 1, 0), (0, 1, 1, 1), (0, 2, 0, 3), (0, 4, 0, 5), (2, 0, 3, 0)]


def make_docx(path: Path) -> None:
    d = docx.Document()
    for t in INTRO:
        d.add_paragraph(t)
    d.add_paragraph(CAPTION)
    tb = d.add_table(rows=len(GRID), cols=6)
    for r, row in enumerate(GRID):
        for c, v in enumerate(row):
            if v is not None:
                tb.cell(r, c).text = v
    for r0, c0, r1, c1 in MERGES:
        tb.cell(r0, c0).merge(tb.cell(r1, c1))
    for t in OUTRO:
        d.add_paragraph(t)
    d.save(path)


def make_pdf(path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    y = 60
    for t in INTRO + [CAPTION]:
        page.insert_text((50, y), t, fontname="china-s", fontsize=11)
        y += 24
    x0, cw, rh, y0 = 50, [60, 60, 70, 70, 80, 80], 26, y
    covered = {(r, c) for r0, c0, r1, c1 in MERGES for r in range(r0, r1 + 1) for c in range(c0, c1 + 1)}
    spans = {(r0, c0): (r1, c1) for r0, c0, r1, c1 in MERGES}
    for r, row in enumerate(GRID):
        for c, v in enumerate(row):
            if (r, c) in covered and (r, c) not in spans:
                continue
            r1, c1 = spans.get((r, c), (r, c))
            rect = pymupdf.Rect(x0 + sum(cw[:c]), y0 + r * rh, x0 + sum(cw[:c1 + 1]), y0 + (r1 + 1) * rh)
            page.draw_rect(rect, width=0.8)
            page.insert_textbox(rect + (2, 6, -2, 0), v or "", fontname="china-s", fontsize=10, align=1)
    y = y0 + len(GRID) * rh + 30
    for t in OUTRO:
        page.insert_text((50, y), t, fontname="china-s", fontsize=11)
        y += 24
    doc.save(path)


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent / "fixtures")
    out.mkdir(parents=True, exist_ok=True)
    make_docx(out / "差旅费管理办法-嵌表.docx")
    make_pdf(out / "差旅费管理办法-嵌表.pdf")
