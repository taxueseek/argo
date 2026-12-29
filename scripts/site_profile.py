#!/usr/bin/env python3
"""site_profile.py — 站点档案：审计即存档，复访廉价探测，只重测变化条目。

设计（借 is-agent-ready 的诚实纪律，不搬它的协议面）：
- 一次全量审计把每个端点的判定（ok / missing / wrong / unknown）连证据与
  时间写入本地档案；复访时先读档案，只有档案过期或关键端点变化才重测，
  且只重测变化条目，其余原样带入并保留原始实测时间。
- 档案自明：kind（站点类型）、checked_at、expires_at、freshness 四个字段
  就能回答「这站是什么、上次结论还算数吗、信到哪天」。
- freshness 四态互斥穷尽：fresh（有效期内且探测无变化）/ stale（已过期）/
  changed（关键探针变化，待重测）/ unknown（无档案或探测失败，明说不知道现况）。
- 判定纪律：测不到报 unknown，不报 missing；missing 是「实测不存在」，
  两者绝不混淆。wrong 只用于「声明与实际不符」（如 robots 声明了但无法解析）。

抓取走 fetch_v3 主链（与 watch 同一入口），只读、不执行页面代码；
探测只发 HEAD 或小体积 GET 比对状态码与内容哈希，不取全文。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

from cli_io import dumps

# 档案有效期：7 天。过期不是错误，是明说「现况未知」。
TTL_DAYS = 7
# 全量审计的端点清单（按站点共性，与 kind 无关的部分 always 查）。
# 每条 = (端点路径, 用途)。判定口径见 _verdict_* 系列函数。
ALWAYS_CHECKS = [
    ("/", "首页可达性与重定向"),
    ("/robots.txt", "爬虫政策"),
    ("/sitemap.xml", "站点地图"),
    ("/llms.txt", "给智能体的站点说明"),
]
# 探针：决定 freshness 的少数端点。只比对状态码与短哈希，变化即触发对应条目重测。
PROBE_PATHS = ["/", "/llms.txt"]

VERDICT_OK = "ok"
VERDICT_MISSING = "missing"
VERDICT_WRONG = "wrong"
VERDICT_UNKNOWN = "unknown"

FRESH = "fresh"
STALE = "stale"
CHANGED = "changed"
UNKNOWN = "unknown"


def _store_path():
    from argo_paths import ensure_state_dir
    return ensure_state_dir("site-profile") / "sites.json"


def _load() -> dict[str, Any]:
    p = _store_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("sites"), dict):
            return data
    except (OSError, ValueError, TypeError):
        pass  # 档案损坏或未建：从空档案起步，下次写入自愈
    return {"_v": 1, "sites": {}}


def _save(data: dict[str, Any]) -> None:
    from argo_paths import atomic_write_text, file_lock
    p = _store_path()
    with file_lock(p):
        atomic_write_text(p, dumps(data))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _content_hash(text: str) -> str:
    norm = re.sub(r"\s+", " ", text or "").strip()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def _origin(url: str) -> str:
    u = urlparse(url if "://" in url else "https://" + url)
    scheme = (u.scheme or "https").lower()
    host = (u.hostname or "").lower()
    port = u.port
    if port and not ((scheme == "https" and port == 443) or (scheme == "http" and port == 80)):
        netloc = f"{host}:{port}"
    else:
        netloc = host or (u.netloc or "").lower()
    return f"{scheme}://{netloc}"


def _norm_origin(url: str) -> str:
    return _origin(url).rstrip("/")


def _target_path(url: str) -> str | None:
    """输入 URL 的非根路径（作为「目标页面」）；根路径或空路径返回 None。

    站点身份仍是 origin（robots/sitemap/llms 按 RFC 属域名级），但审计必须
    覆盖用户真正给的那一页——否则 `site audit <仓库URL>` 只会审到域名根，
    与用户意图脱节（GitHub 仓库页实测：审的是 github.com 而非 /owner/repo）。
    """
    u = urlparse(url if "://" in url else "https://" + url)
    p = (u.path or "").rstrip("/")
    return p if p and p != "/" else None


# ---------- 单端点探测与判定 ----------

def _probe(fetch, url: str) -> dict:
    """对一个端点发一次探测：状态、最终网址、短哈希。失败归 unknown。"""
    try:
        r = fetch(url, max_chars=4000, skip_cache=True)
    except (OSError, ValueError, TypeError, TimeoutError) as exc:
        # 抓取层异常不向上抛，翻译成 unknown（判定纪律：测不到 ≠ 不存在）
        return {"ok": False, "error": str(exc)[:120]}
    content = r.get("content") or ""
    return {
        "ok": bool(r.get("success")) and bool(content),
        "final_url": r.get("url") or url,
        "status": r.get("status_code") or r.get("status") or "",
        "hash": _content_hash(content) if content else "",
        "length": len(content),
        "title": str(r.get("title") or "")[:200],
        "method": str(r.get("fetch_method") or ""),
        "sample": content[:512],
        "error": str(r.get("error") or "")[:200],
    }


_HTML_DOC_RE = re.compile(r"(?i)^\s*(?:<!doctype\s+html|<html\b|<head\b|<body\b)")
_ROBOTS_DIRECTIVE_RE = re.compile(r"(?im)^\s*(?:user-agent|disallow|allow|sitemap|crawl-delay)\s*:")
_SITEMAP_MARKER_RE = re.compile(r"(?i)<(?:urlset|sitemapindex)\b|^https?://", re.M)


def _is_not_found(probe: dict) -> bool:
    """仅 HTTP 404 / 明确 Not Found 判为 missing；DNS 'no such host' 等网络错误属于 unknown。"""
    if str(probe.get("status") or "").strip() == "404":
        return True
    err = (probe.get("error") or "").lower()
    return "404" in err or "not found" in err


def _verdict_for(path: str, probe: dict, origin: str) -> tuple[str, str]:
    """由探测结果给出判定与理由。测不到 → unknown；实测不存在 → missing；声明无效 → wrong。"""
    if not probe.get("ok"):
        if _is_not_found(probe):
            return VERDICT_MISSING, "端点返回 404，实测不存在"
        return VERDICT_UNKNOWN, f"探测失败（{probe.get('error') or '无响应'}），现况未知"
    sample = str(probe.get("sample") or "")
    if path == "/" and probe.get("final_url", "").rstrip("/") != origin:
        return VERDICT_OK, f"可达，最终网址 {probe['final_url']}"
    if path == "/robots.txt":
        if _HTML_DOC_RE.search(sample) or not _ROBOTS_DIRECTIVE_RE.search(sample):
            return VERDICT_WRONG, "端点返回 200 但不含有效 robots 指令（疑似 HTML 错误页或空声明）"
        return VERDICT_OK, "已获取爬虫政策正文"
    if path == "/sitemap.xml":
        if _HTML_DOC_RE.search(sample) or not _SITEMAP_MARKER_RE.search(sample):
            return VERDICT_WRONG, "端点返回 200 但非有效站点地图格式"
        return VERDICT_OK, "已获取站点地图正文"
    return VERDICT_OK, "端点可达且有正文"


def _classify_kind(checks: list[dict]) -> str:
    """由检查结果粗分站点类型，决定后续是否值得扩查。纯本地规则，不联网。"""
    verdicts = {c["endpoint"]: c["verdict"] for c in checks}
    if verdicts.get("/") == VERDICT_UNKNOWN:
        return "unknown"
    # 有登录痕迹或首页不可达 → gated；其余默认 static-content。
    # shop / tool-site 需要该站真实声明对应端点，本地粗分不臆测。
    return "static-content"


def _default_fetch():
    from fetch_v3 import fetch_v3
    return fetch_v3


# ---------- 核心动作 ----------

def audit_site(url: str, fetch=None, ttl_days: int = TTL_DAYS) -> dict:
    """全量审计一个站点并写入档案。返回完整档案。"""
    fetch = fetch or _default_fetch()
    origin = _norm_origin(url)
    target = _target_path(url)
    now = _now()
    checks: list[dict] = []
    probes: dict[str, dict] = {}
    spec = list(ALWAYS_CHECKS)
    if target:
        spec = [(target, "目标页面可达性")] + spec
    for path, purpose in spec:
        ep_url = origin + path
        probe = _probe(fetch, ep_url)
        verdict, reason = _verdict_for(path, probe, origin)
        probes[path] = {"hash": probe.get("hash", ""), "status": probe.get("status", ""),
                        "final_url": probe.get("final_url", "")}
        checks.append({
            "endpoint": path,
            "purpose": purpose,
            "verdict": verdict,
            "reason": reason,
            "evidence": probe.get("final_url") or ep_url,
            "at": _iso(now),
        })
    profile = {
        "site": origin,
        "kind": _classify_kind(checks),
        "checked_at": _iso(now),
        "expires_at": _iso(now + timedelta(days=ttl_days)),
        "freshness": FRESH,
        "checks": checks,
        "probes": probes,
    }
    data = _load()
    data["sites"][origin] = profile
    _save(data)
    return profile


def _is_expired(profile: dict, now: datetime) -> bool:
    exp = _parse_iso(profile.get("expires_at"))
    return exp is None or now >= exp


def _probe_now(origin: str, fetch, extra_paths: tuple[str, ...] = ()) -> dict[str, dict]:
    paths = list(PROBE_PATHS) + [p for p in extra_paths if p not in PROBE_PATHS]
    return {p: _probe(fetch, origin + p) for p in paths}


def revisit_site(url: str, fetch=None) -> dict:
    """复访：读档案 → 过期直接判 stale；未过期做廉价探测 → 无变化套用旧结论，
    有变化只重测变化条目。返回 {profile, freshness, rechecked, reused, requests}。

    requests 计真实发出的探测次数，供实测对比「全量 vs 复访」的请求成本。
    """
    fetch = fetch or _default_fetch()
    origin = _norm_origin(url)
    data = _load()
    profile = data["sites"].get(origin)
    if profile is None:
        fresh_profile = audit_site(url, fetch=fetch)
        return {"profile": fresh_profile, "freshness": FRESH, "source": "audited",
                "rechecked": [c["endpoint"] for c in fresh_profile["checks"]],
                "reused": [], "requests": len(fresh_profile["checks"])}
    now = _now()
    if _is_expired(profile, now):
        profile = dict(profile, freshness=STALE)
        return {"profile": profile, "freshness": STALE, "source": "profile",
                "rechecked": [], "reused": [c["endpoint"] for c in profile["checks"]],
                "requests": 0}

    target = _target_path(url)
    probe_paths = list(PROBE_PATHS) + ([target] if target and target not in PROBE_PATHS else [])
    probes_now = _probe_now(origin, fetch, tuple(probe_paths))
    existing_verdicts = {c["endpoint"]: c.get("verdict") for c in profile["checks"]}
    existing_eps = set(existing_verdicts)
    changed_paths: list[str] = []
    failed_probes: list[str] = []
    for path in probe_paths:
        old = (profile.get("probes") or {}).get(path) or {}
        new = probes_now[path]
        is_new_target = bool(target and path == target and path not in existing_eps)
        if not new.get("ok"):
            if _is_not_found(new):
                # 实测 404：旧档案曾存在正文、旧结论为 unknown，或新目标路径（首次记录 missing）都算变化
                if old.get("hash") or is_new_target or existing_verdicts.get(path) == VERDICT_UNKNOWN:
                    changed_paths.append(path)
                continue
            # 探测失败不等于变化：标 unknown 并保留旧结论，不误判 changed、不续期。
            failed_probes.append(path)
            if is_new_target:
                changed_paths.append(path)  # 新目标路径即使探测失败也要落档（verdict=unknown）
            continue
        if new.get("hash") != old.get("hash") or \
           new.get("final_url", "").rstrip("/") != (old.get("final_url") or "").rstrip("/"):
            changed_paths.append(path)

    if not changed_paths:
        freshness = UNKNOWN if failed_probes else FRESH
        profile = dict(profile, freshness=freshness, last_probe_at=_iso(now))
        data["sites"][origin] = profile
        _save(data)
        out = {"profile": profile, "freshness": freshness, "source": "profile",
               "rechecked": [], "reused": [c["endpoint"] for c in profile["checks"]],
               "requests": len(probe_paths)}
        if failed_probes:
            out["failed_probes"] = failed_probes
        return out

    # 只重测确认变化的条目；未变化或探针失败条目原样保留（连同原始实测时间）。
    # 注意：必须把重测结果写回列表，现地更新的副本不写回会丢更新。
    rechecked, reused = [], []
    new_checks = []
    probes = profile.setdefault("probes", {})
    for c in profile["checks"]:
        ep = c["endpoint"]
        if ep in changed_paths:
            probe = probes_now.get(ep) or _probe(fetch, origin + ep)
            verdict, reason = _verdict_for(ep, probe, origin)
            new_checks.append(dict(
                c, verdict=verdict, reason=reason,
                evidence=probe.get("final_url") or (origin + ep),
                at=_iso(now)))
            probes[ep] = {"hash": probe.get("hash", ""),
                          "status": probe.get("status", ""),
                          "final_url": probe.get("final_url", "")}
            rechecked.append(ep)
        else:
            new_checks.append(c)
            reused.append(ep)
    # 新增目标路径（此前档案未收录）：持久化写入 checks 与 probes，避免结果被静默丢弃
    for ep in changed_paths:
        if ep in existing_eps:
            continue
        probe = probes_now.get(ep) or _probe(fetch, origin + ep)
        verdict, reason = _verdict_for(ep, probe, origin)
        new_checks.insert(0, {
            "endpoint": ep,
            "purpose": "目标页面可达性" if ep == target else dict(ALWAYS_CHECKS).get(ep, "站点端点可达性"),
            "verdict": verdict,
            "reason": reason,
            "evidence": probe.get("final_url") or (origin + ep),
            "at": _iso(now),
        })
        probes[ep] = {
            "hash": probe.get("hash", ""),
            "status": probe.get("status", ""),
            "final_url": probe.get("final_url", ""),
        }
        rechecked.append(ep)
    profile["checks"] = new_checks
    profile["kind"] = _classify_kind(new_checks)
    profile["checked_at"] = _iso(now)
    if failed_probes:
        profile["freshness"] = UNKNOWN
    else:
        profile["freshness"] = FRESH
        profile["expires_at"] = _iso(now + timedelta(days=TTL_DAYS))
    data["sites"][origin] = profile
    _save(data)
    out = {"profile": profile, "freshness": profile["freshness"], "source": "profile",
           "rechecked": rechecked, "reused": reused,
           "requests": len(probe_paths)}
    if failed_probes:
        out["failed_probes"] = failed_probes
    return out


def cmd_audit(url: str) -> dict:
    return {"status": "completed", "action": "audit",
            "profile": audit_site(url)}


def cmd_revisit(url: str) -> dict:
    r = revisit_site(url)
    return {"status": "completed", "action": "revisit", **r}


def cmd_list() -> dict:
    data = _load()
    now = _now()
    out = []
    for origin, p in sorted(data["sites"].items()):
        freshness = STALE if _is_expired(p, now) else p.get("freshness", UNKNOWN)
        out.append({"site": origin, "kind": p.get("kind"),
                    "checked_at": p.get("checked_at"),
                    "expires_at": p.get("expires_at"),
                    "freshness": freshness,
                    "checks": len(p.get("checks") or [])})
    return {"status": "completed", "results": out}


def cmd_show(url: str) -> dict:
    origin = _norm_origin(url)
    profile = _load()["sites"].get(origin)
    if profile is None:
        return {"status": "error", "error": f"无档案：{origin}（先 argo site audit）"}
    if _is_expired(profile, _now()):
        profile = dict(profile, freshness=STALE)
    return {"status": "completed", "profile": profile}


def main() -> None:
    ap = argparse.ArgumentParser(
        description="站点档案：审计即存档，复访廉价探测，只重测变化条目")
    ap.add_argument("action", choices=["audit", "revisit", "list", "show"])
    ap.add_argument("url", nargs="?", default="", help="目标站点 URL（list 时可省略）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if args.action == "list":
        payload = cmd_list()
    elif args.action == "audit":
        if not args.url:
            print(dumps({"status": "error", "error": "用法: argo site audit <url>"})); sys.exit(1)
        payload = cmd_audit(args.url)
    elif args.action == "revisit":
        if not args.url:
            print(dumps({"status": "error", "error": "用法: argo site revisit <url>"})); sys.exit(1)
        payload = cmd_revisit(args.url)
    else:
        if not args.url:
            print(dumps({"status": "error", "error": "用法: argo site show <url>"})); sys.exit(1)
        payload = cmd_show(args.url)
        if payload["status"] == "error":
            print(dumps(payload)); sys.exit(1)

    if args.json or args.action in ("list", "show"):
        print(dumps(payload)); return
    p = payload.get("profile") or {}
    if args.action == "audit":
        print(f"已审计并存档 {p.get('site')}  kind={p.get('kind')}  "
              f"到期 {p.get('expires_at')}")
        for c in p.get("checks", []):
            print(f"  {c['verdict']:<8} {c['endpoint']:<14} {c['reason']}")
    elif args.action == "revisit":
        print(f"复访 {p.get('site')}  freshness={payload.get('freshness')}  "
              f"来源={payload.get('source')}  探测请求={payload.get('requests')}")
        print(f"  重测: {payload.get('rechecked') or '（无）'}")
        print(f"  套用旧结论: {payload.get('reused') or '（无）'}")


if __name__ == "__main__":
    main()
