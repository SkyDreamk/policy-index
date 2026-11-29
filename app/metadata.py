"""Heuristic extraction of 文号 / 发文单位 / 发文日期 / 标题 from the file head."""
import re

_NUM = r"[0-9０-９]"
DOC_NO_RE = re.compile(
    r"[一-龥A-Za-z]{1,16}[〔\[［(（【]\s*\d{4}\s*[〕\]］)）】]\s*第?\s*\d+\s*号"
)
DOC_NO_ORDER_RE = re.compile(r"(?:中华人民共和国)?[一-龥]{2,12}(?:令|主席令)\s*第\s*[\d一二三四五六七八九十百]+\s*号")
DATE_RE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
CN_DIGIT = {"〇": 0, "○": 0, "O": 0, "零": 0, "一": 1, "二": 2, "三": 3, "四": 4,
            "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
CN_DATE_RE = re.compile(r"([〇○零一二三四五六七八九]{4})年([一二三四五六七八九十]{1,3})月([一二三四五六七八九十]{1,3})日")
ISSUER_RE = re.compile(
    r"^[一-龥]{2,30}(?:人民政府|人民代表大会常务委员会|人民代表大会|办公厅|办公室|委员会|"
    r"总局|部|厅|局|署|院|委|办|国务院|中央)$"
)
TITLE_KEY_RE = re.compile(r"(办法|条例|规定|通知|意见|决定|规则|细则|规范|标准|公告|通告|方案|法|一览表|标准表|明细表)$")


def _cn_num(s: str) -> int:
    if "十" in s:
        a, _, b = s.partition("十")
        return (CN_DIGIT.get(a, 1) if a else 1) * 10 + (CN_DIGIT.get(b, 0) if b else 0)
    return CN_DIGIT.get(s, 0)


def _norm_digits(s: str) -> str:
    return s.translate(str.maketrans("０１２３４５６７８９", "0123456789"))


def _find_date(text: str) -> str:
    text = _norm_digits(text)
    m = DATE_RE.search(text)
    if m:
        y, mo, d = map(int, m.groups())
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    m = CN_DATE_RE.search(text)
    if m:
        y = int("".join(str(CN_DIGIT[c]) for c in m.group(1)))
        mo, d = _cn_num(m.group(2)), _cn_num(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    return ""


def extract_metadata(lines: list[str], filename_stem: str) -> dict:
    head = lines[:40]
    tail = lines[-12:]
    meta = {"title": "", "doc_no": "", "issuer": "", "issue_date": ""}

    for t in head:
        m = DOC_NO_RE.search(_norm_digits(t)) or DOC_NO_ORDER_RE.search(t)
        if m and len(t) <= 60:
            meta["doc_no"] = re.sub(r"\s+", "", m.group(0))
            break

    # issuer: a standalone organisation line near the top, else the signature near the end
    for t in head[:12]:
        if ISSUER_RE.match(t) and not TITLE_KEY_RE.search(t):
            meta["issuer"] = t
            break
    if not meta["issuer"]:
        for t in reversed(tail):
            if ISSUER_RE.match(t):
                meta["issuer"] = t
                break
    if not meta["issuer"]:
        # "发文机关：xxx" style
        for t in head:
            m = re.match(r"(?:发文机关|发布机关|制定机关|颁布机关)[:：]\s*(\S+)", t)
            if m:
                meta["issuer"] = m.group(1)
                break

    # date: prefer the signature date at the end, else one in the head
    for t in list(reversed(tail)) + head:
        d = _find_date(t)
        if d and len(t) <= 30:
            meta["issue_date"] = d
            break

    # title: first plausible title line near the top
    for t in head[:12]:
        if t == meta["issuer"] or t == meta["doc_no"] or DOC_NO_RE.search(t):
            continue
        if re.match(r"^第[一二三四五六七八九十百千零〇\d]+[条章节]", t):
            break
        if 4 <= len(t) <= 80 and TITLE_KEY_RE.search(re.sub(r"[（(][^）)]*[）)]$", "", t).strip("》 ")) and not t.endswith("。"):
            meta["title"] = t
            break
    if not meta["title"]:
        meta["title"] = filename_stem
    return meta
