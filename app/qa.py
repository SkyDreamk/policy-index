"""AI Q&A over the hybrid retrieval. The recalled chunks are the only evidence.

The model (local Ollama only) is asked for structured output: the sentences of the recalled blocks that
answer the question, each as a verbatim quote. The answer text is built by code, not by the model:
"根据《文件标题》第X条：<原文句子>". The source block is the one that really contains the quote; a quote
found in no recalled block, one that fails the relevance checks, or one the model judges as not directly
answering the question is dropped, so nothing without a source survives.
If nothing survives (or nothing was recalled), the answer is the fixed "找不到相关规定" sentence.
Nothing is written to the database."""
import json
import re
import urllib.error
import urllib.request

from . import config, db, search
from .doctype import TYPE_LABELS
from .embedder import _opener  # same no-proxy opener: calls never leave the machine

NOT_FOUND = "根据现有政策文件找不到相关规定。"

# recall weighting: the five body-text types are equal; 表格 only on exact field match
TYPE_WEIGHT = {"law": 1.0, "policy": 1.0, "measure": 1.0, "notice": 1.0, "interp": 1.0}
TABLE_MATCH, TABLE_NO_MATCH = 1.5, 0.6

SCHEMA = {
    "type": "object",
    "properties": {
        "found": {"type": "boolean"},
        "items": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "block": {"type": "integer"},
                "conclusion": {"type": "string"},
                "quote": {"type": "string"},
            },
            "required": ["block", "conclusion", "quote"],
        }},
    },
    "required": ["found", "items"],
}

SYSTEM = (
    "你是政策文件问答助手。你只能依据下面【资料】中的内容回答，严禁使用资料以外的任何知识，严禁编造。\n"
    "规则：\n"
    "1. 每条结论必须来自某一个资料块：用 block 填该块编号，用 quote 逐字摘抄该块原文中支持结论的一句话（不得改写、不得拼接）。\n"
    "2. conclusion 只能复述资料块里明确写出的内容，不得推测、不得补充。\n"
    "3. 如果资料里没有能回答问题的内容，必须返回 found=false 且 items 为空数组，不要硬凑。\n"
    "4. 最多给出 3 条最能直接回答问题的结论；与问题所问内容无关的块不要引用。\n"
    "5. 只输出 JSON。"
)


class QAError(RuntimeError):
    pass


def _tags() -> list[str]:
    try:
        req = urllib.request.Request(config.OLLAMA_URL + "/api/tags")
        with _opener.open(req, timeout=5) as r:
            return [m.get("name", "") for m in json.loads(r.read()).get("models", [])]
    except Exception as e:  # noqa: BLE001
        raise QAError(f"Ollama 未运行或无法连接：{e}") from e


def pick_model() -> str:
    """Page-selected model if installed, else the configured model, else the first candidate that is
    pulled (Qwen first, DeepSeek fallback)."""
    names = _tags()
    chosen = db.get_setting("qa_model")
    if chosen:
        for n in names:
            if n == chosen or n == chosen + ":latest":
                return n
    wanted = [config.QA_MODEL] if config.QA_MODEL else config.QA_MODEL_CANDIDATES
    for w in wanted:
        for n in names:
            if n == w or n == w + ":latest":
                return n
    raise QAError("本机 Ollama 未拉取问答模型（需 " + " 或 ".join(wanted) + "）。请先 `ollama pull` 其中之一。")


def qa_status() -> dict:
    try:
        return {"ok": True, "model": pick_model()}
    except QAError as e:
        return {"ok": False, "model": "", "message": str(e)}


def _chat(model: str, messages: list[dict], schema: dict = SCHEMA, num_predict: int = 500,
          extra: "dict | None" = None) -> str:
    payload = {"model": model, "messages": messages, "stream": False, "format": schema,
               "options": {"temperature": 0, "num_ctx": 4096, "num_predict": num_predict}, "keep_alive": "2m"}
    payload["options"].update(extra or {})
    if re.search(r"deepseek-r1|qwen3", model):
        payload["think"] = False
    req = urllib.request.Request(config.OLLAMA_URL + "/api/chat", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with _opener.open(req, timeout=config.QA_TIMEOUT) as r:
            body = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise QAError(f"Ollama HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:300]}") from e
    except (urllib.error.URLError, OSError) as e:
        raise QAError(f"调用本机 Ollama 失败：{e}") from e
    return re.sub(r"<think>.*?</think>", "", body.get("message", {}).get("content", ""), flags=re.S).strip()


def cite_label(r: dict) -> str:
    """Clause number for citation: 第X条 / 问答N / 第N行; notice sections and plain blocks get a position."""
    cn = r["clause_no"]
    if re.match(r"^第[^\s]+条$", cn) or re.match(r"^(问答\d+|第\d+行)$", cn):
        return cn
    m = re.match(r"^([一二三四五六七八九十]+)、$", cn)
    if m:
        return f"第{m.group(1)}部分"
    return f"第{r['seq'] + 1}段"


def recall(con, q: str, doc_type: "str | None" = None) -> list[dict]:
    res = search.search(con, q, top=12, doc_type=doc_type)["results"]
    qn = re.sub(r"\s+", "", q)

    def weight(r):
        if r["doc_type"] == "table":
            try:
                m = json.loads(r["meta"] or "{}")
            except ValueError:
                m = {}
            keys = [x for x in (m.get("items") or []) + (m.get("prices") or []) if x]
            return TABLE_MATCH if any(k in qn for k in keys) else TABLE_NO_MATCH
        return TYPE_WEIGHT.get(r["doc_type"], 1.0)

    for r in res:
        r["qa_score"] = r["score"] * weight(r)
    res.sort(key=lambda r: -r["qa_score"])
    return res[:config.QA_TOP_CHUNKS]


JUDGE_SCHEMA = {"type": "object", "properties": {"directly_answers": {"type": "boolean"}},
                "required": ["directly_answers"]}


def _answers(model: str, question: str, quote: str) -> bool:
    """Ask the same local model whether the quoted sentence directly answers the question
    (on-topic is not enough). Any failure counts as 'no': nothing unverified is shown."""
    msg = [{"role": "system", "content": "你是严格的审核员。只判断，不回答问题本身。只输出 JSON。"},
           {"role": "user", "content": f"问题：{question}\n原文：{quote}\n\n这段原文是否直接回答了问题所问的具体内容？"
            "只是主题相关、但没有给出问题所问的内容（例如问标准/金额/期限而原文没有）时，必须回答 false。"}]
    try:
        raw = _chat(model, msg, JUDGE_SCHEMA, 40)
        return bool(json.loads(raw).get("directly_answers"))
    except (QAError, ValueError):
        return False


def _norm(s: str) -> str:
    """Compare quotes ignoring whitespace and punctuation (models often trim a trailing 。/，)."""
    return re.sub(r"[^0-9A-Za-z一-鿿]+", "", s)


# question words that say nothing about the topic; ignored by the relevance gate
GENERIC = {"需要", "什么", "多少", "是否", "能否", "可以", "如何", "怎么", "怎样", "哪些", "能不", "不能",
           "是多", "有无", "应该", "应当", "吗", "请问", "几个"}
MIN_OVERLAP, MIN_OVERLAP_RATIO = 2, 0.3


def source_span(text: str, quote: str) -> "str | None":
    """The exact substring of `text` that equals `quote` ignoring whitespace/punctuation, else None."""
    keep = [i for i, ch in enumerate(text) if re.match(r"[0-9A-Za-z一-鿿]", ch)]
    flat, nq = "".join(text[i] for i in keep), _norm(quote)
    pos = flat.find(nq) if nq else -1
    if pos < 0:
        return None
    end = keep[pos + len(nq) - 1] + 1
    if end < len(text) and text[end] in "。；！？":  # keep the sentence-final mark
        end += 1
    return text[keep[pos]:end]


def relevant(question: str, quote: str) -> bool:
    """Lexical gate: the quoted source sentence must share enough topic terms with the question.
    Drops conclusions the model attached to a recalled block that does not actually address it."""
    qg = [g for g in search.query_terms(question)[0] if g not in GENERIC]
    if not qg:
        return True
    qt = _norm(quote)
    hit = sum(1 for g in qg if g in qt)
    return hit >= min(MIN_OVERLAP, len(qg)) and hit / len(qg) >= MIN_OVERLAP_RATIO


def build_messages(question: str, blocks: list[dict]) -> list[dict]:
    parts = []
    for i, r in enumerate(blocks, 1):
        parts.append(f"[块{i}] 《{r['title']}》{cite_label(r)}（{r['doc_type_label']}）\n{r['text']}")
    user = "【资料】\n" + "\n\n".join(parts) + f"\n\n【问题】{question}\n\n请按规则只输出 JSON。"
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def ask(con, question: str, doc_type: "str | None" = None) -> dict:
    question = question.strip()
    if not question:
        raise QAError("问题不能为空")
    model = pick_model()
    blocks = recall(con, question, doc_type)
    out = {"question": question, "model": model, "found": False, "answer": NOT_FOUND, "items": [],
           "sources": [_source(i, r) for i, r in enumerate(blocks, 1)]}
    if not blocks:
        return out
    msgs = build_messages(question, blocks)
    try:
        raw = _chat(model, msgs)
    except QAError:  # small models occasionally loop ("token repeat limit"): retry once, sampled differently
        raw = _chat(model, msgs, extra={"temperature": 0.2, "repeat_penalty": 1.15, "seed": 7})
    try:
        data = json.loads(raw)
    except ValueError:
        out["raw"] = raw[:500]
        return out
    items, seen = [], set()
    for it in data.get("items") or []:
        concl, quote = str(it.get("conclusion", "")).strip(), str(it.get("quote", "")).strip()
        nq = _norm(quote)
        if not concl or len(nq) < 4:
            continue
        try:
            stated = int(it.get("block"))
        except (TypeError, ValueError):
            stated = 0
        # the source is the recalled block that really contains the quote (the model's block number is
        # only a hint: small models often mis-number); a quote found in no block is fabricated -> dropped
        order = [stated] if 1 <= stated <= len(blocks) else []
        order += [i for i in range(1, len(blocks) + 1) if i != stated]
        b = next((i for i in order if nq in _norm(blocks[i - 1]["text"])), None)
        if b is None or (b, nq) in seen or not relevant(question, quote):
            continue
        quote = source_span(blocks[b - 1]["text"], quote)  # exact original wording and punctuation
        seen.add((b, nq))
        r, label = blocks[b - 1], cite_label(blocks[b - 1])
        # the displayed conclusion is the verbatim source sentence, never the model's paraphrase:
        # a paraphrase can flip the meaning (方可 -> 即可, 不得 -> 得) and cannot be verified
        items.append({"text": f"根据《{r['title']}》{label}：{quote}", "conclusion": quote, "quote": quote,
                      "model_wording": concl,
                      "title": r["title"], "clause": label, "chunk_id": r["chunk_id"], "doc_id": r["doc_id"],
                      "doc_type_label": r["doc_type_label"], "source_no": b})
        if len(items) >= 3:
            break
    # second local pass: keep only quotes that directly answer the question
    items = [x for x in items if _answers(model, question, x["quote"])]
    if data.get("found") and items:
        out.update(found=True, items=items, answer="\n".join(f"{i}. {x['text']}" for i, x in enumerate(items, 1)))
    return out


def _source(i: int, r: dict) -> dict:
    return {"no": i, "chunk_id": r["chunk_id"], "doc_id": r["doc_id"], "title": r["title"],
            "clause": cite_label(r), "doc_type": r["doc_type"], "doc_type_label": r["doc_type_label"],
            "text": r["text"]}
