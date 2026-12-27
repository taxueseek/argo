#!/usr/bin/env python3
"""tweet.py — X 帖子完整打包（`argo tweet`）。"""
from __future__ import annotations
import argparse, os, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fxtwitter_api as fx  # noqa: E402
from cli_io import dumps, dumps_pretty  # noqa: E402
from content_boundary import CONTENT_TRUST_UNTRUSTED, strip_boundary_markers  # noqa: E402
from net_proxy import http_get  # noqa: E402
from url_safety import check_url  # noqa: E402
MODES = ("status", "thread", "conversation", "quotes", "reposts")
BROWSE_MODES = ("timeline", "media", "followers", "following", "user", "trending", "search-users")
DEFAULT_OUT_PARENT = "argo-tweet"
def _now_iso() -> str: return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
def _safe_name(s: str, max_len: int = 80) -> str:
    s = re.sub(r"[^\w.\-]+", "_", s or "", flags=re.U)
    return (s or "item")[:max_len]
def download_file(url: str, dest: Path, *, timeout: float = 60) -> dict[str, Any]:
    """下载一个媒体文件到 dest。返回 {ok, path, bytes, url, error}。"""
    ok, reason = check_url(url)
    if not ok: return {"ok": False, "path": str(dest), "bytes": 0, "url": url, "error": f"URL 被安全策略拒绝: {reason}"}
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        data, _ = http_get(url, {"User-Agent": fx.USER_AGENT, "Accept": "*/*"}, timeout=timeout)
        dest.write_bytes(data)
        return {"ok": True, "path": str(dest), "bytes": len(data), "url": url, "error": None}
    except Exception as e:  # 单张图失败不该拖垮整次打包
        return {"ok": False, "path": str(dest), "bytes": 0, "url": url, "error": f"{type(e).__name__}: {e}"}
def _author_handle(status: dict[str, Any], author: Any = None) -> str:
    for src in (author, status.get("author")):
        if isinstance(src, dict) and src.get("screen_name"): return str(src["screen_name"])
    return str(status.get("screen_name") or "unknown")
def status_to_md_block(status: dict[str, Any], *, image_rel_paths=None, video_rel_paths=None, heading_level: int = 3) -> str:
    """一条推文 → markdown 区块（含本地媒体相对路径）。"""
    handle = _author_handle(status, status.get("author")); author = status.get("author"); name = author.get("name") if isinstance(author, dict) else ""
    h = "#" * max(2, min(heading_level, 5))
    lines = [f"{h} @{handle}" + (f" ({name})" if name else ""), "", f"- **URL**: {status.get('url') or ''}", f"- **ID**: {status.get('id') or ''}", f"- **时间**: {status.get('created_at') or ''}", f"- **互动**: likes={status.get('likes')} " f"reposts={status.get('reposts') or status.get('retweets')} " f"replies={status.get('replies')} views={status.get('views')}", "", strip_boundary_markers(fx.status_text(status)) or "_(无文本)_", ""]
    if image_rel_paths:
        lines += [f"{h}# 图片", ""] + [f"![]({p})" for p in image_rel_paths] + [""]
    if video_rel_paths:
        lines += [f"{h}# 视频", ""] + [f"- [{Path(p).name}]({p})"
                                       for p in video_rel_paths] + [""]
    return "\n".join(lines)
def user_to_md_block(user: dict[str, Any], *, heading_level: int = 3) -> str:
    """转发列表里是 profile 对象，不是推文。"""
    handle = user.get("screen_name") or user.get("username") or "unknown"; name = user.get("name") or ""
    h = "#" * max(2, min(heading_level, 5))
    lines = [f"{h} @{handle}" + (f" ({name})" if name else ""), "", f"- **ID**: {user.get('id') or ''}", f"- **粉丝**: {user.get('followers') or user.get('followers_count')}", f"- **关注**: {user.get('following') or user.get('friends_count')}", f"- **认证**: {user.get('verified') or user.get('is_blue_verified')}", f"- **主页**: https://x.com/{handle}", ""]
    bio = (user.get("description") or user.get("bio") or "").strip(); return "\n".join(lines + ([bio, ""] if bio else []))
def collect_media_jobs(status: dict[str, Any], *, video_quality: str, prefix: str) -> tuple[list[dict], list[dict]]:
    """返回 (photo_jobs, video_jobs)，每项含 url / dest_rel / meta。"""
    photos = []
    for i, p in enumerate(fx.iter_photos(status), 1):
        url = p.get("url") or ""
        if not url: continue
        ext = ".png" if ".png" in url else ".webp" if ".webp" in url else ".jpg"
        photos.append({"url": url, "meta": p, "kind": "image", "dest_rel": f"media/images/{prefix}_{i:02d}{ext}"})
    videos = []
    for i, v in enumerate(fx.iter_videos(status), 1):
        url, chosen = fx.pick_video_url(v, quality=video_quality)
        videos.append({"url": url, "meta": v, "chosen": chosen, "kind": "video", "dest_rel": f"media/videos/{prefix}_{i:02d}.mp4", "skip_reason": None if url else "no_downloadable_mp4"})
    return photos, videos
def _dedupe_posts(posts: list[Any]) -> list[dict]:
    seen: set[str] = set()
    out: list[dict] = []
    for p in posts:
        if not isinstance(p, dict): continue
        pid = str(p.get("id") or "")
        if pid and pid in seen: continue
        if pid: seen.add(pid)
        out.append(p)
    return out
def _id_sort_key(post: dict[str, Any]) -> tuple[int, int, str]:
    """Snowflake ID 升序键（纯数字按长度再字典序；非数字保底排后）。"""
    pid = str(post.get("id") or "")
    if pid.isdigit(): return (0, len(pid), pid)
    return (1, len(pid), pid)
def _sort_chronological(posts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(posts) <= 1 or not all(str(p.get("id") or "").isdigit() for p in posts): return posts
    return sorted(posts, key=_id_sort_key)
def _promote_author_self_replies(root: dict | None, thread: list[dict], replies: list[dict]) -> tuple[list[dict], list[dict]]:
    """按父帖边闭包把 replies 里的作者自回主串提回 thread；作者回他人留在 replies。"""
    base = _dedupe_posts(([root] if root else []) + thread)
    if not base or not replies: return _sort_chronological(base), _dedupe_posts(replies)
    root_author = _author_handle(base[0]).lower()
    if not root_author or root_author == "unknown": return _sort_chronological(base), _dedupe_posts(replies)
    thread_map: dict[str, dict] = {str(p.get("id") or ""): p for p in base if p.get("id")}
    remaining = [r for r in _dedupe_posts(replies) if str(r.get("id") or "") not in thread_map]
    changed = True
    while changed:
        changed = False
        next_rem: list[dict] = []
        for r in remaining:
            rid = str(r.get("id") or ""); par = fx.parent_status_id(r)
            if rid and par in thread_map and _author_handle(r).lower() == root_author:
                thread_map[rid] = r; changed = True
            else:
                next_rem.append(r)
        remaining = next_rem
    return _sort_chronological(list(thread_map.values())), remaining
def _collect_embedded_quotes(posts: list[dict]) -> list[dict]:
    """收集帖子内嵌的正向引用对象（带 quoted_by，排除已在主串中的帖子）。"""
    post_ids = {str(p.get("id") or "") for p in posts if p.get("id")}
    seen: set[str] = set(); out: list[dict] = []
    for p in posts:
        pid = str(p.get("id") or ""); prev = pid
        for q in fx.iter_embedded_quotes(p):
            qid = str(q.get("id") or "")
            if qid and (qid in post_ids or qid in seen):
                prev = qid or prev; continue
            if qid: seen.add(qid)
            out.append({**q, "_quoted_by": prev}); prev = qid or prev
    return out
def _compute_diagnostics(bundle: dict[str, Any], mode: str) -> dict[str, Any]:
    """输出诚实的完整性诊断：链连通性、残留 t.co 计数、回复缺口与上游通道。"""
    posts = bundle.get("posts") or []; thread = bundle.get("thread") or []
    replies = bundle.get("replies") or []; embedded = bundle.get("embedded_quotes") or []
    upstream_diag = bundle.get("_upstream_diagnostics") or {}
    notes: list[str] = list(upstream_diag.get("incomplete") or [])
    present = {str(p.get("id") or "") for p in thread if p.get("id")}
    if bundle.get("root_status") and bundle["root_status"].get("id"):
        present.add(str(bundle["root_status"]["id"]))
    chain_ok = True
    ordered_thread = _sort_chronological(thread) if thread else []
    for i, p in enumerate(ordered_thread):
        par = fx.parent_status_id(p)
        if i > 0 and par and par not in present:
            chain_ok = False
            notes.append(f"self-chain gap: post {p.get('id')} missing parent {par}")
    if mode == "conversation":
        root = bundle.get("root_status") or {}
        rc = root.get("replies")
        if isinstance(rc, int) and rc > len(replies):
            notes.append(f"replies to {root.get('id')}: reply_count={rc}, enumerated={len(replies)}")
    tco_remaining = sum(len(re.findall(r"https://t\.co/\w+", fx.status_text(p))) for p in posts + embedded)
    return {
        "chain_ok": chain_ok and bool(upstream_diag.get("chain_ok", True)),
        "tco_remaining": tco_remaining,
        "embedded_quote_count": len(embedded),
        "incomplete": list(dict.fromkeys(notes)),
        "provider": bundle.get("provider") or "fxtwitter",
    }
def _fallback_guest_gql(status_id: str, mode: str, timeout: float, fx_err: Exception) -> dict[str, Any]:
    """FxTwitter 失败时降级至未认证 Guest GraphQL 源站通道。"""
    import x_guest_gql as gql
    try:
        if mode == "status":
            b = gql.get_status(status_id, timeout=timeout)
            root = b.get("status"); posts = [root] if isinstance(root, dict) else []
            return {"raw": b.get("raw") or {}, "author": b.get("author"), "root_status": root, "thread": [], "replies": [], "quotes": [], "repost_users": [], "posts": posts, "embedded_quotes": _collect_embedded_quotes(posts), "provider": "x_guest_gql", "_upstream_diagnostics": b.get("diagnostics") or {}}
        b = gql.get_thread(status_id, timeout=timeout, include_replies=(mode == "conversation"))
        thread = [t for t in (b.get("thread") or []) if isinstance(t, dict)]
        replies = [r for r in (b.get("replies") or []) if isinstance(r, dict)]
        root = b.get("status") if isinstance(b.get("status"), dict) else (thread[0] if thread else None)
        posts = _dedupe_posts(thread + replies) if mode == "conversation" else _dedupe_posts(thread)
        return {"raw": b.get("raw") or {}, "author": b.get("author"), "root_status": root, "thread": thread, "replies": replies, "quotes": [], "repost_users": [], "posts": posts, "embedded_quotes": _collect_embedded_quotes(posts), "provider": "x_guest_gql", "_upstream_diagnostics": b.get("diagnostics") or {}}
    except gql.XGuestGqlError as ge:
        raise fx.FxTwitterError(f"{fx_err} (x_guest_gql: {ge.detail})", code=getattr(fx_err, "code", None) or ge.status) from fx_err
def _fetch_bundle(status_id: str, mode: str, *, timeout: float, limit: int) -> dict[str, Any]:
    bundle: dict[str, Any] = {"raw": {}, "author": None, "root_status": None, "thread": [], "replies": [], "quotes": [], "embedded_quotes": [], "repost_users": [], "posts": [], "provider": "fxtwitter"}
    root_error: list[str] = []
    def _root() -> tuple[dict | None, Any]:
        try:
            b = fx.get_status(status_id, timeout=timeout); return (b.get("status") if isinstance(b.get("status"), dict) else None, b.get("raw"))
        except fx.FxTwitterError as e:
            root_error.append(str(e)); return None, None
    def _raw(raw: dict) -> dict: return {**raw, "status_error": root_error[0]} if root_error else raw
    if mode == "quotes":
        with ThreadPoolExecutor(max_workers=2) as pool:
            fq = pool.submit(fx.get_quotes, status_id, limit=limit, timeout=timeout)
            fr = pool.submit(_root)
            q = fq.result(); root, root_raw = fr.result()
        quotes = [r for r in (q.get("results") or []) if isinstance(r, dict)]
        posts = _dedupe_posts(([root] if root else []) + quotes)
        return {**bundle, "raw": _raw({"quotes": q.get("raw"), "status": root_raw}), "author": (root or {}).get("author"), "root_status": root, "quotes": quotes, "embedded_quotes": _collect_embedded_quotes(posts), "posts": posts}
    if mode == "reposts":
        with ThreadPoolExecutor(max_workers=2) as pool:
            frp = pool.submit(fx.get_reposts, status_id, limit=limit, timeout=timeout)
            fr = pool.submit(_root)
            r = frp.result(); root, root_raw = fr.result()
        users = [u for u in (r.get("results") or []) if isinstance(u, dict)]
        posts = [root] if root else []
        return {**bundle, "raw": _raw({"reposts": r.get("raw"), "status": root_raw}), "author": (root or {}).get("author"), "root_status": root, "repost_users": users, "embedded_quotes": _collect_embedded_quotes(posts), "posts": posts}
    if mode == "thread":
        try:
            b = fx.get_thread(status_id, timeout=timeout)
        except fx.FxTwitterError as e:
            return _fallback_guest_gql(status_id, mode, timeout, e)
        root = b.get("status") if isinstance(b.get("status"), dict) and b.get("status") else None
        raw_thread = [i for i in (b.get("thread") or []) if isinstance(i, dict)]
        posts = _sort_chronological(_dedupe_posts(([root] if root else []) + raw_thread))
        first = posts[0] if posts else root
        return {**bundle, "raw": b["raw"], "author": (first or {}).get("author") or b.get("author"), "root_status": first, "thread": posts, "embedded_quotes": _collect_embedded_quotes(posts), "posts": posts}
    if mode == "conversation":
        try:
            b = fx.get_conversation(status_id, timeout=timeout)
        except fx.FxTwitterError as e:
            return _fallback_guest_gql(status_id, mode, timeout, e)
        root = b.get("status") if isinstance(b.get("status"), dict) and b.get("status") else None
        raw_thread = [i for i in (b.get("thread") or []) if isinstance(i, dict)]
        raw_replies = [i for i in (b.get("replies") or []) if isinstance(i, dict)]
        had_explicit_thread = bool(raw_thread) and (not root or any(str(t.get("id") or "") != str(root.get("id") or "") for t in raw_thread))
        promoted_thread, clean_replies = _promote_author_self_replies(root, raw_thread, raw_replies)
        first = promoted_thread[0] if promoted_thread else root
        out_thread = [t for t in promoted_thread if not (had_explicit_thread and root and str(t.get("id") or "") == str(root.get("id") or "") and str(root.get("id") or "") not in {str(x.get("id") or "") for x in raw_thread})]
        posts = _dedupe_posts(([first] if first else []) + promoted_thread + clean_replies)
        return {**bundle, "raw": b["raw"], "author": (first or {}).get("author") or b.get("author"), "root_status": first, "thread": out_thread, "replies": clean_replies, "embedded_quotes": _collect_embedded_quotes(posts), "posts": posts}
    try:
        b = fx.get_status(status_id, timeout=timeout)
    except fx.FxTwitterError as e:
        return _fallback_guest_gql(status_id, mode, timeout, e)
    root = b.get("status") if isinstance(b.get("status"), dict) and b.get("status") else None
    thr = b.get("thread")
    raw_thread = [i for i in thr if isinstance(i, dict)] if isinstance(thr, list) and len(thr) > 1 else []
    posts = _sort_chronological(_dedupe_posts(([root] if root else []) + raw_thread))
    first = posts[0] if posts else root
    return {**bundle, "raw": b["raw"], "author": (first or {}).get("author") or b.get("author"), "root_status": first, "thread": raw_thread, "embedded_quotes": _collect_embedded_quotes(posts), "posts": posts}
def build_bundle(target: str, *, mode: str = "status", timeout: float = 15, with_quotes: bool = False, with_reposts: bool = False, limit: int = 20) -> tuple[str, dict[str, Any]]:
    """拉取并叠加 flags，返回 (status_id, bundle)。"""
    status_id = fx.extract_status_id(target)
    if not status_id: raise ValueError(f"无法解析 status id: {target!r}（给推文 URL 或纯数字 ID）")
    mode = (mode or "status").lower()
    if mode not in MODES: raise ValueError(f"未知 mode: {mode}（可选 {', '.join(MODES)}）")
    limit = max(1, min(int(limit), 100)); bundle = _fetch_bundle(status_id, mode, timeout=timeout, limit=limit)
    raw_extra: dict[str, Any] = {}
    need_quotes = with_quotes and mode != "quotes"
    need_reposts = with_reposts and mode != "reposts"
    if need_quotes and need_reposts:
        with ThreadPoolExecutor(max_workers=2) as pool:
            fq = pool.submit(fx.get_quotes, status_id, limit=limit, timeout=timeout)
            fr = pool.submit(fx.get_reposts, status_id, limit=limit, timeout=timeout)
            try:
                q = fq.result(); bundle["quotes"] = [r for r in (q.get("results") or []) if isinstance(r, dict)]; raw_extra["quotes"] = q.get("raw")
            except fx.FxTwitterError as e:
                raw_extra["quotes_error"] = str(e)
            try:
                r = fr.result(); bundle["repost_users"] = [u for u in (r.get("results") or []) if isinstance(u, dict)]; raw_extra["reposts"] = r.get("raw")
            except fx.FxTwitterError as e:
                raw_extra["reposts_error"] = str(e)
    elif need_quotes:
        try:
            q = fx.get_quotes(status_id, limit=limit, timeout=timeout); bundle["quotes"] = [r for r in (q.get("results") or []) if isinstance(r, dict)]; raw_extra["quotes"] = q.get("raw")
        except fx.FxTwitterError as e:
            raw_extra["quotes_error"] = str(e)
    elif need_reposts:
        try:
            r = fx.get_reposts(status_id, limit=limit, timeout=timeout); bundle["repost_users"] = [u for u in (r.get("results") or []) if isinstance(u, dict)]; raw_extra["reposts"] = r.get("raw")
        except fx.FxTwitterError as e:
            raw_extra["reposts_error"] = str(e)
    if raw_extra:
        base = bundle.get("raw")
        bundle["raw"] = ({**base, **raw_extra} if isinstance(base, dict) else {"primary": base, **raw_extra})
    bundle["_extra_quotes"] = bundle.get("quotes") or []; bundle["_extra_repost_users"] = bundle.get("repost_users") or []; return status_id, bundle
def _render_text(status_id: str, mode: str, bundle: dict[str, Any]) -> str:
    """stdout 紧凑交付：头部一行元数据 + 每帖标题与正文（归档块见 pack/status_to_md_block）。"""
    root = bundle.get("root_status") or {}; handle = _author_handle(root, bundle.get("author"))
    out = [f"@{handle} · {root.get('created_at') or '?'} · mode={mode} · likes={root.get('likes')} reposts={root.get('reposts') or root.get('retweets')} replies={root.get('replies')} views={root.get('views')}", f"{root.get('url') or 'https://x.com/i/status/' + status_id}", ""]
    posts = bundle.get("posts") or []
    for i, p in enumerate(posts, 1):
        if len(posts) > 1: out.append(f"--- [{i}/{len(posts)}] ---")
        phandle = _author_handle(p); pauthor = p.get("author"); pname = pauthor.get("name") if isinstance(pauthor, dict) else ""
        out.append(f"## @{phandle}" + (f" ({pname})" if pname else "")); out.append("")
        out.append(strip_boundary_markers(fx.status_text(p)) or "_(无文本)_"); out.append("")
    embedded = bundle.get("embedded_quotes") or []
    if embedded:
        out.append(f"--- 被引用推文 {len(embedded)} ---")
        for q in embedded:
            qhandle = _author_handle(q); qby = q.get("_quoted_by") or ""
            out.append(f"### @{qhandle}" + (f"（被 {qby} 引用）" if qby else "")); out.append("")
            out.append(strip_boundary_markers(fx.status_text(q)) or "_(无文本)_"); out.append("")
    users = bundle.get("_extra_repost_users") or []
    if users:
        out.append(f"--- 转发用户 {len(users)} ---")
        for u in users[:50]: out.append(user_to_md_block(u, heading_level=3))
    photos = sum(len(fx.iter_photos(p)) for p in posts); videos = sum(len(fx.iter_videos(p)) for p in posts)
    if photos or videos: out.append(""); out.append(f"[媒体] images={photos} videos={videos}" f"（用 --out DIR --media 下载到本地）")
    diag = _compute_diagnostics(bundle, mode)
    if diag.get("incomplete"):
        out.append(""); out.append("[诊断] " + "；".join(diag["incomplete"]))
    return "\n".join(out)
def _author_brief(author: Any) -> dict[str, Any] | None:
    """交付轨作者摘要：只保留定位字段，完整资料留在 raw.json。"""
    if not isinstance(author, dict): return None
    handle = author.get("screen_name") or author.get("username")
    brief: dict[str, Any] = {"screen_name": handle, "name": author.get("name"), "url": author.get("url") or (f"https://x.com/{handle}" if handle else None)}
    return {k: v for k, v in brief.items() if v is not None}
def to_json(status_id: str, mode: str, bundle: dict[str, Any]) -> dict[str, Any]:
    """结构化输出：全文 + 媒体 URL + 互动 + 串/引用/转发 + 完整性诊断，原样可消费。"""
    def _brief(st: dict[str, Any]) -> dict[str, Any]:
        row = {
            "id": str(st.get("id") or ""),
            "url": st.get("url"),
            "author": (st.get("author") or {}).get("screen_name") if isinstance(st.get("author"), dict) else None,
            "created_at": st.get("created_at"),
            "text": strip_boundary_markers(fx.status_text(st)),
            "likes": st.get("likes"), "reposts": st.get("reposts") or st.get("retweets"),
            "replies": st.get("replies"), "views": st.get("views"),
            "images": [p.get("url") for p in fx.iter_photos(st) if p.get("url")],
            "videos": [v.get("url") for v in fx.iter_videos(st) if v.get("url")],
            "is_note_tweet": st.get("is_note_tweet"),
        }
        if st.get("_quoted_by"): row["quoted_by"] = str(st["_quoted_by"])
        if isinstance(st.get("article"), dict): row["is_article"] = True
        return row
    root = bundle.get("root_status") or {}
    diag = _compute_diagnostics(bundle, mode)
    return {
        "schema_version": "argo-tweet/1.0",
        "content_trust": CONTENT_TRUST_UNTRUSTED,
        "status_id": status_id,
        "mode": mode,
        "entry_url": root.get("url"),
        "author": _author_brief(bundle.get("author") or root.get("author")),
        "post_count": len(bundle.get("posts") or []),
        "posts": [_brief(p) for p in (bundle.get("posts") or [])],
        "thread": [_brief(t) for t in (bundle.get("thread") or [])],
        "replies": [_brief(r) for r in (bundle.get("replies") or [])],
        "quotes": [_brief(q) for q in (bundle.get("quotes") or [])],
        "embedded_quotes": [_brief(q) for q in (bundle.get("embedded_quotes") or [])],
        "repost_users": [{"screen_name": u.get("screen_name") or u.get("username"), "name": u.get("name"), "followers": u.get("followers")} for u in (bundle.get("repost_users") or []) if isinstance(u, dict)],
        "diagnostics": diag,
        "provider": bundle.get("provider") or "fxtwitter",
    }
def pack(target: str, *, mode: str = "status", out_dir: Path | None = None, download_media: bool = False, video_quality: str = "max", timeout: float = 15, with_quotes: bool = False, with_reposts: bool = False, limit: int = 20) -> dict[str, Any]:
    """完整打包：落盘 post.md / raw.json / manifest.json / CHECKLIST.md（可选媒体）。"""
    t0 = time.time(); status_id, bundle = build_bundle(target, mode=mode, timeout=timeout, with_quotes=with_quotes, with_reposts=with_reposts, limit=limit); posts = bundle.get("posts") or []; users = bundle.get("_extra_repost_users") or []; embedded = bundle.get("embedded_quotes") or []
    if not posts and not users: raise ValueError("API 返回空（无帖子、无转发用户）")
    root = (Path(out_dir).expanduser() if out_dir else Path.cwd() / DEFAULT_OUT_PARENT / status_id).resolve(); root.mkdir(parents=True, exist_ok=True)
    media_results: list[dict[str, Any]] = []
    md_parts: list[str] = []
    root_status = bundle.get("root_status") or (posts[0] if posts else None); handle = _author_handle(root_status or {}, bundle.get("author"))
    summary = fx.status_text(root_status or {})[:60].replace("\n", " ")
    md_parts += [f"# X 打包 · @{handle}", "",
                 f"- **入口 ID**: `{status_id}`", f"- **模式**: `{mode}`",
                 f"- **帖子条数**: {len(posts)}"]
    if bundle.get("quotes"): md_parts.append(f"- **引用条数**: {len(bundle['quotes'])}")
    if embedded: md_parts.append(f"- **被引用推文数**: {len(embedded)}")
    if users: md_parts.append(f"- **转发用户数**: {len(users)}")
    md_parts += [f"- **打包时间**: {_now_iso()}"]
    if summary: md_parts.append(f"- **摘要**: {summary}")
    md_parts += ["", "---", ""]
    def _dl_one(item: tuple[str, dict[str, Any]]) -> dict[str, Any]:
        sid, job = item
        dest = root / job["dest_rel"]
        res = download_file(job["url"], dest, timeout=max(timeout * 4, 120))
        res.update(kind=job["kind"], status_id=sid)
        return res
    dl_cache: dict[tuple[str, str], dict[str, Any]] = {}
    if download_media:
        all_dl_items = []
        for _sec in (posts, embedded, (bundle.get("quotes") or [])):
            for st in _sec:
                sid = str(st.get("id") or "unknown")
                photos, videos = collect_media_jobs(st, video_quality=video_quality, prefix=_safe_name(sid))
                for job in photos + videos:
                    key = (sid, job["dest_rel"])
                    if job.get("url") and key not in dl_cache:
                        dl_cache[key] = {}
                        all_dl_items.append((sid, job))
        if len(all_dl_items) > 1:
            with ThreadPoolExecutor(max_workers=min(8, len(all_dl_items))) as pool:
                for (sid, job), res in zip(all_dl_items, pool.map(_dl_one, all_dl_items)):
                    dl_cache[(sid, job["dest_rel"])] = res
        elif len(all_dl_items) == 1:
            sid, job = all_dl_items[0]
            dl_cache[(sid, job["dest_rel"])] = _dl_one(all_dl_items[0])
    def render_one(st: dict[str, Any]) -> str:
        sid = str(st.get("id") or "unknown"); photos, videos = collect_media_jobs(st, video_quality=video_quality, prefix=_safe_name(sid)); img_rels, vid_rels = [], []
        for job in photos + videos:
            if download_media and job.get("url"):
                key = (sid, job["dest_rel"])
                res = dl_cache.get(key) or _dl_one((sid, job))
                media_results.append(res)
                if res["ok"]: (img_rels if job["kind"] == "image" else vid_rels).append(job["dest_rel"])
            else:
                media_results.append({"ok": None, "path": None, "bytes": 0, "url": job.get("url"), "kind": job["kind"], "status_id": sid, "skipped_download": True, "has_url": bool(job.get("url")), "error": job.get("skip_reason"), "chosen": job.get("chosen")})
        return status_to_md_block(st, image_rel_paths=img_rels, video_rel_paths=vid_rels, heading_level=3)
    def section(title: str, items: list[dict], *, as_users: bool = False) -> None:
        if not items: return
        md_parts.append(f"## {title}")
        md_parts.append("")
        for it in items: md_parts.append(user_to_md_block(it, heading_level=3) if as_users else render_one(it)); md_parts.extend(["---", ""])
    if mode == "conversation":
        root_id = str((root_status or {}).get("id") or ""); thread = [t for t in (bundle.get("thread") or []) if str(t.get("id") or "") != root_id]; tids = {str(t.get("id") or "") for t in thread}
        replies = [r for r in (bundle.get("replies") or []) if str(r.get("id") or "") not in tids]
        if root_status: section("主帖", [root_status])
        section("Thread", thread); section("回复", replies)
    elif mode == "quotes":
        if root_status: section("主帖", [root_status])
        section("引用", bundle.get("quotes") or [])
    elif mode == "reposts":
        if root_status: section("主帖", [root_status])
        section("转发用户", users, as_users=True)
    elif mode == "thread": section("Thread", posts)
    else:
        for st in posts: md_parts.append(render_one(st)); md_parts += ["---", ""]
    if embedded: section("被引用推文", embedded)
    if with_quotes and mode != "quotes" and bundle.get("quotes"): section("引用", bundle["quotes"])
    if with_reposts and mode != "reposts" and users: section("转发用户", users, as_users=True)
    post_md = root / "post.md"; post_md.write_text("\n".join(md_parts), encoding="utf-8"); raw_path = root / "raw.json"; raw_path.write_text(dumps_pretty(bundle.get("raw")), encoding="utf-8")
    def _ok(kind: str, flag: bool) -> list[dict]: return [m for m in media_results if m.get("kind") == kind and not m.get("skipped_download") and bool(m.get("ok")) is flag]
    images_ok, images_fail = _ok("image", True), _ok("image", False); videos_ok, videos_fail = _ok("video", True), _ok("video", False); text_ok = any(fx.status_text(p) for p in posts) or bool(users); quotes = bundle.get("quotes") or []
    diag = _compute_diagnostics(bundle, mode)
    manifest = {
        "schema_version": "argo-tweet/1.0",
        "status_id": status_id, "mode": mode, "packed_at": _now_iso(),
        "elapsed_ms": round((time.time() - t0) * 1000, 1),
        "entry_url": (root_status or {}).get("url"),
        "author": bundle.get("author") if isinstance(bundle.get("author"), dict) else None,
        "post_count": len(posts),
        "post_ids": [str(p.get("id")) for p in posts],
        "quote_count": len(quotes),
        "quote_ids": [str(q.get("id")) for q in quotes],
        "embedded_quote_count": len(embedded),
        "repost_user_count": len(users),
        "repost_handles": [str(u.get("screen_name") or u.get("username") or "") for u in users],
        "with_quotes": with_quotes or mode == "quotes",
        "with_reposts": with_reposts or mode == "reposts",
        "limit": limit, "download_media": download_media,
        "video_quality": video_quality, "media": media_results,
        "counts": {"posts": len(posts), "quotes": len(quotes), "embedded_quotes": len(embedded), "repost_users": len(users), "images_ok": len(images_ok), "images_fail": len(images_fail), "videos_ok": len(videos_ok), "videos_fail": len(videos_fail), "text_ok": text_ok},
        "diagnostics": diag,
        "paths": {"root": str(root), "post_md": str(post_md), "raw_json": str(raw_path)},
        "provider": bundle.get("provider") or "fxtwitter",
    }
    manifest_path = root / "manifest.json"; manifest_path.write_text(dumps_pretty(manifest), encoding="utf-8"); n_images = sum(1 for m in media_results if m.get("kind") == "image")
    n_videos = sum(1 for m in media_results if m.get("kind") == "video")
    def _media_check(label: str, n: int, ok: list, fail: list) -> tuple:
        if not download_media: return (label, True, f"未下载（{n} 待下，--media 开启）" if n else "无媒体（skip）")
        return (label, not fail, "无媒体（skip）" if n == 0 else f"ok={len(ok)} fail={len(fail)}")
    checks = [("正文/内容非空", text_ok, "至少一条有 text 或有效列表"), ("raw.json 已写", raw_path.is_file() and raw_path.stat().st_size > 2, str(raw_path)), ("post.md 已写", post_md.is_file() and post_md.stat().st_size > 10, str(post_md)), _media_check("图片下载", n_images, images_ok, images_fail), _media_check("视频下载", n_videos, videos_ok, videos_fail)]
    all_pass = all(c[1] for c in checks)
    cl = [f"# CHECKLIST · {status_id}", "",
          f"- 打包时间: {_now_iso()}", f"- 模式: {mode}",
          f"- 结果: **{'PASS' if all_pass else 'PARTIAL'}**", "",
          "| 项 | 状态 | 说明 |", "|----|------|------|"]
    cl += [f"| {n} | {'✅' if ok else '❌'} | {d} |" for n, ok, d in checks]
    if images_fail or videos_fail:
        cl += ["", "## 失败明细", ""]
        cl += [f"- `{m.get('kind')}` {m.get('url') or m.get('path')}: {m.get('error')}" for m in images_fail + videos_fail]
    checklist_path = root / "CHECKLIST.md"; checklist_path.write_text("\n".join(cl + [""]), encoding="utf-8")
    manifest["paths"]["checklist"] = str(checklist_path); manifest["checklist_pass"] = all_pass; manifest_path.write_text(dumps_pretty(manifest), encoding="utf-8"); return manifest
def fetch_batch(targets: list[str], *, mode: str = "status", timeout: float = 15, max_workers: int = 8, with_quotes: bool = False, with_reposts: bool = False, limit: int = 20) -> list[dict[str, Any]]:
    """并发批量读取推文 URL/ID（吸收自 x-post-reader batch，并由串行改为并发）。"""
    clean = [t.strip() for t in targets if t and t.strip()]
    if not clean: return []
    def _one(target: str) -> dict[str, Any]:
        try:
            status_id, bundle = build_bundle(target, mode=mode, timeout=timeout, with_quotes=with_quotes, with_reposts=with_reposts, limit=limit)
            return {"ok": True, "target": target, "data": to_json(status_id, mode, bundle)}
        except (ValueError, fx.FxTwitterError) as e:
            return {"ok": False, "target": target, "error": str(e)}
    workers = max(1, min(int(max_workers or 1), len(clean)))
    if workers == 1 or len(clean) == 1:
        return [_one(t) for t in clean]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(_one, clean))
def _run_browse(mode: str, target: str, *, limit: int, with_replies: bool, timeout: float) -> dict[str, Any]:
    if mode == "trending": return fx.get_trending(limit=limit, timeout=timeout)
    if not target: raise ValueError(f"mode={mode} 需要提供 handle 或 query")
    if mode == "timeline": return fx.get_timeline(target, limit=limit, with_replies=with_replies, timeout=timeout)
    if mode == "media": return fx.get_user_media(target, limit=limit, timeout=timeout)
    if mode == "followers": return fx.get_followers(target, limit=limit, timeout=timeout)
    if mode == "following": return fx.get_following(target, limit=limit, timeout=timeout)
    if mode == "user": return fx.get_profile(target, timeout=timeout)
    if mode == "search-users": return fx.search_users(target, limit=limit, timeout=timeout)
    raise ValueError(f"未知 browse mode: {mode}")
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="argo tweet", description="X 帖子完整打包与并发批量读取（FxTwitter/VxTwitter，零 Key；搜索用 argo search）"); ap.add_argument("target", nargs="?", default="", help="推文 URL、纯数字 status id、handle 或 query")
    ap.add_argument("--mode", choices=list(MODES + BROWSE_MODES), default="status", help="status（默认）| thread | conversation | quotes | reposts | timeline | media | followers | following | user | trending | search-users"); ap.add_argument("--out", type=Path, default=None, help=f"落盘目录（默认 ./{DEFAULT_OUT_PARENT}/<id>）；给了就写四件套")
    ap.add_argument("--batch", type=str, default=None, help="并发批量读取文件（每行一个 URL/id，传 - 从 stdin 读）"); ap.add_argument("--workers", type=int, default=8, help="batch 并发数（默认 8）"); ap.add_argument("--with-replies", action="store_true", help="timeline 模式包含回复")
    ap.add_argument("--media", action="store_true", help="下载图片/视频（需 --out；默认只记 URL 不下载）"); ap.add_argument("--video-quality", choices=["max", "min", "720"], default="max")
    ap.add_argument("--with-quotes", action="store_true", help="额外附加「引用」分区"); ap.add_argument("--with-reposts", action="store_true", help="额外附加「转发用户」分区")
    ap.add_argument("--limit", type=int, default=20, help="列表上限（默认 20，上限 100）"); ap.add_argument("--timeout", type=float, default=15); ap.add_argument("--json", action="store_true", help="输出结构化 JSON（全文+媒体 URL+互动）")
    args = ap.parse_args(argv)
    try:
        if args.batch is not None:
            raw_lines = sys.stdin.read().splitlines() if args.batch == "-" else Path(args.batch).read_text(encoding="utf-8").splitlines()
            results = fetch_batch(raw_lines, mode=args.mode if args.mode in MODES else "status", timeout=args.timeout, max_workers=args.workers, with_quotes=args.with_quotes, with_reposts=args.with_reposts, limit=args.limit)
            if args.json: print(dumps({"schema_version": "argo-tweet-batch/1.0", "count": len(results), "results": results}))
            else:
                for item in results:
                    if item["ok"]:
                        d = item["data"]; root = (d.get("posts") or [{}])[0]; print(f"### @{root.get('author') or '?'} ({d.get('status_id')})\n{root.get('text') or ''}\n")
                    else:
                        print(f"[{item['target']}] ERROR: {item['error']}\n")
            return 0 if any(r["ok"] for r in results) else 1
        if args.mode in BROWSE_MODES:
            res = _run_browse(args.mode, args.target, limit=args.limit, with_replies=args.with_replies, timeout=args.timeout)
            if args.json: print(dumps({"schema_version": "argo-tweet-browse/1.0", "mode": args.mode, "content_trust": CONTENT_TRUST_UNTRUSTED, **res}))
            elif args.mode == "user": print(dumps(res.get("user") or res))
            elif args.mode == "trending":
                for t in res.get("results") or []: print(f"- {t.get('name')} ({t.get('context', '')})")
            elif args.mode in ("followers", "following", "search-users"):
                for u in res.get("results") or []: print(f"@{u.get('screen_name') or u.get('username')}  {u.get('name') or ''}  followers={u.get('followers')}")
            else:
                for p in res.get("results") or []: print(status_to_md_block(p, heading_level=3))
            return 0
        if not args.target:
            print("argo tweet: 需要提供 target（或使用 --batch / --mode trending）", file=sys.stderr); return 1
        if args.out is not None or args.media:
            manifest = pack(args.target, mode=args.mode, out_dir=args.out, download_media=args.media, video_quality=args.video_quality, timeout=args.timeout, with_quotes=args.with_quotes, with_reposts=args.with_reposts, limit=args.limit)
            if args.json: print(dumps(manifest))
            else:
                c = manifest["counts"]; extra = "".join(f" {k}={c[k]}" for k in ("quotes", "repost_users") if c.get(k)); print(f"packed → {manifest['paths']['root']}")
                print(f"posts={c['posts']}{extra} " f"images={c['images_ok']}/{c['images_ok'] + c['images_fail']} " f"videos={c['videos_ok']}/{c['videos_ok'] + c['videos_fail']} " f"checklist={'PASS' if manifest.get('checklist_pass') else 'PARTIAL'} " f"({manifest['elapsed_ms']}ms)")
                for key in ("post_md", "raw_json", "checklist"): print(f"  {key:<10} {manifest['paths'][key]}")
            return 0
        status_id, bundle = build_bundle(args.target, mode=args.mode, timeout=args.timeout, with_quotes=args.with_quotes, with_reposts=args.with_reposts, limit=args.limit)
        if not bundle.get("posts") and not bundle.get("_extra_repost_users"): print("API 返回空（无帖子、无转发用户）", file=sys.stderr); return 1
        if args.json: print(dumps(to_json(status_id, args.mode, bundle)))
        else:
            print(_render_text(status_id, args.mode, bundle))
        return 0
    except ValueError as e:
        print(f"argo tweet: {e}", file=sys.stderr)
        return 1
    except fx.FxTwitterError as e:
        print(f"argo tweet: FxTwitter 错误: {e}", file=sys.stderr)
        return 2
if __name__ == "__main__": raise SystemExit(main())
