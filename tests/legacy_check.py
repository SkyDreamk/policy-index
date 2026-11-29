"""v1 -> v2 regression on a COPY of a real v1 database (never the live file). Usage:
  mkdir -p /tmp/legacy && cp data/index.sqlite3 /tmp/legacy/
  python tests/legacy_check.py <v1-code-dir> before.json   # v1 code (git checkout-index -a --prefix=/tmp/v1/)
  python tests/legacy_check.py <v2-code-dir> after.json    # v2 code; migrate first: init_db() adds doc_type
  diff before.json after.json                               # must be identical"""
import sys, json, os
code, out = sys.argv[1], sys.argv[2]
os.environ["POLICY_INDEX_DATA"] = "/tmp/legacy"
sys.path.insert(0, code)
from app import db, search
if hasattr(db, "migrate"):  # v2 only: migrate the copy in place first
    db.init_db()
con = db.connect()
res = {}
for q in ["林地征占用审批条件", "公益林", "湿地占补平衡", "事故报告时限", "生产经营单位安全生产责任制"]:
    r = search.search(con, q)["results"]
    res[q] = [(x["chunk_id"], x["clause_no"], x["text"], x["similarity"], x["via"]) for x in r]
json.dump(res, open(out, "w"), ensure_ascii=False, indent=1)
print({q: len(v) for q, v in res.items()})
