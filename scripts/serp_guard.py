#!/usr/bin/env python3
"""serp_guard — SERP / 模糊搜索结果的垃圾结果守卫（判定规则单点）。"""
from __future__ import annotations
import json, os, re
from typing import Any
from urllib.parse import urlparse
from result_lang import is_cjk_segment, script_segments
_GUARD_WINDOW = 5      # 只看前 5 条：SERP 的「答非所问」看头部即可下结论
_MIN_QUERY_TOKENS = 2  # query token 少于此数 → 无裁决权，恒不拦
_MIN_COVERAGE = 0.2    # 单条结果至少要覆盖 20% 的 query token 才算「在答这题」
_SWITCH_ENV = "ARGO_SERP_GUARD"
def guard_enabled() -> bool:
    """逃生门：仅 ARGO_SERP_GUARD=0 关闭，其余取值（含未设置）均开启。"""
    return os.environ.get(_SWITCH_ENV, "") != "0"
def _extract_tokens(text: str) -> set[str]:
    """文本 → 覆盖判定词元集：CJK/假名/谚文段取二元组，其余文字段（含西里尔/阿拉伯等）整段。"""
    tokens: set[str] = set()
    for run in script_segments(text or ""):
        if is_cjk_segment(run): tokens.update(run[i:i + 2] for i in range(len(run) - 1))
        else:
            tokens.add(run)
    return tokens
def _result_text(item: object) -> str:
    if not isinstance(item, dict): return ""
    return f"{item.get('title') or ''} {item.get('snippet') or ''}"
def _query_tokens(query: str) -> set[str]:
    tokens = _extract_tokens(query)
    if any(is_cjk_segment(tok) for tok in tokens): tokens = {tok for tok in tokens if not tok.isdigit()}
    return tokens
def is_junk_serp(query: str, results: list[dict]) -> bool:
    """判一页 SERP 结果是否整体答非所问（口径见模块 docstring）。"""
    if not guard_enabled(): return False
    q_tokens = _query_tokens(query if isinstance(query, str) else "")
    if len(q_tokens) < _MIN_QUERY_TOKENS: return False
    if not isinstance(results, list): return False
    head = [r for r in results[:_GUARD_WINDOW] if r is not None]
    if not head: return False
    for item in head:
        hit = _extract_tokens(_result_text(item)) & q_tokens
        if len(hit) / len(q_tokens) >= _MIN_COVERAGE: return False
    return True
_BACKENDS_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backends"))
_CN_OVERRIDES: "dict[str, Any] | None" = None
def _load_cn_source_types() -> dict[str, Any]:
    global _CN_OVERRIDES
    if _CN_OVERRIDES is not None: return _CN_OVERRIDES
    path = os.path.join(_BACKENDS_DIR, "source_types_cn.json")
    try:
        with open(path, "r", encoding="utf-8") as f: _CN_OVERRIDES = json.load(f)
    except Exception:
        _CN_OVERRIDES = {}
    return _CN_OVERRIDES
def _normalize_domain(url: str) -> str:
    if not url: return ""
    try:
        host = urlparse(url).netloc.lower()
    except Exception:
        return ""
    if "@" in host: host = host.rsplit("@", 1)[1]
    if ":" in host: host = host.split(":", 1)[0]
    if host.startswith("www."): host = host[4:]
    return host
def _query_has_param(query: str, name: str) -> bool: return query.startswith(name + "=") or ("&" + name + "=") in query
def is_serp_or_jump_url(url: str) -> bool:
    """是否为搜索引擎结果页 / 跳转壳（不可当信源正文）。"""
    if not url: return True
    low = url.lower(); host = _normalize_domain(url); _serp_whitelist = ("baijiahao.baidu.com", "pan.baidu.com", "tieba.baidu.com", "zhidao.baidu.com", "wenku.baidu.com")
    host_bare = host[4:] if host.startswith("www.") else host
    if host in _serp_whitelist or host_bare in _serp_whitelist: return False
    cfg = _load_cn_source_types()
    for pat in cfg.get("serp_url_patterns") or []:
        if pat.lower() in low: return True
    if re.search(r"(?:^|\.)baidu\.com/s\?", low): return True
    if "baidu.com/link" in low or "baidu.com/baidu.php" in low: return True
    if "sogou.com/link" in low: return True
    if "google.com/url?" in low or "google.com.hk/url?" in low: return True
    if re.search(r"(bing|google|google\.com\.hk)\.com/search\?", low): return True
    if "weixin.sogou.com/weixin" in low: return True
    try:
        path = urlparse(url).path or ""; query = urlparse(url).query or ""
    except Exception:
        path, query = "", ""
    serp_hosts = tuple(cfg.get("serp_host_markers") or ()); _hit = any(host_bare == m or host == m or host_bare.endswith("." + m) or host.endswith("." + m) for m in serp_hosts)
    if _hit:
        if path in ("", "/", "/s", "/web", "/search") \
                or "link" in path or "search" in path \
                or _query_has_param(query, "q") or _query_has_param(query, "wd"):
            return True
    return False
def drop_shell_urls(results: list) -> list:
    """过滤结果列表里的 SERP/跳转壳条目——壳判定的唯一过滤出口。"""
    kept = []
    for r in results:
        if not isinstance(r, dict): continue
        u = r.get("url")
        if isinstance(u, str) and u and is_serp_or_jump_url(u): continue
        kept.append(r)
    return kept
_FARM_CONNECTORS = ("首先", "其次", "然后", "接下来", "最后", "综上所述")
_FARM_AI_PHRASES = ("业内人士表示", "专家分析", "消费者认为", "看完这篇你就懂了", "看完你就懂了", "建议收藏", "综上所述")
def is_content_farm(url: str = "", title: str = "", snippet: str = "") -> bool:
    """判定某条目是否属于内容农场 / 机翻爬虫 / 批量流水线 AI 废话。"""
    if not guard_enabled(): return False
    cfg = _load_cn_source_types(); host = _normalize_domain(url)
    host_bare = host[4:] if host.startswith("www.") else host
    farm_markers = tuple(cfg.get("content_farm_markers") or ())
    if any(host_bare == m or host == m or host_bare.endswith("." + m) or host.endswith("." + m) for m in farm_markers): return True
    low_url = (url or "").lower()
    for pat in cfg.get("content_farm_url_patterns") or []:
        if pat.lower() in low_url:
            if any(host.endswith(tld) for tld in (".top", ".xyz", ".site", ".cc", ".icu", ".work")): return True
    t = (title or "").strip()
    if t:
        if re.search(r"自费\s*\d+\s*元?实测", t): return True
        if re.search(r"\d{4}\s*最新推荐\s*\d+\s*款.*看完这篇你就懂了", t): return True
    body = f"{t} {snippet or ''}".strip()
    if body:
        hit_conn = sum(1 for w in _FARM_CONNECTORS if w in body); hit_ai = sum(1 for w in _FARM_AI_PHRASES if w in body)
        if hit_conn >= 4 and hit_ai >= 1: return True
        if hit_ai >= 2 and hit_conn >= 1: return True
        if hit_ai >= 3: return True
    return False
def is_unusable_url(url: str, title: str = "", snippet: str = "") -> bool:
    """是否为不可作为信源引用的条目（SERP壳 或 确凿内容农场）。"""
    if is_serp_or_jump_url(url): return True
    return is_content_farm(url, title, snippet)
def is_unusable_row(row: dict) -> bool:
    """条目级闸（issue #29 口径 B）：spec 声明 url_kind: none 的条目不以 url 为"""
    if row.get("url_kind") == "none":
        url = row.get("url", "")
        if url and is_serp_or_jump_url(url): return True
        return is_content_farm(url, row.get("title", ""), row.get("snippet", ""))
    if "url_resolved" in row: url = row.get("url", ""); return is_content_farm(url, row.get("title", ""), row.get("snippet", ""))
    return is_unusable_url(row.get("url", ""), row.get("title", ""), row.get("snippet", ""))
