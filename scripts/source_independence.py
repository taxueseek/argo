#!/usr/bin/env python3
"""source_independence.py — Wide Research 来源独立性审计（方案 B）。

解决的问题：账本里的 S1..Sn 是「URL 数」，不是「独立出处数」。同一通稿被
五家转载，consensus 会得到 5 个来源并把结论抬到 high；第一性原理要求按
独立出处计数。本模块只做机械聚类，判据限定为可复现的三类信号：

  1. canonical URL：复用 url_canon.canonical_url，折叠追踪参数、www、AMP、
     尾斜杠与 fragment 等同一资源的 URL 变体。
  2. 正文 shingle 相似度：复用 cache_similarity.query_similarity（字符 3-gram
     MinHash），同站或跨站转载同一通稿时高相似。短正文或弱相似不聚类，避免误伤。
     去空白后逐字相同、且不少于 8 个字符的正文不受这条长度门槛限制。
  3. 通讯社/转载特征：以通讯社电头开头或带明确转载标记，且正文足够相似时
     聚为一簇。只用标记做弱信号，不因标记本身把不同内容硬并。

每簇给一个 root（簇内按账本顺序最早者）。簇内每个成员（含 root）记
1/簇大小，一簇合计 1.0；total_independence 是各簇之和，等于「独立出处数」。
wide_research.evaluate_gates 据此把「多源交叉印证」改成「独立性总和 ≥ 2」，
虚假共识（含单源）降 cap 到 medium；真正独立来源不改变行为。

用法：
    python3 scripts/source_independence.py --sources '<sources JSON>'
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cache_similarity import query_similarity  # noqa: E402
from cli_io import dumps  # noqa: E402
from url_canon import canonical_url  # noqa: E402

MIN_TEXT_LENGTH = 40
EXACT_MIN_LENGTH = 8
SIMILARITY_THRESHOLD = 0.82
WIRE_THRESHOLD = 0.55

# 通讯社电头开头特征；只做弱信号，仍要过正文相似度门槛。
# 覆盖「路透社报道」「据路透社消息」「新华社北京1月1日电」等常见电头形态。
_WIRE_HEAD_RE = re.compile(
    r"^\s*(?:据|根据|综合)?\s*(?:新华社|中新社|路透社|美联社|法新社|德新社|"
    r"共同社|韩联社|中央社|澎湃新闻|财联社)"
    r"(?:.{0,20}?(?:电|讯|消息|报道|获悉|称|发布)|\s|[：:，,、]|\d{4}年)"
)
# 英文通讯社电头：此前只认中文电头，英文同稿（路透/AP/法新社/彭博/dpa/塔斯社等）
# 即便 sim 0.75 也只靠 0.82 的硬门槛，转载被算成多个独立出处。同样只做弱信号。
# 短名（AP、AFP、ANI）与可作普通词的名字（Bloomberg）要求后接报道动词或破折号，
# 避免「AP tests」「Approvals」这类正文开头误亮。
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
    "转载", "转自", "摘自", "编译自", "译自", "综合自", "来源：", "来源:", "来源｜", "来源 |",
    "原文：", "原文:", "援引", "据援引",
    "reposted from", "via @", "credit:", "courtesy",
    "originally published", "originally appeared", "syndicated from",
    "republished from", "reprinted from", "with files from",
)
# 英文标记按小写比对：文末的「Originally published by」首字母常大写。
_REPOST_MARKERS_LOWER = tuple(m.lower() for m in _REPOST_MARKERS)


def _source_text(source: dict[str, Any]) -> str:
    claim = str(source.get("claim") or "")
    excerpt = str(source.get("excerpt") or "")
    if excerpt.strip() == "No excerpt supplied.":
        excerpt = ""
    return f"{claim} {excerpt}".strip()


def _exact_key(text: str) -> str:
    """逐字相同的判据：NFKC + 小写后去掉全部空白。短于 8 字不参与，避免「同上」互粘。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).lower()


def _has_repost_marker(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in _REPOST_MARKERS_LOWER)


def _has_wire_signal(source: dict[str, Any]) -> bool:
    """电头只认 claim 与 excerpt 各自的开头：合并后 claim 在前会把 excerpt 的
    电头推出 160 字窗口，弱信号就永远点不着。转载标记同时看正文开头与结尾——
    「来源：」「Originally published by」在聚合页通常落在文末。"""
    head_hit = any(
        _WIRE_HEAD_RE.search(str(source.get(field) or "")[:160])
        or _WIRE_HEAD_EN_RE.search(str(source.get(field) or "")[:160])
        for field in ("claim", "excerpt")
    )
    if head_hit:
        return True
    body = _source_text(source)
    return _has_repost_marker(body[:200]) or _has_repost_marker(body[-160:])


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


def cluster_sources(sources: list[dict[str, Any]]) -> dict[str, Any]:
    """按三类信号聚类，返回紧凑 JSON 结构（不含正文）。"""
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
    has_wire = [_has_wire_signal(s) for s in rows]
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

    for i in range(len(rows)):
        if not eligible[i]:
            continue
        for j in range(i + 1, len(rows)):
            if not eligible[j]:
                continue
            sim = query_similarity(texts[i], texts[j])
            if sim >= SIMILARITY_THRESHOLD or (
                sim >= WIRE_THRESHOLD and (has_wire[i] or has_wire[j])
            ):
                uf.union(i, j)
                signal = "wire_syndication" if (
                    sim < SIMILARITY_THRESHOLD and (has_wire[i] or has_wire[j])
                ) else "body_shingle"
                signals.append({"keys": f"{rows[i]['key']},{rows[j]['key']}", "signal": signal})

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


def _empty_result() -> dict[str, Any]:
    return {
        "total_independence": 0.0,
        "independent_cluster_count": 0,
        "clusters": [],
        "assignments": {},
        "signals": [],
    }


def _load_sources(raw: str) -> list[dict[str, Any]]:
    text = (raw or "").strip()
    if not text:
        return []
    value = json.loads(text)
    if isinstance(value, dict):
        value = value.get("sources") or []
    if not isinstance(value, list):
        raise ValueError("sources 须为 JSON 数组")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sources", default="", help="来源 JSON 数组（含 key/url/claim/excerpt）")
    args = parser.parse_args(argv)
    try:
        sources = _load_sources(args.sources)
    except (json.JSONDecodeError, ValueError) as exc:
        print(f"source_independence: 输入不合法: {exc}", file=sys.stderr)
        return 2
    print(dumps(cluster_sources(sources)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
