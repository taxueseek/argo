#!/usr/bin/env python3
"""secret_guard.py — 输出流自动脱敏拦截器（防止真实凭据反射/外泄给 Agent 与 LLM）。"""
from __future__ import annotations
import os
import re
from typing import Any
_GENERIC_KEY_PATTERNS = [
    re.compile(r"\b(sk-[a-zA-Z0-9_\-]{20,})\b"),
    re.compile(r"\b(tvly-[a-zA-Z0-9_\-]{20,})\b"),
    re.compile(r"\b(ghp_[a-zA-Z0-9]{36}|github_pat_[a-zA-Z0-9_]{40,})\b"),
    re.compile(r"(?i)\bBearer\s+([a-zA-Z0-9_\-\.]{24,})\b"),
    re.compile(r"(?i)(?:api_key|access_token|secret_key|api_secret)\s*[:=]\s*['\"]?([a-zA-Z0-9_\-]{24,})['\"]?"),
]
_URL_PARAM_PATTERN = re.compile(r"([?&](?:api_?key|access_?token|token|key|secret|password|auth)=)[^& \t\r\n\"'>]+", re.I)
_URL_USERINFO_PATTERN = re.compile(r"(https?://[^/\s:@]+:)([^/\s@]+)(@)", re.I)
_WHITELIST = {"undefined", "null", "false", "true", "none", "password", "secret", "bearer", "http_proxy", "https_proxy", "all_proxy", "no_proxy"}
_SECRET_NAME_SUFFIXES = ("_KEY", "_TOKEN", "_SECRET", "_PASSWORD", "_PASS", "_APIKEY", "_APPID", "_CREDENTIAL", "_COOKIE", "_AUTH")
_SECRET_NAME_SUBSTRS = ("API_KEY", "ACCESS_KEY", "SECRET_KEY", "PRIVATE_KEY", "AUTH_TOKEN")
def _is_secret_env_name(name: str) -> bool:
    """判断环境变量名是否属于密钥/凭据类（避免把 ARGO_STATE_DIR 等普通配置当密钥误脱敏）。"""
    k_upper = name.upper(); return (k_upper.endswith(_SECRET_NAME_SUFFIXES) or any(sub in k_upper for sub in _SECRET_NAME_SUBSTRS))
def get_active_secrets() -> set[str]:
    """收集当前环境中加载的真实有效长密钥字符串集合（去重、过滤短串）。"""
    secrets: set[str] = set()
    for k, v in os.environ.items():
        if not v or len(v) < 8: continue
        if _is_secret_env_name(k):
            stripped = v.strip()
            if len(stripped) >= 8 and stripped.lower() not in _WHITELIST: secrets.add(stripped)
    try:
        from engine_env import _envfile_load
        file_env = _envfile_load()
        for k, v in file_env.items():
            if not v or not _is_secret_env_name(k): continue
            stripped = v.strip()
            if len(stripped) >= 8 and stripped.lower() not in _WHITELIST: secrets.add(stripped)
    except Exception:
        pass
    return secrets
def _redact_text_with(text: str, sorted_secrets: list[str]) -> str:
    """使用预先收集并按长度降序排列的密钥列表执行文本脱敏。"""
    if not text or not isinstance(text, str): return text
    out = text
    for sec in sorted_secrets:
        if sec in out: out = out.replace(sec, "[REDACTED_API_KEY]")
    for pat in _GENERIC_KEY_PATTERNS: out = pat.sub("[REDACTED_SECRET]", out)
    out = _URL_USERINFO_PATTERN.sub(r"\1[REDACTED]\3", out); out = _URL_PARAM_PATTERN.sub(r"\1[REDACTED]", out); return out
def redact_text(text: str, extra_secrets: set[str] | None = None) -> str:
    """对单段文本执行深度脱敏替换。"""
    if not text or not isinstance(text, str): return text
    active_secrets = get_active_secrets()
    if extra_secrets: active_secrets.update(extra_secrets)
    return _redact_text_with(text, sorted(active_secrets, key=len, reverse=True))
def redact_data(data: Any, extra_secrets: set[str] | None = None) -> Any:
    """递归对复杂数据结构（dict / list / tuple / str）进行全量脱敏（密钥集合仅收集一次）。"""
    active_secrets = get_active_secrets()
    if extra_secrets: active_secrets.update(extra_secrets)
    sorted_secrets = sorted(active_secrets, key=len, reverse=True)
    def _walk(obj: Any) -> Any:
        if isinstance(obj, str): return _redact_text_with(obj, sorted_secrets)
        if isinstance(obj, list): return [_walk(item) for item in obj]
        if isinstance(obj, tuple): return tuple(_walk(item) for item in obj)
        if isinstance(obj, dict): return {k: _walk(v) for k, v in obj.items()}
        return obj
    return _walk(data)
