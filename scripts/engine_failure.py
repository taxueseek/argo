#!/usr/bin/env python3
"""engine_failure.py — 引擎失败归因（依赖缺失 / 认证失效 / 上游改版 / 网络）。"""
from __future__ import annotations
import engine_states  # 状态词表唯一真源（2026-11-09 收口）
import re
from typing import Any
DEPENDENCY = engine_states.FAILURE_DEPENDENCY
AUTH = engine_states.FAILURE_AUTH
RATE_LIMITED = engine_states.FAILURE_RATE_LIMITED
QUOTA_EXHAUSTED = engine_states.FAILURE_QUOTA_EXHAUSTED
BLOCKED = engine_states.FAILURE_BLOCKED
UPSTREAM = engine_states.FAILURE_UPSTREAM
NETWORK = engine_states.FAILURE_NETWORK
UNKNOWN = engine_states.FAILURE_UNKNOWN
NOTE_STATUS: dict[str, str] = dict(engine_states.CATEGORY_TO_OUTCOME)
_ACTIONS = {DEPENDENCY: "按 requires.fix 安装缺失的后端命令，确保其在 PATH 上", AUTH: "重新登录/刷新凭证；登录态结果应标记 cache_eligible=false 进独立分区", RATE_LIMITED: "源端限流，等待后重试（尊重 Retry-After）；不降权、不改代码", QUOTA_EXHAUSTED: "配额/余额已耗尽：充值或等下一计费周期自动恢复；" "期间自动跳过该引擎（quota.py reset 可提前恢复）", BLOCKED: "请求在到达内容前被拦截（反爬/TLS 指纹）。升级请求形态" "（完整浏览器请求头 / TLS 指纹 / 浏览器态通道），重登录与重试均无效", UPSTREAM: "上游接口或页面结构可能已改版，需更新该引擎的解析实现", NETWORK: "属网络层瞬时问题，优先重试或切换网络，通常无需改代码", UNKNOWN: "信息不足，建议手动复现一次以定位（不要据此改代码）"}
_AUTH_PATTERNS = (r"\b401\b", r"unauthor", r"forbidden", r"login required", r"not logged in", r"please log ?in", r"cookie.*(expired|invalid)", r"token.*(expired|invalid|revoked)", r"需要登录", r"登录已过期", r"请先登录", r"认证失败", r"无权限", r"permission denied.*auth")
_BLOCKED_PATTERNS = (r"just a moment", r"enable javascript and cookies", r"checking your browser", r"cf-browser-verification", r"cf_chl", r"challenge-platform", r"ddos-guard", r"perimeterx", r"px-captcha", r"captcha-delivery", r"unable to handshake", r"handshake failure", r"sslv3_alert", r"access denied", r"request blocked", r"banned", r"防火墙", r"访问被拒", r"验证码", r"安全验证", r"滑动验证")
_RATE_LIMITED_PATTERNS = (r"\b429\b", r"too many requests", r"rate limit", r"ratelimit", r"quota.*(exceed|exhausted| depleted)", r"请求过于频繁", r"限流", r"访问频率", r"not enough money", r"package quota", r"insufficient (funds|balance|credit|quota)", r"(余额|额度|配额).{0,4}(不足|不够|耗尽)", r"(套餐|package).{0,12}(到期|用尽|不足|quota)")
_QUOTA_EXHAUSTED_PATTERNS = (r"insufficient (funds|balance|credit|quota)", r"not enough (money|credit|balance)", r"(do not|don't|does not) have enough (money|credit|balance)", r"package quota", r"out of credits", r"no (remaining|available) quota", r"quota.{0,20}(exhausted|depleted|used up)", r"(余额|额度|配额).{0,4}(不足|不够|耗尽)", r"(套餐|package).{0,12}(到期|用尽|不足)")
_UPSTREAM_PATTERNS = (r"\b404\b", r"\b410\b", r"\b50[0-9]\b", r"not found", r"object not found", r"no such (endpoint|api|route)", r"deprecated", r"api.*(changed|removed)", r"unexpected (html|response|structure)", r"parse (error|failed)", r"schema.*(mismatch|changed)", r"接口.*(变更|不可用|不存在)", r"页面结构")
_NETWORK_PATTERNS = (r"timed? ?out", r"timeout", r"connection (reset|refused|aborted|error)", r"name or service not known", r"temporary failure in name resolution", r"ssl", r"tls", r"\bdns\b", r"network is unreachable", r"connectionpool", r"超时", r"连接.*(失败|重置|被拒)", r"网络")
_DEPENDENCY_TYPE_NAMES = ("FileNotFoundError", "PermissionError", "NotADirectoryError", "ImportError", "ModuleNotFoundError")
_DEPENDENCY_PATTERNS = (r"no such file or directory", r"command not found", r"not found in \$?PATH", r"executable file not found", r"is not recognized as an internal", r"找不到.*(命令|文件)", r"未安装")
def _matches(patterns: tuple[str, ...], text: str) -> str | None:
    for p in patterns:
        if re.search(p, text, re.IGNORECASE): return p
    return None
def _looks_blocked(text: str) -> bool: return _matches(_BLOCKED_PATTERNS, text) is not None
def classify(*, error: BaseException | None = None, status_code: int | None = None, output: str | None = None, missing_deps: list[dict[str, Any]] | None = None, missing_env: list[str] | None = None, anti_bot: bool | None = None) -> dict[str, Any]:
    """把一次失败归类。"""
    missing_deps = missing_deps or []; missing_env = missing_env or []; blob_probe = " ".join(p for p in (str(error) if error is not None else "", output or "") if p)
    if missing_deps:
        bins = ", ".join(d.get("bin", "?") for d in missing_deps)
        return {"category": DEPENDENCY, "reason": "declared-missing-deps", "evidence": f"requires 声明缺失: {bins}", "action": _ACTIONS[DEPENDENCY], "confidence": "high"}
    if missing_env: return {"category": AUTH, "reason": "declared-missing-env", "evidence": f"缺少环境变量: {', '.join(missing_env)}", "action": _ACTIONS[AUTH], "confidence": "high"}
    if anti_bot: return {"category": BLOCKED, "reason": "anti-bot-page", "evidence": blob_probe[:200] or "拦截页特征命中", "action": _ACTIONS[BLOCKED], "confidence": "high"}
    if error is not None:
        tname = type(error).__name__
        if tname in _DEPENDENCY_TYPE_NAMES: return {"category": DEPENDENCY, "reason": f"exception:{tname}", "evidence": str(error)[:200], "action": _ACTIONS[DEPENDENCY], "confidence": "high"}
    if status_code is not None:
        if status_code == 0: return {"category": NETWORK, "reason": "connection-failed", "evidence": "未收到 HTTP 响应", "action": _ACTIONS[NETWORK], "confidence": "high"}
        if status_code in (429, 503): return {"category": RATE_LIMITED, "reason": f"http-{status_code}", "evidence": f"HTTP {status_code}", "action": _ACTIONS[RATE_LIMITED], "confidence": "high"}
        if status_code == 408: return {"category": NETWORK, "reason": "http-408", "evidence": "HTTP 408 请求超时", "action": _ACTIONS[NETWORK], "confidence": "high"}
        if status_code in (401, 402, 403) and blob_probe:
            if _matches(_QUOTA_EXHAUSTED_PATTERNS, blob_probe): return {"category": QUOTA_EXHAUSTED, "reason": f"http-{status_code}+quota-exhausted", "evidence": blob_probe[:200], "action": _ACTIONS[QUOTA_EXHAUSTED], "confidence": "high"}
            hit = _matches(_RATE_LIMITED_PATTERNS, blob_probe)
            if hit: return {"category": RATE_LIMITED, "reason": f"http-{status_code}+quota-sign", "evidence": blob_probe[:200], "action": _ACTIONS[RATE_LIMITED], "confidence": "high"}
        if status_code == 401: return {"category": AUTH, "reason": "http-401", "evidence": "HTTP 401", "action": _ACTIONS[AUTH], "confidence": "high"}
        if status_code == 403:
            if _looks_blocked(blob_probe): return {"category": BLOCKED, "reason": "http-403+block-sign", "evidence": blob_probe[:200], "action": _ACTIONS[BLOCKED], "confidence": "high"}
            return {"category": AUTH, "reason": "http-403", "evidence": "HTTP 403", "action": _ACTIONS[AUTH], "confidence": "high"}
        if status_code in (404, 410) or 500 <= status_code < 600: return {"category": UPSTREAM, "reason": f"http-{status_code}", "evidence": f"HTTP {status_code}", "action": _ACTIONS[UPSTREAM], "confidence": "high"}
    if blob_probe:
        for patterns, category in ((_AUTH_PATTERNS, AUTH), (_BLOCKED_PATTERNS, BLOCKED), (_QUOTA_EXHAUSTED_PATTERNS, QUOTA_EXHAUSTED), (_RATE_LIMITED_PATTERNS, RATE_LIMITED), (_DEPENDENCY_PATTERNS, DEPENDENCY), (_UPSTREAM_PATTERNS, UPSTREAM), (_NETWORK_PATTERNS, NETWORK)):
            hit = _matches(patterns, blob_probe)
            if hit: return {"category": category, "reason": f"text:{hit}", "evidence": blob_probe[:200], "action": _ACTIONS[category], "confidence": "medium"}
    return {"category": UNKNOWN, "reason": "insufficient-signal", "evidence": blob_probe[:200], "action": _ACTIONS[UNKNOWN], "confidence": "low"}
def explain(engine_id: str, *, spec: dict[str, Any] | None = None, error: BaseException | None = None, status_code: int | None = None, output: str | None = None, anti_bot: bool | None = None) -> dict[str, Any]:
    """引擎级便捷入口：自动带上该引擎已声明的依赖/密钥缺失事实再归类。"""
    spec = spec or {}
    missing_deps: list[dict[str, Any]] = []
    missing_env: list[str] = []
    try:
        from engine_requires import requires_status
        missing_deps = requires_status(spec).get("missing_deps") or []
    except Exception:
        pass
    try:
        from engine_env import missing_env_for
        missing_env = missing_env_for(engine_id, spec) or []
    except Exception:
        pass
    res = classify(error=error, status_code=status_code, output=output, missing_deps=missing_deps, missing_env=missing_env, anti_bot=anti_bot); res["engine_id"] = engine_id; return res
def from_note(note: dict[str, Any] | None, engine_id: str = "") -> dict[str, Any]:
    """把归因寄存器里的一条记录规整成与 classify 同构的归因契约。"""
    note = note or {}; category = str(note.get("category") or UNKNOWN); reason = str(note.get("reason") or "")
    if not note.get("category"): confidence = "low"
    elif reason.startswith("http-"): confidence = "high"
    elif reason.startswith("text:") or reason == "insufficient-signal": confidence = "medium" if reason.startswith("text:") else "low"
    else:
        confidence = "medium"
    return {"category": category, "reason": reason, "evidence": str(note.get("detail") or "")[:200], "action": _ACTIONS.get(category, _ACTIONS[UNKNOWN]), "confidence": confidence, "engine_id": engine_id}
class ThreadLocalNotes:
    """线程隔离失败归因表（防并发查询/早停弃置线程串味），兼容 dict 读写接口。"""
    def __init__(self) -> None:
        import threading
        self._local = threading.local()
    def _d(self) -> dict[str, dict[str, Any]]:
        d = getattr(self._local, "notes", None)
        if d is None: d = {}; self._local.notes = d
        return d
    def __getitem__(self, k: str) -> dict[str, Any]: return self._d()[k]
    def __setitem__(self, k: str, v: dict[str, Any]) -> None: self._d()[k] = v
    def __contains__(self, k: object) -> bool: return k in self._d()
    def get(self, k: str, default: Any = None) -> Any: return self._d().get(k, default)
    def pop(self, k: str, *args: Any) -> Any: return self._d().pop(k, *args)
    def clear(self) -> None: self._d().clear()
