#!/usr/bin/env python3
"""academic_profile.py — 学术画像层（方案 A／B）：venue 分级、引用速度、paper_type、
难度、版本链合并、专题分层与三层缺口。纯确定性后处理，不联网、不加引擎。

与 evidence 流水线的分工（各管一件事）：evidence 管「能不能信」（selection/absorption/
freshness/traceability/consensus）；本模块管「值不值得先读、属于哪一层、缺口在哪」
（profile_score / read_first_score / paper_type / difficulty / venue_rank）。两套分并列
输出，互不覆盖：禁止把 profile_score 混入 evidence 五维，禁止用画像分冒充证据质量。

奥卡姆剃刀边界：不建语料库、不跑向量、不调 LLM。venue 分级查小表，引用速度取行内
citation_counts 最大值除以年龄，paper_type 与 difficulty 用标题+摘要关键词判，
三层缺口只抽原文句并挂证据链接。开关 ARGO_ACADEMIC_PROFILE 默认开，=0 回退原行为。
分级表维护口径：会议看公认档次（参照公开 A* 清单自建），期刊看分区与影响因子量级；
表外 venue 给 rank 与 score 均为空（诚实「未分级」），绝不编造档次。
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from typing import Any

_CURRENT_YEAR = datetime.now(timezone.utc).year

# ── venue 分级小表（唯一真源；改表须更新本注释与测试期望）────────────────────
# rank: A* / A / B / C；score 0-5 与 academic-query.md「发表场所」因子同标尺。
# 键为规范化短名（小写、去标点空格）。只收高频venue，表外不猜。
_VENUE_TABLE: dict[str, tuple[str, float]] = {
    # 会议 A*
    "neurips": ("A*", 5.0), "nips": ("A*", 5.0), "icml": ("A*", 5.0),
    "iclr": ("A*", 5.0), "cvpr": ("A*", 5.0), "iccv": ("A*", 5.0),
    "eccv": ("A*", 5.0), "acl": ("A*", 5.0), "emnlp": ("A*", 5.0),
    "aaai": ("A*", 5.0), "ijcai": ("A*", 5.0), "kdd": ("A*", 5.0),
    "sigir": ("A*", 5.0), "www": ("A*", 5.0), "the web conference": ("A*", 5.0),
    "colm": ("A*", 5.0), "jmlr": ("A*", 5.0), "tacl": ("A*", 5.0),
    "tpami": ("A*", 5.0), "ijcv": ("A*", 5.0), "communications of the acm": ("A*", 5.0),
    "cacm": ("A*", 5.0),
    # 会议 A
    "naacl": ("A", 4.0), "eacl": ("A", 4.0), "coling": ("A", 4.0),
    "sigmod": ("A", 4.0), "vldb": ("A", 4.0), "icse": ("A", 4.0),
    "chi": ("A", 4.0), "wsdm": ("A", 4.0), "recsys": ("A", 4.0),
    "tmlr": ("A", 4.0), "nature": ("A*", 5.0), "science": ("A*", 5.0),
    "plos one": ("A", 4.0), "pnas": ("A*", 5.0),
    # 会议 B / 期刊量级
    "findings": ("B", 3.0), "workshop": ("C", 2.0),
    "arxiv": ("", 1.5), "corr": ("", 1.5), "biorxiv": ("", 1.5),
    "medrxiv": ("", 1.5), "ssrn": ("", 1.0), "openreview": ("", 2.5),
    "preprint": ("", 1.5),
}

_VENUE_HOST_HINTS: tuple[tuple[str, str], ...] = (
    ("arxiv.org", "arxiv"), ("openreview.net", "OpenReview"),
    ("aclanthology.org", "ACL Anthology"), ("proceedings.mlr.press", "PMLR"),
    ("openaccess.thecvf.com", "CVF"), ("pubmed.ncbi.nlm.nih.gov", "PubMed"),
    ("pmc.ncbi.nlm.nih.gov", "PMC"), ("nature.com", "Nature"),
    ("science.org", "Science"), ("dl.acm.org", "ACM DL"), ("ieeexplore.ieee.org", "IEEE Xplore"),
)

_PREPRINT_HOSTS = ("arxiv.org", "biorxiv.org", "medrxiv.org", "ssrn.com", "chemrxiv.org")


def _norm_venue_key(name: str) -> str:
    s = unicodedata.normalize("NFKC", str(name or "")).casefold()
    s = s.replace("&", " and ")
    s = re.sub(r"[^\w\s]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"^\d{4}\s+", "", s)  # 去「2024 ACL」年份前缀
    s = re.sub(r"\s+\d{4}$", "", s)
    return s


def venue_profile(row: dict[str, Any]) -> dict[str, Any]:
    """从行内 journal/venue/container 或 URL 主机推 venue 与分级（查不出诚实空）。"""
    raw = ""
    for f in ("journal", "venue", "container", "publisher"):
        v = row.get(f)
        if v:
            raw = str(v).strip()
            break
    url = str(row.get("url") or "")
    host = ""
    m = re.search(r"://([^/:#?]+)", url)
    if m:
        host = m.group(1).casefold()
    if not raw:
        for h, label in _VENUE_HOST_HINTS:
            if host == h or host.endswith("." + h):
                raw = label
                break
    if not raw and host == "doi.org":
        # DOI 代理链接本身不含 venue；按 DOI 前缀登记的注册方粗推（仅作线索字段，rank 不猜）
        mdoi = re.search(r"10\.(\d{4,9})/", url, re.I)
        prefix = mdoi.group(1) if mdoi else ""
        _DOI_PREFIX_VENUE = {
            "18653": "ACL Anthology (DOI)", "1145": "ACM (DOI)",
            "1109": "IEEE (DOI)", "1007": "Springer (DOI)",
            "1038": "Nature Portfolio (DOI)", "1126": "Science (DOI)",
            "1016": "Elsevier (DOI)", "1371": "PLOS (DOI)",
            "2139": "SSRN (DOI)", "48550": "arXiv (DOI)",
            "1101": "bioRxiv (DOI)",
        }
        raw = _DOI_PREFIX_VENUE.get(prefix, "")
    key = _norm_venue_key(raw)
    rank, score = _VENUE_TABLE.get(key, ("", None))
    if score is None:
        # 含子串兜底：长 venue 名包含已知短名（如 "Annual Meeting of ... Linguistics" 不在此列，诚实空）
        for k, (r, s) in _VENUE_TABLE.items():
            if len(k) >= 4 and k in key:
                rank, score = r, s
                break
    label = re.sub(r"\s*\d{4}\s*$", "", raw.strip()).strip() or raw.strip()
    return {"venue": label or None, "venue_rank": rank or None,
            "venue_score": score, "venue_key": key or None}


def _year_of(row: dict[str, Any]) -> int | None:
    for f in ("year", "published_year"):
        v = row.get(f)
        try:
            if v:
                y = int(str(v)[:4])
                if 1900 <= y <= _CURRENT_YEAR + 1:
                    return y
        except (TypeError, ValueError):
            continue
    m = re.search(r"(20\d{2}|19\d{2})", str(row.get("published_at") or ""))
    if m:
        return int(m.group(1))
    # venue 名内嵌年份（「EACL 2024」）、DOI URL 年份段（10.18653/v1/2024.xxx）
    for f in ("journal", "venue", "container"):
        m = re.search(r"(?<!\d)(20\d{2}|19\d{2})(?!\d)", str(row.get(f) or ""))
        if m:
            y = int(m.group(1))
            if 1900 <= y <= _CURRENT_YEAR + 1:
                return y
    m = re.search(r"/abs/(\d{2})\d{2}\.\d+", str(row.get("url") or ""))
    if m:
        return 2000 + int(m.group(1))
    m = re.search(r"(?<!\d)(20\d{2})(?!\d)", str(row.get("url") or ""))
    if m:
        return int(m.group(1))
    return None


def citation_velocity(row: dict[str, Any]) -> dict[str, Any]:
    """引用速度＝max(citation_counts)／max(年龄,1)，并给 log 归一 0-5 子分。

    citation_counts 按源隔离存储（不相加不覆盖，沿用 search_rank 口径）；取最大值
    作速度分子并明示来源源名，禁把多源引用数相加冒充总量。无引用数据诚实空。
    """
    counts = row.get("citation_counts") or {}
    best_src, best_n = None, None
    if isinstance(counts, dict):
        for src, v in counts.items():
            try:
                n = int(v)
            except (TypeError, ValueError):
                continue
            if best_n is None or n > best_n:
                best_src, best_n = str(src), n
    if best_n is None:
        up = row.get("upstream_authority")
        try:
            if up is not None:
                best_n, best_src = int(up), str(row.get("source") or "upstream")
        except (TypeError, ValueError):
            best_n = None
    if best_n is None:
        return {"citations": None, "citation_velocity": None, "velocity_score": None, "citation_source": None}
    year = _year_of(row)
    if year is None:
        # 年份未知时速度不可计算：诚实空，保留引用总数（禁以年龄 1 岁冒充速度）
        return {"citations": best_n, "citation_velocity": None, "velocity_score": None, "citation_source": best_src}
    age = max(1, _CURRENT_YEAR - year + 1)
    vel = best_n / age
    # log 归一：1/年→~1 分，10/年→~2.9，50/年→~4.5，200/年→5 封顶
    vscore = min(5.0, 0.5 + math.log1p(vel) * 1.22) if vel >= 0 else 0.0
    return {"citations": best_n, "citation_velocity": round(vel, 1),
            "velocity_score": round(vscore, 2), "citation_source": best_src}


_TYPE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("survey", re.compile(r"\bsurvey\b|\breview\b(?!.{0,20}peer)|systematic review|literature review|meta-?analysis|综述|系统综述", re.I)),
    ("benchmark", re.compile(r"\bbenchmark\b|\bevaluation suite\b|\bdataset\b.*\bfor\b|基准|评测集", re.I)),
    ("dataset", re.compile(r"\bdataset\b|\bcorpus\b|\bdata set\b|数据集|语料库", re.I)),
    ("negative_result", re.compile(r"negative result|does not work|fails to|no significant|负结果|未见显著", re.I)),
    ("replication", re.compile(r"\breplication\b|\breproducibility\b|\breplicate\b|复现|重复实验", re.I)),
    ("theory", re.compile(r"\btheorem\b|\bproof\b|\blemma\b|\bcorollary\b|\bbound\b.*\bproof\b|定理|证明", re.I)),
    ("empirical", re.compile(r"\bempirical\b|\bexperiment|实证|实验研究|user study|临床试验", re.I)),
)

_L4_RE = re.compile(r"\b(theorem|proof|lemma|corollary|convergence|variational|bayesian|manifold|topology|information.theoretic|regret bound|certified|causal inference)\b|定理|证明|收敛性", re.I)
_L3_RE = re.compile(r"\b(novel architecture|custom loss|gradient|optimization|transformer|attention|神经网络架构|优化)\b", re.I)
_L1_RE = re.compile(r"\b(survey|overview|tutorial|introduction|primer|beginner|getting started|explainer)\b|综述|入门|教程|概述", re.I)


def paper_type_of(title: str, text: str) -> str:
    """关键词判 paper_type（survey/benchmark/dataset/negative/replication/theory/empirical/methods）。"""
    blob = f"{title} {text}"
    for label, pat in _TYPE_RULES:
        if pat.search(blob):
            return label
    return "methods"


def difficulty_of(title: str, text: str, ptype: str) -> str:
    """L1 入门／L2 中级／L3 进阶／L4 前沿（与 ResearchScope 分级同标尺，规则自研）。"""
    blob = f"{title} {text}"
    if _L4_RE.search(blob):
        return "L4"
    if ptype == "survey" or _L1_RE.search(blob):
        return "L1"
    if _L3_RE.search(blob):
        return "L3"
    return "L2"


def _read_first(text: str, ptype: str, difficulty: str) -> float:
    """先读分 0-5：清晰度（结构词）＋奠基性（survey/基础概念词）＋可达性（难度低者高）。"""
    low = text.casefold()
    clarity_hits = sum(1 for w in ("we propose", "we present", "we introduce", "this paper", "in this work", "实验", "结果表明") if w in low)
    clarity = min(5.0, 1.5 + clarity_hits * 0.7)
    foundational = 5.0 if ptype == "survey" else (3.5 if re.search(r"\b(foundation|fundamental|classic|seminal|pioneering)\b|奠基|经典|开创", low) else 1.5)
    access = {"L1": 5.0, "L2": 4.0, "L3": 2.5, "L4": 1.0}.get(difficulty, 3.0)
    return round(0.4 * clarity + 0.35 * foundational + 0.25 * access, 2)


def _evidence_strength(row: dict[str, Any]) -> float | None:
    """证据强度子分 0-5：五维 evidence 字段均值映射（无五维数据则空，不猜）。"""
    vals = [row.get(k) for k in ("selection", "absorption", "freshness", "traceability")]
    vals = [float(v) for v in vals if isinstance(v, (int, float))]
    if not vals:
        return None
    return round(sum(vals) / len(vals) * 5.0, 2)


_ATTACHMENT_RE = re.compile(r"\.s\d{3}(?:/|$)|/fig-\d+|/suppl(?:ement|ementary)?\b|/additional[-_]?file|/review\d*(?:/|$)|/v\d+/review", re.I)


def is_attachment_row(row: dict[str, Any]) -> bool:
    """附件/图表/审稿页判据：URL 含 .sNNN 补充文件、/fig-N、suppl、additional file、
    或 Crossref 审稿附件（/vN/reviewN）。这类行不是论文本体，学术排序须降权。"""
    url = str((row or {}).get("url") or "")
    return bool(_ATTACHMENT_RE.search(url))


def annotate_profile_row(row: dict[str, Any]) -> dict[str, Any]:
    """给单行补画像字段（原地修改并返回）：venue/venue_rank/citations/citation_velocity/
    velocity_score/paper_type/difficulty_level/read_first_score/profile_score/profile_label。
    已有画像字段不覆盖（调用方重复调用幂等）。publication 实体外（trial 等）跳过。"""
    if not isinstance(row, dict) or row.get("entity_type") == "trial":
        return row
    if row.get("profile_score") is not None:
        return row
    title = str(row.get("title") or "")
    text = f"{title} {row.get('snippet') or row.get('abstract') or ''}"
    vp = venue_profile(row)
    cv = citation_velocity(row)
    ptype = paper_type_of(title, text)
    diff = difficulty_of(title, text, ptype)
    rfirst = _read_first(text, ptype, diff)
    evid = _evidence_strength(row)
    vscore = vp["venue_score"]
    vel = cv["velocity_score"]
    # profile_score：场所 35% + 引用速度 35% + 先读 30%（仅画像内比较；缺项按中位 2.0 计并明示缺项）
    parts = []
    parts.append((float(vscore) if vscore is not None else 2.0, 0.35))
    parts.append((float(vel) if vel is not None else 2.0, 0.35))
    parts.append((rfirst, 0.30))
    profile_score = round(sum(s * w for s, w in parts), 2)
    is_preprint = any(h in str(row.get("url") or "") for h in _PREPRINT_HOSTS) or (
        row.get("source_type") == "preprint")
    comp = {"venue": vscore, "velocity": vel, "read_first": rfirst, "evidence": evid}
    # 附件降权（方案甲）：补充文件/图表/审稿页不是论文本体，画像分打 3 折并明示，
    # 避免 .s001 类行凭题名词项分压过正文行（CRISPR 题实测第一名即 .s001）。
    row["is_attachment"] = is_attachment_row(row)
    if row["is_attachment"]:
        profile_score = round(profile_score * 0.3, 2)
        comp["attachment_penalty"] = 0.3
    row["venue"] = vp["venue"]
    row["venue_rank"] = vp["venue_rank"]
    row["venue_score"] = vscore
    row["citations"] = cv["citations"]
    row["citation_velocity"] = cv["citation_velocity"]
    row["velocity_score"] = vel
    row["citation_source"] = cv["citation_source"]
    row["paper_type"] = ptype
    row["difficulty_level"] = diff
    row["read_first_score"] = rfirst
    row["evidence_strength"] = evid
    row["profile_score"] = profile_score
    row["profile_components"] = comp
    row["is_preprint"] = is_preprint
    row["profile_label"] = _profile_label(row)
    return row


def _profile_label(row: dict[str, Any]) -> str:
    bits = []
    if row.get("is_attachment"):
        bits.append("附件")
    v = row.get("venue")
    rank = row.get("venue_rank")
    if v:
        bits.append(f"{v} {rank}".strip() if rank else v)
    if row.get("is_preprint") and not row.get("version_chain"):
        bits.append("预印本")
    elif row.get("venue") is None and not row.get("venue_rank"):
        bits.append("场所未分级")
    vel = row.get("citation_velocity")
    if vel is not None:
        bits.append(f"引用速度 {vel}/年")
    bits.append(f"{row.get('paper_type') or '?'}")
    bits.append(f"{row.get('difficulty_level') or '?'}")
    return " · ".join(bits)


def annotate_profile_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for r in rows:
        if isinstance(r, dict):
            annotate_profile_row(r)
    return rows


# ── 版本链合并（方案 A 核心）────────────────────────────────────────────────
def _title_key(title: str) -> str:
    s = unicodedata.normalize("NFKC", str(title or "")).casefold()
    s = re.sub(r"[^\w\s]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _published_rank(row: dict[str, Any]) -> int:
    """版本主条优先级：已发表同行评审(3) ＞ DOI 载体未分级(2) ＞ 预印本(1)。

    DOI 载体（doi.org 链接）本身已是正式发表的强信号，即使 venue 表外也应压过
    预印本——故 source=crossref/openalex 等元数据权威源给 3，任意 DOI 链接给 2。
    """
    if row.get("is_preprint") or row.get("source_type") == "preprint":
        return 1
    rank = str(row.get("venue_rank") or "")
    if rank in ("A*", "A", "B"):
        return 3
    if rank == "C":
        return 2
    src = str(row.get("source") or "")
    if src in ("crossref", "openalex", "dblp", "europepmc", "doi"):
        return 3
    if str(row.get("doi") or "") or "doi.org/" in str(row.get("url") or ""):
        return 2
    return 0


def merge_version_chains(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """按强标识符交集或规范标题相同合并同一工作的不同版本（预印本↔已发表版）。

    合并键：共享 arxiv_id/doi（经 identifier 规范化）或标题规范键完全相同（至少 12 字符）。
    主条取已发表版（_published_rank 高者），其余版本记入 version_chain（url/source/venue）
    并回填 always_seen 不增；主条缺 venue/citations 时从次条补齐（不覆盖已有）。
    返回 (合并后行, 合并掉的条数)。标题键合并要求 venue 或年份不互斥的保守条件：
    同标题但年份差 >3 年不合并（防同名不同作误并）。
    """
    try:
        from identifier import extract_identifiers_from_row
    except ImportError:
        extract_identifiers_from_row = None  # type: ignore
    indexed: list[dict[str, Any]] = []
    groups: list[list[int]] = []
    id_to_group: dict[str, int] = {}
    title_to_group: dict[str, int] = {}
    for idx, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        ids = extract_identifiers_from_row(row) if extract_identifiers_from_row else {}
        tk = _title_key(str(row.get("title") or ""))
        gid = None
        for f in ("arxiv_id", "doi"):
            v = ids.get(f)
            if v and f"{f}:{v}" in id_to_group:
                gid = id_to_group[f"{f}:{v}"]
                break
        if gid is None and len(tk) >= 12 and tk in title_to_group:
            cand = title_to_group[tk]
            ys = {_year_of(rows[i]) for i in groups[cand] if _year_of(rows[i])}
            y0 = _year_of(row)
            if y0 is None or not ys or all(abs(y0 - y) <= 3 for y in ys):
                gid = cand
        if gid is None:
            gid = len(groups)
            groups.append([])
        groups[gid].append(idx)
        for f, v in ids.items():
            id_to_group.setdefault(f"{f}:{v}", gid)
        if len(tk) >= 12:
            title_to_group.setdefault(tk, gid)
    if not groups:
        return rows, 0
    merged: list[dict[str, Any]] = []
    folded = 0
    used_positions = []
    for g in groups:
        if len(g) == 1:
            merged.append(rows[g[0]])
            used_positions.append(g[0])
            continue
        folded += len(g) - 1
        members = [rows[i] for i in g]
        main = max(members, key=lambda r: (_published_rank(r), float(r.get("profile_score") or 0), float(r.get("relevance_score") or 0)))
        chain = []
        for m in members:
            if m is main:
                continue
            chain.append({"url": m.get("url"), "source": m.get("source"),
                          "venue": m.get("venue"), "is_preprint": bool(m.get("is_preprint"))})
            # 保留次版本摘录：缺口抽取（方案 B）需要 limitation 原句，折叠不能丢正文线索
            snip = str(m.get("snippet") or m.get("abstract") or "").strip()
            if snip:
                main.setdefault("version_snippets", []).append(
                    {"url": m.get("url"), "title": m.get("title"), "snippet": snip[:600]})
            for f in ("venue", "venue_rank", "venue_score"):
                if not main.get(f) and m.get(f):
                    main[f] = m[f]
            if main.get("citations") in (None, 0) and m.get("citations") is not None:
                main["citations"] = m["citations"]
                main["citation_velocity"] = m.get("citation_velocity")
                main["velocity_score"] = m.get("velocity_score")
                main["citation_source"] = m.get("citation_source")
            if not main.get("journal") and m.get("journal"):
                main["journal"] = m["journal"]
        main["version_chain"] = chain
        main["version_count"] = len(members)
        main["profile_label"] = _profile_label(main) + f" · 含{len(members)}版本"
        merged.append(main)
        used_positions.append(g[members.index(main)])
    # 保持主条相对顺序（按其在合并组中的首次出现位置排序组内主条时已按组序；组序即首见序）
    return merged, folded


# ── 三层缺口（方案 B）──────────────────────────────────────────────────────
_EXPLICIT_GAP_RE = re.compile(
    r"(?:limitation|future work|open problem|open challenge|open question|remains to be|"
    r"yet to be|not addressed|unsolved|we leave|promising direction|further research|"
    r"does not handle|we cannot|cannot handle|fails to|struggles with|does not scale|"
    r"out of scope)[^.!?]{5,180}[.!?]",
    re.I,
)
_PATTERN_SIGNALS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("负结果/不显著", re.compile(r"negative result|no significant differ|does not improve|未见显著|无显著", re.I)),
    ("可复现性不足", re.compile(r"reproducib|not released|code.*not available|难以复现|未公开代码", re.I)),
    ("规模化困难", re.compile(r"does not scale|scalability|efficiency bottleneck|难以扩展|扩展性", re.I)),
    ("鲁棒性不足", re.compile(r"robustness|adversarial|brittle|鲁棒性|对抗", re.I)),
    ("泛化不足", re.compile(r"generaliz|out.of.distribution|domain shift|泛化|分布外", re.I)),
    ("数据可得性", re.compile(r"data scarcity|limited data|small dataset|数据稀缺|样本有限", re.I)),
)


def extract_gaps(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """三层缺口：explicit（原文 limitation 句，conf 0.8）／pattern（跨行反复信号，conf 按频次）
    ／starter（入门向探索建议，conf 0.5）。每条挂证据行（url/title）与原文摘录，禁无源缺口。

    输入行需带 snippet/abstract（或已 fetch 正文 summary）。输出按层内频次降序。
    """
    gaps: list[dict[str, Any]] = []
    # 展开版本附带摘录（version_snippets）：折叠版本保留的 limitation 句仍须入账
    expanded: list[dict[str, Any]] = []
    for r in rows:
        expanded.append(r)
        for vs in (r.get("version_snippets") or []):
            expanded.append({"title": vs.get("title"), "url": vs.get("url"), "snippet": vs.get("snippet")})
    rows = expanded
    # Layer 1：显式句
    seen_sents: set[str] = set()
    for r in rows:
        text = str(r.get("snippet") or r.get("abstract") or r.get("summary") or "")
        for m in _EXPLICIT_GAP_RE.findall(text):
            sent = re.sub(r"\s+", " ", m).strip()
            key = sent[:80].casefold()
            if key in seen_sents or len(sent) < 20:
                continue
            seen_sents.add(key)
            gaps.append({"layer": "explicit", "title": sent[:120], "confidence": 0.8,
                         "evidence": [{"url": r.get("url"), "title": r.get("title"), "excerpt": sent[:240]}],
                         "frequency": 1})
    # Layer 2：模式信号跨行计数（同一行只计一次）
    counts: Counter[str] = Counter()
    evid: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        text = f"{r.get('title') or ''} {r.get('snippet') or r.get('abstract') or ''}"
        for label, pat in _PATTERN_SIGNALS:
            if pat.search(text):
                counts[label] += 1
                evid.setdefault(label, []).append({"url": r.get("url"), "title": r.get("title")})
    for label, n in counts.most_common():
        if n >= 2:
            gaps.append({"layer": "pattern", "title": label, "confidence": round(min(0.9, 0.4 + 0.12 * n), 2),
                         "evidence": evid[label][:4], "frequency": n})
    # Layer 3：starter（公开可查方向：高频 pattern 的反面即切入点；无信号则诚实空）
    for label, n in counts.most_common(3):
        if n >= 2:
            gaps.append({"layer": "starter", "title": f"围绕「{label}」的入门复现/改进实验",
                         "confidence": 0.5, "evidence": evid[label][:2], "frequency": n})
    return gaps


# ── 专题分层（方案 B）──────────────────────────────────────────────────────
def build_topic_pack(rows: list[dict[str, Any]], *, top_n: int = 5) -> dict[str, Any]:
    """把学术结果集分层：starter（L1-L2 综述/教程）／core（主干方法）／frontier（L4 或近 12 个月）。
    每层按 read_first_score（starter）或 profile_score（core/frontier）排序并保留 profile 字段。
    非 publication 行与无画像行跳过（先 annotate 再调用）。"""
    # publication 判据：entity_type 显式 publication 或带强标识符/record_id publication 前缀；
    # 排除本机文件（local_files）与社交/通用网页行——分层包只收论文，网页噪声不入包
    _PUB_SOURCES = {"arxiv", "crossref", "openalex", "europepmc", "semantic_scholar",
                    "dblp", "doaj", "hal", "openaire", "cnii", "core", "hf_papers",
                    "openreview", "biorxiv", "medrxiv", "local_pubmed", "local_arxiv",
                    "local_crossref", "local_semantic_scholar"}
    def _is_pub(r: dict[str, Any]) -> bool:
        if r.get("entity_type") == "trial":
            return False
        if r.get("source") == "local_files":
            return False
        if r.get("entity_type") == "publication":
            return True
        if str(r.get("record_id") or "").startswith("publication:"):
            return True
        if r.get("source") in _PUB_SOURCES:
            return True
        return bool(r.get("doi") or r.get("pmid") or r.get("arxiv_id") or r.get("pmcid") or r.get("openalex_id"))
    pubs = [r for r in rows if isinstance(r, dict) and _is_pub(r) and r.get("profile_score") is not None]
    cur_year = _CURRENT_YEAR

    def _brief(r: dict[str, Any]) -> dict[str, Any]:
        return {"title": r.get("title"), "url": r.get("url"), "source": r.get("source"),
                "venue": r.get("venue"), "venue_rank": r.get("venue_rank"),
                "paper_type": r.get("paper_type"), "difficulty_level": r.get("difficulty_level"),
                "citations": r.get("citations"), "citation_velocity": r.get("citation_velocity"),
                "read_first_score": r.get("read_first_score"), "profile_score": r.get("profile_score"),
                "profile_label": r.get("profile_label"), "published_at": r.get("published_at")}

    starter_c = [r for r in pubs if r.get("difficulty_level") in ("L1", "L2") and r.get("paper_type") in ("survey", "benchmark")]
    frontier_c = [r for r in pubs if r.get("difficulty_level") == "L4" or ((_year_of(r) or 0) >= cur_year - 1)]
    starter_ids = {id(r) for r in starter_c}
    frontier_ids = {id(r) for r in frontier_c}
    core_c = [r for r in pubs if id(r) not in starter_ids | frontier_ids]
    starter = sorted(starter_c, key=lambda r: -float(r.get("read_first_score") or 0))[:top_n]
    frontier = sorted(frontier_c, key=lambda r: -float(r.get("profile_score") or 0))[:top_n]
    core = sorted(core_c, key=lambda r: -float(r.get("profile_score") or 0))[:top_n]
    return {
        "starter": [_brief(r) for r in starter],
        "core": [_brief(r) for r in core],
        "frontier": [_brief(r) for r in frontier],
        "counts": {"starter": len(starter_c), "core": len(core_c), "frontier": len(frontier_c), "total_publications": len(pubs)},
        "note": "分层按 paper_type/difficulty/年份确定性判定；阅读顺序（starter 按先读分）与证据分并列，勿混用。",
    }


# ── venue 投稿匹配（方案 B 轻量试点）────────────────────────────────────────
# venue 画像关键词（投稿匹配的比对面）：每个 venue 的领域词表。
# 会议缩写永远不会出现在稿件正文里——匹配只能用领域词对领域词。
_VENUE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "acl": ("natural language", "nlp", "language model", "machine translation", "parsing", "dialogue"),
    "emnlp": ("natural language", "nlp", "language model", "sentiment", "question answering"),
    "naacl": ("natural language", "nlp", "language model", "grammar"),
    "neurips": ("machine learning", "deep learning", "optimization", "theory", "probabilistic"),
    "icml": ("machine learning", "deep learning", "optimization", "reinforcement learning"),
    "iclr": ("representation learning", "deep learning", "generative", "reinforcement learning"),
    "cvpr": ("computer vision", "image", "object detection", "segmentation", "visual"),
    "iccv": ("computer vision", "image", "visual recognition"),
    "eccv": ("computer vision", "image", "visual"),
    "aaai": ("artificial intelligence", "reasoning", "planning", "multi-agent"),
    "ijcai": ("artificial intelligence", "reasoning", "planning"),
    "kdd": ("data mining", "recommendation", "knowledge discovery", "big data"),
    "sigir": ("information retrieval", "search", "ranking", "recommender"),
    "www": ("web", "social network", "online advertising", "web search"),
    "jmlr": ("machine learning theory", "statistical learning", "optimization"),
    "tmlr": ("machine learning", "technically sound", "replication"),
    "tacl": ("computational linguistics", "natural language", "language"),
    "tpami": ("pattern recognition", "computer vision", "image processing"),
    "ijcv": ("computer vision", "visual perception", "image"),
    "nature": ("breakthrough", "interdisciplinary", "broad significance"),
    "science": ("breakthrough", "interdisciplinary"),
    "pnas": ("interdisciplinary", "broad significance"),
}


def recommend_venues(text: str, *, top_n: int = 3) -> list[dict[str, Any]]:
    """轻量投稿匹配：稿件标题+摘要 对 venue 领域词表做命中计数排序。

    匹配面是 venue 领域词（非会议缩写）；无命中时诚实空（不硬推）。
    全程离线、零依赖；返回带 rank/score 与命中的领域词，供人核对。
    """
    low = str(text or "").casefold()
    if not low:
        return []
    scored = []
    for key, words in _VENUE_KEYWORDS.items():
        rank, score = _VENUE_TABLE.get(key, ("", None))
        if score is None:
            continue
        hits = [w for w in words if w in low]
        if hits:
            scored.append((len(hits), key, rank, score, hits))
    scored.sort(key=lambda t: (-t[0], -(t[3] or 0)))
    return [{"venue_key": k, "rank": r, "score": s, "hits": h} for _, k, r, s, h in scored[:top_n]]


PROFILE_VERSION = "argo-academic-profile-1"
