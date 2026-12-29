#!/usr/bin/env python3
"""code_search.py — 代码搜索门面：qa / doc / snippet 三模式。

设计（奥卡姆剃刀 + 第一性原理 + MECE）：
  - 三种信息形态互斥穷尽：qa 排障问答、doc 文档说明、snippet 真实源码；
  - 引擎只在既有源里编排：anysearch 的 code.* 子域为主，GitHub Issues、
    Stack Overflow、MDN、grep.app（含 GitHub 代码 API）按模式补位；
  - 统一参数：repo / lang / path / library / regex，按模式校验，不支持的
    源自动跳过，不静默忽略用户约束；
  - 二跳读取：full=True 时用 AnySearch precision -> read_id 取全文，或对
    GitHub blob 结果转 raw 抓整文件。
"""
from __future__ import annotations

import re
import sys
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Any

CODE_MODES = ("qa", "doc", "snippet")
_ANYSEARCH_SUB = {"qa": "code.qa", "doc": "code.doc", "snippet": "code.snippet"}
_ENGINE_TIMEOUTS = {"anysearch": 8.0, "grep_app": 10.0, "github": 10.0, "stackoverflow": 8.0, "mdn": 8.0}
_FULL_CONTENT_CAP = 12000


def _call_engine(query: str, engine: str, n: int, timeout: float, **kwargs: Any) -> Any:
    """统一引擎调用薄包装；测试可打桩此函数，全程零网络。"""
    from engines import search as _engine_search
    return _engine_search(query, engine, n=n, timeout=timeout, depth="fast", mode="fast", **kwargs)


def _normalize_filters(mode: str, *, repo: str | None, lang: str | None, path: str | None, library: str | None, regex: bool) -> dict[str, Any]:
    """校验并按模式收敛过滤参数；非法组合 fail-fast，不静默丢约束。"""
    repo = (repo or "").strip() or None
    lang = (lang or "").strip() or None
    path = (path or "").strip() or None
    library = (library or "").strip() or None
    if mode in ("qa", "doc"):
        if lang or path: raise ValueError(f"{mode} 模式不支持 --lang / --path（仅 snippet 支持语言与路径过滤）")
        if regex: raise ValueError(f"{mode} 模式不支持 --regex（仅 snippet 支持正则匹配）")
        if repo and library: raise ValueError("--repo 与 --library 只能传一个（两者在 qa/doc 中映射到同一仓库/库作用域）")
        scope = library or repo
        out: dict[str, Any] = {}
        if scope: out["library"] = scope
        return out
    if library: raise ValueError("snippet 模式不支持 --library（请用 --repo）")
    out = {}
    if repo: out["repo"] = repo
    if lang: out["lang"] = lang
    if path: out["path"] = path
    if regex: out["regex"] = True
    return out


def _anysearch_params(mode: str, filters: dict[str, Any], *, precision: bool = False, read_id: str | None = None) -> dict[str, Any]:
    if read_id: return {"read_id": read_id}
    params: dict[str, Any] = {}
    if mode in ("qa", "doc"):
        if filters.get("library"): params["library"] = filters["library"]
    else:
        for key in ("repo", "lang", "path"):
            if filters.get(key): params[key] = filters[key]
        if filters.get("regex"): params["regex"] = True
    if precision: params["precision"] = True
    return params


def _grep_params(filters: dict[str, Any]) -> dict[str, Any]:
    params: dict[str, Any] = {}
    for key in ("repo", "path"):
        if filters.get(key): params[key] = filters[key]
    if filters.get("lang"): params["language"] = filters["lang"]
    if filters.get("regex"): params["useRegexp"] = True
    return params


def _github_code_query(query: str, filters: dict[str, Any]) -> str:
    parts = [query, "in:file"]
    if filters.get("repo"): parts.append(f"repo:{filters['repo']}")
    if filters.get("lang"): parts.append(f"language:{filters['lang']}")
    if filters.get("path"): parts.append(f"path:{filters['path']}")
    return " ".join(parts)


def _github_issue_query(query: str, filters: dict[str, Any]) -> str:
    parts = [query, "is:issue"]
    if filters.get("library"): parts.append(f"repo:{filters['library']}")
    return " ".join(parts)


def _github_has_token() -> bool:
    try:
        from engine_env import get_env
        return bool(get_env(["ARGO_GITHUB_TOKEN", "GITHUB_TOKEN"]).strip())
    except Exception:
        return False


def _source_plan(mode: str, query: str, filters: dict[str, Any], *, full: bool = False) -> list[tuple[str, str, dict[str, Any]]]:
    """返回 [(engine, query, kwargs)]；补位源只在能尊重过滤约束时加入。"""
    plan: list[tuple[str, str, dict[str, Any]]] = []
    _any = {"domain": "code", "sub_domain": _ANYSEARCH_SUB[mode], "sub_domain_params": _anysearch_params(mode, filters, precision=full) or None}
    if mode == "qa":
        plan.append(("anysearch", query, _any))
        plan.append(("github", _github_issue_query(query, filters), {}))
        if not filters.get("library"): plan.append(("stackoverflow", query, {}))
    elif mode == "doc":
        plan.append(("anysearch", query, _any))
        if not filters.get("library"): plan.append(("mdn", query, {}))
    else:
        plan.append(("anysearch", query, _any))
        plan.append(("grep_app", query, {"engine_params": _grep_params(filters) or None}))
        if _github_has_token(): plan.append(("github", _github_code_query(query, filters), {}))
    return plan


def _split_outcome(engine: str, res: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if isinstance(res, dict) and "items" in res:
        rows = [r for r in (res.get("items") or []) if isinstance(r, dict)]
        errs = list(res.get("errors") or [])
        return rows, [e if isinstance(e, dict) else {"engine": engine, "error": str(e)} for e in errs]
    if isinstance(res, list):
        goods: list[dict[str, Any]] = []
        errs = []
        for r in res:
            if not isinstance(r, dict): continue
            if "error" in r: errs.append({"engine": engine, "error": str(r.get("error"))})
            else: goods.append(r)
        return goods, errs
    return [], []


def _extract_read_id(text: str | None) -> str | None:
    m = re.search(r"read_id:\s*(\S+)", text or "")
    return m.group(1) if m else None


def _extract_repo(row: dict[str, Any]) -> str | None:
    raw = row.get("repo")
    if isinstance(raw, str) and raw.strip(): return re.sub(r"^github\.com/", "", raw.strip())
    text = " ".join(str(row.get(k) or "") for k in ("snippet", "title"))
    m = re.search(r"repo[=:]\s*(?:github\.com/)?([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", text)
    if m: return m.group(1)
    url = str(row.get("url") or "")
    m = re.match(r"https?://github\.com/([^/]+)/([^/]+)(?:/|$)", url)
    if m: return f"{m.group(1)}/{m.group(2)}"
    return None


def _extract_path(row: dict[str, Any]) -> str | None:
    raw = row.get("path")
    if isinstance(raw, str) and raw.strip(): return raw.strip()
    url = str(row.get("url") or "")
    m = re.match(r"https?://github\.com/[^/]+/[^/]+/blob/[^/]+/([^?#]+)", url)
    if m: return m.group(1)
    return None


def _extract_lang(row: dict[str, Any]) -> str | None:
    raw = row.get("lang")
    if isinstance(raw, str) and raw.strip(): return raw.strip()
    text = " ".join(str(row.get(k) or "") for k in ("snippet", "title"))
    m = re.search(r"\blang=([A-Za-z0-9+#._-]+)", text)
    return m.group(1) if m else None


def _normalize_row(engine: str, row: dict[str, Any]) -> dict[str, Any] | None:
    url = str(row.get("url") or "").strip()
    title = str(row.get("title") or "").strip()
    if not url and not title: return None
    snippet = str(row.get("snippet") or "").strip()
    out: dict[str, Any] = {"title": title or url, "url": url, "snippet": snippet, "source": engine}
    read_id = row.get("read_id") or _extract_read_id(snippet)
    if read_id: out["read_id"] = str(read_id)
    repo = _extract_repo(row)
    if repo: out["repo"] = repo
    path = _extract_path(row)
    if path: out["path"] = path
    lang = _extract_lang(row)
    if lang: out["lang"] = lang
    if row.get("published_at"): out["published_at"] = row["published_at"]
    return out


def _matches_filters(row: dict[str, Any], filters: dict[str, Any]) -> bool:
    """对补位源做约束守恒校验：已知 repo/lang 与用户限定不一致的结果丢弃。"""
    scope = filters.get("repo")
    if not scope and "/" in str(filters.get("library") or ""): scope = filters.get("library")
    rrepo = row.get("repo")
    if scope and rrepo and str(rrepo).lower() != str(scope).lower(): return False
    lang = filters.get("lang"); rlang = row.get("lang")
    if lang and rlang and str(rlang).lower() != str(lang).lower(): return False
    return True


def _raw_github_url(url: str) -> str | None:
    m = re.match(r"https?://github\.com/([^/]+)/([^/]+)/blob/([^/#?]+)/([^?#]+)", url or "")
    if not m: return None
    return f"https://raw.githubusercontent.com/{m.group(1)}/{m.group(2)}/{m.group(3)}/{m.group(4)}"


def _fetch_github_raw(url: str, timeout: float) -> str | None:
    raw = _raw_github_url(url)
    if not raw: return None
    try:
        from fetch_v3 import fetch_v3
        res = fetch_v3(raw, max_chars=_FULL_CONTENT_CAP, timeout=timeout, use_browser_fallback=False, deadline_s=timeout)
    except Exception:
        return None
    if isinstance(res, dict) and res.get("success") and res.get("content"):
        return str(res["content"])[:_FULL_CONTENT_CAP]
    return None


def _read_anysearch(sub_domain: str, read_id: str, timeout: float) -> str | None:
    try:
        res = _call_engine("continue", "anysearch", 1, timeout, domain="code", sub_domain=sub_domain, sub_domain_params={"read_id": read_id})
    except Exception:
        return None
    rows, _errs = _split_outcome("anysearch", res)
    for row in rows:
        text = str(row.get("snippet") or "").strip()
        if text: return text[:_FULL_CONTENT_CAP]
    return None


def _expand_context(mode: str, rows: list[dict[str, Any]], timeout: float) -> None:
    """二跳读取：AnySearch read_id 优先，GitHub blob 回落 raw；失败保持原结果不抛错。"""
    for row in rows:
        if row.get("source") == "anysearch" and row.get("read_id"):
            content = _read_anysearch(_ANYSEARCH_SUB[mode], str(row["read_id"]), timeout)
            if content:
                row["full_content"] = content; row["context_source"] = "anysearch_read"
                continue
        if _raw_github_url(str(row.get("url") or "")):
            content = _fetch_github_raw(str(row["url"]), timeout)
            if content:
                row["full_content"] = content; row["context_source"] = "github_raw"


def _dedupe(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按 URL（无 URL 时按 title|source）去重，保持首次出现顺序。"""
    seen: set[str] = set(); out: list[dict[str, Any]] = []
    for row in rows:
        key = row.get("url") or f"{row.get('title')}|{row.get('source')}"
        if key in seen: continue
        seen.add(key); out.append(row)
    return out


def _run_plan(plan: list[tuple[str, str, dict[str, Any]]], n: int, timeout: float | None,
              filters: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """并发执行检索计划：返回 (按约束守恒过滤后的合并结果, 错误, 引擎状态)。"""
    def _run(item: tuple[str, str, dict[str, Any]]) -> tuple[str, Any, Exception | None]:
        eng, q, kw = item
        to = float(timeout) if timeout else _ENGINE_TIMEOUTS.get(eng, 8.0)
        try: return eng, _call_engine(q, eng, n, to, **kw), None
        except Exception as e: return eng, None, e
    if len(plan) == 1:
        states = [_run(plan[0])]
    else:
        ex = ThreadPoolExecutor(max_workers=min(4, len(plan)))
        try:
            futures = [ex.submit(_run, item) for item in plan]
            wait(futures, timeout=max((float(timeout) if timeout else max(_ENGINE_TIMEOUTS.get(i[0], 8.0) for i in plan)) + 3.0, 5.0))
            states = [f.result() if f.done() else (plan[idx][0], None, TimeoutError("engine deadline exceeded")) for idx, f in enumerate(futures)]
        finally:
            ex.shutdown(wait=False)
    errors: list[dict[str, Any]] = []
    engine_outcomes: list[dict[str, Any]] = []
    merged: list[dict[str, Any]] = []
    for eng, res, exc in states:
        if exc is not None:
            errors.append({"engine": eng, "error": f"{type(exc).__name__}: {exc}"[:200]})
            engine_outcomes.append({"engine": eng, "status": "error", "results_count": 0})
            continue
        rows, errs = _split_outcome(eng, res)
        errors.extend(errs)
        engine_outcomes.append({"engine": eng, "status": "ok" if rows else "empty", "results_count": len(rows)})
        for row in rows:
            norm = _normalize_row(eng, row)
            if norm and _matches_filters(norm, filters): merged.append(norm)
    return merged, errors, engine_outcomes


def search_code(mode: str, query: str, *, repo: str | None = None, lang: str | None = None,
                path: str | None = None, library: str | None = None, regex: bool = False,
                full: bool = False, n: int = 5, timeout: float | None = None) -> dict[str, Any]:
    """代码搜索统一入口：三模式、规范过滤、主源+补位、可选二跳读取。"""
    mode = (mode or "").strip().lower()
    if mode not in CODE_MODES: raise ValueError(f"mode 必须是 {'/'.join(CODE_MODES)} 之一，收到 {mode!r}")
    query = (query or "").strip()
    if not query: raise ValueError("query 不能为空")
    try: n = max(1, min(int(n), 10))
    except (TypeError, ValueError): raise ValueError("max_results 必须是 1-10 的整数") from None
    if timeout is not None and (isinstance(timeout, bool) or float(timeout) <= 0): raise ValueError("timeout 必须为正数")
    filters = _normalize_filters(mode, repo=repo, lang=lang, path=path, library=library, regex=regex)
    plan = _source_plan(mode, query, filters, full=full)
    merged, errors, engine_outcomes = _run_plan(plan, n, timeout, filters)
    deduped = _dedupe(merged)
    truncated = len(deduped) > n
    final = deduped[:n]
    used_plan = plan
    # 长尾仓库兜底：限定（repo/library）在托管源里查不到时，把限定降级为关键词
    # 再查一次。不放宽就只能是 empty——而「查不到」不等于「不存在」，静默空结果
    # 会让用户以为该仓库没有文档（GitHub 长尾仓库实测：code doc 返回 0 条）。
    relaxed = False
    relaxed_note = ""
    scope = filters.get("repo") or filters.get("library")
    if not final and scope:
        relaxed_filters = {k: v for k, v in filters.items() if k not in ("repo", "library", "regex")}
        relaxed_plan = _source_plan(mode, f"{scope} {query}", relaxed_filters, full=full)
        rmerged, rerrors, rengines = _run_plan(relaxed_plan, n, timeout, relaxed_filters)
        rdeduped = _dedupe(rmerged)
        errors = errors + rerrors
        engine_outcomes = engine_outcomes + rengines
        if rdeduped:
            final = rdeduped[:n]
            truncated = len(rdeduped) > n
            relaxed = True
            relaxed_note = f"限定 {scope} 无命中，已放宽为关键词检索（结果未按该限定过滤）"
            filters = relaxed_filters
            used_plan = relaxed_plan
    if full and final:
        try: _expand_context(mode, final, float(timeout) if timeout else 8.0)
        except Exception as e: errors.append({"engine": "context", "error": f"{type(e).__name__}: {e}"[:200]})
    if final and errors: outcome = "partial"
    elif final: outcome = "ok"
    elif errors: outcome = "error"
    else: outcome = "empty"
    payload = {
        "query": query, "mode": mode, "filters": filters,
        "count": len(final), "results": final,
        "engines_used": [e for e, _q, _kw in used_plan],
        "engine_outcomes": engine_outcomes,
        "outcome": outcome, "truncated": truncated, "errors": errors,
        "relaxed": relaxed,
    }
    if relaxed_note: payload["relaxed_note"] = relaxed_note
    return payload


if __name__ == "__main__":
    from code_cli import main as _main
    sys.exit(_main())
