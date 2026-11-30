"""抓取命令的 JSON 摘要与终端正文输出。"""

from cli_io import dumps
from content_boundary import CONTENT_TRUST_UNTRUSTED, strip_boundary_markers


# 人类可读输出的默认显示上限（字符）。--limit 管的是交付窗口，这里是显示上限；
# 显式 --full / --limit 时按调用方要求放开，截断时打印可翻页的提示。
_DISPLAY_CHARS = 2000


def print_result(r: dict, *, json_only: bool, include_links: bool, focus: str,
                 pre_focus_len: int, full: bool, limit: int) -> None:
    focus_requested = bool(focus)
    summary = {k: r[k] for k in ("success", "fetch_method", "dispatch_handler",
                                  "content_ok", "quality_score", "page_type",
                                  "source_type", "is_official", "length",
                                  "url", "title", "video_meta") if k in r}
    summary["content_trust"] = CONTENT_TRUST_UNTRUSTED
    if isinstance(summary.get("title"), str):
        summary["title"] = strip_boundary_markers(summary["title"])
    if json_only and "content" in r:
        summary["content"] = strip_boundary_markers(r["content"])
    # 截断必须可见：只给 8,000 字却不说明「还有多少没给」，调用方会当全文用
    for k in ("truncated", "full_length", "full_text_path", "total_length",
              "offset", "full_source", "final_url", "is_fulltext", "note",
              "image_count", "attempts",
              "login_state_used", "cache_eligible"):
        if k in r:
            summary[k] = r[k]
    delivered = strip_boundary_markers(r.get("content", "") or "")
    show_all = bool(full) or bool(limit and limit > 0)
    shown = delivered if show_all else delivered[:_DISPLAY_CHARS]
    if not json_only and delivered:
        summary["content_length"] = r.get("full_length") or r.get("total_length") or len(delivered)
        summary["displayed_length"] = len(shown)
    if "content_type" in r and "next_offset" in r:
        summary.update({k: r[k] for k in ("status", "content_type", "next_offset")})
        if json_only:
            summary["content"] = strip_boundary_markers(r["content"])
    if focus_requested:
        # 显式回报聚焦是否真的生效：正文过短时 focus_applied=False，
        # 不谎报「已省 token」
        summary["focus_applied"] = bool(r.get("focus_applied"))
    if r.get("error"):
        summary["error"] = r["error"]
    if r.get("links"):
        summary["links_count"] = len(r["links"])
        if include_links:
            summary["links"] = r["links"]
    print(dumps(summary))
    if not json_only:
        if summary.get("title"):
            print(f"\nTitle: {summary['title']}")
        if focus_requested:
            print(f"\n[focus] query={focus!r} applied={bool(r.get('focus_applied'))} "
                  f"chars={pre_focus_len} → {r.get('length', 0)}")
        if r.get("is_fulltext") is False:
            print("\n[non-fulltext] 当前为搜索兜底摘要，非原文全文。")
        print(f"\n--- CONTENT ({r['length']} chars) ---")
        print(shown)
        if len(shown) < len(delivered):
            full_len = r.get("full_length") or r.get("total_length") or len(delivered)
            remaining = max(0, full_len - (int(r.get("offset") or 0) + len(shown)))
            archive_hint = f"；完整存档：{r['full_text_path']}" if r.get("full_text_path") else ""
            if focus_requested:
                print(f"\n[truncated] 终端展示截断：已显示 {len(shown)}/{len(delivered)} 字"
                      f"（页面全文 {full_len} 字{archive_hint}）。当前为 --focus 抽取结果，"
                      f"非正文连续窗口；要完整正文请用 --full")
            else:
                next_offset = int(r.get("offset") or 0) + len(shown)
                print(f"\n[truncated] 终端展示截断（完整正文已取回，非抓取失败）："
                      f"已显示 {len(shown)}/{len(delivered)} 字，剩余约 {remaining} 字"
                      f"（页面全文 {full_len} 字{archive_hint}）。"
                      f"继续读：--offset {next_offset} --limit {_DISPLAY_CHARS}；"
                      f"全文：--full")
