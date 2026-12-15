# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2026 taxueseek
"""Sentence-level co-occurrence and rarity bridge activation for offline two-hop retrieval."""
from __future__ import annotations

import math
import re
from typing import Any, Mapping, Sequence

__all__ = [
    "extract_bridge_terms_from_text",
    "query_cooccurrence_units",
    "activate_bridge_terms",
]

_EN_STOPWORDS = frozenset({
    "on", "in", "at", "to", "of", "by", "as", "is", "be", "or", "an", "it",
    "we", "he", "us", "up", "so", "no", "if", "do", "go",
    "the", "and", "for", "that", "this", "with", "from", "have", "has", "had",
    "are", "was", "were", "been", "being", "will", "would", "could", "should",
    "can", "may", "might", "not", "but", "into", "onto", "over", "under",
    "about", "after", "before", "between", "through", "during", "without",
    "within", "also", "more", "most", "other", "some", "such", "than", "then",
    "them", "they", "their", "there", "these", "those", "when", "where",
    "which", "while", "who", "whom", "what", "how", "why", "all", "any",
    "both", "each", "few", "many", "much", "only", "own", "same", "very",
    "just", "def", "class", "return", "import", "none", "true", "false",
    "uses", "using", "used", "relies", "rely", "based", "created", "create",
    "made", "make", "built", "build", "memory", "model", "system",
})
_ZH_FUNC_SPLIT = re.compile(
    r"(?:宣布|完成|正式|全资|收购|并购|任命|离职|加盟|加入|推出|发布|采用|独家|供应|供货|担任|位于|属于|成为|负责)"
    r"|[的了是在和与为对从被把由给让向于将及等或而也都就但这那个中上下内外之以所其并仍已曾又很更最可会要能想]"
)
_SENT_SPLIT_RE = re.compile(r"[。！？!?\n;；]+")
_EN_TERM_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9_.-]{1,}\b")
_ZH_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")


def extract_bridge_terms_from_text(text: str) -> list[str]:
    """Extract candidate Latin and CJK entity/concept terms from a passage."""
    out: list[str] = []
    for m in _EN_TERM_RE.finditer(text or ""):
        tok = m.group(0).strip("._-")
        if len(tok) >= 2 and tok.lower() not in _EN_STOPWORDS:
            out.append(tok)
    for run in _ZH_RUN_RE.findall(text or ""):
        for seg in _ZH_FUNC_SPLIT.split(run):
            seg = seg.strip()
            if 2 <= len(seg) <= 12:
                out.append(seg)
    return out


def query_cooccurrence_units(text: str) -> set[str]:
    """Extract lowercase query/sentence units (Latin tokens + CJK bigrams) for co-occurrence matching."""
    units: set[str] = set()
    for t in extract_bridge_terms_from_text(text):
        low = t.lower()
        units.add(low)
        if not low.isascii() and len(low) >= 3:
            for i in range(len(low) - 1):
                units.add(low[i : i + 2])
    return units


def activate_bridge_terms(
    query: str,
    seeds: Sequence[Mapping[str, Any]],
    *,
    max_terms: int = 3,
) -> list[dict[str, Any]]:
    """Activate second-hop bridge terms from first-hop seed passages via sentence-level co-occurrence x IDF.

    Each seed mapping expects `text` (str), `score` (float), and optional `path` (str).
    """
    if not seeds or max_terms <= 0:
        return []
    q_units = query_cooccurrence_units(query)
    q_low = (query or "").lower()
    n_docs = len(seeds)
    max_s = max((float(s.get("score", 0.0) or 0.0) for s in seeds), default=1.0) or 1.0

    doc_tf: list[dict[str, int]] = []
    doc_sents: list[list[tuple[set[str], set[str]]]] = []
    display: dict[str, str] = {}
    df: dict[str, int] = {}
    q_df: dict[str, int] = {}

    for s in seeds:
        text = str(s.get("text") or "")
        tf: dict[str, int] = {}
        for t in extract_bridge_terms_from_text(text):
            k = t.lower()
            tf[k] = tf.get(k, 0) + 1
            if k not in display or (
                any(c.isupper() for c in t) and not any(c.isupper() for c in display[k])
            ):
                display[k] = t
        doc_tf.append(tf)
        for k in tf:
            df[k] = df.get(k, 0) + 1
        pairs: list[tuple[set[str], set[str]]] = []
        seen_q: set[str] = set()
        for sent in _SENT_SPLIT_RE.split(text):
            sent = sent.strip()
            if not sent:
                continue
            st = {t.lower() for t in extract_bridge_terms_from_text(sent)}
            su = query_cooccurrence_units(sent)
            seen_q |= su & q_units
            pairs.append((st, su))
        doc_sents.append(pairs)
        for u in seen_q:
            q_df[u] = q_df.get(u, 0) + 1

    def _idf(c: int) -> float:
        return math.log((n_docs - c + 0.5) / (c + 0.5) + 1.0)

    best: dict[str, dict[str, Any]] = {}
    for idx, s in enumerate(seeds):
        w_d = 0.5 + 0.5 * (float(s.get("score", 0.0) or 0.0) / max_s)
        for k, freq in doc_tf[idx].items():
            if k in q_units or k in q_low:
                continue
            idf_t = _idf(df.get(k, 1))
            g_q = 0.0
            for st, su in doc_sents[idx]:
                if k in st:
                    ov = su & q_units
                    if ov:
                        g_q = max(g_q, sum(_idf(q_df.get(u, 1)) for u in ov))
            prio = w_d * (1.0 + math.log(freq)) * idf_t * (1.0 + g_q)
            disp = display.get(k, k)
            if disp.isascii() and (any(c.isupper() for c in disp) or any(c.isdigit() for c in disp)):
                prio *= 1.25
            prev = best.get(k)
            if prev is None or prio > prev["priority"]:
                best[k] = {
                    "term": disp,
                    "priority": round(prio, 4),
                    "cooccur": round(g_q, 4),
                    "seed_path": str(s.get("path") or ""),
                }
    ranked = sorted(best.values(), key=lambda x: (x["priority"], x["cooccur"]), reverse=True)
    return ranked[:max_terms]
