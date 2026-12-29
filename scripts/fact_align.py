#!/usr/bin/env python3
"""fact_align.py — 关键事实交叉标记（P0-004）

事实类型：version / percent / money / date / law_code / ratio。
- ratio：裸小数（0.92、0.87），按「指标名」分组比较，避免把 effect size 0.02
  与 p=0.41 这类不同指标误判为冲突。
- version：同一文档里出现多个版本且带「取代/升级/supersede」信号时，只保留
  最高版本为当前值，低版本视为历史，不再判冲突（区分「过时」与「冲突」）。
"""
from __future__ import annotations
import re
from collections import defaultdict
from typing import Any
from urllib.parse import urlparse
from cli_io import dumps

_FACT_PATTERNS: dict[str, re.Pattern] = {
    "version": re.compile(r"(?i)(?:" r"\b(?:version|ver|release|rel)\b[\s.]*(\d+(?:\.\d+){1,3})" r"|" r"(?<![\d.])(?:版本|版号)[\s.]*(\d+(?:\.\d+){1,3})" r"|" r"(?<![a-zA-Z\d.])v[\s.]*(\d+(?:\.\d+){1,3})(?![\d.])" r"|" r"(?<![\d.])(\d+\.\d+\.\d+)(?![\d.])" r"|" r"\b(?:python|node|java|kubernetes|k8s|docker|react|vue|angular|" r"tensorflow|pytorch|django|flask|ubuntu|windows|macos|ios|android)" r"[\s.]*(\d+(?:\.\d+){1,2})" r")", re.I),
    "percent": re.compile(r"(\d+(?:\.\d+)?)\s*%|(\d+(?:\.\d+)?)\s*percent", re.I),
    "money": re.compile(r"(?:[￥$€]|人民币|美元)\s*(\d+(?:\.\d+)?(?:\s*(?:亿|万|千|百万))?)" r"|(\d+(?:\.\d+)?)\s*(?:亿元|万元|亿美元|billion|million)", re.I),
    "date": re.compile(r"(\d{4}-\d{1,2}-\d{1,2})" r"|(\d{4}\s*年\s*\d{1,2}\s*月(?:\s*\d{1,2}\s*日)?)" r"|(\d{1,2}/\d{1,2}/\d{4})"),
    "law_code": re.compile(r"(《[^》]{2,20}(?:法|条例|规定|办法|解释)》(?:第[\d一二三四五六七八九十百]+条)?)" r"|(法释〔?\d{4}〕?\d+号)"),
}

# 裸小数：必须带「指标名」前缀，按指标分组比较；排除标识符内数字与百分数。
_RATIO_RE = re.compile(
    r"(?P<metric>[A-Za-z\u4e00-\u9fff][\w@.\-\u4e00-\u9fff]{0,24})"
    r"\s*(?:=|:|：|为|达|达到|约|是|up\s+to|of|is)?\s*"
    r"(?P<value>\d+\.\d+)(?![\d.%])"
)
_SUPERSEDE_RE = re.compile(
    r"(?i)\b(?:supersed\w*|replac\w*|deprecat\w*|obsolet\w*)\b|取代|替代|更新为|升级为|已废弃|不再使用"
)
# 自然表述「3.12 supersedes 3.11」里被取代版本常无 version 前缀，仅在取代信号邻近窗口提取裸版本号，
# 排除带单位/百分数或指标赋值（如 F1=0.92、latency=1.5ms、12.5%），避免毒化 ratio 冲突。
_BARE_VERSION_RE = re.compile(r"(?<![\d.])\d{1,3}\.\d{1,3}(?:\.\d{1,3})?(?![\d.])")
_BARE_VERSION_UNIT_RE = re.compile(r"^\s*(?:%|percent\b|ms\b|s\b|kb\b|mb\b|gb\b|tb\b|x\b)", re.I)
_RETRACTION_RE = re.compile(
    r"(?i)\b(?:retract(?:ed|ion|s)?|withdrawn|fabricated|falsified|debunked|refuted)\b"
    r"|撤稿|已撤回|数据造假|学术造假|证伪|辟谣"
)


def _normalize_value(fact_type: str, raw: str) -> str:
    v = raw.strip()
    if fact_type == "percent": return v.replace(" ", "").rstrip("%") + "%"
    if fact_type == "version": return v.lower().lstrip("v")
    if fact_type == "date": return re.sub(r"\s+", "", v).replace("年", "-").replace("月", "-").replace("日", "").strip("-")
    if fact_type == "money": return re.sub(r"\s+", "", v)
    return re.sub(r"\s+", "", v)


def _norm_metric(raw: str) -> str:
    return re.sub(r"\s+", "", str(raw or "").lower())


def _version_key(value: str) -> tuple[int, ...]:
    parts: list[int] = []
    for p in re.split(r"[.\-]", value):
        try:
            parts.append(int(p))
        except ValueError:
            parts.append(0)
    return tuple(parts)


def _extract_facts_meta(text: str) -> list[dict[str, Any]]:
    """抽取事实并保留指标名与字符区间（供 ratio 去重与分组）。"""
    facts: list[dict[str, Any]] = []
    if not text:
        return facts
    consumed: list[tuple[int, int]] = []
    seen: set[tuple[str, str, str]] = set()
    for ftype, pat in _FACT_PATTERNS.items():
        for m in pat.finditer(text):
            raw = next((g for g in m.groups() if g), None)
            if not raw:
                continue
            val = _normalize_value(ftype, raw)
            key = (ftype, val, "")
            if val and key not in seen:
                seen.add(key)
                facts.append({"type": ftype, "value": val, "metric": "", "start": m.start(), "end": m.end()})
            consumed.append((m.start(), m.end()))
    for m in _RATIO_RE.finditer(text):
        s, e = m.start(), m.end()
        if any(not (e <= cs or s >= ce) for cs, ce in consumed):
            continue
        val = m.group("value")
        metric = _norm_metric(m.group("metric"))
        key = ("ratio", val, metric)
        if val and key not in seen:
            seen.add(key)
            facts.append({"type": "ratio", "value": val, "metric": metric, "start": s, "end": e})
    return facts


def extract_facts(text: str) -> list[tuple[str, str]]:
    """从文本抽取 (type, normalized_value) 列表。"""
    return [(f["type"], f["value"]) for f in _extract_facts_meta(text)]


def _domain_of(url: str) -> str:
    try:
        host = urlparse(url).netloc.lower()
    except Exception:
        return ""
    if host.startswith("www."): host = host[4:]
    return host


def align_facts(results: list[dict[str, Any]], min_results: int = 3, mode: str = "auto", depth: str = "balanced") -> dict[str, Any] | None:
    """对多源结果做事实交叉标记。"""
    if mode == "fast" or depth == "fast": return None
    if not results or len(results) < min_results: return None
    extracted: list[tuple[str, str, str, list[dict[str, Any]]]] = []
    for r in results:
        if not isinstance(r, dict): continue
        url = str(r.get("url", "") or "")
        text = f"{r.get('title', '')} {r.get('snippet', '')}"; domain = _domain_of(url) or (r.get("source", "") or "unknown")
        extracted.append((domain, url, text, _extract_facts_meta(text)))
    # 被取代的版本值全局排除：区分「过时」与「冲突」。
    global_superseded: set[str] = set()
    for _domain, _url, text, facts in extracted:
        sup_matches = list(_SUPERSEDE_RE.finditer(text))
        if sup_matches:
            versions = [f["value"] for f in facts if f["type"] == "version"]
            non_ver_spans = [(f["start"], f["end"]) for f in facts if f["type"] in ("percent", "money", "date")]
            for sm in sup_matches:
                ws, we = max(0, sm.start() - 40), min(len(text), sm.end() + 40)
                for m in _BARE_VERSION_RE.finditer(text, ws, we):
                    prefix = text[max(0, m.start() - 3):m.start()].rstrip()
                    if prefix and prefix[-1] in "=:：":
                        continue
                    if _BARE_VERSION_UNIT_RE.match(text[m.end():m.end() + 10]):
                        continue
                    if any(not (m.end() <= cs or m.start() >= ce) for cs, ce in non_ver_spans):
                        continue
                    versions.append(m.group(0))
            versions = list(dict.fromkeys(v.lower().lstrip("v") for v in versions))
            if len(versions) >= 2:
                top = max(versions, key=_version_key)
                global_superseded.update(v for v in versions if v != top)
    tv_domains: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    type_values: dict[tuple[str, str], set[str]] = defaultdict(set)
    retraction_domains: set[str] = set()
    claim_domains: set[str] = set()
    retraction_urls: set[str] = set()
    claim_urls: set[str] = set()
    for domain, url, text, facts in extracted:
        src_id = url or domain
        if _RETRACTION_RE.search(text):
            retraction_domains.add(domain)
            retraction_urls.add(src_id)
        else:
            claim_domains.add(domain)
            claim_urls.add(src_id)
        for f in facts:
            if f["type"] in ("version", "ratio") and f["value"] in global_superseded:
                continue
            key = (f["type"], f["metric"])
            tv_domains[(f["type"], f["metric"], f["value"])].add(domain)
            type_values[key].add(f["value"])
    has_retraction_conflict = bool(retraction_urls and claim_urls and retraction_urls != claim_urls)
    if not tv_domains and not has_retraction_conflict: return None
    corroborated = []
    for (ftype, metric, val), domains in tv_domains.items():
        if len(domains) >= 2:
            entry = {"type": ftype, "value": val, "domains": sorted(domains)}
            if metric: entry["metric"] = metric
            corroborated.append(entry)
    conflicts = []
    for (ftype, metric), values in type_values.items():
        if len(values) >= 2:
            value_entries = []
            for val in sorted(values): value_entries.append({"value": val, "domains": sorted(tv_domains[(ftype, metric, val)])})
            entry = {"type": ftype, "values": value_entries}
            if metric: entry["metric"] = metric
            conflicts.append(entry)
    if has_retraction_conflict:
        conflicts.append({
            "type": "retraction",
            "values": [
                {"value": "retracted", "domains": sorted(retraction_domains)},
                {"value": "unretracted_claim", "domains": sorted(claim_domains)},
            ],
        })
    return {"enabled": True, "fact_conflicts": conflicts, "fact_corroborated": corroborated, "stats": {"facts_extracted": len(tv_domains), "conflicts": len(conflicts), "corroborated": len(corroborated)}}


if __name__ == "__main__":
    sample = [{"title": "Python 3.12 发布", "snippet": "性能提升 5%，2023-10-02 正式发布", "url": "https://python.org/news"}, {"title": "Python 3.12 新特性", "snippet": "官方称提速约 5% ，发布于 2023年10月", "url": "https://realpython.com/py312"}, {"title": "Python 版本对比", "snippet": "3.11 相比 3.10 提速 25%", "url": "https://blog.example.com/x"}, {"title": "营收报告", "snippet": "该公司营收 120亿元，同比增长 15%", "url": "https://finance.a.com"}, {"title": "财报快讯", "snippet": "营收达 130亿元", "url": "https://finance.b.com"}]
    out = align_facts(sample, mode="auto", depth="deep"); print(dumps(out))
