#!/usr/bin/env python3
"""corpus_search.py — 离线语料检索（ARGO_RESEARCH_CORPUS 用）。

设计原则：
- 纯本地、确定性、无网络：只读 task.json 与 corpus/*.md。
- 与 super_search 同形输出：{title, url, snippet, source, score}，
  让 research.py 的取证/评分链路无需感知数据来自语料还是网络。
- 语料目录含 task.json 时按其 corpus 元数据读；否则递归扫 *.md/*.txt。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

_NUM_RE = re.compile(r"(?<![@\w])\d[\d,]*(?:\.\d+)?")
_LATIN_RE = re.compile(r"[a-z]{3,}")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _norm(text: Any) -> str:
    return " ".join(str(text or "").lower().split())


def _tokens(text: str) -> set[str]:
    s = _norm(text)
    latin = set(_LATIN_RE.findall(s))
    cjk = _CJK_RE.findall(s)
    bigrams = {"".join(cjk[i:i + 2]) for i in range(len(cjk) - 1)}
    return latin | bigrams


def _numbers(text: str) -> set[str]:
    return {m.replace(",", "") for m in _NUM_RE.findall(_norm(text)) if m.replace(",", "")}


def load_corpus(corpus_dir: str | Path) -> list[dict[str, Any]]:
    """读取语料目录，返回 [{url, title, text, type}]。"""
    base = Path(corpus_dir)
    if not base.is_dir():
        return []
    docs: list[dict[str, Any]] = []
    task_path = base / "task.json"
    if task_path.is_file():
        try:
            task = json.loads(task_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            task = {}
        for item in task.get("corpus") or []:
            if not isinstance(item, dict) or not item.get("path"):
                continue
            p = base / item["path"]
            text = p.read_text(encoding="utf-8") if p.exists() else ""
            docs.append({
                "url": str(item.get("url") or ""),
                "title": str(item.get("title") or ""),
                "text": text,
                "type": str(item.get("type") or ""),
            })
        return docs
    for p in sorted(base.rglob("*")):
        if p.is_file() and p.suffix.lower() in (".md", ".txt"):
            docs.append({
                "url": f"file://{p.resolve()}",
                "title": p.stem,
                "text": p.read_text(encoding="utf-8", errors="ignore"),
                "type": "local",
            })
    return docs


def score_doc(query: str, doc: dict[str, Any]) -> float:
    """查询与文档的确定性相关度：数字锚点优先，其次词元与标题重叠。"""
    text = str(doc.get("text") or "")
    qn, dn = _numbers(query), _numbers(text)
    qt, dt = _tokens(query), _tokens(text)
    score = 0.0
    if qn and dn:
        score += 2.0 * len(qn & dn) / max(1, len(qn))
    if qt:
        score += len(qt & dt) / max(1, len(qt))
        tt = _tokens(str(doc.get("title") or ""))
        if tt:
            score += 0.5 * len(qt & tt) / max(1, len(qt))
    return score


def search(query: str, corpus_dir: str | Path, n: int = 5) -> list[dict[str, Any]]:
    """在离线语料中检索，返回与 super_search 同形的 results 列表。"""
    docs = load_corpus(corpus_dir)
    scored: list[tuple[float, dict[str, Any]]] = []
    for d in docs:
        s = score_doc(query, d)
        if s > 0:
            scored.append((s, d))
    scored.sort(key=lambda pair: (-pair[0], pair[1].get("url") or ""))
    out: list[dict[str, Any]] = []
    for s, d in scored[:max(1, int(n))]:
        snippet = " ".join(str(d.get("text") or "").split())[:200]
        out.append({
            "title": d.get("title") or "",
            "url": d.get("url") or "",
            "snippet": snippet,
            "source": "corpus",
            "score": round(s, 4),
        })
    return out


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="离线语料检索")
    parser.add_argument("query")
    parser.add_argument("--corpus", required=True)
    parser.add_argument("-n", type=int, default=5)
    args = parser.parse_args()
    from cli_io import dumps
    print(dumps(search(args.query, args.corpus, args.n)))
