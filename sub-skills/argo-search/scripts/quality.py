#!/usr/bin/env python3
"""登录态抓取质量信号：空页 / 登录墙 / 验证码提示 / Cookie 与限权归因。"""
from __future__ import annotations
import re, sys
from pathlib import Path
from typing import Any
_ARGO_SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"
if _ARGO_SCRIPTS.is_dir() and str(_ARGO_SCRIPTS) not in sys.path: sys.path.insert(0, str(_ARGO_SCRIPTS))
try: from engine_states import EGO_AUTH_COOLDOWN_STATES, EGO_AUTH_FAILED, EGO_AUTH_HEALTHY, EGO_AUTH_OK, EGO_AUTH_RESTRICTED, EGO_AUTH_TO_PAGE_AUTH, EGO_AUTH_UNKNOWN
except ImportError:  # pragma: no cover
    EGO_AUTH_OK, EGO_AUTH_HEALTHY, EGO_AUTH_FAILED, EGO_AUTH_RESTRICTED, EGO_AUTH_UNKNOWN = "ok", "healthy", "auth_failed", "account_restricted", "unknown"
    EGO_AUTH_COOLDOWN_STATES = frozenset({EGO_AUTH_FAILED, EGO_AUTH_RESTRICTED})
    EGO_AUTH_TO_PAGE_AUTH = {EGO_AUTH_OK: "ready", EGO_AUTH_HEALTHY: "ready", EGO_AUTH_FAILED: "signed_out", EGO_AUTH_RESTRICTED: "search_restricted"}
_AUTH_WALL_RE = re.compile(r"(请先登录|立即登录|登录后查看|sign\s*in\s*to\s*continue|log\s*in\s*to\s*continue|create\s*an\s*account|验证码|captcha|cloudflare|access\s*denied|403\s*forbidden|请完成人机验证|扫码登录|登录以继续)", re.I)
def _score_text(text: str, title: str = "") -> dict[str, Any]:
    n, auth = len(text.strip()), bool(_AUTH_WALL_RE.search(f"{title}\n{text}"))
    empty = n < 80
    return {"content_chars": n, "empty_or_thin": empty, "auth_wall_suspected": auth, "login_likely_ok": not empty and not auth, "hint": "可能掉登录或撞验证码，请在对应运行时人工登录后用 --keep-space 重试" if (auth or empty) else "body_ok"}
def assess_auth_with_cookies(base_quality: dict[str, Any], *, url: str = "", present_cookie_names: list[str] | set[str] | None = None, strict_cookie_check: bool = False) -> dict[str, Any]:
    import site_profiles
    q, profile = dict(base_quality), site_profiles.match_site(url)
    if profile is None: return q
    q["site"], q["login_url"] = profile.name, profile.login_url
    if present_cookie_names is None:
        if q.get("auth_wall_suspected"): q["auth_state"], q["handoff_required"] = EGO_AUTH_FAILED, True
        return q
    present = {str(n).strip() for n in present_cookie_names if str(n).strip()}
    expected = list(profile.cookie_names); matched, missing = [c for c in expected if c in present], [c for c in expected if c not in present]
    q["cookie_probe"] = {"site": profile.name, "matched_count": len(matched), "missing_cookies": missing}
    if expected and not matched and (strict_cookie_check or q.get("auth_wall_suspected") or q.get("empty_or_thin")):
        q.update(auth_state=EGO_AUTH_FAILED, login_likely_ok=False, handoff_required=True, hint=f"检测到 {profile.name} 登录态失效（缺少关键 Cookie: {', '.join(missing) or 'auth'}），请在浏览器打开 {profile.login_url} 人工登录后重试")
    else: q.update(auth_state=EGO_AUTH_OK, handoff_required=False)
    return q
def assess_health_probe(probe_data: Any, *, url: str = "", site: str = "") -> dict[str, Any]:
    import site_profiles
    profile = site_profiles.get_profile(site) if site else site_profiles.match_site(url)
    if profile is None or probe_data is None: return {"auth_state": EGO_AUTH_UNKNOWN}
    code: int | None = None
    if isinstance(probe_data, dict):
        rc = probe_data.get("code")
        code = rc if isinstance(rc, int) else (int(rc) if isinstance(rc, str) and rc.lstrip("-").isdigit() else None)
        if isinstance(probe_data.get("data"), dict) and probe_data["data"].get("isLogin") is False:
            return {"site": profile.name, "login_url": profile.login_url, "auth_state": EGO_AUTH_FAILED, "login_likely_ok": False, "handoff_required": True, "hint": f"{profile.name} 身份探针返回未登录（isLogin=false），请在 {profile.login_url} 登录后重试"}
        blob = f"{probe_data.get('msg', '')} {probe_data.get('message', '')} {probe_data.get('error', '')}"
    else: blob = str(probe_data)[:500]
    if (code is not None and code in profile.restricted_codes) or any(kw.lower() in blob.lower() for kw in profile.restricted_keywords):
        unauth = profile.name == "bilibili" and code == -101
        hint = f"{profile.name} 未登录（code={code}），请在 {profile.login_url} 登录后重试" if unauth else f"检测到 {profile.name} 账号被平台静默限权（code={code}），重登同账号通常无效；建议切换正常活跃小号，或退回 L0 公开检索（argo search）。"
        return {"site": profile.name, "login_url": profile.login_url, "auth_state": EGO_AUTH_FAILED if unauth else EGO_AUTH_RESTRICTED, "restricted_code": code, "login_likely_ok": False, "handoff_required": True, "hint": hint}
    return {"site": profile.name, "auth_state": EGO_AUTH_HEALTHY, "login_likely_ok": True, "handoff_required": False}
def build_handoff(quality_info: dict[str, Any], *, url: str = "") -> dict[str, Any]:
    import site_profiles
    sn = str(quality_info.get("site") or ""); p = site_profiles.get_profile(sn) if sn else site_profiles.match_site(url)
    scopes = list(p.public_web_scopes) if p else []; expr = " OR ".join(f"site:{s}" for s in scopes)
    return {"handoff_required": True, "auth_state": str(quality_info.get("auth_state") or EGO_AUTH_FAILED), "site": p.name if p else (sn or "unknown"), "login_url": str(quality_info.get("login_url") or (p.login_url if p else "")), "clear_cooldown_cmd": f"argo argo-search status --clear-cooldown {p.domains[0]}" if p and p.domains else "argo argo-search status --clear-cooldown", "public_fallback": {"tier": "L0", "available": bool(scopes), "site_scopes": scopes, "suggested_query_filter": f"({expr})" if expr else ""}, "action_required": "切换活跃小号或在浏览器人工完成登录/验证后，再清除冷却重试；不尝试绕过验证码或风控。"}
def assess_body(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict): return payload
    cookies, strict, out = payload.get("cookie_names"), bool(payload.get("cookie_names_complete", False)), dict(payload)
    if out.get("content") is None and isinstance(out.get("detail"), dict):
        d = dict(out["detail"])
        d["quality"] = assess_auth_with_cookies(_score_text(d.get("content") or "", d.get("title") or ""), url=str(d.get("url") or out.get("url") or ""), present_cookie_names=d.get("cookie_names") if d.get("cookie_names") is not None else cookies, strict_cookie_check=strict)
        out["detail"], out["quality"] = d, d["quality"]
        if d["quality"].get("handoff_required"): out["handoff_required"], out["login_url"] = True, d["quality"].get("login_url") or ""
        return out
    if out.get("content") is None and out.get("api_url"):
        api_err, preview = out.get("data_type") == "error" or out.get("data") in (None, "", {}, []), str(out.get("data") or "")[:600]
        auth, turl = bool(_AUTH_WALL_RE.search(preview)), str(out.get("api_url") or out.get("page_url") or "")
        q = assess_auth_with_cookies({"content_chars": len(preview), "empty_or_thin": api_err, "auth_wall_suspected": auth, "login_likely_ok": not api_err and not auth, "hint": "api_error_or_empty" if api_err else "api_ok"}, url=turl, present_cookie_names=cookies, strict_cookie_check=strict)
        # 主数据本身即风控响应（B站未登录 code=-412/-101、知乎限权码等）时判受限，
        # 原逻辑只看 health_probe 探针，主数据风控会被误判为 api_ok（实测 B站预设返回风控 JSON 却无 restricted 标注）
        main_probe = assess_health_probe(out.get("data"), url=turl)
        if main_probe.get("auth_state") in EGO_AUTH_COOLDOWN_STATES: q.update(main_probe)
        elif (probe := assess_health_probe(out.get("health_probe") if out.get("health_probe") is not None else out.get("data"), url=turl)).get("auth_state") in EGO_AUTH_COOLDOWN_STATES: q.update(probe)
    else:
        turl = str(out.get("url") or "")
        q = assess_auth_with_cookies(_score_text(out.get("content") if isinstance(out.get("content"), str) else "", str(out.get("title") or "")), url=turl, present_cookie_names=cookies, strict_cookie_check=strict)
    out["quality"] = q
    if q.get("handoff_required"): out["handoff_required"], out["login_url"], out["handoff"] = True, q.get("login_url") or "", build_handoff(q, url=turl)
    return out
