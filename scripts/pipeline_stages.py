#!/usr/bin/env python3
"""pipeline_stages.py — 搜索后处理 5 步管线的独立阶段实现与 O(1) SimHash。"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Callable
from text_fingerprint import simhash64  # noqa: F401 — 统一指纹原语（兼容原导入路径）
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
    site_filtered: int = 0
    filetype_filtered: int = 0
    intitle_filtered: int = 0
    inurl_filtered: int = 0
    funnel_deduped: int = 0
    funnel_filtered: int = 0
    image_dropped: dict[str, int] = field(default_factory=dict)
    time_filter_warning: str | None = None
def run_serp_and_dedupe(merged: list[dict[str, Any]], *, pool_limit: int, minhash_dedupe_fn: Callable[..., tuple[list[dict[str, Any]], int]], log_fn: Callable[[str], None]) -> tuple[list[dict[str, Any]], int, int, int, int]:
    """阶段 3a：SERP 壳链过滤 + 文本近重复去重 + 图片直链去重。"""
    funnel_deduped = len(merged)
    if merged:
        try:
            from serp_guard import is_unusable_row
            merged = [r for r in merged if not is_unusable_row(r)]
        except ImportError:
            pass
    serp_dropped = funnel_deduped - len(merged); minhash_removed = 0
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
def apply_request_filters(
    results: list[dict[str, Any]],
    *,
    query: str = "",
    operators: dict[str, Any] | None = None,
    exclude_terms: list[str] | None = None,
    since_ts: float | None = None,
    until_ts: float | None = None,
    apply_time_window_fn: Callable[[list[dict[str, Any]], float | None, float | None], tuple[list[dict[str, Any]], int]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """统一请求侧后置过滤（单一真源）：站点限定、短语精确匹配、否定词、时间窗。

    供主流水线（run_filter_chain）、恢复链与早停后台补全（tail_completion）共享，
    避免三处各自维护导致过滤口径漂移或遗漏维度。
    """
    counts = {"site_filtered": 0, "filetype_filtered": 0, "intitle_filtered": 0, "inurl_filtered": 0, "phrase_dropped": 0, "excluded_count": 0, "time_filtered": 0}
    items = list(results or [])
    ops = operators if isinstance(operators, dict) else {}
    sites = list(ops.get("sites") or [])
    exclude_sites = list(ops.get("exclude_sites") or [])
    if items and (sites or exclude_sites):
        from query_operators import filter_results_by_sites
        items, counts["site_filtered"] = filter_results_by_sites(items, sites, exclude_sites)
    filetypes = list(ops.get("filetypes") or [])
    if items and filetypes:
        from query_operators import filter_results_by_filetypes
        items, counts["filetype_filtered"] = filter_results_by_filetypes(items, filetypes)
    intitles = list(ops.get("intitles") or [])
    if items and intitles:
        from query_operators import filter_results_by_intitles
        items, counts["intitle_filtered"] = filter_results_by_intitles(items, intitles)
    inurls = list(ops.get("inurls") or [])
    if items and inurls:
        from query_operators import filter_results_by_inurls
        items, counts["inurl_filtered"] = filter_results_by_inurls(items, inurls)
    if items and query:
        from phrase_filter import apply_phrase_filter, extract_phrases
        phrases = extract_phrases(query)
        if phrases:
            items, counts["phrase_dropped"] = apply_phrase_filter(items, phrases)
    terms = list(exclude_terms or [])
    if not terms and ops.get("exclude_terms"):
        terms = list(ops.get("exclude_terms") or [])
    if items and terms:
        import re as _re
        low_terms = [t.lower() for t in terms if t]
        if low_terms:
            # 纯 ASCII 词用词边界匹配（防 `-ad` 误杀 `download`/`thread`），CJK 与含符号词保持子串匹配。
            term_matchers = [
                _re.compile(rf"(?<![a-z0-9]){_re.escape(t)}(?![a-z0-9])")
                if (t.isascii() and t.replace("-", "").replace("_", "").isalnum())
                else t
                for t in low_terms
            ]
            kept: list[dict[str, Any]] = []
            for r in items:
                hay = f"{r.get('title', '')} {r.get('snippet', '')} {r.get('url', '')}".lower()
                if any((m.search(hay) if hasattr(m, "search") else (m in hay)) for m in term_matchers):
                    counts["excluded_count"] += 1
                    continue
                kept.append(r)
            items = kept
    if items and (since_ts is not None or until_ts is not None):
        fn = apply_time_window_fn
        if fn is None:
            from time_utils import apply_time_window as fn
        items, counts["time_filtered"] = fn(items, since_ts, until_ts)
    return items, counts


def run_filter_chain(
    merged: list[dict[str, Any]],
    *,
    decision: dict[str, Any] | None,
    pool_limit: int | None,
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
    """阶段 3b：单阶段整合语言软排、视频/时长、截断、否定词、时间窗与图片可用性过滤。"""
    rep = FilterReport()
    # 仅在即将截断 pool_limit 时才提前做语言软排；否则留到 dedupe 后执行，避免 minhash_dedupe 重排冲掉语言序
    if pool_limit is not None:
        try:
            p_lang = ((decision or {}).get("features") or {}).get("primary_lang")
            if p_lang in lang_script: merged = lang_prefer_rerank_fn(merged, p_lang)
        except (ImportError, TypeError, ValueError, KeyError, AttributeError):
            pass
    video_only = bool((decision or {}).get("video_only")); min_d = (decision or {}).get("min_duration"); max_d = (decision or {}).get("max_duration"); video_scope = video_only or min_d is not None or max_d is not None
    if merged and video_scope:
        from video_meta import filter_duration, filter_video_results
        if video_only: merged, rep.video_filtered = filter_video_results(merged)
        if min_d is not None or max_d is not None: merged, rep.duration_filtered, rep.duration_unknown = filter_duration(merged, min_d, max_d)
        log_fn(f"视频过滤：非视频 {rep.video_filtered}，时长不符 {rep.duration_filtered}，" f"时长未知保留 {rep.duration_unknown}")
    _ops = (decision or {}).get("operators") if isinstance(decision, dict) else None
    time_window_set = time_aware and (since_ts is not None or until_ts is not None)
    # 告警判据取「过滤前引擎返回的日期认不认得出」，不取过滤后的残余：带日期的行
    # 被时间窗剔掉后，剩下的无日期行不代表过滤没生效。
    pre_window_coverage: tuple[int, int] | None = None
    pre_window_sample = ""
    if time_window_set and merged:
        from time_utils import published_date_coverage
        pre_window_coverage = published_date_coverage(merged)
        pre_window_sample = next((str(r.get("published_at")) for r in merged if r.get("published_at")), "")
    merged, _fcounts = apply_request_filters(
        merged,
        operators=_ops,
        exclude_terms=exclude_terms,
        since_ts=since_ts if time_aware else None,
        until_ts=until_ts if time_aware else None,
        apply_time_window_fn=apply_time_window_fn,
    )
    if pool_limit is not None: merged = merged[:pool_limit]
    rep.excluded_count = _fcounts["excluded_count"]
    rep.time_filtered = _fcounts["time_filtered"]
    rep.site_filtered = _fcounts["site_filtered"]
    rep.filetype_filtered = _fcounts["filetype_filtered"]
    rep.intitle_filtered = _fcounts["intitle_filtered"]
    rep.inurl_filtered = _fcounts["inurl_filtered"]
    if rep.time_filtered: log_fn(f"时间窗后过滤剔除 {rep.time_filtered} 条（since={since_iso}, until={until_iso}）")
    rep.funnel_filtered = len(merged)
    from engine_capabilities import REVERSE_IMAGE_ENGINES
    reverse_scope = bool(engines) and set(engines) <= REVERSE_IMAGE_ENGINES
    if merged and domain == "image_search" and not reverse_scope:
        try:
            from image_ops import filter_usable_images
            merged, rep.image_dropped = filter_usable_images(merged)
        except Exception as exc:
            log_fn(f"图片可用性过滤跳过: {type(exc).__name__}")
    if pre_window_coverage is not None and merged:
        dated, parseable = pre_window_coverage
        window = f"{since_iso or '任意'} ~ {until_iso or '任意'}"
        if dated == 0:
            rep.time_filter_warning = f"引擎未返回 published_at，时间窗 {window} 未实际过滤"
        elif parseable == 0:
            # 日期字段在场但一条都认不出（如非标准写法）：告警要如实说明「没过滤」，
            # 不能让 time_filter_warning=null 假装时间窗生效。
            rep.time_filter_warning = (
                f"引擎返回的 {dated} 条 published_at 均无法解析（如 {pre_window_sample[:24]!r}），"
                f"时间窗 {window} 未实际过滤")
    return merged, rep, video_scope


def apply_result_guards(results: list[dict[str, Any]], *, decision: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """旁路召回共用的结果质量闸：SERP 壳 / 内容农场 + 视频范围（video_only 与时长）。

    与 apply_request_filters 正交：请求边界看 site/排除词/时间窗，质量闸看条目本身
    是否可作信源、是否符合视频约束。主管线在 run_serp_and_dedupe 已执行同一套闸门；
    恢复链与早停补全若不补这一层，农场页/非视频条目会进缓存并被记成引擎成功。
    """
    items = [r for r in (results or []) if isinstance(r, dict)]
    try:
        from serp_guard import is_unusable_row
        items = [r for r in items if not is_unusable_row(r)]
    except ImportError:
        pass
    d = decision if isinstance(decision, dict) else {}
    video_only = bool(d.get("video_only")); min_d = d.get("min_duration"); max_d = d.get("max_duration")
    if items and (video_only or min_d is not None or max_d is not None):
        try:
            from video_meta import filter_duration, filter_video_results
            if video_only: items, _ = filter_video_results(items)
            if min_d is not None or max_d is not None: items, _, _ = filter_duration(items, min_d, max_d)
        except ImportError:
            pass
    return items
