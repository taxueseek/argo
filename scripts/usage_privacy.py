#!/usr/bin/env python3
"""usage_privacy.py — 使用日志落盘前的个人信息擦除（默认开，不可关）。

why（2026-12-02 日志审计）：usage_log 是本机长期留存的明文流水，query 原文
会带进邮箱、手机号、身份证号、订单号、家目录路径、带 token 的链接。此前只有
两种状态——原文落盘，或 ARGO_USAGE_LOG_MASK=1 整条哈希成 [masked:n:sha]。
后者分析精度归零：坏例归因、重复查询、空结果复核全靠读 query。

这里走中间路线：**只擦识别得出的个人标识，保留查询语义**。擦除后
「张三 13800138000 的快递到哪了」→「张三 <phone> 的快递到哪了」，根因分析
（域、语言、引擎、错误）一字不损，敏感串不落盘。每个模式独立可测，见
tests/test_usage_privacy_gate.py。

替换规则（顺序即优先级，先长后短避免部分匹配）：
  <home>   家目录用户名       /Users/x/、/home/x/、C:\\Users\\x\\
  <cred>   口令/token 参数    password= / pwd= / token= / secret= / sig= / api_key=
  <email>  邮箱
  <urlq>   链接查询串         https://host/path?x=1&y=2 → https://host/path?<urlq>
  <id>     中国身份证         18 位（末位 X）
  <phone>  中国手机号         1[3-9] 开头 11 位
  <ip>     IPv4
  <num>    ≥8 位连续数字      订单号 / 流水号（7 位以下保留：年份、型号、CVE 编号）
"""
from __future__ import annotations

import re
from typing import Any

_HOME_RE = re.compile(
    r'(?i)(?P<prefix>(?:/Users/|/home/|[A-Z]:[\\/]+Users[\\/]+))(?P<user>[^/"\\\s]+)')
_CRED_RE = re.compile(
    r"(?i)\b(password|passwd|pwd|token|secret|sig|signature|api[_-]?key|access[_-]?token)"
    r"(\s*[=:]\s*)(?!\s)[^\s&,\"']{3,}")
_EMAIL_RE = re.compile(r"(?i)\b[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}\b")
_URLQ_RE = re.compile(r"(https?://[^\s?\"'<>&]+)\?[^\s\"'<>]*")
_ID_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_IPV4_RE = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
_LONGNUM_RE = re.compile(r"(?<!\d)\d{8,}(?!\d)")

# 顺序即优先级：链接查询串先于口令（?token=abc&… 整段抹掉），家目录先于长数字。
_RULES: tuple[tuple[re.Pattern[str], Any], ...] = (
    (_HOME_RE, lambda m: f"{m.group('prefix')}<home>"),
    (_URLQ_RE, lambda m: f"{m.group(1)}?<urlq>"),
    (_CRED_RE, lambda m: f"{m.group(1)}{m.group(2)}<cred>"),
    (_EMAIL_RE, "<email>"),
    (_ID_RE, "<id>"),
    (_PHONE_RE, "<phone>"),
    (_IPV4_RE, "<ip>"),
    (_LONGNUM_RE, "<num>"),
)


def scrub_text(text: str) -> str:
    """擦除一段文本里可识别的个人标识；非字符串原样返回。"""
    if not isinstance(text, str) or not text:
        return text
    out = text
    for pat, repl in _RULES:
        out = pat.sub(repl, out)
    return out


def scrub_data(obj: Any) -> Any:
    """递归擦除 dict / list 里所有字符串值（键不动）。"""
    if isinstance(obj, str):
        return scrub_text(obj)
    if isinstance(obj, dict):
        return {k: scrub_data(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [scrub_data(v) for v in obj]
    return obj
