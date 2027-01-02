#!/usr/bin/env python3
"""watch.py — 观察模式：网页快照与变化检测（Monitor 形态）。"""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import re
import sys
import time
from typing import Any
from cli_io import dumps, dumps_pretty
import engine_states  # 状态词表唯一真源（2026-11-09 收口）
_SNAP_CAP = 10  # 每个 URL 保留的快照历史上限（旧的丢弃）

def _store_path():
    from argo_paths import ensure_state_dir
    return ensure_state_dir("watch") / "watch.json"

def _load() -> dict[str, Any]:
    p = _store_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("urls"), dict): return data
    except Exception:
        pass
    return {"_v": 1, "urls": {}}

def _save(data: dict[str, Any]) -> None:
    from argo_paths import atomic_write_text, file_lock
    p = _store_path()
    with file_lock(p):
        atomic_write_text(p, dumps_pretty(data))

def _norm(text: str) -> str:
    """规范化：折叠空白。抓取批次间排版噪声不触发假变化。"""
    return re.sub(r"\s+", " ", text or "").strip()

def _content_hash(text: str) -> str:
    return hashlib.sha256(_norm(text).encode("utf-8")).hexdigest()[:16]
_NOISE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("date", re.compile(
        r"(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?:[T ]\d{1,2}:\d{2}(?::\d{2})?)?"
        r"|\d{4}年\d{1,2}月(?:\d{1,2}[日号])?"
        r"|\d{1,2}月\d{1,2}[日号]"
        r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d{1,2}(?:, \d{4})?\b)",
        re.IGNORECASE)),
    ("relative_time", re.compile(
        r"(?:\b(?:\d+|an?|one)\s?(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?"
        r"|weeks?|months?|years?|yrs?)\s+ago\b|\bjust now\b|\byesterday\b"
        r"|\d+\s?(?:个)?(?:秒钟?|分钟|小时|天|周|星期|个月|年)[前后]|刚刚|昨天|前天)",
        re.IGNORECASE)),
    ("price", re.compile(
        r"(?:(?:US\$|[$€£¥￥₹₩])\s?\d[\d,]*(?:\.\d+)?"
        r"|\b(?:USD|EUR|GBP|CNY|RMB|JPY)\s?\d[\d,]*(?:\.\d+)?"
        r"|\d[\d,]*(?:\.\d+)?\s?(?:USD|EUR|GBP|CNY|RMB|JPY|元|块钱|美元|欧元|日元|港元))",
        re.IGNORECASE)),
    ("count", re.compile(
        r"(?:\d[\d,]*(?:\.\d+)?[kKmM万]?\s?(?:次阅读|次浏览|次播放|次下载|条评论|条回复"
        r"|个赞|人关注|人在看|阅读|浏览|评论|点赞|收藏|播放|转发|分享|下载|回复|关注|赞"
        r"|views?|comments?|likes?|reads?|shares?|replies|retweets?|stars?|downloads?"
        r"|followers?|subscribers?|votes?|points?|visits?|viewers?|reviews?|ratings?)\b"
        r"|(?:次阅读|次浏览|次播放|次下载|条评论|条回复|个赞|人关注|人在看|阅读|浏览|评论"
        r"|点赞|收藏|播放|转发|分享|下载|回复|关注|赞)[:：]?\s?\d[\d,]*)",
        re.IGNORECASE)),
]

def _mask_noise(text: str) -> str:
    for name, pattern in _NOISE_PATTERNS:
        text = pattern.sub(f"<{name.upper()}>", text)
    return text

def _noise_categories(old: str, new: str) -> list[str]:
    """找出在两版正文间发生变化的噪声类别（支持多类同时变化）。"""
    changed = []
    for name, pattern in _NOISE_PATTERNS:
        if pattern.findall(old) != pattern.findall(new):
            changed.append(name)
    return changed

def _blocks(text: str) -> list[str]:
    """按空行切块；围栏代码块内部的空行不切（否则 diff 会把代码拆散）。"""
    blocks: list[str] = []
    current: list[str] = []
    fence = False
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")): fence = not fence
        if not stripped and not fence:
            if current:
                blocks.append("\n".join(current).strip()); current = []
            continue
        current.append(line)
    if current:
        blocks.append("\n".join(current).strip())
    return [b for b in blocks if b]

def _block_key(block: str) -> str:
    return _norm(block)

def diff_text(old: str, new: str) -> dict:
    """比较两版正文。返回 change_type（none/noise/substantive）与变化块样本。"""
    if _norm(old) == _norm(new):
        return {"change_type": engine_states.WATCH_CHANGE_NONE,
                "noise_categories": [],
                "added_blocks": [], "removed_blocks": []}
    old_blocks = _blocks(old); new_blocks = _blocks(new); old_keys = {_block_key(b) for b in old_blocks}; new_keys = {_block_key(b) for b in new_blocks}
    added = [b for b in new_blocks if _block_key(b) not in old_keys][:3]
    removed = [b for b in old_blocks if _block_key(b) not in new_keys][:3]
    if _norm(_mask_noise(old)) == _norm(_mask_noise(new)): change_type = engine_states.WATCH_CHANGE_NOISE
    else:
        change_type = engine_states.WATCH_CHANGE_SUBSTANTIVE
    return {
        "change_type": change_type,
        "noise_categories": (_noise_categories(old, new)
                             if change_type == engine_states.WATCH_CHANGE_NOISE
                             else []),
        "added_blocks": [b[:200] for b in added],
        "removed_blocks": [b[:200] for b in removed],
    }

def _revalidate_enabled() -> bool:
    """快照走条件再验证的开关（ARGO_WATCH_REVALIDATE=0 回退整页重抓）。"""
    from engine_env import env_flag
    return env_flag("ARGO_WATCH_REVALIDATE")

def _snapshot(url: str) -> dict:
    """抓一帧快照：默认条件再验证（源站未变 → 304 复用缓存正文；变了或无校验头 → 整页重抓）。"""
    from fetch_v3 import fetch_v3
    reval = _revalidate_enabled()
    r = fetch_v3(url, max_chars=20000, revalidate=reval, skip_cache=not reval); content = r.get("content") or ""
    return {
        "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "hash": _content_hash(content) if content else "",
        "length": len(content),
        "title": str(r.get("title") or "")[:200],
        "method": str(r.get("fetch_method") or ""),
        "head": _norm(content)[:200],
        "content": content[:20000],
        "revalidated": bool(r.get("revalidated")),
        "success": bool(r.get("success")) and bool(content),
        "error": str(r.get("error") or "")[:200],
    }

def _safe_snapshot(url: str) -> dict:
    """单 URL 快照异常隔离：并发下任一 URL 抛错只记该 URL 的 error，不拖垮整次 check。"""
    try:
        return _snapshot(url)
    except Exception as e:
        return {
            "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "hash": "", "length": 0,
            "title": "", "method": "", "head": "", "content": "", "success": False,
            "error": f"snapshot error: {type(e).__name__}: {str(e)[:120]}",
        }

def _trim_contents(entry: dict) -> None:
    """只保留最新一帧正文，历史帧删掉内容字段（旧数据本来就没有）。"""
    snaps = entry.get("snapshots") or []
    for snap in snaps[:-1]:
        snap.pop("content", None)

def _latest(url: str, data: dict) -> dict | None:
    snaps = (data["urls"].get(url) or {}).get("snapshots") or []; return snaps[-1] if snaps else None

def cmd_add(url: str, note: str) -> dict:
    data = _load()
    entry = data["urls"].get(url) or {"note": note, "added_at":
                                      time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                      "snapshots": []}
    entry["note"] = note or entry.get("note", ""); snap = _safe_snapshot(url)
    if snap["success"] or not entry["snapshots"]:
        entry["snapshots"] = (entry["snapshots"] + [snap])[-_SNAP_CAP:]
        _trim_contents(entry)
    data["urls"][url] = entry; _save(data)
    return {"url": url, "snapshot": snap}

def _goal_matches(goal: str, blocks: list[str]) -> bool:
    """零 LLM 成本本地相关性过滤（Firecrawl monitor --goal 模式）：按关键词/子串判命中。"""
    terms = [t.strip().lower() for t in re.split(r"[,，\s]+", goal or "") if t.strip()]
    if not terms:
        return True
    hay = "\n".join(blocks).lower()
    return any(t in hay for t in terms)

def cmd_check(only_url: str | None, *, goal: str = "", max_workers: int = 8) -> list[dict]:
    data = _load(); urls = [only_url] if only_url else sorted(data["urls"].keys())
    if only_url and only_url not in data["urls"]: return [{"url": only_url, "error": "未在观察列表中（先 argo watch add）"}]
    if not urls:
        return []
    workers = max(1, min(int(max_workers or 1), len(urls)))
    if workers == 1 or len(urls) == 1:
        snaps = {u: _safe_snapshot(u) for u in urls}
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            snaps = dict(zip(urls, pool.map(_safe_snapshot, urls)))
    reports = []
    for url in urls:
        prev = _latest(url, data); snap = snaps[url]
        report: dict[str, Any] = {"url": url}
        if not snap["success"]:
            report.update({"changed": None, "error": snap["error"] or "抓取失败",
                           "kept_snapshot": prev is not None})
            reports.append(report); continue
        if prev is None:
            report.update({"changed": None, "note": "无历史快照（首帧已记录）"})
        else:
            report.update({
                "changed": snap["hash"] != prev.get("hash"),
                "previous_hash": prev.get("hash"),
                "new_hash": snap["hash"],
                "length_delta": snap["length"] - prev.get("length", 0),
                "previous_fetched_at": prev.get("fetched_at"),
                "revalidated": bool(snap.get("revalidated")),
            })
            if prev.get("content") and snap.get("content"):
                diff = diff_text(prev["content"], snap["content"]); report.update(diff); report["changed"] = (diff["change_type"] != engine_states.WATCH_CHANGE_NONE)
                if goal and report.get("change_type") == engine_states.WATCH_CHANGE_SUBSTANTIVE:
                    report["goal_match"] = _goal_matches(goal, report.get("added_blocks", []) + report.get("removed_blocks", []))
            elif report["changed"]: report["change_type"] = engine_states.WATCH_CHANGE_UNKNOWN
        entry = data["urls"][url]
        entry["snapshots"] = (entry["snapshots"] + [snap])[-_SNAP_CAP:]
        _trim_contents(entry); entry["last_checked"] = snap["fetched_at"]; reports.append(report)
    _save(data); return reports

def summarize(reports: list[dict]) -> dict:
    """一次 check 的增量摘要：宿主只看这一段就能决定要不要叫醒人。"""
    changed = [r["url"] for r in reports if r.get("changed") is True]
    failed = [r["url"] for r in reports if r.get("error")]
    return {"checked": len(reports), "changed": len(changed), "changed_urls": changed,
            "errors": len(failed), "revalidated": sum(1 for r in reports if r.get("revalidated")),
            "quiet": not changed and not failed}

def check_payload(only_url: str | None, *, goal: str = "", max_workers: int = 8,
                  only_changed: bool = False) -> dict:
    """check 的标准交付：summary 恒在；only_changed=True 时 results 只留变化与失败项。"""
    reports = cmd_check(only_url, goal=goal, max_workers=max_workers)
    payload: dict[str, Any] = {"summary": summarize(reports), "results": reports}
    if only_changed:
        payload["results"] = [r for r in reports if r.get("changed") is True or r.get("error")]
    return payload

def cmd_list() -> list[dict]:
    data = _load(); out = []
    for url, entry in sorted(data["urls"].items()):
        latest = (entry.get("snapshots") or [{}])[-1]
        out.append({"url": url, "note": entry.get("note", ""),
                    "added_at": entry.get("added_at"),
                    "last_checked": entry.get("last_checked"),
                    "snapshots": len(entry.get("snapshots") or []),
                    "last_hash": latest.get("hash"),
                    "last_method": latest.get("method")})
    return out

def cmd_remove(url: str) -> bool:
    data = _load()
    if url in data["urls"]:
        del data["urls"][url]
        _save(data); return True
    return False

def main() -> None:
    ap = argparse.ArgumentParser(description="观察模式：网页快照与变化检测"); ap.add_argument("action", choices=["add", "check", "list", "remove"]); ap.add_argument("url", nargs="?", default="", help="目标 URL")
    ap.add_argument("--note", default="", help="add 时的备注"); ap.add_argument("--goal", default="", help="check 时的关注关键词过滤（逗号/空格分隔）"); ap.add_argument("--workers", type=int, default=8, help="check 并发数（默认 8）"); ap.add_argument("--json", action="store_true")
    ap.add_argument("--only-changed", action="store_true", help="check 只留变化与失败项（定时任务省宿主上下文）"); ap.add_argument("--brief", action="store_true", help="check 只打一行摘要，无变化时也不刷屏")
    args = ap.parse_args()
    if args.action == "add":
        if not args.url:
            print(dumps({"status": "error", "error": "用法: argo watch add <url>"}))
            sys.exit(1)
        r = cmd_add(args.url, args.note)
        payload = {"status": "completed", **r}
    elif args.action == "check":
        payload = {"status": "completed", **check_payload(args.url or None, goal=args.goal, max_workers=args.workers, only_changed=args.only_changed)}
    elif args.action == "list":
        payload = {"status": "completed", "results": cmd_list()}
    else:
        if not args.url or not cmd_remove(args.url):
            print(dumps({"status": "error",
                         "error": f"未找到观察目标: {args.url}"}))
            sys.exit(1)
        payload = {"status": "completed", "removed": args.url}
    if args.brief and args.action == "check":
        s = payload["summary"]
        print(f"{s['changed']}/{s['checked']} 变化" + (" → " + "、".join(s["changed_urls"]) if s["changed_urls"] else "") + (f"；{s['errors']} 个失败" if s["errors"] else ""))
        return
    if args.json or args.action in ("check", "list"):
        print(dumps(payload)); return
    if args.action == "add":
        s = payload["snapshot"]
        if s["success"]:
            print(f"已观察 {payload['url']}")
            print(f"  首帧: hash={s['hash']} length={s['length']} method={s['method']}")
            print(f"  开头: {s['head'][:100]}")
        else:
            print(f"已记录 {payload['url']}，但首帧抓取失败: {s['error']}")
    else:
        print(f"已移除 {payload['removed']}")
if __name__ == "__main__":
    main()
