"""Document type detection. Six types; content features decide, file name is not used.
Anything that cannot be placed clearly falls back to `notice`."""
import re

DOC_TYPES = ("law", "policy", "measure", "notice", "interp", "table")
DEFAULT_TYPE = "notice"
TYPE_LABELS = {
    "law": "法条法规", "policy": "政策条例", "measure": "管理办法",
    "notice": "通知文件", "interp": "司法解释", "table": "表格",
}
CLAUSE_TYPES = ("law", "policy", "measure", "interp")

NUMS = r"[一二三四五六七八九十百千零〇\d]+"
ARTICLE_RE = re.compile(rf"^(第{NUMS}条)")
# 司法解释 markers (issuing body / title / 文号 line in the head of the document)
INTERP_RE = re.compile(r"(最高人民法院|最高人民检察院|司法解释|法释)")
# table rows: cells separated by | (docx tables are joined with " | " by the parser)
PIPE_SPLIT = re.compile(r"\s*[|｜]\s*")
MD_SEP_RE = re.compile(r"^[\s|｜:：\-—–]+$")

TITLE_KEY_RE = re.compile(r"(办法|条例|规定|通知|通告|公告|函|意见|决定|规则|细则|规范|标准|方案|法律|法规|法)$")
NOTICE_TITLE_RE = re.compile(r"(通知|通告|公告|函|复函|批复)$")


def is_pipe_row(t: str) -> bool:
    return len([c for c in PIPE_SPLIT.split(t.strip().strip("|｜")) if c.strip()]) >= 2 and len(re.findall(r"[|｜]", t)) >= 1


def table_cells(t: str) -> list[str]:
    return [c.strip() for c in PIPE_SPLIT.split(t.strip().strip("|｜"))]


def _strip_paren(t: str) -> str:
    return re.sub(r"[（(][^）)]*[）)]\s*$", "", t).strip(" 》《")


def title_candidates(lines: list[str], limit: int = 40) -> list[str]:
    """Standalone short title-like lines at the head, before the first article."""
    out = []
    for t in lines[:limit]:
        if ARTICLE_RE.match(t):
            break
        s = _strip_paren(t)
        if 4 <= len(s) <= 80 and TITLE_KEY_RE.search(s) and not s.endswith(("。", "；", "：", ":")):
            out.append(s)
    return out


def _clause_subtype(lines: list[str]) -> str:
    """law / policy / measure for a document that has an article structure."""
    cands = title_candidates(lines)
    # a 通知 that merely carries an attached 办法/条例 text: prefer the embedded title
    chosen = next((c for c in reversed(cands) if not NOTICE_TITLE_RE.search(c)), cands[0] if cands else "")
    if chosen:
        if re.search(r"(办法|细则|规则)$", chosen):
            return "measure"
        if re.search(r"(条例|规定|决定|意见|规范|标准|方案)$", chosen):
            return "policy"
        if re.search(r"(法|法律|法规|法典)$", chosen):
            return "law"
    head = "\n".join(lines[:60])
    m = re.search(r"制定本(办法|细则|条例|规定|法)", head)
    if m:
        return {"办法": "measure", "细则": "measure", "条例": "policy", "规定": "policy", "法": "law"}[m.group(1)]
    if re.search(r"(主席令|全国人民代表大会)", head):
        return "law"
    return "policy"


def classify(lines: list[str]) -> str:
    """lines: non-empty text lines of the document."""
    n = len(lines)
    if n == 0:
        return DEFAULT_TYPE
    pipe = sum(1 for t in lines if is_pipe_row(t))
    if pipe >= 3 and pipe * 10 >= n * 4:
        return "table"

    n_art = sum(1 for t in lines if ARTICLE_RE.match(t))
    if n_art >= 2:
        if INTERP_RE.search("\n".join(lines[:12])):
            return "interp"
        return _clause_subtype(lines)
    return DEFAULT_TYPE
