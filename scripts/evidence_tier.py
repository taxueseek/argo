#!/usr/bin/env python3
"""evidence_tier.py — 证据分层系统"""
from __future__ import annotations
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse
@dataclass(frozen=True)
class EvidenceTier:
    """证据等级常量"""
    A = "official"      # 官方来源
    B = "third_party"   # 知名第三方
    C = "self_claim"    # 品牌自述
    D = "unverified"    # 未验证
TIER_WEIGHTS = {EvidenceTier.A: 1.0, EvidenceTier.B: 0.7, EvidenceTier.C: 0.3, EvidenceTier.D: 0.0}
_A_DOMAINS = frozenset(["gov.cn", "gov.uk", "gov", "gob.mx", "go.jp", "go.kr", "edu", "edu.cn", "ac.uk", "ac.jp", "ac.kr", "docs.microsoft.com", "developer.apple.com", "developers.google.com", "docs.python.org", "readthedocs.io", "w3.org", "ietf.org", "iso.org", "ieee.org"])
_B_DOMAINS = frozenset([
    "nytimes.com", "bbc.com", "bbc.co.uk", "reuters.com", "theguardian.com",
    "washingtonpost.com", "bloomberg.com", "apnews.com", "aljazeera.com",
    "cnbc.com", "ft.com", "economist.com", "techcrunch.com", "theverge.com",
    "arstechnica.com", "wired.com", "nature.com", "science.org",
    "xinhuanet.com", "people.com.cn", "chinanews.com.cn", "cctv.com",
    "caixin.com", "163.com", "sohu.com", "sina.com.cn", "qq.com",
    "36kr.com", "huxiu.com", "tmtpost.com", "leiphone.com",
    "mckinsey.com", "bcg.com", "bain.com", "deloitte.com", "pwc.com",
    "ey.com", "kpmg.com", "accenture.com", "gartner.com", "forrester.com",
    "idc.com", "statista.com", "pewresearch.org", "brookings.edu",
    "github.com", "gitlab.com", "stackoverflow.com", "stackexchange.com",
    "medium.com", "substack.com", "wordpress.com",
    "wikipedia.org", "baike.baidu.com", "zhihu.com",
])
_C_PATTERNS = [
    r"^blog\.",           # 企业博客
    r"^news\.",           # 企业新闻
    r"^press\.",          # 企业公关
    r"^about\.",          # 企业介绍
    r"^company\.",        # 企业信息
]
@dataclass
class EvidenceAssessment:
    """证据评估结果"""
    tier: str                    # 证据等级 A/B/C/D
    tier_weight: float           # 等级权重
    source_type: str             # 来源类型
    is_official: bool            # 是否官方
    has_date: bool = False       # 是否有明确日期
    has_author: bool = False     # 是否有明确作者
    has_citation: bool = False   # 是否有引用/参考
    notes: list[str] = field(default_factory=list)  # 评估说明
def assess_evidence_tier(url: str, source_type: str = "", is_official: bool = False, has_date: bool = False, has_author: bool = False, has_citation: bool = False, content: str = "") -> EvidenceAssessment:
    """评估内容的证据等级。"""
    host = _extract_host(url); notes = []
    if _is_a_tier_domain(host):
        tier = EvidenceTier.A
        notes.append(f"官方域名: {host}")
    elif _is_b_tier_domain(host):
        tier = EvidenceTier.B
        notes.append(f"知名第三方域名: {host}")
    elif _is_c_tier_pattern(host):
        tier = EvidenceTier.C
        notes.append(f"企业自述域名: {host}")
    else:
        tier = EvidenceTier.D
        notes.append(f"未知域名: {host}")
    if tier == EvidenceTier.C and has_date and has_author and has_citation: tier = EvidenceTier.B; notes.append("企业自述但有完整证据链（日期+作者+引用），升级为 B 级")
    if tier == EvidenceTier.B and not has_date and not has_author: tier = EvidenceTier.C; notes.append("第三方来源但缺乏日期和作者，降级为 C 级")
    if content:
        content_signals = _assess_content_signals(content)
        if content_signals["has_data"] and content_signals["has_citation"]:
            if tier == EvidenceTier.C: tier = EvidenceTier.B; notes.append("内容含数据和引用，升级为 B 级")
        elif content_signals["is_thin"]:
            if tier == EvidenceTier.B: tier = EvidenceTier.C; notes.append("内容单薄，降级为 C 级")
    return EvidenceAssessment(tier=tier, tier_weight=TIER_WEIGHTS[tier], source_type=source_type, is_official=is_official, has_date=has_date, has_author=has_author, has_citation=has_citation, notes=notes)
def _extract_host(url: str) -> str:
    if not url: return ""
    try:
        host = urlparse(url).netloc.lower()
        if "@" in host: host = host.rsplit("@", 1)[1]
        if ":" in host: host = host.split(":", 1)[0]
        return host
    except Exception:
        return ""
def _is_a_tier_domain(host: str) -> bool:
    if not host: return False
    if host in _A_DOMAINS: return True
    for domain in _A_DOMAINS:
        if host.endswith("." + domain): return True
    if host.endswith(".gov") or host.endswith(".edu") or host.endswith(".ac.uk"): return True
    return False
def _is_b_tier_domain(host: str) -> bool:
    if not host: return False
    if host in _B_DOMAINS: return True
    for domain in _B_DOMAINS:
        if host.endswith("." + domain): return True
    return False
def _is_c_tier_pattern(host: str) -> bool:
    if not host: return False
    for pattern in _C_PATTERNS:
        if re.search(pattern, host): return True
    return False
def _assess_content_signals(content: str) -> dict:
    if not content: return {"has_data": False, "has_citation": False, "is_thin": True}
    has_data = bool(re.search(r"\d+[\d,\.]*[%％]?", content))
    has_citation = bool(re.search(r"(https?://|参考文献|references|资料来源)", content, re.IGNORECASE))
    word_count = len(content); sentence_count = len(re.findall(r'[.!?。！？]', content)); is_thin = word_count < 200 or sentence_count < 3
    return {"has_data": has_data, "has_citation": has_citation, "is_thin": is_thin}
