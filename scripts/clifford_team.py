#!/usr/bin/env python3
"""clifford_team.py — Argo 角色化子智能体研究团队（自明、零外部依赖，Python/JS 对等）。

对应 CliffordNet 的「双流 + 场演化」思想在团队层的映射：
- 每条研究轨道绑定一个明确职能角色（primary_retriever / deep_reader / quant_auditor /
  falsifier / cross_lingual / synthesizer），不同角色负责不同的证据切面与核验职责。
- 层间演化（Eq.12 H_l = H_{l-1} + γ·H_mix）：Stage 2+ 的 worker 不仅拿到全局几何上下文，
  还拿到其 depends_on 上游轨道经 GGR 密度筛选的高价值发现摘要，实现真正的团队交接。
"""
from __future__ import annotations

import re
from typing import Any

VALID_ROLES: tuple[str, ...] = (
    "primary_retriever",
    "deep_reader",
    "quant_auditor",
    "falsifier",
    "cross_lingual",
    "synthesizer",
)

_ROLE_DIRECTIVES: dict[str, str] = {
    "primary_retriever": (
        "Role=primary_retriever (一手检索员): Prioritize official filings, regulator/industry bodies, "
        "standards, original papers (arXiv/DOI) and company announcements. Prefer site: or official domains; "
        "set source_type accurately (official/paper/filing). Do not cite SEO farms or repost chains."
    ),
    "deep_reader": (
        "Role=deep_reader (全文精读员): Do not stop at SERP snippets. Use argo_fetch / web_fetch / --verify on the "
        "most promising primary URLs, read the actual tables/methodology/paragraphs, and record verbatim-grounded "
        "claims with concrete excerpts, page/section context, and explicit limitations."
    ),
    "quant_auditor": (
        "Role=quant_auditor (数据口径审计员): For every number record its metric definition, time period, currency/unit "
        "scale, sample scope and actual-vs-forecast basis. When sources disagree, check whether differences come from "
        "gross-vs-net, geographic scope, hardware/precision (e.g. FP16 vs FP32), or period, and state the caliber explicitly."
    ),
    "falsifier": (
        "Role=falsifier (反方证伪员): Actively seek disconfirming evidence, negative results, failed replications, "
        "delays, cost blowouts and boundary conditions under which the mainstream thesis breaks. Record specific "
        "falsification signals and separate opinion/commentary from documented failures."
    ),
    "cross_lingual": (
        "Role=cross_lingual (跨语言对照员): Search authoritative sources in English and the original language of the "
        "field (and compare with Chinese-language reporting). Reconcile terminology translations and flag where "
        "cross-language figures or claims diverge in meaning or scope."
    ),
    "synthesizer": (
        "Role=synthesizer (集中综合员): Reconcile established consensus, cross-verified numbers and residual conflicts. "
        "Cite only ledger keys [S#], never merge conflicting calibers silently, and downgrade claims whose gates cap them."
    ),
}

_GENERIC_TERMS = frozenset({
    "报告", "指出", "官方", "公司", "行业", "研究", "显示", "主要", "数据", "情况", "分析", "市场",
    "来源", "信息", "内容", "进行", "相关", "通过", "以及", "一个", "这些", "这个", "可以", "认为",
    "report", "analysis", "study", "official", "source", "sources", "company", "industry",
})


def normalize_role(raw: Any) -> str:
    r = str(raw or "").strip().lower().replace("-", "_")
    return r if r in VALID_ROLES else ""


def role_for_track(track: dict[str, Any] | None, fallback: str = "") -> str:
    if not isinstance(track, dict):
        return fallback or "primary_retriever"
    explicit = normalize_role(track.get("role"))
    if explicit:
        return explicit
    blob = " ".join(str(track.get(k) or "") for k in ("id", "track_id", "title", "rationale", "question")).lower()
    # 用 title/rationale 优先于完整 question（避免 question 里的话题词误判角色）
    head = " ".join(str(track.get(k) or "") for k in ("id", "track_id", "title", "rationale")).lower()
    if re.search(r"(counter|risk|falsif|skeptic|critique|bear|争议|风险|证伪|质疑|反例|局限|批判|挑战)", head):
        return "falsifier"
    if re.search(r"(cross.?lingual|global|international|english|multilingual|国际|全球|英文|跨语言|海外|外文)", head):
        return "cross_lingual"
    if re.search(r"(data|quant|market|sizing|cost|margin|price|benchmark|metrics|数据|测算|规模|成本|价格|利润|良率|量化|财务)", head):
        return "quant_auditor"
    if re.search(r"(method|mechanism|deep|paper|tech|architecture|方法|机制|技术|原理|精读|路线)", head):
        return "deep_reader"
    if re.search(r"(primary|official|definition|fact|survey|一手|官方|定义|事实|综述|文献|政策|法规)", head):
        return "primary_retriever"
    return fallback or "primary_retriever"


def role_prompt_directive(role: str) -> str:
    return _ROLE_DIRECTIVES.get(normalize_role(role) or "", _ROLE_DIRECTIVES["primary_retriever"])


def assign_team_roles(tracks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """为轨道列表绑定互补角色（保持显式 role 不变；隐式角色尽量去重分工）。"""
    out: list[dict[str, Any]] = []
    used: set[str] = set()
    cycle = ["primary_retriever", "quant_auditor", "deep_reader", "falsifier", "cross_lingual"]
    for idx, t in enumerate(tracks or []):
        item = dict(t)
        explicit = normalize_role(item.get("role"))
        role = explicit or role_for_track(item, fallback=cycle[idx % len(cycle)])
        # 若两条非预设轨道推断出同一非核心角色且还有空位，保留推断（真实主题匹配优先），只对完全相同的重复补位去重
        if not explicit and role in used and role == "primary_retriever":
            for alt in cycle:
                if alt not in used:
                    role = alt
                    break
        used.add(role)
        item["role"] = role
        if not item.get("role_directive"):
            item["role_directive"] = role_prompt_directive(role)
        out.append(item)
    return out


def clean_query_terms(terms: list[str] | tuple[str, ...], limit: int = 3) -> list[str]:
    """把 TF-IDF/正交词元清洗成可直接用于搜索引擎的完整词，剔除 2-gram 碎片与虚词拼接。"""
    cleaned: list[str] = []
    raw_list = [str(t or "").strip() for t in (terms or []) if t]
    for term in raw_list:
        if len(term) < 2 or term.isdigit() or term in _GENERIC_TERMS:
            continue
        if re.fullmatch(r"[\W_]+", term):
            continue
        # 剔除包含「的/是/为/在/和/与/了」等非首尾实词切片的 2 字碎片（如「收达」「锂是」「态电」）
        if len(term) == 2 and re.search(r"[的是为在和与了及于或将把被这那其不也就都]", term):
            continue
        # 若 term 是候选集中另一个更长词的子串，优先保留长词
        if any(other != term and term in other for other in raw_list):
            continue
        # 去掉以动词补语结尾的长切片（如「务营收达到」「了增长」），或截取核心名词段
        term = re.sub(r"(达到|延续增长态势|保持|有所|为)$", "", term).strip()
        if len(term) < 2 or term in _GENERIC_TERMS:
            continue
        if term in cleaned:
            continue
        cleaned.append(term)
        if len(cleaned) >= max(1, int(limit)):
            break
    return cleaned


def build_upstream_digest(
    results: list[dict[str, Any]],
    depends_on: list[str] | None,
    *,
    max_chars: int = 700,
    max_items_per_track: int = 3,
) -> str:
    """Stage 2+ 团队交接：把本轨道依赖的上游轨道核心发现压缩成带 track_id 引用的证据摘要。"""
    deps = [str(d) for d in (depends_on or []) if str(d)]
    if not deps:
        return ""
    by_tid = {str(r.get("track_id") or ""): r for r in (results or [])}
    blocks: list[str] = []
    for d in deps:
        row = by_tid.get(d)
        if not row or row.get("error"):
            continue
        lines = [f"[Upstream track {d}] {str(row.get('summary') or '')[:180]}"]
        urls = row.get("finding_urls") or []
        for idx, f in enumerate((row.get("findings") or [])[:max_items_per_track]):
            u = urls[idx] if idx < len(urls) else ""
            lines.append(f"  - {str(f)[:200]}" + (f" ({u})" if u else ""))
        blocks.append("\n".join(lines))
    if not blocks:
        return ""
    text = "Upstream Team Evidence Handoff (build on these verified findings instead of re-searching them):\n" + "\n\n".join(blocks)
    return text[:max_chars]


def build_team_worker_prompt(
    track: dict[str, Any],
    question: str,
    *,
    stage_index: int = 0,
    upstream_results: list[dict[str, Any]] | None = None,
    clifford_packet: str = "",
    max_sources: int = 6,
) -> str:
    """为任意宿主（DSH / Claude Code Task / Codex / 通用子智能体）构造自明 worker 指令。

    包含：角色职责、专属轨道问题、上游团队交接摘要、Clifford 双尺度几何上下文、
    一手核验纪律、输出 JSON 契约与禁止套娃规则。
    """
    role = normalize_role(track.get("role")) or role_for_track(track)
    directive = str(track.get("role_directive") or role_prompt_directive(role))
    lines = [
        "You are one specialist worker in an evidence-first Wide Research team.",
        f"Main research question: {question}",
        f"Your role ({role}): {directive}",
        f"Your dedicated track ({track.get('id', '')}): {track.get('title', '')}",
        f"Track question: {track.get('question', '')}",
        f"Why this track exists: {track.get('rationale', '')}",
    ]
    if stage_index > 0:
        upstream_txt = build_upstream_digest(upstream_results or [], track.get("depends_on") or [])
        if upstream_txt:
            lines.append(upstream_txt)
    if clifford_packet:
        lines.append(clifford_packet)
    lines.extend([
        f"Budget discipline: finish within your step/time budget; fetch full text for high-stakes primary URLs instead of relying on SERP snippets; prefer primary sources (official filings, papers, standards) and cite real http(s) URLs only (resolve SERP redirect chains before recording).",
        f"Return at most {max_sources} sources. Every source requires title, url, source_type (official/paper/filing/media/report/database), claim, excerpt, confidence (high/medium/low), limitations. Include concrete numbers WITH their period, unit, metric definition and actual-vs-forecast basis.",
        "If your track contains conflicting numbers, explain whether they come from different metrics, periods, currencies or calibers.",
        "Record disagreements and remaining gaps explicitly. Do NOT call wide_research or spawn further agents.",
        "Return ONLY JSON matching: {trackId, summary, findings[], sources[{title,url,sourceType,claim,excerpt,confidence,limitations}], disagreements[], gaps[]}",
    ])
    return "\n".join(lines)
