#!/usr/bin/env python3
"""raw_direct.py — 正文直达（方案乙）：搜索结果同次附正文片段，逐条标状态。

借 RustXNG include_raw_content 的机制，不借其运行时：复用既有 fetch_v3
与证据缓存。学术域默认仅精确标题类 top3（--no-raw 关闭），通用域显式
--raw-content 才取；eval20 实测 top5 全量使均时翻倍，故默认收紧。
每条写 raw_content（≤8KB 片段）＋ raw_content_status：
  ok            正文取到（片段为前 8KB，含摘要页/全文页文本）
  paywalled     取到页面但正文过短（多为付费墙/登录墙的落地页）
  fetch_failed  网络或解析失败（不以标题冒充正文）
不改排序分；与 --verify 分工：verify 回填证据分并可重排，raw 只交付正文。
"""
from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

_MAX_CHARS = 8000
_MIN_OK_CHARS = 200

# 取正文专用短超时（与 verify 的 4s 同档）：total budget 由 attach 并发等待
# 兜底（默认 8s，学术题实测壁钟增量须 <3s，见 eval20 planB 对照）；
# 单条 fetch_v3 内部 deadline 必须短于总预算。
_PER_FETCH_TIMEOUT = 2.0
_PER_FETCH_DEADLINE = 2.5
# 墙钟硬上限：fetch_v3 的 deadline 只是软约束，慢站点仍可拖到 20s+。
# 用守护线程＋join 超时兜底，超时即按 fetch_failed 返回（宁可标注失败，不拖整单）。
_WALL_S = 2.5


def _budget_s() -> float:
    try:
        return max(0.0, float(os.environ.get("ARGO_RAW_BUDGET_S", "8") or "8"))
    except ValueError:
        return 8.0


def _fetch_guarded(url: str) -> tuple[str, str]:
    """守护线程取正文：墙钟超时即放弃，按 fetch_failed 返回（不拖整单）。"""
    import threading as _th
    _box: dict[str, Any] = {}

    def _run() -> None:
        try:
            _box["v"] = _fetch_one_inner(url)
        except Exception as _e:  # 失败可见：守护线程内异常记日志后降级，不静默
            import logging as _lg
            _lg.getLogger("unified_search.raw_direct").debug(f"取正文异常 {url[:80]}: {type(_e).__name__}")
            _box["v"] = ("fetch_failed", "")

    _t = _th.Thread(target=_run, daemon=True)
    _t.start()
    _t.join(_WALL_S)
    if _t.is_alive():
        return "fetch_failed", ""
    return _box.get("v", ("fetch_failed", ""))


def _fetch_one_inner(url: str) -> tuple[str, str]:
    """返回 (status, text)。优先走证据缓存 summary（已取过正文的零网络回填）。"""
    try:
        from evidence_loop import lookup_fetch_evidence
        ev = lookup_fetch_evidence(url)
        if ev and (ev.get("summary") or ""):
            return "ok", str(ev["summary"])[:_MAX_CHARS]
    except ImportError as _ie:
        import logging as _lg
        _lg.getLogger("unified_search.raw_direct").debug(f"证据缓存不可用: {type(_ie).__name__}")
    try:
        from fetch_v3 import fetch_v3
        fr = fetch_v3(url, max_chars=_MAX_CHARS, timeout=_PER_FETCH_TIMEOUT, use_browser_fallback=False, deadline_s=_PER_FETCH_DEADLINE)
    except Exception:
        return "fetch_failed", ""
    if not isinstance(fr, dict) or not fr.get("success"):
        return "fetch_failed", ""
    text = str(fr.get("content") or "").strip()
    if len(text) < _MIN_OK_CHARS:
        return "paywalled", text[:_MAX_CHARS]
    return "ok", text[:_MAX_CHARS]


def attach_raw_content(rows: list[dict[str, Any]], *, top_k: int = 5) -> dict[str, Any]:
    """对前 top_k 行并发取正文并回填；返回统计头。已带正文的行跳过不重复取。"""
    t0 = time.perf_counter()
    targets: list[dict[str, Any]] = []
    for r in rows[: max(0, int(top_k or 0))]:
        if not isinstance(r, dict) or not r.get("url"):
            continue
        if r.get("raw_content_status") == "ok" and r.get("raw_content"):
            continue
        targets.append(r)
    stats: dict[str, Any] = {"attempted": len(targets), "ok": 0, "paywalled": 0, "failed": 0, "ms": 0}
    if not targets:
        stats["ms"] = round((time.perf_counter() - t0) * 1000)
        return stats
    budget = _budget_s()
    done = 0
    ex = ThreadPoolExecutor(max_workers=min(len(targets), 5))
    futs = {ex.submit(_fetch_guarded, str(r.get("url") or "")): r for r in targets}
    try:
        _done_futs = list(as_completed(futs, timeout=budget if budget > 0 else None))
    except Exception:
        _done_futs = [f for f in futs if f.done()]
    for fut in _done_futs:
        r = futs[fut]
        try:
            status, text = fut.result()
        except Exception:
            status, text = "fetch_failed", ""
        r["raw_content_status"] = status
        if text:
            r["raw_content"] = text
        if status == "ok":
            stats["ok"] += 1
        elif status == "paywalled":
            stats["paywalled"] += 1
        else:
            stats["failed"] += 1
        done += 1
    ex.shutdown(wait=False, cancel_futures=True)
    # 超时未完成的标 fetch_failed（诚实，不留空状态让调用方误判已取）
    for r in targets:
        if "raw_content_status" not in r:
            r["raw_content_status"] = "fetch_failed"
            stats["failed"] += 1
    stats["ms"] = round((time.perf_counter() - t0) * 1000)
    return stats
