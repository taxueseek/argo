#!/usr/bin/env python3
"""pipeline_stages.py — 搜索后处理 5 步管线的独立阶段实现与 O(1) SimHash。

将 search_pipeline.postprocess 的 16 段零散过程收口为职责正交的可复测阶段：
  1. simhash64：64-bit 局部敏感哈希（零外部依赖），用于去重热路径 O(1) 快速剪枝。
  2. run_dedupe_stage：统一结果级近重复去重（SimHash + MinHash/rapidfuzz）与图片去重。
  3. run_filter_chain：将语言偏好软排、视频/时长、截断、否定词、时间窗与图片可用性
     过滤收口为单一阶段，统一产出 FilterReport 漏斗账。
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Callable

_SH_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]{1,2}")


@lru_cache(maxsize=2048)
def simhash64(text: str) -> int:
    """计算 64-bit SimHash 指纹（零外部依赖，适合 >=40 字符长文本 O(1) 汉明剪枝）。"""
    low = (text or "").lower()
    if not low:
        return 0
    # 混合拉丁词与 CJK 滑窗二元组，兼容中英混排
    tokens: list[str] = []
    pos = 0
    n = len(low)
    while pos < n:
        ch = low[pos]
        if "\u4e00" <= ch <= "\u9fff":
            end = pos + 1
            while end < n and "\u4e00" <= low[end] <= "\u9fff":
                end += 1
            run = low[pos:end]
            if len(run) == 1:
                tokens.append(run)
            else:
                for i in range(len(run) - 1):
                    tokens.append(run[i:i + 2])
            pos = end
        elif ch.isalnum():
            end = pos + 1
            while end < n and low[end].isalnum():
                end += 1
            tokens.append(low[pos:end])
            pos = end
        else:
            pos += 1
    if not tokens:
        return 0

    weights = [0] * 64
    for tok in tokens:
        h = int.from_bytes(hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest(), "little")
        for bit in range(64):
            if (h >> bit) & 1:
                weights[bit] += 1
            else:
                weights[bit] -= 1
    fp = 0
    for bit, w in enumerate(weights):
        if w > 0:
            fp |= 1 << bit
    return fp


@dataclass
class FilterReport:
    """过滤阶段统一漏斗账。"""
    serp_dropped: int = 0
    minhash_removed: int = 0
    image_dup_removed: int = 0
    video_filtered: int = 0
    duration_filtered: int = 0
    duration_unknown: int = 0
    excluded_count: int = 0
    time_filtered: int = 0
    funnel_deduped: int = 0
    funnel_filtered: int = 0
    image_dropped: dict[str, int] = field(default_factory=dict)
    time_filter_warning: str | None = None


def run_serp_and_dedupe(
    merged: list[dict[str, Any]],
    *,
    pool_limit: int,
    minhash_dedupe_fn: Callable[..., tuple[list[dict[str, Any]], int]],
    log_fn: Callable[[str], None],
) -> tuple[list[dict[str, Any]], int, int, int, int]:
    """阶段 3a：SERP 壳链过滤 + 文本近重复去重 + 图片直链去重。

    返回 (merged, funnel_deduped, serp_dropped, minhash_removed, image_dup_removed)。
    """
    funnel_deduped = len(merged)
    if merged:
        try:
            from serp_guard import is_unusable_row
            merged = [r for r in merged if not is_unusable_row(r)]
        except ImportError:
            pass
    serp_dropped = funnel_deduped - len(merged)

    minhash_removed = 0
    if merged and len(merged) > 1:
        try:
            merged, minhash_removed = minhash_dedupe_fn(merged, max_keep=pool_limit)
        except Exception as exc:
            log_fn(f"minhash 去重跳过: {type(exc).__name__}")

    image_dup_removed = 0
    if merged and len(merged) > 1:
        try:
            from image_ops import deduplicate_images
            merged, image_dup_removed = deduplicate_images(merged)
        except Exception as exc:
            log_fn(f"图片去重跳过: {type(exc).__name__}")

    return merged, funnel_deduped, serp_dropped, minhash_removed, image_dup_removed


def run_filter_chain(
    merged: list[dict[str, Any]],
    *,
    decision: dict[str, Any] | None,
    pool_limit: int,
    exclude_terms: list[str],
    time_aware: bool,
    since_ts: float | None,
    until_ts: float | None,
    since_iso: str | None,
    until_iso: str | None,
    domain: str | None,
    engines: list[str],
    lang_script: Any,
    lang_prefer_rerank_fn: Callable[[list[dict[str, Any]], str], list[dict[str, Any]]],
    apply_time_window_fn: Callable[[list[dict[str, Any]], float | None, float | None], tuple[list[dict[str, Any]], int]],
    log_fn: Callable[[str], None],
) -> tuple[list[dict[str, Any]], FilterReport, bool]:
    """阶段 3b：单阶段整合语言软排、视频/时长、截断、否定词、时间窗与图片可用性过滤。

    返回 (merged, FilterReport, video_scope)。
    """
    rep = FilterReport()
    # 1. 多语言书写系统软排序（软排不删条）
    try:
        p_lang = ((decision or {}).get("features") or {}).get("primary_lang")
        if p_lang in lang_script:
            merged = lang_prefer_rerank_fn(merged, p_lang)
    except (ImportError, TypeError, ValueError, KeyError, AttributeError):
        pass

    # 2. 视频/时长过滤（必须在截断之前，避免 B 站等视频源被截出池外）
    video_only = bool((decision or {}).get("video_only"))
    min_d = (decision or {}).get("min_duration")
    max_d = (decision or {}).get("max_duration")
    video_scope = video_only or min_d is not None or max_d is not None
    if merged and video_scope:
        from video_meta import filter_duration, filter_video_results
        if video_only:
            merged, rep.video_filtered = filter_video_results(merged)
        if min_d is not None or max_d is not None:
            merged, rep.duration_filtered, rep.duration_unknown = filter_duration(
                merged, min_d, max_d
            )
        log_fn(
            f"视频过滤：非视频 {rep.video_filtered}，时长不符 {rep.duration_filtered}，"
            f"时长未知保留 {rep.duration_unknown}"
        )

    # 3. 精排池截断
    merged = merged[:pool_limit]

    # 4. 否定词过滤
    if merged and exclude_terms:
        low_terms = [t.lower() for t in exclude_terms if t]
        kept: list[dict[str, Any]] = []
        for r in merged:
            hay = f"{r.get('title', '')} {r.get('snippet', '')} {r.get('url', '')}".lower()
            if any(t in hay for t in low_terms):
                rep.excluded_count += 1
                continue
            kept.append(r)
        merged = kept

    # 5. 时间窗后过滤
    if time_aware and (since_ts is not None or until_ts is not None) and merged:
        merged, rep.time_filtered = apply_time_window_fn(merged, since_ts, until_ts)
        if rep.time_filtered:
            log_fn(
                f"时间窗后过滤剔除 {rep.time_filtered} 条（since={since_iso}, until={until_iso}）"
            )

    rep.funnel_filtered = len(merged)

    # 6. 图片检索域可用性过滤（显式反搜图引擎跳过）
    from plan import REVERSE_IMAGE_ENGINES
    reverse_scope = bool(engines) and set(engines) <= REVERSE_IMAGE_ENGINES
    if merged and domain == "image_search" and not reverse_scope:
        try:
            from image_ops import filter_usable_images
            merged, rep.image_dropped = filter_usable_images(merged)
        except Exception as exc:
            log_fn(f"图片可用性过滤跳过: {type(exc).__name__}")

    # 7. 时间窗空操作告警
    if time_aware and (since_ts is not None or until_ts is not None) and merged:
        if not any(r.get("published_at") for r in merged):
            rep.time_filter_warning = (
                f"引擎未返回 published_at，时间窗 {since_iso or '任意'} ~ "
                f"{until_iso or '任意'} 未实际过滤"
            )

    return merged, rep, video_scope
