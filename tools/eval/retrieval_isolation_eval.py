#!/usr/bin/env python3
"""retrieval_isolation_eval.py — 检索器隔离评测（C 方案）。

## 解决什么问题

仓库现有的评测各管一段，但都回答不了同一个问题：**改了检索/重排之后，
分数变化该归因给谁**。

  - `ranking_eval.py`   合成引擎输出，MRR 地板恒 1.0 → 只能防回归，无分辨力；
  - `replay_eval.py`    真实返回重跑全流程，但没有分级标注，只比 kept/bytes；
  - `matrix_search_eval` 只判路由选得对不对（布尔）。

本脚本按 BrowseComp-Plus（ACL 2026 Main）的核心方法做隔离：
**固定一侧、只换另一侧**，让归因唯一。

两个正交的隔离维度：

  1. `--layer retriever`：固定重排器，逐引擎单独评测。
     「这个源自己返回的东西好不好」与「融合/重排把它用得好不好」是两件事，
     混在端到端分数里永远分不开。逐引擎 nDCG 直接量检索器本体。

  2. `--layer reranker`：固定检索结果，只换相关性算子。
     同一批真实返回，BM25 开/关各跑一遍，位次差异全部归因给算子本身。

## 关于标注（重要，先读再信数字）

真实返回**没有人工相关度分级**。本脚本给三种口径，各自的可信边界写死在这里：

  - `--labels consensus`（默认）：被 ≥2 个独立引擎同时返回的 URL 记为相关。
    客观、可复现、零人工。**但它偏袒融合类改动**——RRF 与共识先验本来就
    吃这个信号，用它评「共识加权」等于自证。评价相关性算子时尚可（BM25
    不看共识），评价融合改动时必须换口径。
  - `--labels engine-agreement`：以某个引擎（`--oracle <engine>`）的排序为
    参照，测另一个引擎与它的 top-k 重合。用于「A 源能不能替代 B 源」这类
    判断，不用于绝对质量。
  - `--labels none`：只报位次变动（churn）与 top-k 组成差异，不做质量结论。
    需要人眼 spot check 时用这个——本脚本会打印前后对照表。

任何口径都不等于「内容正确」。要看正确性走 `argo search --verify` 抓正文。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("ARGO_STATE_DIR", tempfile.mkdtemp(prefix="argo-retiso-"))

SCRIPT_DIR = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

DEFAULT_DATA = SCRIPT_DIR.parent / "tests" / "golden" / "pipeline_golden.json"


# ── 数据装载 ──────────────────────────────────────────────────────────────────

def _load(path: Path) -> list[dict]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    return doc.get("cases") or []


def _engine_lists(case: dict) -> dict[str, list[dict]]:
    """把录制数据还原成 {engine: [rows]}，只取每引擎的第一次调用。

    重跑时同一引擎可能被调用多次（重试/变体召回），第一次才是「它对这个
    查询的原始回答」。取后续调用会把重试策略的差异混进来。
    """
    out: dict[str, list[dict]] = {}
    for eng, attempts in (case.get("engines") or {}).items():
        if not attempts:
            continue
        rows = attempts[0] if isinstance(attempts[0], list) else []
        clean = [dict(r) for r in rows if isinstance(r, dict) and "error" not in r]
        if clean:
            out[eng] = clean
    return out


# ── 指标 ──────────────────────────────────────────────────────────────────────

def _dcg(grades: list[float]) -> float:
    return sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(grades))


def ndcg_at_k(ranked: list[dict], labels: dict[str, int], k: int = 10) -> float | None:
    """graded nDCG@k。labels 为 {canonical_url: grade}，无标注返回 None。"""
    if not labels:
        return None
    from url_canon import canonical_url
    grades: list[float] = []
    seen: set[str] = set()
    for r in ranked:
        u = canonical_url(r.get("url", "") or "")
        if not u or u in seen:
            continue
        seen.add(u)
        grades.append(float(labels.get(u, 0)))
        if len(grades) >= k:
            break
    if not grades:
        return 0.0
    ideal = sorted((float(g) for g in labels.values()), reverse=True)[:k]
    idcg = _dcg(ideal)
    if idcg <= 0:
        return None
    return round(min(1.0, _dcg(grades) / idcg), 4)


def mrr_at_k(ranked: list[dict], labels: dict[str, int], k: int = 10,
             rel_grade: int = 1) -> float:
    from url_canon import canonical_url
    for i, r in enumerate(ranked[:k], 1):
        u = canonical_url(r.get("url", "") or "")
        if labels.get(u, 0) >= rel_grade:
            return round(1.0 / i, 4)
    return 0.0


def _urls(rows: list[dict]) -> list[str]:
    from url_canon import canonical_url
    out, seen = [], set()
    for r in rows:
        u = canonical_url(r.get("url", "") or "")
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out


def churn(before: list[dict], after: list[dict], k: int = 10) -> dict:
    """两套排序的位次变动：进了谁、掉了谁、动了多少位。"""
    b, a = _urls(before)[:k], _urls(after)[:k]
    bs, as_ = set(b), set(a)
    moved = sum(1 for u in (bs & as_) if b.index(u) != a.index(u))
    return {
        "entered": [u for u in a if u not in bs],
        "left": [u for u in b if u not in as_],
        "moved": moved,
        "stable": len(bs & as_) - moved,
        "top1_before": b[0] if b else None,
        "top1_after": a[0] if a else None,
    }


# ── 标注构造 ──────────────────────────────────────────────────────────────────

def build_labels(lists: dict[str, list[dict]], mode: str,
                 oracle: str | None = None,
                 judged: dict[str, int] | None = None) -> dict[str, int]:
    if mode == "none":
        return {}
    from url_canon import canonical_url
    if mode == "judged":
        # 人工标注优先：真实 Argo 返回里跨引擎 URL 重叠近乎为零（实测 10 条
        # 查询最多 12 引擎只重叠 2 对），consensus 口径在现场不可用。
        return dict(judged or {})
    if mode == "consensus":
        counts: dict[str, int] = {}
        for rows in lists.values():
            for u in set(_urls(rows)):
                counts[u] = counts.get(u, 0) + 1
        # 2 源同意 = grade 1，3 源以上 = grade 2（更强的独立印证）
        return {u: (2 if n >= 3 else 1) for u, n in counts.items() if n >= 2}
    if mode == "engine-agreement":
        if not oracle or oracle not in lists:
            return {}
        return {canonical_url(u): 1 for u in _urls(lists[oracle])}
    raise SystemExit(f"未知标注口径：{mode}")


# ── 隔离评测 ──────────────────────────────────────────────────────────────────

def _rerank(query: str, rows: list[dict], domain: str) -> list[dict]:
    from search import local_five_dim_rerank
    return local_five_dim_rerank(query, rows, domain=domain, top_n=len(rows))


def eval_retriever(cases: list[dict], label_mode: str, oracle: str | None,
                   k: int, judge: dict[str, dict] | None = None) -> dict:
    """逐引擎评测：每个源自己返回的排序质量（固定重排器）。"""
    per_engine: dict[str, list[float]] = {}
    per_engine_mrr: dict[str, list[float]] = {}
    for case in cases:
        lists = _engine_lists(case)
        judged = (judge or {}).get(case["id"], {}).get("relevant") if judge else None
        # 逐引擎标注：consensus 口径要排除引擎自己，否则「自己返回的必然命中自己」
        for eng, rows in lists.items():
            if label_mode == "judged":
                labels = build_labels(lists, "judged", judged=judged)
            elif label_mode == "engine-agreement":
                if not oracle or eng == oracle:
                    continue
                labels = build_labels(lists, "engine-agreement", oracle)
            else:
                others = {e: r for e, r in lists.items() if e != eng}
                labels = build_labels(others, label_mode)
            if not labels:
                continue
            ranked = _rerank(case["query"], rows, case.get("domain", "general"))
            s = ndcg_at_k(ranked, labels, k)
            if s is not None:
                per_engine.setdefault(eng, []).append(s)
                per_engine_mrr.setdefault(eng, []).append(mrr_at_k(ranked, labels, k))
    rows = []
    for eng, vals in per_engine.items():
        mrr = per_engine_mrr.get(eng) or [0.0]
        rows.append({
            "engine": eng, "n": len(vals),
            "ndcg": round(sum(vals) / len(vals), 4),
            "mrr": round(sum(mrr) / len(mrr), 4),
        })
    rows.sort(key=lambda r: (-r["ndcg"], -r["n"]))
    return {"layer": "retriever", "label_mode": label_mode, "k": k, "engines": rows}


def eval_reranker(cases: list[dict], label_mode: str, oracle: str | None,
                  k: int, b_values: list[float],
                  judge: dict[str, dict] | None = None) -> dict:
    """固定检索结果，只换相关性算子（BM25 开/关 × 长度归一化 b）。

    开关走环境变量而不是打补丁：`relevance_bm25_enabled()` 每次调用都读
    环境，改 env 即可，与生产代码读同一个真源。直接改写模块函数会让
    「评测跑了什么」和「线上跑什么」变成两套逻辑。
    """
    import rank_signals as rs

    variants: dict[str, list[float]] = {}
    churn_rows: dict[str, list[dict]] = {}
    prev_env = os.environ.get("ARGO_RELEVANCE_BM25")
    prev_b = rs._BM25_B

    try:
        # b < 0 表示「关掉 BM25，纯覆盖率」，作为对照基线
        for b in b_values:
            if b < 0:
                os.environ["ARGO_RELEVANCE_BM25"] = "0"
                name = "coverage_only"
            else:
                os.environ["ARGO_RELEVANCE_BM25"] = "1"
                rs._BM25_B = b
                name = f"bm25_b{b:g}"

            for case in cases:
                lists = _engine_lists(case)
                if not lists:
                    continue
                labels = build_labels(
                    lists, label_mode, oracle,
                    judged=(judge or {}).get(case["id"], {}).get("relevant")
                    if judge else None)
                pool = _dedupe_pool(lists)
                ranked = _rerank(case["query"], pool, case.get("domain", "general"))
                s = ndcg_at_k(ranked, labels, k) if labels else None
                if s is not None:
                    variants.setdefault(name, []).append(s)
                if name in ("coverage_only", f"bm25_b{prev_b}"):
                    churn_rows.setdefault(name, []).append(
                        {"id": case["id"], "top": _urls(ranked)[:5]})
    finally:
        rs._BM25_B = prev_b
        if prev_env is None:
            os.environ.pop("ARGO_RELEVANCE_BM25", None)
        else:
            os.environ["ARGO_RELEVANCE_BM25"] = prev_env

    rows = [{"variant": n, "n": len(v), "ndcg": round(sum(v) / len(v), 4)}
            for n, v in sorted(variants.items())]
    return {"layer": "reranker", "label_mode": label_mode, "k": k,
            "variants": rows, "topk": churn_rows}


def _dedupe_pool(lists: dict[str, list[dict]]) -> list[dict]:
    """跨引擎合并去重（同一 URL 只留第一条，保留其 source）。"""
    seen: set[str] = set()
    pool: list[dict] = []
    for rows in lists.values():
        for r in rows:
            u = r.get("url", "") or ""
            if u and u in seen:
                continue
            seen.add(u)
            pool.append(r)
    return pool


# ── CLI ───────────────────────────────────────────────────────────────────────

def main() -> int:
    ap = argparse.ArgumentParser(description="检索器隔离评测")
    ap.add_argument("--data", help=f"录制数据（默认 {DEFAULT_DATA.name}）")
    ap.add_argument("--layer", choices=["retriever", "reranker", "both"],
                    default="both")
    ap.add_argument("--labels", choices=["consensus", "engine-agreement",
                                        "judged", "none"],
                    default="consensus")
    ap.add_argument("--judge", help="人工标注文件（--labels judged 时必填）")
    ap.add_argument("--oracle", help="engine-agreement 口径的参照引擎")
    ap.add_argument("-k", type=int, default=10)
    ap.add_argument("--b-values", default="0.0,0.3,0.5,0.75",
                    help="reranker 层的长度归一化扫描")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--case", help="只看某条（query 子串匹配），打印覆盖率与 "
                                   "BM25 两种算法的 top-k 前后对照")
    args = ap.parse_args()

    path = Path(args.data) if args.data else DEFAULT_DATA
    cases = _load(path)
    if args.case:
        # 单条对照（人眼 spot check 用）：同一批真实候选，只换相关性算子。
        # 上面的 --labels none 口径正是为此设计——只报位次变动，不做质量结论。
        needle = args.case.strip().lower()
        cases = [c for c in cases
                 if needle in str(c.get("query", "")).lower()
                 or needle == str(c.get("id", "")).lower()]
        if not cases:
            print(f"没有匹配 --case 的录制用例：{args.case}", file=sys.stderr)
            return 2
    if not cases:
        print(f"没有可用数据：{path}", file=sys.stderr)
        return 2

    report: dict = {"data": str(path), "n_cases": len(cases)}

    # 人工标注按 **query 文本**匹配，不靠 id：两边的 id 是各自 slug 出来的
    # （录制侧 "python-asyncio-事件循环-最佳实践"、标注侧 "python-asyncio"），
    # id 映射表会随任一侧改 slug 而静默失配——失配的表现是「n=0」，
    # 看起来像没数据，实际是没对上。query 是语义主键，稳定得多。
    judge: dict[str, dict] | None = None
    if args.labels == "judged":
        if not args.judge:
            print("--labels judged 需要 --judge <标注文件>", file=sys.stderr)
            return 2
        raw = json.loads(Path(args.judge).read_text(encoding="utf-8"))
        by_query = {c["query"]: c for c in raw.get("cases") or []}
        judge = {}
        for c in cases:
            hit = by_query.get(c["query"])
            if hit:
                judge[c["id"]] = hit
        if not judge:
            print(f"标注集与数据没有一条 query 对得上：{args.judge}", file=sys.stderr)
            return 2

    bvals = [float(x) for x in args.b_values.split(",") if x.strip()]
    if args.layer in ("retriever", "both"):
        report["retriever"] = eval_retriever(
            cases, args.labels, args.oracle, args.k, judge)
    if args.layer in ("reranker", "both"):
        report["reranker"] = eval_reranker(
            cases, args.labels, args.oracle, args.k, [-1.0] + bvals, judge)

    if args.json:
        import cli_io
        print(cli_io.dumps(report))
        return 0

    print(f"数据：{path}（{len(cases)} 条）  标注口径：{args.labels}")
    if "retriever" in report:
        print("\n== 检索器层（逐引擎，固定重排器）==")
        print(f"{'engine':<22}{'n':>4}{'nDCG@%d' % args.k:>10}{'MRR':>8}")
        for r in report["retriever"]["engines"]:
            print(f"{r['engine']:<22}{r['n']:>4}{r['ndcg']:>10.4f}{r['mrr']:>8.4f}")
        if not report["retriever"]["engines"]:
            print("  （无足够标注，换 --labels 口径）")
    if "reranker" in report:
        print("\n== 重排层（固定检索结果，只换相关性算子）==")
        for r in report["reranker"]["variants"]:
            print(f"  {r['variant']:<16} n={r['n']:<3} nDCG@{args.k}={r['ndcg']:.4f}")
        base = next((r for r in report["reranker"]["variants"]
                     if r["variant"] == "coverage_only"), None)
        best = max((r for r in report["reranker"]["variants"]
                    if r["variant"] != "coverage_only"),
                   key=lambda r: r["ndcg"], default=None)
        if base and best:
            print(f"\n  最佳：{best['variant']}  ΔnDCG={best['ndcg'] - base['ndcg']:+.4f}")
        if args.case:
            # 前后对照表：coverage_only vs bm25_b0.3 的 top-k 位次差异（人眼复核）
            for case in cases:
                lists = _engine_lists(case)
                if not lists:
                    continue
                pool = _dedupe_pool(lists)
                prev = os.environ.get("ARGO_RELEVANCE_BM25")
                try:
                    os.environ["ARGO_RELEVANCE_BM25"] = "0"
                    before = _urls(_rerank(case["query"], pool,
                                           case.get("domain", "general")))[:args.k]
                    os.environ["ARGO_RELEVANCE_BM25"] = "1"
                    after = _urls(_rerank(case["query"], pool,
                                          case.get("domain", "general")))[:args.k]
                finally:
                    if prev is None:
                        os.environ.pop("ARGO_RELEVANCE_BM25", None)
                    else:
                        os.environ["ARGO_RELEVANCE_BM25"] = prev
                print(f"\n== 单条对照 {case['id']}：{case['query']} ==")
                print(f"{'#':>3}  {'coverage_only':<60} {'bm25':<60}")
                for i in range(max(len(before), len(after))):
                    b = before[i] if i < len(before) else "-"
                    a = after[i] if i < len(after) else "-"
                    mark = " " if b == a else "*"
                    print(f"{i + 1:>3}{mark} {b[:58]:<60} {a[:58]:<60}")
                print("  * 后缀标记=该位次换了 URL；位次变动不等于质量变化，"
                      "需人工判断（口径边界见文件头注）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
