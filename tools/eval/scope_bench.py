#!/usr/bin/env python3
"""scope_bench.py — 研究入口操作符作用域的离线 A/B 基准（零网络、确定性）。

量什么：同一条带操作符的研究查询，在深度研究（deep_research）与广泛研究
（run_wide_research）两条链路上，最终发出的子查询/轨道是否继承了入口作用域
（site:/-site:/lang:/after:/before:/country:/-词），以及由此得到的域内结果占比。

为什么这样量：真实检索里 site: 是召回边界——带 site: 的子查询走原生下推的
站点引擎（域内命中），不带 site: 的子查询走全域引擎（域外结果，或后置过滤后
归零）。基准把这条契约固化成假的 collect_sources / super_search：
  - 子查询继承入口作用域且有检索词 → 返回域内结果；
  - 子查询只有操作符没有检索词 → 空（真实引擎会退化或返回 0）；
  - 子查询不带作用域 → 返回域外结果。
旧实现里 english anchor / 对比拆分 / 问句拆分把 site: 丢掉或只剩操作符，
子查询各自漂出域外；新实现在入口解析一次、每个子查询继承，域内占比应为 100%。

用法：
  python3 tools/eval/scope_bench.py --json
  python3 tools/eval/scope_bench.py --json --repo /path/to/old/checkout   # 对旧版本跑同一基准

退出码恒 0（测量工具不是门禁）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

DEFAULT_REPO = Path(__file__).resolve().parents[2]
QUERIES = (
    "site:gov.cn 数据出境 安全评估",
    "site:gov.cn 固态电池 vs 液态电池 对比",
    "site:gov.cn 什么是数据出境？需要哪些材料？",
    "site:arxiv.org 固态电池 界面阻抗",
    "lang:zh after:2026-01-01 数据出境 安全评估 办法",
)
SCOPE_KEYS = ("sites", "exclude_sites", "exclude_terms", "langs", "after", "before", "country")


def _load(repo: Path) -> None:
    scripts = str(repo / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)


def _as_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v).strip().lower() for v in value if str(v).strip()]
    text = str(value or "").strip().lower()
    return [text] if text else []


def carries(sub_ops: dict[str, Any], want_ops: dict[str, Any]) -> bool:
    """子查询解析出的操作符是否覆盖入口作用域（任一维度缺失即未继承）。"""
    for key in SCOPE_KEYS:
        want = _as_list(want_ops.get(key))
        if not want:
            continue
        have = _as_list(sub_ops.get(key))
        if not all(w in have for w in want):
            return False
    return True


def _has_any(want_ops: dict[str, Any]) -> bool:
    return any(_as_list(want_ops.get(key)) for key in SCOPE_KEYS)


def _fake_rows(sub_queries: list[dict[str, Any]], parse, want_ops: dict[str, Any]) -> dict[str, Any]:
    """按「作用域是召回边界」契约造结果：继承作用域 → 域内，否则域外。"""
    sub_results = []
    merged: list[dict[str, Any]] = []
    site = str((want_ops.get("sites") or [""])[0]).split("/")[0]
    for i, sq in enumerate(sub_queries):
        clean, sub_ops = parse(str(sq.get("query") or ""))
        content = bool(str(clean or "").strip())
        rows: list[dict[str, Any]] = []
        if content and carries(sub_ops, want_ops):
            url = f"https://www.{site}/doc/{i}" if site else f"https://scoped.example.org/doc/{i}"
            rows = [{"title": f"{clean} 一手文件 {i}", "url": url, "snippet": f"{clean} 官方证据 2026", "source": "keenable_free", "score": 0.82}]
        elif content:
            rows = [{"title": f"off-scope page {i}", "url": f"https://news{i}.example.com/p/{i}", "snippet": "off scope page 2026", "source": "anysearch", "score": 0.61}]
        merged.extend(rows)
        sub_results.append({"sub_query": sq.get("query") or "", "intent": sq.get("intent") or "", "strategy": sq.get("strategy") or "", "results": rows, "engines_used": [], "elapsed_ms": 1, "package_id": sq.get("package_id")})
    return {"merged_results": merged, "sub_results": sub_results, "engines_used": [], "total_results": len(merged), "elapsed_ms": 1, "budget_exhausted": False, "budget_limit": None}


def _score(query: str, chain: str, captured: list[str], urls: list[str], parse) -> dict[str, Any]:
    _, want_ops = parse(query)
    scoped = [q for q in captured if carries(parse(q)[1], want_ops)]
    bare = [q for q in captured if not str(parse(q)[0] or "").strip()]
    site = str((want_ops.get("sites") or [""])[0]).split("/")[0]
    in_scope = [u for u in urls if (site and site in u) or (not site and "scoped.example.org" in u)]
    return {
        "query": query, "chain": chain,
        "issued": len(captured), "issued_scoped": len(scoped),
        "scope_coverage": round(len(scoped) / len(captured), 3) if captured else 0.0,
        "bare_operator_queries": len(bare),
        "sources": len(urls), "in_scope_sources": len(in_scope),
        "in_scope_ratio": round(len(in_scope) / len(urls), 3) if urls else 0.0,
    }


def bench_deep(query: str, parse) -> dict[str, Any]:
    import research
    _, want_ops = parse(query)
    captured: list[str] = []

    def fake_collect(sub_queries, *a, **kw):
        captured.extend(str(sq.get("query") or "") for sq in sub_queries)
        return _fake_rows(sub_queries, parse, want_ops)

    orig = research.collect_sources
    research.collect_sources = fake_collect
    research.clear_dossier_cache()
    try:
        report = research.deep_research(query, num_sub_queries=4, max_results=3, timeout=2, depth="fast", mode="fast")
    finally:
        research.collect_sources = orig
    urls = [str(s.get("url") or "") for s in (report.get("sources") or [])]
    return _score(query, "deep_research", captured, urls, parse)


def _wide_run(query: str, parse, tracks: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    import wide_research as wr
    import search as search_mod
    _, want_ops = parse(query)
    captured: list[str] = []

    def fake_super_search(**kw):
        q = str(kw.get("query") or "")
        captured.append(q)
        clean, sub_ops = parse(q)
        rows: list[dict[str, Any]] = []
        if str(clean or "").strip() and carries(sub_ops, want_ops):
            site = str((want_ops.get("sites") or [""])[0]).split("/")[0]
            url = f"https://www.{site}/w/{len(captured)}" if site else f"https://scoped.example.org/w/{len(captured)}"
            rows = [{"title": f"{clean} 一手文件", "url": url, "snippet": f"{clean} 官方证据 2026", "source": "keenable_free", "score": 0.82}]
        elif str(clean or "").strip():
            rows = [{"title": "off-scope page", "url": f"https://news{len(captured)}.example.com/w", "snippet": "off scope page 2026", "source": "anysearch", "score": 0.61}]
        return {"results": rows, "engines_used": ["keenable_free"] if rows else []}

    orig = search_mod.super_search
    search_mod.super_search = fake_super_search
    wr.clear_wide_run_cache()
    try:
        payload = wr.run_wide_research(query, tracks=tracks, preset="" if tracks else "general", followup=False, use_cache=False)
    finally:
        search_mod.super_search = orig
    urls = [str(s.get("url") or "") for s in (payload.get("sources") or [])]
    row = _score(query, "wide_research", captured, urls, parse)
    if tracks: row["custom_tracks"] = True
    rel = payload.get("relevance") or {}
    row["relevance_anchor"] = str(rel.get("anchor") or "")
    row["off_topic_sources"] = int(rel.get("off_topic") or 0)
    return row


def bench_wide(query: str, parse) -> dict[str, Any]:
    return _wide_run(query, parse)


def bench_wide_custom(query: str, parse) -> dict[str, Any]:
    tracks = [
        {"id": "t1", "title": "一手事实", "question": "数据出境 安全评估 办法 条文"},
        {"id": "t2", "title": "处罚案例", "question": "数据出境 违规 处罚 案例"},
    ]
    return _wide_run(query, parse, tracks=tracks)


def bench_entry(parse) -> dict[str, Any]:
    """入口层（shift-left）三项：带空格操作符归一 / 结果回显 / 站点备选链覆盖。"""
    out: dict[str, Any] = {}
    clean, ops = parse("site: gov.cn 数据出境")
    out["spaced_site_parsed"] = bool(ops.get("sites"))
    out["spaced_site_clean"] = clean
    clean2, ops2 = parse("数据出境 -site: spam.example.com")
    out["spaced_exclude_site_parsed"] = ops2.get("exclude_sites") == ["spam.example.com"]
    out["spaced_exclude_leaks_into_terms"] = "site:" in (ops2.get("exclude_terms") or [])
    try:
        from route_domains import site_scoped_fallbacks
        fb = site_scoped_fallbacks("keenable_free", enabled={"keenable_free", "byted", "firecrawl", "tavily", "parallel", "exa", "contextdev", "anysearch"})
    except Exception:
        fb = []
    out["site_fallbacks"] = fb
    out["site_fallback_count"] = len(fb)
    try:
        import search_pipeline as sp
        req = sp._SearchRequest(
            query="数据出境", decision={"features": {"primary_lang": "zh"}, "reason": "site: 限定",
                                        "operators": {"sites": ["gov.cn"], "exclude_sites": [], "exclude_terms": [],
                                                      "langs": [], "country": None, "after": None, "before": None, "dropped": []}},
            engines=["keenable_free"], engines_combo=["keenable_free"], domain="general",
            mode="fast", depth="fast", timeout=5, max_results=3, retrieval_query="数据出境", parallel=False,
            eff_timeout=5.0, exclude_terms=[], qu=None, since_iso=None, until_iso=None, since_ts=None, until_ts=None,
            time_aware=False, skip_cache=True, timing=None, on_progress=None, sort="relevance", cache=None,
            engine_label="keenable_free", cache_engine_key="auto", emit_usage_log=None, breaker=None)

        class _FakeBatch:
            def add(self, engine, success): pass
            def flush(self): pass

        run = sp._SearchRun(raw_results={"keenable_free": [{"title": "数据出境安全评估办法", "url": "https://www.gov.cn/a", "snippet": "官方", "_engine": "keenable_free"}]},
                            engine_outcomes=[], merged=[], quota_batch=_FakeBatch())

        class _Hooks:
            engine_search = None
            @staticmethod
            def available_engines(): return {"keenable_free"}

        payload = sp.postprocess(req, run, _Hooks()).result_payload
        out["operators_echo"] = payload.get("operators")
        out["operators_echo_present"] = "operators" in payload
    except Exception as exc:  # 旧版本可能没有该字段/构造差异
        out["operators_echo_present"] = False
        out["operators_echo_error"] = f"{type(exc).__name__}: {exc}"
    return out


def run(repo: Path) -> dict[str, Any]:
    _load(repo)
    from query_operators import parse_query_operators as parse
    rows: list[dict[str, Any]] = []
    for q in QUERIES:
        rows.append(bench_deep(q, parse))
        rows.append(bench_wide(q, parse))
    rows.append(bench_wide_custom("site:gov.cn 数据出境 安全评估", parse))
    agg: dict[str, Any] = {"rows": len(rows)}
    for chain in ("deep_research", "wide_research"):
        sel = [r for r in rows if r["chain"] == chain]
        issued = sum(r["issued"] for r in sel)
        scoped = sum(r["issued_scoped"] for r in sel)
        srcs = sum(r["sources"] for r in sel)
        inscope = sum(r["in_scope_sources"] for r in sel)
        agg[chain] = {
            "issued": issued, "issued_scoped": scoped,
            "scope_coverage": round(scoped / issued, 3) if issued else 0.0,
            "bare_operator_queries": sum(r["bare_operator_queries"] for r in sel),
            "sources": srcs, "in_scope_sources": inscope,
            "in_scope_ratio": round(inscope / srcs, 3) if srcs else 0.0,
            "off_topic_sources": sum(int(r.get("off_topic_sources") or 0) for r in sel),
            "polluted_anchors": sorted({r["relevance_anchor"] for r in sel if r.get("relevance_anchor") in ("site", "gov", "cn", "arxiv", "org")}),
        }
    custom = [r for r in rows if r.get("custom_tracks")]
    if custom:
        issued = sum(r["issued"] for r in custom); scoped = sum(r["issued_scoped"] for r in custom)
        agg["wide_research_custom_tracks"] = {
            "issued": issued, "issued_scoped": scoped,
            "scope_coverage": round(scoped / issued, 3) if issued else 0.0,
            "sources": sum(r["sources"] for r in custom),
            "in_scope_sources": sum(r["in_scope_sources"] for r in custom),
        }
    return {"repo": str(repo), "rows": rows, "aggregate": agg, "entry": bench_entry(parse)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=str(DEFAULT_REPO), help="argo skill 仓库根（默认本仓）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()
    out = run(Path(args.repo).expanduser().resolve())
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
