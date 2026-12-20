# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2026 taxueseek
"""Source independence clustering via canonical URL, exact text, and pigeonhole-indexed MinHash."""
from __future__ import annotations

import math
import operator
import re
import unicodedata
from typing import Any, Sequence

_EQ = operator.eq
_WS_RE = re.compile(r"\s+")

from ..primitives.similarity import MINHASH_PERM, minhash_signature_k
from ..primitives.url_canon import canonical_url

__all__ = [
    "MIN_TEXT_LENGTH",
    "EXACT_MIN_LENGTH",
    "SIMILARITY_THRESHOLD",
    "WIRE_THRESHOLD",
    "DOC_MINHASH_PERM",
    "cluster_sources",
]

MIN_TEXT_LENGTH = 40
EXACT_MIN_LENGTH = 8
SIMILARITY_THRESHOLD = 0.82
WIRE_THRESHOLD = 0.55
DOC_MINHASH_PERM = 16

_WIRE_HEAD_RE = re.compile(
    r"^\s*(?:据|根据|综合)?\s*(?:新华社|中新社|路透社|美联社|法新社|德新社|"
    r"共同社|韩联社|中央社|澎湃新闻|财联社)"
    r"(?:.{0,20}?(?:电|讯|消息|报道|获悉|称|发布)|\s|[：:，,、]|\d{4}年)"
)
_WIRE_HEAD_EN_RE = re.compile(
    r"^\s*(?:\(?(?:Reuters|TASS|Xinhua|Kyodo|Yonhap|Jiji|DPA|dpa)\)?"
    r"(?:\s*[-–—:|]|\s+(?:reported|news|said|writes?|contributed)\b|\s*$)"
    r"|\(?(?:AP|AFP|ANI|EFE|ANSA|Bloomberg|Associated\s+Press|Agence\s+France-Presse|"
    r"AP\s+News|Bloomberg\s+News|Kyodo\s+News)\)?\s*(?:[-–—:|]|reported\b|said\b)"
    r"|[A-Z][A-Za-z0-9 .,'-]{1,36}\(\s*(?:Reuters|AP|AFP|ANI|EFE|ANSA|Bloomberg|DPA|TASS|"
    r"Xinhua|Kyodo|Yonhap|Jiji|Associated\s+Press|Agence\s+France-Presse)\s*\)\s*[-–—:|]"
    r"|(?:According\s+to|Per)\s+(?:Reuters|the\s+AP|AP|AFP|Bloomberg|DPA|TASS|Xinhua|ANI|Kyodo|Yonhap)\b"
    r"|By\s+(?:Reuters|AP|AFP|Bloomberg|Associated\s+Press|TASS|Xinhua)\b)",
    re.I,
)
_REPOST_MARKERS = (
    "转载", "综合报道", "转自", "摘自", "编译自", "译自", "综合自", "来源：", "来源:", "来源｜", "来源 |",
    "原文：", "原文:", "援引", "据援引", "reposted from", "via @", "credit:", "courtesy",
    "originally published", "originally appeared", "syndicated from", "republished from",
    "reprinted from", "with files from",
)
_REPOST_MARKERS_LOWER = tuple(m.lower() for m in _REPOST_MARKERS)
_REPOST_RE = re.compile("|".join(re.escape(m) for m in _REPOST_MARKERS_LOWER))


def _source_text(source: dict[str, Any]) -> str:
    claim = str(source.get("claim") or "")
    excerpt = str(source.get("excerpt") or "")
    if excerpt.strip() == "No excerpt supplied.":
        excerpt = ""
    return f"{claim} {excerpt}".strip()


def _exact_key(text: str) -> str:
    return _WS_RE.sub("", unicodedata.normalize("NFKC", text)).lower()


def _has_repost_marker(text: str) -> bool:
    return _REPOST_RE.search(text.lower()) is not None


def _has_wire_signal(source: dict[str, Any], body: str | None = None) -> bool:
    for field in ("claim", "excerpt"):
        head = str(source.get(field) or "")[:160]
        if head and (_WIRE_HEAD_RE.search(head) or _WIRE_HEAD_EN_RE.search(head)):
            return True
    text = body if body is not None else _source_text(source)
    return _has_repost_marker(text[:200]) or (len(text) > 200 and _has_repost_marker(text[-160:]))


class _UnionFind:
    def __init__(self, size: int) -> None:
        self.parent = list(range(size))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def _empty_result() -> dict[str, Any]:
    return {
        "total_independence": 0.0,
        "independent_cluster_count": 0,
        "clusters": [],
        "assignments": {},
        "signals": [],
    }


def cluster_sources(
    sources: Sequence[dict[str, Any]],
    *,
    perms: int = DOC_MINHASH_PERM,
) -> dict[str, Any]:
    """Cluster sources into independent provenance groups using URL, exact text, and pigeonhole MinHash."""
    rows: list[dict[str, Any]] = [
        s for s in sources if isinstance(s, dict) and s.get("key") and s.get("url")
    ]
    if not rows:
        return _empty_result()
    uf = _UnionFind(len(rows))
    signals: list[dict[str, str]] = []
    by_url: dict[str, int] = {}
    for i, source in enumerate(rows):
        key = canonical_url(str(source.get("url") or ""))
        if not key:
            continue
        if key in by_url:
            uf.union(by_url[key], i)
            signals.append({"keys": f"{rows[by_url[key]]['key']},{source['key']}", "signal": "canonical_url"})
        else:
            by_url[key] = i

    texts = [_source_text(s) for s in rows]
    wire_cache: dict[int, bool] = {}

    def _wire(idx: int) -> bool:
        val = wire_cache.get(idx)
        if val is None:
            val = _has_wire_signal(rows[idx], texts[idx])
            wire_cache[idx] = val
        return val

    eligible = [len(t) >= MIN_TEXT_LENGTH for t in texts]

    seen_exact: dict[str, int] = {}
    for i, text in enumerate(texts):
        key = _exact_key(text)
        if len(key) < EXACT_MIN_LENGTH:
            continue
        prior = seen_exact.get(key)
        if prior is None:
            seen_exact[key] = i
            continue
        uf.union(prior, i)
        signals.append({"keys": f"{rows[prior]['key']},{rows[i]['key']}", "signal": "exact_text"})

    n_perms = max(MINHASH_PERM, int(perms))
    sigs = [minhash_signature_k(texts[i], n_perms) if eligible[i] else () for i in range(len(rows))]
    # Pigeonhole exact candidate index: sim >= WIRE_THRESHOLD on n_perms lanes
    # guarantees at least one match within the first `probe_lanes` lanes.
    probe_lanes = max(1, n_perms - math.ceil(WIRE_THRESHOLD * n_perms) + 1)
    buckets: dict[tuple[int, int], list[int]] = {}
    for i, sig in enumerate(sigs):
        if not sig:
            continue
        for lane in range(min(probe_lanes, len(sig))):
            buckets.setdefault((lane, sig[lane]), []).append(i)

    checked_pairs: set[tuple[int, int]] = set()
    for members in buckets.values():
        if len(members) < 2:
            continue
        for idx_a in range(len(members)):
            i = members[idx_a]
            si = sigs[i]
            for idx_b in range(idx_a + 1, len(members)):
                j = members[idx_b]
                pair = (i, j) if i < j else (j, i)
                if pair in checked_pairs:
                    continue
                checked_pairs.add(pair)
                a, b = pair
                if uf.find(a) == uf.find(b):
                    continue
                sa = si if a == i else sigs[a]
                sj = sigs[b] if a == i else si
                hits = sum(map(_EQ, sa, sj))
                sim = hits / n_perms
                if sim >= SIMILARITY_THRESHOLD:
                    uf.union(a, b)
                    signals.append({"keys": f"{rows[a]['key']},{rows[b]['key']}", "signal": "body_shingle"})
                elif sim >= WIRE_THRESHOLD and (_wire(a) or _wire(b)):
                    uf.union(a, b)
                    signals.append({"keys": f"{rows[a]['key']},{rows[b]['key']}", "signal": "wire_syndication"})

    clusters: dict[int, list[int]] = {}
    for i in range(len(rows)):
        clusters.setdefault(uf.find(i), []).append(i)
    ordered = sorted(clusters.values(), key=lambda members: members[0])
    assignments: dict[str, dict[str, Any]] = {}
    cluster_rows: list[dict[str, Any]] = []
    total_independence = 0.0
    for cluster_id, members in enumerate(ordered, 1):
        root_key = str(rows[members[0]]["key"])
        score = 1.0 / len(members)
        total_independence += score * len(members)
        cluster_rows.append({
            "id": cluster_id,
            "root": root_key,
            "members": [str(rows[i]["key"]) for i in members],
            "independence": round(score, 4),
        })
        for i in members:
            assignments[str(rows[i]["key"])] = {
                "cluster": cluster_id,
                "root": root_key,
                "independence": round(score, 4),
            }
    return {
        "total_independence": round(total_independence, 4),
        "independent_cluster_count": len(ordered),
        "clusters": cluster_rows,
        "assignments": assignments,
        "signals": signals[:32],
    }
