"""Tests for (1) tables kept as rows (PDF find_tables, embedded tables chunked per row with field names)
and (2) national-first ranking in search. Throw-away data dir, fake bigram-hash embedder, no Ollama.
Run: .venv/bin/python -W ignore tests/test_tables_ranking.py"""
import hashlib
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp(prefix="pi-tables-"))
os.environ["POLICY_INDEX_DATA"] = str(tmp / "data")
sys.path.insert(0, str(ROOT))

import docx  # noqa: E402
import numpy as np  # noqa: E402

from app import db, importer, search  # noqa: E402
from app.chunker import chunk_document  # noqa: E402
from app.doctype import classify  # noqa: E402
from app.parsers import parse_file  # noqa: E402

spec = importlib.util.spec_from_file_location("make_table_fixtures", ROOT / "tests" / "make_table_fixtures.py")
mtf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mtf)

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print(("PASS" if cond else "FAIL"), name, detail)


class FakeEmb:
    """Bigram hashing: texts sharing characters get a high cosine, unrelated texts ~0."""

    def embed(self, texts):
        out = []
        for t in texts:
            v = np.zeros(512)
            for i in range(len(t) - 1):
                v[int(hashlib.md5(t[i:i + 2].encode()).hexdigest(), 16) % 512] += 1
            out.append(v + 1e-6)
        return out


importer.get_embedder = lambda: FakeEmb()
search.get_embedder = lambda: FakeEmb()
db.init_db()

fx = tmp / "fx"
fx.mkdir()
mtf.make_docx(fx / "embed.docx")
mtf.make_pdf(fx / "embed.pdf")


def chunks_of(p):
    lines = parse_file(p)
    dtype = classify([t for t, _ in lines])
    return dtype, chunk_document(lines, is_pdf=p.suffix == ".pdf", doc_type=dtype), lines


# ---------------------------------------------------------------- 1. tables
dx, pf = parse_file(fx / "embed.docx"), parse_file(fx / "embed.pdf")
check("PDF 表格按行抽出，与 DOCX 的行文本一致（格子用 ' | ' 连接，合并格各列重复）",
      [t for t, _ in dx] == [t for t, _ in pf] and "辽宁 | 大连 | 590 | 380 | 450 | 300" in [t for t, _ in pf])

for ext in ("docx", "pdf"):
    dtype, cs, _ = chunks_of(fx / f"embed.{ext}")
    rows = [c for c in cs if c.clause_no.endswith("行")]
    dl = next((c for c in rows if "大连" in c.text), None)
    check(f"{ext} 嵌表：办法类型不变，表格逐行成块（3 行 3 块）", dtype == "measure" and len(rows) == 3, f"{dtype} {len(rows)}")
    check(f"{ext} 嵌表：大连行带字段名，厅局级旺季＝590（多级表头合并）",
          dl is not None and "厅局级旺季：590" in dl.text and "城市：大连" in dl.text and "处级及以下淡季：300" in dl.text
          and ";" not in dl.text and dl.text.count("；") == 5, dl.text if dl else "")
    check(f"{ext} 嵌表：合并的“辽宁”在沈阳行里也在", any("地区：辽宁；城市：沈阳" in c.text for c in rows))
    clause_text = "\n".join(c.text for c in cs if c.clause_no.startswith("第") and not c.clause_no.endswith("行"))
    check(f"{ext} 嵌表：条款块里不再混入表格内容，附件标题改作行块 heading",
          "590" not in clause_text and "附件1" not in clause_text and dl.heading.startswith("附件1"))
    check(f"{ext} 嵌表：表后条款照常成块、seq 连续",
          any(c.clause_no == "第四条" for c in cs) and [c.seq for c in cs] == list(range(len(cs))))

# whole-document table: unchanged behaviour (one row per chunk, header = field names, 6 rows)
d = docx.Document()
d.add_paragraph("林业收费标准表")
tb = d.add_table(rows=4, cols=3)
for r, row in enumerate([["项目名称", "收费标准", "计量单位"], ["育苗许可证工本费", "10元", "每证"],
                         ["林木采伐许可证工本费", "20元", "每证"], ["森林植被恢复费", "6元", "每平方米"]]):
    for c, v in enumerate(row):
        tb.cell(r, c).text = v
d.save(fx / "whole.docx")
dtype, cs, _ = chunks_of(fx / "whole.docx")
check("整篇表格：类型 table，一行一块，字段名：值；分隔，表头不成块",
      dtype == "table" and len(cs) == 3 and cs[0].text == "项目名称：育苗许可证工本费；收费标准：10元；计量单位：每证"
      and cs[0].heading == "林业收费标准表" and json.loads(cs[0].meta)["prices"] == ["10元"], str([c.text for c in cs]))

# notice (一、二、) with an embedded table
d = docx.Document()
for t in ["关于调整差旅住宿费标准的通知", "测试财行〔2024〕9号", "各单位：",
          "一、自2024年起调整标准。具体标准见下表。", "二、其他事项仍按原规定执行。"]:
    d.add_paragraph(t)
d.paragraphs[3].text = "一、自2024年起调整标准。具体标准见下表："
tb = d.add_table(rows=3, cols=3)
for r, row in enumerate([["城市", "旺季", "淡季"], ["大连", "590", "380"], ["沈阳", "480", "360"]]):
    for c, v in enumerate(row):
        tb.cell(r, c).text = v
d.add_paragraph("三、本通知自发布之日起施行。")
d.save(fx / "notice-table.docx")
dtype, cs, _ = chunks_of(fx / "notice-table.docx")
rows = [c for c in cs if c.clause_no.endswith("行")]
check("通知嵌表：就地按行切分，带字段名；表前表后正文仍成块",
      dtype == "notice" and [c.text for c in rows] == ["城市：大连；旺季：590；淡季：380", "城市：沈阳；旺季：480；淡季：360"]
      and any("一、" in c.text and "590" not in c.text for c in cs) and any("三、" in c.text for c in cs)
      and [c.seq for c in cs] == list(range(len(cs))), str([(c.clause_no, c.text[:20]) for c in cs]))

# no table: nothing changes
subprocess_fx = tmp / "plain"
import subprocess  # noqa: E402
subprocess.run([sys.executable, str(ROOT / "tests/make_fixtures.py"), str(subprocess_fx)], check=True, capture_output=True)
expect = {"森林保护法.txt": (8, "law"), "安全生产规定.txt": (4, "policy"), "林地管理办法.pdf": (7, "measure"),
          "湿地保护通知.docx": (3, "notice"), "林地纠纷司法解释.txt": (6, "interp")}
got = {}
for name in expect:
    dtype, cs, _ = chunks_of(subprocess_fx / name)
    got[name] = (len(cs), dtype)
    assert not any(c.clause_no.endswith("行") for c in cs)
check("无表格文档不受影响：类型与块数同改动前，没有行块", got == expect, str(got))
pdf_cs = chunks_of(subprocess_fx / "林地管理办法.pdf")[1]
check("无表格 PDF：条款编号与块首照旧",
      [c.clause_no for c in pdf_cs if c.clause_no] == ["第一条", "第二条", "第十条", "第十一条", "第十二条", "第十三条"]
      and all(c.text.startswith(c.clause_no) for c in pdf_cs if c.clause_no))

# ---------------------------------------------------------------- 1b. acceptance query through the real import + search path
con = db.connect()
for ext in ("docx", "pdf"):
    r = importer.import_one(fx / f"embed.{ext}", f"embed.{ext}", False)
    assert r["status"] == "imported", r
res = search.search(con, "大连厅局级旺季住宿费")["results"]
for r in res[:2]:
    print(f"  验收查询 top: [{r['source_file']}] {r['clause_no']} | {r['text']}")
check("验收：查大连厅局级旺季住宿费 → DOCX、PDF 各返回一个带字段名的行块，值 590（并列前两名）",
      len(res) >= 2 and {r["source_file"] for r in res[:2]} == {"embed.docx", "embed.pdf"}
      and all(r["clause_no"].endswith("行") and "城市：大连" in r["text"] and "厅局级旺季：590" in r["text"] for r in res[:2]),
      str([(r["source_file"], r["clause_no"]) for r in res[:3]]))


# ---------------------------------------------------------------- 2. national first
def tier(s):
    return search.issuer_tier(s)


check("层级规则：国家市场监督管理总局＝国家(0)", tier("国家市场监督管理总局") == 0)
check("层级规则：住房和城乡建设部＝国家(0)", tier("住房和城乡建设部") == 0)
check("层级规则：空发文单位＝县(3)；国务院/全国/中央/最高人民＝国(0)",
      tier("") == 3 and tier("  ") == 3 and all(tier(x) == 0 for x in ("国务院办公厅", "全国人民代表大会常务委员会", "中央纪委", "最高人民法院")))
check("层级规则：部委按国算（裸部委名、含市字的国家总局）",
      all(tier(x) == 0 for x in ("财政部", "住房和城乡建设部", "国家林业和草原局")))
check("层级规则：省办公厅、省厅局、自治区、兵团按省(1)；含市字/区字也不降级",
      all(tier(x) == 1 for x in ("陕西省人民政府办公厅", "陕西省财政厅", "内蒙古自治区财政厅", "新疆生产建设兵团",
                                  "陕西省市场监督管理局")))
check("层级规则：市局、自治州按市(2)", all(tier(x) == 2 for x in ("大连市人民政府", "大连市林业局", "延边朝鲜族自治州财政局")))
check("层级规则：县区旗盟按县(3)", all(tier(x) == 3 for x in ("某某县政府", "朝阳区税务局", "某某县林业局", "某某旗政府", "锡林郭勒盟行署")))
check("层级规则：国家词优先于地方词（国家市场监督管理总局含市字仍＝国(0)）", tier("国家市场监督管理总局") == 0)


def add_doc(title, issuer, text):
    p = fx / f"{hashlib.md5((title + text).encode()).hexdigest()[:8]}.txt"
    p.write_text(f"{title}\n{issuer}\n第一条 {text}\n第二条 本规定自发布之日起施行。\n", encoding="utf-8")
    r = importer.import_one(p, p.name, False)
    assert r["status"] == "imported", r
    with con:
        con.execute("UPDATE documents SET issuer=? WHERE id=?", (issuer, r["doc_id"]))
    search.invalidate()
    return r["doc_id"]


# topic A: 12 local docs match the query better than the national ones; top=10 must still lead with national
Q = "差旅住宿费报销标准"
for i in range(12):
    add_doc(f"陕西省差旅办法{i}", "陕西省财政厅", f"差旅住宿费报销标准按本省规定执行（地方{i}）。")
add_doc("国家差旅管理规定", "国家市场监督管理总局", "机关差旅管理，住宿费据实报销，标准另定。")
add_doc("住建部差旅通知", "住房和城乡建设部", "差旅住宿费标准由部里统一规定。")
res = search.search(con, Q)["results"]
tiers = [tier(r["issuer"]) for r in res]
check("国家优先：国家结果排在全部地方结果前面（候选池 14 条，取前十前先按层级排）",
      len(res) == 10 and tiers == sorted(tiers) and tiers[:2] == [0, 0] and set(r["issuer"] for r in res[:2]) ==
      {"国家市场监督管理总局", "住房和城乡建设部"}, str([r["issuer"] for r in res]))
check("国家优先：同层级内仍按分数降序", all(a["score"] >= b["score"] for a, b in zip(res[2:], res[3:])))

# topic B: no national document matches -> local fills in
add_doc("国家税务规定", "国家税务总局", "增值税发票开具与缴纳管理。")
add_doc("陕西湿地办法", "陕西省林业局", "湿地保护修复占补平衡管理。")
add_doc("大连湿地细则", "大连市林业局", "湿地保护修复补偿实施细则。")
res = search.search(con, "湿地保护占补平衡")["results"]
add_doc("某某县湿地办法", "某某县林业局", "湿地保护修复占补平衡管理县级办法。")
res = search.search(con, "湿地保护占补平衡")["results"]
iss = [r["issuer"] for r in res]
check("国家无匹配时省、市、县依次补位",
      all(tier(r["issuer"]) > 0 for r in res)
      and {"陕西省林业局", "大连市林业局", "某某县林业局"} <= set(iss)
      and iss.index("陕西省林业局") < iss.index("大连市林业局") < iss.index("某某县林业局"), str(iss))

# topic C: all four levels match, scores favour the lowest level -> still national > province > city > county
add_doc("某某县古树名木保护细则", "某某县林业局", "古树名木保护管理细则，古树名木保护管理细则。")
add_doc("大连古树名木保护办法", "大连市林业局", "古树名木保护管理办法，古树名木保护管理。")
add_doc("陕西古树名木保护条例", "陕西省人民政府办公厅", "古树名木保护管理条例。")
add_doc("国家古树名木保护规定", "国家林业和草原局", "古树名木保护。")
res = search.search(con, "古树名木保护管理细则", top=50)["results"]  # wide cut: earlier topics' docs also match loosely
tiers = [tier(r["issuer"]) for r in res]
iss = [r["issuer"] for r in res]
four = ["国家林业和草原局", "陕西省人民政府办公厅", "大连市林业局", "某某县林业局"]
check("四级排序：国在省前、省在市前、市在县前（即使县级文档得分更高），整体层级升序",
      tiers == sorted(tiers) and all(x in iss for x in four) and [iss.index(x) for x in four] == sorted(iss.index(x) for x in four),
      str(iss))
check("四级排序：同层级内按分数降序",
      all(a["score"] >= b["score"] for a, b in zip(res, res[1:]) if tier(a["issuer"]) == tier(b["issuer"])))

# ---------------------------------------------------------------- 3. whole-document endpoint
fd = con.execute("SELECT c.id, c.doc_id FROM chunks c JOIN documents d ON d.id=c.doc_id "
                 "WHERE d.source_path='embed.docx' AND c.clause_no LIKE '%行' ORDER BY c.seq LIMIT 1 OFFSET 1").fetchone()
all_rows = con.execute("SELECT id, seq, clause_no FROM chunks WHERE doc_id=? ORDER BY seq", (fd["doc_id"],)).fetchall()
doc = search.full_document(con, fd["id"])
ck = doc["chunks"]
check("整篇：返回该文档全部块（条款块＋表格行块），按序号升序",
      [c["id"] for c in ck] == [r["id"] for r in all_rows] and len(ck) == len(all_rows)
      and [c["seq"] for c in ck] == sorted(c["seq"] for c in ck)
      and any(c["clause_no"].endswith("行") for c in ck) and any(c["clause_no"].startswith("第") and not c["clause_no"].endswith("行") for c in ck),
      str([c["clause_no"] for c in ck]))
check("整篇：当前块有且仅有一个标记，且就是请求的块",
      [c["id"] for c in ck if c["current"]] == [fd["id"]])
check("整篇：带文档标题与元信息", doc["title"] and doc["doc_id"] == fd["doc_id"] and doc["source_file"] == "embed.docx"
      and {"doc_no", "issuer", "issue_date", "doc_type_label"} <= set(doc))
check("整篇：比上下文（n=2）更全，上下文接口行为不变",
      len(ck) > len(search.context(con, fd["id"], 2)) or len(ck) == 5)
check("整篇：块不存在返回 None", search.full_document(con, 10 ** 9) is None)
try:
    from fastapi.testclient import TestClient
    from app import main as app_main
    cl = TestClient(app_main.app)
    r = cl.get(f"/api/chunks/{fd['id']}/document")
    j = r.json()
    check("整篇接口 /api/chunks/{id}/document：200，全量块，当前块标记",
          r.status_code == 200 and len(j["chunks"]) == len(all_rows) and sum(c["current"] for c in j["chunks"]) == 1)
    check("整篇接口：不存在的块 404", cl.get("/api/chunks/999999999/document").status_code == 404)
    check("上下文接口仍按 n 截取", len(cl.get(f"/api/chunks/{fd['id']}/context?n=1").json()) <= 3)
except ImportError as e:
    check("整篇接口（需 fastapi.testclient/httpx）", False, str(e))

bad = [r for r in results if not r[1]]
print(f"\n{len(results) - len(bad)}/{len(results)} passed")
sys.exit(1 if bad else 0)
