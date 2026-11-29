"""Pre-release audit: list documents that share a title (and type) but differ in revision year.
Read-only. Usage: python scripts/audit-db-versions.py <index.sqlite3>"""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.importer import extract_year, norm_title  # noqa: E402

if len(sys.argv) != 2:
    sys.exit(__doc__)
con = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
groups: dict = {}
for doc_id, title, doc_no, issue_date, dtype in con.execute(
        "SELECT id,title,doc_no,issue_date,doc_type FROM documents ORDER BY id"):
    groups.setdefault((norm_title(title), dtype), []).append(
        (doc_id, title, doc_no, extract_year(issue_date, doc_no, title)))
n = diff = 0
for (key, dtype), rows in groups.items():
    if len(rows) < 2:
        continue
    n += 1
    dated = [r for r in rows if r[3] is not None]
    diff += len({r[3] for r in dated}) > 1
    best = max((r[3] for r in dated), default=None)
    print(f"\n[{n}] {rows[0][1]}  (类型 {dtype}，共 {len(rows)} 条)")
    for doc_id, title, doc_no, y in rows:
        if y is None:
            tag = "年份未知，需人工复核"
        elif y == best and sum(1 for r in dated if r[3] == best) == 1:
            tag = "建议保留（最新）"
        elif y == best:
            tag = "年份并列最新，需人工复核"
        else:
            tag = "建议删除（旧版）"
        print(f"  doc_id={doc_id}  年份={y}  文号={doc_no or '-'}  {tag}")
total = len(groups) and sum(len(r) for r in groups.values())
print(f"\n共 {len(groups)} 个不同标题键，{n} 组同名多条（其中 {diff} 组年份不同、有明确新旧），库内 {total} 个文件。（只报告，未改库）")
