#!/usr/bin/env python3
"""source_independence.py — Wide Research 来源独立性审计（方案 B）。"""
from __future__ import annotations
import argparse, json, re, sys, unicodedata
from pathlib import Path
from typing import Any
sys.path.insert(0, str(Path(__file__).resolve().parent))
from cache_similarity import _MINHASH_PERM, _signature, query_similarity  # noqa: E402
from cli_io import dumps  # noqa: E402
from url_canon import canonical_url  # noqa: E402
MIN_TEXT_LENGTH = 40
EXACT_MIN_LENGTH = 8
SIMILARITY_THRESHOLD = 0.82
WIRE_THRESHOLD = 0.55
_WIRE_HEAD_RE = re.compile(r"^\s*(?:据|根据|综合)?\s*(?:新华社|中新社|路透社|美联社|法新社|德新社|" r"共同社|韩联社|中央社|澎湃新闻|财联社)" r"(?:.{0,20}?(?:电|讯|消息|报道|获悉|称|发布)|\s|[：:，,、]|\d{4}年)")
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
_REPOST_MARKERS = ("转载", "转自", "摘自", "编译自", "译自", "综合自", "来源：", "来源:", "来源｜", "来源 |", "原文：", "原文:", "援引", "据援引", "reposted from", "via @", "credit:", "courtesy", "originally published", "originally appeared", "syndicated from", "republished from", "reprinted from", "with files from")
_REPOST_MARKERS_LOWER = tuple(m.lower() for m in _REPOST_MARKERS)
def _source_text(source: dict[str, Any]) -> str:
    claim = str(source.get("claim") or ""); excerpt = str(source.get("excerpt") or "")
    if excerpt.strip() == "No excerpt supplied.": excerpt = ""
    return f"{claim} {excerpt}".strip()
def _exact_key(text: str) -> str: return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).lower()
def _has_repost_marker(text: str) -> bool: lowered = text.lower(); return any(marker in lowered for marker in _REPOST_MARKERS_LOWER)
def _has_wire_signal(source: dict[str, Any]) -> bool:
    head_hit = any(_WIRE_HEAD_RE.search(str(source.get(field) or "")[:160]) or _WIRE_HEAD_EN_RE.search(str(source.get(field) or "")[:160]) for field in ("claim", "excerpt"))
    if head_hit: return True
    body = _source_text(source)
    return _has_repost_marker(body[:200]) or _has_repost_marker(body[-160:])
class _UnionFind:
    def __init__(self, size: int) -> None: self.parent = list(range(size))
    def find(self, x: int) -> int:
        while self.parent[x] != x: self.parent[x] = self.parent[self.parent[x]]; x = self.parent[x]
        return x
    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb: self.parent[max(ra, rb)] = min(ra, rb)
def cluster_sources(sources: list[dict[str, Any]]) -> dict[str, Any]:
    """按三类信号聚类，返回紧凑 JSON 结构（不含正文）。"""
    rows: list[dict[str, Any]] = [s for s in sources if isinstance(s, dict) and s.get("key") and s.get("url")]
    if not rows: return _empty_result()
    uf = _UnionFind(len(rows))
    signals: list[dict[str, str]] = []
    by_url: dict[str, int] = {}
    for i, source in enumerate(rows):
        key = canonical_url(str(source.get("url") or ""))
        if not key: continue
        if key in by_url:
            uf.union(by_url[key], i)
            signals.append({"keys": f"{rows[by_url[key]]['key']},{source['key']}", "signal": "canonical_url"})
        else:
            by_url[key] = i
    texts = [_source_text(s) for s in rows]; has_wire = [_has_wire_signal(s) for s in rows]; eligible = [len(t) >= MIN_TEXT_LENGTH for t in texts]
    seen_exact: dict[str, int] = {}
    for i, text in enumerate(texts):
        key = _exact_key(text)
        if len(key) < EXACT_MIN_LENGTH: continue
        prior = seen_exact.get(key)
        if prior is None: seen_exact[key] = i; continue
        uf.union(prior, i)
        signals.append({"keys": f"{rows[prior]['key']},{rows[i]['key']}", "signal": "exact_text"})
    sigs = [_signature(texts[i]) if eligible[i] else () for i in range(len(rows))]
    # Pigeonhole exact candidate index: sim >= 0.55 on 8 lanes requires >=5 matches,
    # so any qualifying pair must match on at least one of the first 4 lanes.
    probe_lanes = max(1, _MINHASH_PERM - int(WIRE_THRESHOLD * _MINHASH_PERM))
    buckets: dict[tuple[int, int], list[int]] = {}
    for i, sig in enumerate(sigs):
        if not sig: continue
        for lane in range(min(probe_lanes, len(sig))):
            buckets.setdefault((lane, sig[lane]), []).append(i)
    checked_pairs: set[tuple[int, int]] = set()
    for members in buckets.values():
        if len(members) < 2: continue
        for idx_a in range(len(members)):
            i = members[idx_a]
            si = sigs[i]
            for idx_b in range(idx_a + 1, len(members)):
                j = members[idx_b]
                pair = (i, j) if i < j else (j, i)
                if pair in checked_pairs: continue
                checked_pairs.add(pair)
                a, b = pair
                if uf.find(a) == uf.find(b): continue
                sj = sigs[b] if a == i else si
                sa = si if a == i else sigs[a]
                hits = sum(1 for x, y in zip(sa, sj) if x == y)
                sim = hits / _MINHASH_PERM
                if sim >= SIMILARITY_THRESHOLD or (sim >= WIRE_THRESHOLD and (has_wire[a] or has_wire[b])):
                    uf.union(a, b); signal = "wire_syndication" if (sim < SIMILARITY_THRESHOLD and (has_wire[a] or has_wire[b])) else "body_shingle"
                    signals.append({"keys": f"{rows[a]['key']},{rows[b]['key']}", "signal": signal})
    clusters: dict[int, list[int]] = {}
    for i in range(len(rows)): clusters.setdefault(uf.find(i), []).append(i)
    ordered = sorted(clusters.values(), key=lambda members: members[0])
    assignments: dict[str, dict[str, Any]] = {}
    cluster_rows: list[dict[str, Any]] = []
    total_independence = 0.0
    for cluster_id, members in enumerate(ordered, 1):
        root_key = str(rows[members[0]]["key"]); score = 1.0 / len(members); total_independence += score * len(members)
        cluster_rows.append({"id": cluster_id, "root": root_key, "members": [str(rows[i]["key"]) for i in members], "independence": round(score, 4)})
        for i in members: assignments[str(rows[i]["key"])] = {"cluster": cluster_id, "root": root_key, "independence": round(score, 4)}
    return {"total_independence": round(total_independence, 4), "independent_cluster_count": len(ordered), "clusters": cluster_rows, "assignments": assignments, "signals": signals[:32]}
def _empty_result() -> dict[str, Any]: return {"total_independence": 0.0, "independent_cluster_count": 0, "clusters": [], "assignments": {}, "signals": []}
def _load_sources(raw: str) -> list[dict[str, Any]]:
    text = (raw or "").strip()
    if not text: return []
    value = json.loads(text)
    if isinstance(value, dict): value = value.get("sources") or []
    if not isinstance(value, list): raise ValueError("sources 须为 JSON 数组")
    return value
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0]); parser.add_argument("--sources", default="", help="来源 JSON 数组（含 key/url/claim/excerpt）"); args = parser.parse_args(argv)
    try:
        sources = _load_sources(args.sources)
    except (json.JSONDecodeError, ValueError) as exc:
        print(f"source_independence: 输入不合法: {exc}", file=sys.stderr)
        return 2
    print(dumps(cluster_sources(sources))); return 0
if __name__ == "__main__": raise SystemExit(main())
