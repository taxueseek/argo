#!/usr/bin/env python3
"""research_work_packages.py — Agent 工作包交接。"""
from __future__ import annotations
import json, os
from pathlib import Path
from typing import Any
from research_control import (normalize_extra_queries, normalize_question_kind, normalize_role, normalize_search_budget)
_ALLOWED_KINDS = frozenset({"csv", "tsv", "xlsx", "xls", "parquet", "json", "jsonl", "sqlite", "md", "txt", "pdf"})
_EXT_KIND = {".csv": "csv", ".tsv": "tsv", ".xlsx": "xlsx", ".xls": "xls", ".parquet": "parquet", ".json": "json", ".jsonl": "jsonl", ".ndjson": "jsonl", ".sqlite": "sqlite", ".sqlite3": "sqlite", ".db": "sqlite", ".md": "md", ".txt": "txt", ".pdf": "pdf"}
def normalize_recompute(raw: Any) -> dict[str, Any] | None:
    """校验工作包 recompute 契约：{script 或 sql 二选一必填, budget 可选}。"""
    if raw is None: return None
    if not isinstance(raw, dict): raise ValueError("recompute 须为对象")
    script = str(raw.get("script") or "").strip(); sql = str(raw.get("sql") or "").strip()
    if not script and not sql: raise ValueError("recompute 缺少 script 或 sql")
    if script and sql: raise ValueError("recompute 的 script 与 sql 不能同时指定")
    budget = raw.get("budget") or {}
    if not isinstance(budget, dict): raise ValueError("recompute.budget 须为对象")
    out: dict[str, Any] = {"script": script, "sql": sql, "expect": str(raw.get("expect") or "").strip(), "budget": {"timeout_s": max(5, min(int(budget.get("timeout_s") or 30), 300)), "max_mem_mb": max(64, min(int(budget.get("max_mem_mb") or 512), 4096))}}
    if sql:
        if raw.get("limit") is not None: out["limit"] = max(1, min(int(raw["limit"]), 5000))
        if raw.get("all_varchar"): out["all_varchar"] = True
    return out
def normalize_file_inputs(items: Any) -> list[dict[str, Any]]:
    """校验并规范化工作包的 file_inputs（默认拒绝）。"""
    if items is None: return []
    if not isinstance(items, list): raise ValueError("file_inputs 须为数组")
    out: list[dict[str, Any]] = []
    for i, item in enumerate(items):
        if not isinstance(item, dict): raise ValueError(f"file_inputs[{i}] 须为对象")
        raw_path = str(item.get("path") or "").strip()
        if not raw_path: raise ValueError(f"file_inputs[{i}] 缺少 path")
        path = Path(raw_path).expanduser().resolve()
        if not path.exists(): raise ValueError(f"file_inputs[{i}] 文件不存在: {raw_path}")
        if not path.is_file(): raise ValueError(f"file_inputs[{i}] 不是普通文件: {raw_path}")
        if not os.access(path, os.R_OK): raise ValueError(f"file_inputs[{i}] 不可读: {raw_path}")
        kind = str(item.get("kind") or "").strip().lower()
        if not kind: kind = _EXT_KIND.get(path.suffix.lower(), "")
        if kind not in _ALLOWED_KINDS: raise ValueError(f"file_inputs[{i}] 类型不受支持: {path.suffix or kind}" f"（允许: {', '.join(sorted(_ALLOWED_KINDS))}）")
        role = str(item.get("role") or "data").strip()
        out.append({"path": str(path), "kind": kind, "role": role, "size": path.stat().st_size})
    return out
def parse_work_packages(raw: Any) -> list[dict[str, Any]]:
    """接受 list[dict]、JSON 数组字符串或 JSON 文件内容。"""
    if raw is None or raw == "": return []
    if isinstance(raw, str):
        text = raw.strip()
        if not text: return []
        if text[0] not in "[{": raise ValueError("work_packages 须为 JSON 数组或对象")
        raw = json.loads(text)
    if isinstance(raw, dict): raw = raw.get("work_packages") or raw.get("packages") or [raw]
    if not isinstance(raw, list): raise ValueError("work_packages 须为数组")
    packages: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, item in enumerate(raw):
        if not isinstance(item, dict): raise ValueError(f"work_packages[{i}] 须为对象")
        question = str(item.get("question") or item.get("query") or "").strip()
        if not question: raise ValueError(f"work_packages[{i}] 缺少 question")
        pid = str(item.get("id") or f"wp-{i + 1}").strip()
        if pid in seen: raise ValueError(f"重复工作包 id: {pid}")
        seen.add(pid); deps_raw = item.get("depends_on") or item.get("dependsOn") or []
        if isinstance(deps_raw, str): deps = [d.strip() for d in deps_raw.split(",") if d.strip()]
        elif isinstance(deps_raw, list): deps = [str(d).strip() for d in deps_raw if str(d).strip()]
        else:
            deps = []
        packages.append({
            "id": pid,
            "question": question,
            "query": str(item.get("query") or question).strip(),
            "intent": str(item.get("intent") or question[:40]).strip(),
            "priority_sources": [str(s) for s in (item.get("priority_sources") or []) if s],
            "depends_on": deps,
            "file_inputs": normalize_file_inputs(item.get("file_inputs")),
            "recompute": normalize_recompute(item.get("recompute")),
            "question_kind": normalize_question_kind(item.get("question_kind")),
            "role": normalize_role(item.get("role")),
            "search_budget": normalize_search_budget(item.get("search_budget")),
            "extra_queries": normalize_extra_queries(item.get("extra_queries")),
        })
    return packages
def stage_work_packages(packages: list[dict[str, Any]]) -> tuple[list[list[dict[str, Any]]], list[str]]:
    """按 depends_on 分层。成环的剩余包并入最后一阶段并记 warning。"""
    by_id = {p["id"]: p for p in packages}
    remaining = set(by_id)
    stages: list[list[dict[str, Any]]] = []
    warnings: list[str] = []
    known = set(by_id)
    for p in packages:
        missing = [d for d in p["depends_on"] if d not in known]
        if missing: warnings.append(f"{p['id']} 依赖不存在: {', '.join(missing)}")
    while remaining:
        ready = []
        for pid in list(remaining):
            deps = [d for d in by_id[pid]["depends_on"] if d in known]
            if all(d not in remaining for d in deps): ready.append(by_id[pid])
        if not ready:
            leftover = [by_id[pid] for pid in sorted(remaining)]
            warnings.append("工作包依赖成环，剩余包并入末阶段: " + ", ".join(p["id"] for p in leftover))
            stages.append(leftover); break
        ready.sort(key=lambda p: p["id"])
        stages.append(ready)
        for p in ready: remaining.discard(p["id"])
    return stages, warnings
def packages_to_sub_queries(packages: list[dict[str, Any]]) -> list[dict[str, str]]:
    """转成 collect_sources 的输入形状。"""
    out: list[dict[str, str]] = []
    for p in packages:
        sq: dict[str, str] = {"query": str(p.get("query") or p.get("question") or ""), "intent": p.get("intent") or "", "strategy": "work_package", "package_id": p.get("id") or ""}
        prefs = p.get("priority_sources") or []
        if prefs: sq["preferred_engine"] = str(prefs[0]); sq["preferred_engines"] = [str(s) for s in prefs if s]
        out.append(sq)
    return out


def _normalize_query_text(raw: str) -> tuple[str, bool, str]:
    """返回 (normalized_key, is_url, canonical_text)。

    纯 URL 用 url_canon 剥离追踪参数，普通文本折叠首尾空白与大小写。
    """
    from plan import canonicalize_url, is_pure_url

    text = (raw or "").strip()
    if text and is_pure_url(text):
        canon = canonicalize_url(text)
        return canon, True, canon
    norm = " ".join(text.lower().split())
    return norm, False, text


def query_cse_key(sq: dict[str, Any]) -> tuple[str, tuple[str, ...]]:
    """子查询的公共子表达式（CSE）等价键：(归一化查询, 保序偏好引擎元组)。"""
    norm, _, _ = _normalize_query_text(str(sq.get("query") or ""))
    raw_prefs = sq.get("preferred_engines") or []
    if not raw_prefs and sq.get("preferred_engine") and sq.get("preferred_engine") != "auto":
        raw_prefs = [sq["preferred_engine"]]
    engines = tuple(str(e).strip() for e in raw_prefs if str(e).strip())
    return norm, engines


def _default_cost_tier(engine: str) -> str:
    try:
        from config import cost_tier_of
        return cost_tier_of(engine)
    except ImportError:
        return "free"


def compile_work_packages(
    packages: list[dict[str, Any]],
    *,
    allow_recompute: bool = False,
    strict_cycles: bool = False,
    engine_cost_lookup: Any = None,
) -> dict[str, Any]:
    """零 I/O 静态编译工作包：效应推导、事前预检、拓扑分层与 CSE 重写账本。

    不发起任何网络请求，不修改调用方传入的原始列表。
    """
    from plan import LOGIN_REQUIRED_MARKERS
    from research_control import package_search_plan

    cost_of = engine_cost_lookup or _default_cost_tier
    stages, warnings = stage_work_packages(packages)

    effects: dict[str, list[str]] = {
        "net_free": [],
        "net_paid": [],
        "local_read": [],
        "recompute": [],
        "auth_required": [],
    }
    preflight_issues: list[dict[str, Any]] = []
    rewrites: list[dict[str, Any]] = []

    by_id = {str(p.get("id") or ""): p for p in packages}
    known_ids = set(by_id)

    for p in packages:
        pid = str(p.get("id") or "")
        missing = [d for d in (p.get("depends_on") or []) if d not in known_ids]
        if missing:
            preflight_issues.append({
                "code": "missing_dependency",
                "severity": "warning",
                "package_id": pid,
                "detail": f"依赖不存在: {', '.join(missing)}",
            })

    # 检测成环：stage_work_packages 遇到环时会把剩余包并入末阶段并发出含「成环」的告警
    cycle_warnings = [w for w in warnings if "成环" in w]
    if cycle_warnings:
        if strict_cycles:
            raise ValueError(cycle_warnings[0])
        preflight_issues.append({
            "code": "cycle_detected",
            "severity": "warning",
            "package_id": "",
            "detail": cycle_warnings[0],
        })

    seen_cse: dict[tuple[str, tuple[str, ...]], dict[str, Any]] = {}
    logical_queries = 0
    physical_queries = 0
    known_url_count = 0

    for stage in stages:
        for p in stage:
            pid = str(p.get("id") or "")
            if p.get("file_inputs"):
                effects["local_read"].append(pid)
            if p.get("recompute"):
                effects["recompute"].append(pid)
                if not allow_recompute:
                    preflight_issues.append({
                        "code": "recompute_unauthorized",
                        "severity": "warning",
                        "package_id": pid,
                        "detail": "声明了 recompute 但未授权 allow_recompute，执行期将跳过复算",
                    })

            prefs = [str(e) for e in (p.get("priority_sources") or []) if e]
            paid_engines = [e for e in prefs if cost_of(e) in ("paid", "api")]
            if paid_engines:
                effects["net_paid"].append(pid)
            else:
                effects["net_free"].append(pid)

            planned, _ = package_search_plan(p)
            for sq in planned:
                logical_queries += 1
                raw_q = str(sq.get("query") or "")
                ql = raw_q.lower()
                if any(m in ql for m in LOGIN_REQUIRED_MARKERS) and pid not in effects["auth_required"]:
                    effects["auth_required"].append(pid)
                    preflight_issues.append({
                        "code": "auth_required",
                        "severity": "warning",
                        "package_id": pid,
                        "detail": "命中登录态检索词，需显式登录授权",
                    })

                norm_q, is_url, canon_q = _normalize_query_text(raw_q)
                if is_url:
                    known_url_count += 1
                    preflight_issues.append({
                        "code": "known_url_in_search",
                        "severity": "info",
                        "package_id": pid,
                        "detail": f"纯 URL 落在搜索包中，建议用 argo_fetch 抓取正文: {canon_q}",
                    })
                    if canon_q != raw_q.strip():
                        rewrites.append({
                            "kind": "known_url_canonicalized",
                            "package_id": pid,
                            "raw_url": raw_q.strip(),
                            "canonical_url": canon_q,
                        })

                key = query_cse_key(sq)
                existing = seen_cse.get(key)
                if existing is None:
                    physical_queries += 1
                    seen_cse[key] = {
                        "kept_package_id": pid,
                        "query": canon_q if is_url else raw_q.strip(),
                        "aliased_package_ids": [],
                        "count": 1,
                    }
                else:
                    existing["aliased_package_ids"].append(pid)
                    existing["count"] += 1

    for (norm_q, engines), entry in seen_cse.items():
        if entry["aliased_package_ids"]:
            rewrites.append({
                "kind": "cse_dedup",
                "canonical_query": norm_q,
                "engines": list(engines),
                "kept_package_id": entry["kept_package_id"],
                "aliased_package_ids": list(entry["aliased_package_ids"]),
                "saved_queries": len(entry["aliased_package_ids"]),
            })

    return {
        "stages": stages,
        "stage_ids": [[str(p.get("id") or "") for p in stage] for stage in stages],
        "warnings": warnings,
        "effects": {k: v for k, v in effects.items() if v},
        "preflight_issues": preflight_issues,
        "rewrites": rewrites,
        "stats": {
            "package_count": len(packages),
            "stage_count": len(stages),
            "logical_queries": logical_queries,
            "physical_queries": physical_queries,
            "dedup_saved": logical_queries - physical_queries,
            "known_url_count": known_url_count,
        },
    }


def _fanout_sub_result(base_sr: dict[str, Any], alias_sq: dict[str, Any]) -> dict[str, Any]:
    return {
        **base_sr,
        "sub_query": alias_sq["query"],
        "intent": alias_sq.get("intent") or base_sr.get("intent") or "",
        "strategy": alias_sq.get("strategy") or base_sr.get("strategy") or "work_package",
        "package_id": alias_sq.get("package_id") or "",
        "results": list(base_sr.get("results") or []),
        "reused_from": str(base_sr.get("package_id") or ""),
        "elapsed_ms": 0,
        "cached": True,
    }


def plan_stage_cse(
    logical_queries: list[dict[str, str]],
    cse_cache: dict[tuple[str, tuple[str, ...]], dict[str, Any]],
) -> tuple[
    list[dict[str, str]],
    dict[tuple[str, str], list[tuple[str, tuple[str, ...]]]],
    dict[tuple[str, tuple[str, ...]], list[dict[str, str]]],
    list[dict[str, Any]],
    int,
]:
    """对单阶段逻辑查询做同阶段 + 跨阶段 CSE 折叠，返回物理查询与扇出映射。"""
    physical_queries: list[dict[str, str]] = []
    exec_key_buckets: dict[tuple[str, str], list[tuple[str, tuple[str, ...]]]] = {}
    stage_seen_keys: set[tuple[str, tuple[str, ...]]] = set()
    stage_aliases: dict[tuple[str, tuple[str, ...]], list[dict[str, str]]] = {}
    reused_sub_results: list[dict[str, Any]] = []
    saved = 0
    for sq in logical_queries:
        key = query_cse_key(sq)
        cached_sr = cse_cache.get(key)
        if cached_sr is not None:
            reused_sub_results.append(_fanout_sub_result(cached_sr, sq))
            saved += 1
            continue
        if key in stage_seen_keys:
            stage_aliases.setdefault(key, []).append(sq)
            saved += 1
            continue
        stage_seen_keys.add(key)
        norm_q = key[0]
        sq_exec = dict(sq)
        if norm_q.startswith(("http://", "https://")) and norm_q != str(sq.get("query") or "").strip():
            sq_exec["query"] = norm_q
        physical_queries.append(sq_exec)
        exec_key_buckets.setdefault((str(sq_exec.get("package_id") or ""), norm_q), []).append(key)
    return physical_queries, exec_key_buckets, stage_aliases, reused_sub_results, saved


def finalize_stage_cse(
    part: dict[str, Any] | None,
    exec_key_buckets: dict[tuple[str, str], list[tuple[str, tuple[str, ...]]]],
    stage_aliases: dict[tuple[str, tuple[str, ...]], list[dict[str, str]]],
    reused_sub_results: list[dict[str, Any]],
    cse_cache: dict[tuple[str, tuple[str, ...]], dict[str, Any]],
    *,
    max_results: int,
    deduplicate_fn: Any,
) -> dict[str, Any]:
    """将物理查询结果按 (package_id, 归一化查询) 反查回填 CSE 缓存并扇出给别名包。"""
    if part is None:
        reused_hits = [
            hit for sr in reused_sub_results
            for hit in (sr.get("results") or []) if isinstance(hit, dict)
        ]
        return {
            "merged_results": deduplicate_fn(reused_hits)[:max_results * 3],
            "sub_results": reused_sub_results,
            "engines_used": sorted({
                e for sr in reused_sub_results for e in (sr.get("engines_used") or [])
            }),
            "total_results": len(reused_hits),
            "elapsed_ms": 0,
            "budget_exhausted": False,
            "budget_limit": None,
        }
    sub_results = list(part.get("sub_results") or [])
    key_to_sr: dict[tuple[str, tuple[str, ...]], dict[str, Any]] = {}
    for sr in sub_results:
        sr_norm = query_cse_key({"query": sr.get("sub_query") or ""})[0]
        bucket = exec_key_buckets.get((str(sr.get("package_id") or ""), sr_norm))
        if not bucket:
            continue
        key = bucket.pop(0)
        key_to_sr[key] = sr
        if sr.get("results") and not sr.get("error"):
            cse_cache[key] = sr
    for key, aliases in stage_aliases.items():
        base_sr = key_to_sr.get(key)
        if base_sr is not None:
            for alias_sq in aliases:
                sub_results.append(_fanout_sub_result(base_sr, alias_sq))
    if reused_sub_results:
        sub_results.extend(reused_sub_results)
    return {**part, "sub_results": sub_results}
