"""arXiv Atom API 查询编译与内嵌 arXiv ID 提取（纯 stdlib，零重依赖）。"""
from __future__ import annotations

import re

ARXIV_SYNTAX_RE = re.compile(r'(?:\b(?:all|ti|au|abs|co|jr|cat|rn|id):|\b(?:AND|OR|ANDNOT)\b|")')
_ARXIV_MODERN_ID_RE = re.compile(
    r"(?<![A-Za-z0-9./_-])(?:arXiv:)?(\d{4}\.\d{4,5}(?:v\d+)?)(?![A-Za-z0-9./_-])",
    re.IGNORECASE,
)
_ARXIV_LEGACY_ID_RE = re.compile(
    r"(?<![A-Za-z0-9./_-])(?:arXiv:)?((?:astro-ph|cond-mat|gr-qc|hep-ex|hep-lat|hep-ph|hep-th|math|math-ph|nlin|nucl-ex|nucl-th|physics|quant-ph|cs|q-bio|q-fin|stat)(?:\.[A-Za-z\-]+)?/\d{7}(?:v\d+)?)(?![A-Za-z0-9./_-])",
    re.IGNORECASE,
)
_ARXIV_STOPWORDS = frozenset({
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "of", "for", "in", "on", "to", "and", "or", "with", "from", "by",
    "at", "as", "it", "its", "you", "your", "all", "this", "that",
    "these", "those", "into", "over", "under", "about", "what", "when",
})


def extract_arxiv_ids(query: str) -> list[str]:
    """提取自然语言查询中内嵌的合法 arXiv ID（现代 YYMM.NNNNN 与旧式 archive/YYMMNNN）。

    现代 arXiv 编号自 2007 年 4 月（0704）启用，据此过滤版本号与普通小数
    （如 2024.1000、1234.5678、0601.1234），避免误走 id_list=。
    """
    q = (query or "").strip()
    if not q:
        return []
    found: list[tuple[int, str]] = []
    for m in _ARXIV_MODERN_ID_RE.finditer(q):
        aid = m.group(1)
        yy, mm = int(aid[:2]), int(aid[2:4])
        if 1 <= mm <= 12 and (yy > 7 or (yy == 7 and mm >= 4)):
            found.append((m.start(), aid))
    for m in _ARXIV_LEGACY_ID_RE.finditer(q):
        found.append((m.start(), m.group(1)))
    found.sort(key=lambda x: x[0])
    seen: set[str] = set()
    out: list[str] = []
    for _, aid in found:
        key = aid.lower()
        if key not in seen:
            seen.add(key)
            out.append(aid)
    return out


_ARXIV_QUESTION_LEADS = frozenset({
    "what", "how", "why", "when", "where", "which", "who", "compare",
    "difference", "differences", "explain", "is", "are", "does", "do", "can",
})


def format_arxiv_query(query: str) -> str:
    """将自然语言查询编译为 arXiv Atom API 语法，避免裸多词退化为 OR 噪声。"""
    q = (query or "").strip()
    if not q:
        return ""
    if ARXIV_SYNTAX_RE.search(q) or not q.isascii():
        return q
    raw_tokens = [t.strip(".,;:!?()[]{}") for t in q.split()]
    tokens = [t for t in raw_tokens if t]
    if not tokens:
        return q
    if len(tokens) >= 2:
        without_platform = [t for t in tokens if t.casefold() != "arxiv"]
        if len(without_platform) >= 2:
            tokens = without_platform
    if len(tokens) == 1:
        return f"all:{tokens[0]}"
    stop_count = sum(1 for t in tokens if t.casefold() in _ARXIV_STOPWORDS)
    is_question = q.endswith("?") or tokens[0].casefold() in _ARXIV_QUESTION_LEADS
    if not is_question and 3 <= len(tokens) <= 7 and stop_count >= 2:
        return f'all:"{" ".join(tokens)}"'
    content = [t for t in tokens if t.casefold() not in _ARXIV_STOPWORDS and t.casefold() not in _ARXIV_QUESTION_LEADS][:8]
    if not content:
        return f'all:"{" ".join(tokens)}"'
    return " AND ".join(f"all:{t}" for t in content)
