#!/usr/bin/env python3
"""retry_policy.py — 失败类别与重试判据（唯一来源）。"""
from __future__ import annotations
from typing import Any
import re
from cache_guard import _QUOTA_ERROR_KEYWORDS
from engine_failure import NOTE_STATUS as _NOTE_STATUS
import engine_states  # 状态词表唯一真源（2026-11-09 收口）
_BLOCKED_ERROR_KEYWORDS = ("just a moment", "checking your browser", "cf-browser-verification", "challenge", "ddos-guard", "perimeterx", "access denied", "handshake failure", "unable to handshake", "安全验证", "滑动验证", "captcha", "cloudflare", "verify you are human", "content exists risk")
_TRANSIENT_ERROR_KEYWORDS = (
    "timeout", "timed out", "connection-failed", "connection reset",
    "connection refused", "connection aborted", "remote disconnected",
    "eof occurred", "broken pipe", "urlopen error", "getaddrinfo",
    "name or service not known", "nodename nor servname",
    "network is unreachable", "temporary failure", "未收到 http 响应",
    "ssl:", "certificate verify failed", "bad gateway", "service unavailable",
    "gateway timeout", "internal server error",
    "http-408", "http 408", "http-500", "http-502", "http-503", "http-504",
    "http 500", "http 502", "http 503", "http 504",
    " 500 ", " 502 ", " 503 ", " 504 ",
    # Cloudflare 520–526（源站异常/连接超时/SSL 握手失败）同为瞬时态，不驱动熔断。
    *(f"http {code}" for code in range(520, 527)),
    *(f"http-{code}" for code in range(520, 527)),
)
# "rate" 必须词边界且与限流搭配。旧判据 `"rate" in m` 是裸子串：Keenable HTTP 520 的
# "failed to generate response" 因 generate 含 rate 被判成 rate-limited（2026-12-25 实测），
# rating / operate / integrate 等词同理。
_RATE_LIMIT_RE = re.compile(r"(?<![a-z])rates?[\s_-]*(?:limit|exceed|quota|cap|reached|too)")
# 认证失败同样必须词边界：旧裸子串 `"auth" in m or "401" in m or "403" in m` 会把
# "author field missing" 与 "arXiv 2401.12345" 误判成 auth-failed 并触发自动停用。
_AUTH_FAIL_RE = re.compile(
    r"(?<![a-z0-9])(?:auth(?:entication|orization)?[\s_-]*(?:fail\w*|error|denied|required|invalid|expired)"
    r"|unauthori[sz]ed|forbidden|invalid[\s_-]+(?:api[\s_-]+)?key"
    r"|(?:http[\s:/_-]*|status[\s:=_-]*)?(?:401|403))(?![a-z0-9])"
)
NON_RETRYABLE_STATUS = engine_states.NON_RETRYABLE_OUTCOMES
_DETERMINISTIC_NOTE_CATEGORIES = frozenset(cat for cat, status in _NOTE_STATUS.items() if status in NON_RETRYABLE_STATUS)
def classify_error_status(message: Any) -> str:
    """错误文本 → 失败类别。**重试判据与归因判据的共同定义点**。"""
    m = str(message or "").lower(); padded = f" {m} "
    if any(k in padded for k in _TRANSIENT_ERROR_KEYWORDS): return engine_states.OUTCOME_TIMEOUT
    if any(k in m for k in _QUOTA_ERROR_KEYWORDS): return engine_states.OUTCOME_QUOTA_EXHAUSTED
    if _RATE_LIMIT_RE.search(m) or "429" in m or "too many requests" in m or "throttl" in m: return engine_states.OUTCOME_RATE_LIMITED
    if any(k in m for k in _BLOCKED_ERROR_KEYWORDS): return engine_states.OUTCOME_BLOCKED
    if _AUTH_FAIL_RE.search(m): return engine_states.OUTCOME_AUTH_FAILED
    return engine_states.OUTCOME_ERROR
def is_retryable_failure(res: list[Any] | None, failure_note: dict[str, Any] | None = None) -> bool:
    """这组结果值不值得再试一次（纯函数，门禁可直接打到）。"""
    note_category = str((failure_note or {}).get("category") or "")
    if note_category in _DETERMINISTIC_NOTE_CATEGORIES: return False
    for r in res or []:
        if isinstance(r, dict) and "error" in r: return classify_error_status(r.get("error")) not in NON_RETRYABLE_STATUS
    return True
def record_attempts(outcome: dict[str, Any], attempts: dict[str, int]) -> None:
    """把「实际发了几次网络请求」如实写进 outcome。"""
    outcome["attempts"] = max(1, int((attempts or {}).get("n", 1)))
