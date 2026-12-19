#!/usr/bin/env python3
"""academic_pipeline.py — 学术专用管线（方案乙）：源池收窄、实体隔离、MeSH 前置、相关性单义。

与通用管线的边界（奥卡姆剃刀第一刀）：--intent academic / --academic-deep 显式
触发时，本模块接管选源与后处理头，通用域、语言合并、geo 与通用种子一律不参与；
未命中学术域时只给诚实回退（仍走学术源池），绝不静默回落 general_search——
基线实测 `--academic-deep` 落 `domain=general_search` 混入 yuanbao 等通用源，
是意图层装饰的实锤，本模块即为堵此口。

MECE 四格在本模块的落点：
- 论文发现：publication 源池检索 + 强 ID 去重 + 相关性单义排序；
- 论文核验：见 verdict.py（四态），本模块只透传 sources 账；
- 试验发现：clinicaltrials_gov 台账（独立实体，不与论文按题名合并）；
- 试验核验：解析走 identifier NCT 路径（纯标识符已拦截），主题检索禁生成论文引用。

相关性单义（第一性原理）：学术行只输出 relevance_score（题名 5 档规则）与
ranking_reasons；通用融合分 score 保持原样供管线内部排序，但不得冒充证据质量——
对外以 relevance_score 为唯一「相关」口径，证据质量仍归 evidence 命令二维判定。
"""
from __future__ import annotations

import re
from typing import Any

# 论文默认源池：与 Nature 默认五源同构 + Argo 学术长尾（显式可选不删源）。
# 顺序即预算窗位次：前两位保 Crossref/OpenAlex（元数据权威），其余按深度档触达。
PUBLICATION_SOURCES: tuple[str, ...] = (
    "crossref", "openalex", "europepmc", "arxiv", "semantic_scholar",
    "local_pubmed", "core", "dblp", "doaj", "hal", "openaire", "cnii", "hf_papers", "openreview", "biorxiv",
)
TRIAL_SOURCES: tuple[str, ...] = ("clinicaltrials",)

# 试验意图信号：命中即走 trial 台账（与论文发现物理隔离）
_TRIAL_RE = re.compile(
    r"(clinical\s*trial|临床试验|在研试验|试验注册|NCT\d{8}|招募|入组|申办方|sponsor"
    r"|phase\s*[0-4]\b.*(?:trial|study|试验|研究)|(?:试验|研究).{0,12}phase\s*[0-4])",
    re.I,
)

_CJK_RE = re.compile(r"[一-鿿぀-ヿ가-힯]")
_LATIN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_+\-]*|\d+(?:\.\d+)+")


def entity_type_for_query(query: str) -> str:
    """按试验信号分实体；其余默认 publication。纯 NCT 已被 identifier 快路径拦截，
    本函数只服务主题检索的实体分流。"""
    return "trial" if _TRIAL_RE.search(query or "") else "publication"


def analyze_query(query: str) -> dict[str, Any]:
    """查询分析（MeSH 前置判据）：含 CJK 且有拉丁词残片时 mesh_required=true。

    与 Nature 同理但自研：中文整句直搜英文源必然落空，必须先核 MeSH 或扩英文式；
    无拉丁残片的纯中文_query同样 mesh_required（无词可扩），由 academic_query_hint
    给出「先核词」提示（本模块不假装已翻译）。
    """
    text = str(query or "")
    cjk_terms = sorted(set(_CJK_RE.findall(text)))
    latin_terms = list(dict.fromkeys(t.casefold() for t in _LATIN_RE.findall(text)))
    contains_cjk = bool(cjk_terms)
    return {
        "contains_cjk": contains_cjk,
        "latin_terms": latin_terms,
        "mesh_required": contains_cjk,
        "entity_type": entity_type_for_query(text),
    }


def english_expansion_for_query(query: str) -> str:
    """中文课题 → 英文检索式（离线同义词表推导，供学术源池补召）。

    机制：先查 backends/query_synonyms_cn.json 的中英对照；表外中文段落
    无法翻译则原样保留（不假装已翻译）——补召仍以原查询为主路，英文式为
    增量路，由 variant_recall 在学术源池内补跑。无表命中时返回空串，
    调用方据此判定「中文直搜零召回是否可由扩词挽救」并在头中明示。
    """
    text = str(query or "")
    if not text:
        return ""
    try:
        import json as _json
        from pathlib import Path as _Path
        _p = _Path(__file__).resolve().parent.parent / "backends" / "query_synonyms_cn.json"
        _data = _json.loads(_p.read_text(encoding="utf-8")) if _p.exists() else {}
        _syn = _data.get("synonyms") or {}
    except (OSError, ValueError, AttributeError) as _e:
        import logging as _lg
        _lg.getLogger("unified_search.academic").debug(f"同义词表读取跳过: {type(_e).__name__}")
        _syn = {}
    out = text
    # 长词优先替换，避免短词先把长词吃掉（如「人工智能」先于「生成式人工智能」）
    for cn in sorted(_syn.keys(), key=len, reverse=True):
        if cn in out:
            en_list = [v for v in (_syn.get(cn) or []) if re.search(r"[A-Za-z]", str(v))]
            if en_list:
                out = out.replace(cn, str(en_list[0]))
    # 内置高频医学课题映射（与 lookup_mesh_hint 同表，保一致）
    _builtin = {
        "生成式人工智能": "Generative Artificial Intelligence",
        "生成式AI": "Generative Artificial Intelligence",
        "人工智能": "Artificial Intelligence",
        "医学教育": "Education Medical",
        "临床试验": "Clinical Trials",
    }
    for cn in sorted(_builtin.keys(), key=len, reverse=True):
        if cn in out and cn not in _syn:
            out = out.replace(cn, _builtin[cn])
    # 残余中文（无表项）保留原样：若全无英文词增益返回空，避免无效重复查询
    if out == text:
        return ""
    return re.sub(r"\s+", " ", out).strip()


def lookup_mesh_hint(query: str) -> dict[str, Any]:
    """MeSH 前置的离线提示（不联网）：给调用方已核词或未核词的诚实状态。

    真核词需 NCBI API（见下方 lookup_mesh_online）；离线路径只做术语表命中
    （query_synonyms_cn + 内置医学映射），命中即回候选词，未命中明示未核，
    禁止把「同义词表命中」冒充「MeSH 官方核词」。
    """
    analysis = analyze_query(query)
    if not analysis["mesh_required"]:
        return {"checked": False, "reason": "query_no_cjk", "mesh_terms": [], "query_analysis": analysis}
    # 内置最小医学映射（生成式 AI 医学教育等高频中文课题形态）；表外不编造
    builtin = {
        "生成式人工智能": ["Generative Artificial Intelligence"],
        "生成式AI": ["Generative Artificial Intelligence"],
        "生成式 ai": ["Generative Artificial Intelligence"],
        "人工智能": ["Artificial Intelligence"],
        "医学教育": ["Education, Medical"],
        "临床试验": ["Clinical Trials as Topic"],
    }
    text = str(query or "")
    low = text.casefold()
    hits: list[str] = []
    for cn, en_list in builtin.items():
        if cn.casefold() in low:
            hits.extend(en_list)
    return {
        "checked": bool(hits),
        "source": "builtin_hint" if hits else "none",
        "mesh_terms": list(dict.fromkeys(hits)),
        "query_analysis": analysis,
        "note": "" if hits else "中英术语表未命中：需先核 MeSH 官方词或人工扩英文式，中文整句直搜英文源召回不可靠",
    }


def lookup_mesh_online(term: str, *, timeout: float = 10.0) -> list[dict[str, str]]:
    """NCBI MeSH 在线核词（真核验路径）：MeSH Lookup API 返回官方主题词与 ID。

    网络失败抛异常由调用方降级为离线提示，禁把失败解释为「无此主题词」。
    """
    import urllib.parse
    import urllib.request
    from engines_base import http_open
    url = ("https://id.nlm.nih.gov/mesh/lookup/descriptor"
           f"?label={urllib.parse.quote(term)}&match=contains&limit=10&format=json")
    req = urllib.request.Request(url, headers={"User-Agent": "argo-academic/1.0 (+https://github.com/taxueseek/argo)", "Accept": "application/json"})
    with http_open(req, timeout=timeout, engine="mesh") as resp:
        import json as _json
        data = _json.loads(resp.read().decode("utf-8", errors="replace"))
    out: list[dict[str, str]] = []
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                out.append({"label": str(item.get("label") or ""), "id": str(item.get("@id") or item.get("id") or "")})
    return out


def narrow_academic_combo(combo: list[str], enabled: set[str], *, entity_type: str = "publication", explicit_engines: list[str] | None = None) -> list[str]:
    """把任意 combo 收窄到学术源池（论文池或试验台账）。

    - explicit_engines 非空（用户显式 --engine）：原样返回（显式指定优先，不收窄）。
    - trial：只留 clinicaltrials（缺席时返回空，由上层报缺口，不补通用源冒充）。
    - publication：默认源池顺序 ∩ enabled，与入参 combo 交集优先（域内成员保位次），
      通用源（web_general 族）一律剔除；池子全缺席时回退入参中学术族成员。
    """
    if explicit_engines:
        return [e for e in explicit_engines if e in enabled] or list(explicit_engines)
    if entity_type == "trial":
        return [e for e in TRIAL_SOURCES if e in enabled]
    pool = [e for e in PUBLICATION_SOURCES if e in enabled]
    in_pool = [e for e in combo if e in set(pool)]
    ordered = in_pool + [e for e in pool if e not in in_pool]
    if ordered:
        return ordered
    # 池全缺席（引擎注册异常）：退回入参学术族成员，仍禁通用源冒充学术
    try:
        from engine_families import family_of
        from config import get_engines
        specs = get_engines() or {}
        academic = [e for e in combo if family_of(e, specs.get(e)) == "academic" and e in enabled]
        if academic:
            return academic
    except (ImportError, OSError, ValueError, TypeError, AttributeError) as _e:
        import logging as _lg
        _lg.getLogger("unified_search.academic").debug(f"学术族回退跳过: {type(_e).__name__}")
    return []


def relevance_score_row(row: dict[str, Any], query: str) -> tuple[float, list[str]]:
    """学术相关性单义打分（版本化规则，与融合分分离）：题名命中 5、摘要 2、主题词 1、
    整短语题名命中 +3、强标识符精确命中 +100。只测检索相关，不测证据质量。

    中文课题经英文扩式补召时行文本为英文——此时除原查询词外并入扩式词
    （english_expansion_for_query 推导结果）一并打分，否则英文行恒 0 分被
    误排末位（实测）；原查询词仍主路计分，扩式词记 expanded: 前缀可审计。
    """
    text = str(query or "").strip()
    folded = text.casefold()
    title = str(row.get("title") or "").casefold()
    abstract = str(row.get("snippet") or row.get("abstract") or "").casefold()
    subjects = " ".join(str(row.get(f) or "") for f in ("tags", "categories", "subjects")).casefold()
    score = 0.0
    reasons: list[str] = []
    # 拉丁词逐词；中文按双字切（与 Nature 同理：无分词器时双字是召回下限）
    terms: list[str] = []
    for tok in _LATIN_RE.findall(text):
        t = tok.casefold()
        if t not in terms:
            terms.append(t)
    cjk_runs = re.findall(r"[一-鿿]+", text)
    for run in cjk_runs:
        if len(run) == 1:
            if run not in terms:
                terms.append(run)
        else:
            for i in range(len(run) - 1):
                bg = run[i:i + 2]
                if bg not in terms:
                    terms.append(bg)
    for term in terms:
        if term and term in title:
            score += 5.0; reasons.append(f"title:{term}")
        elif term and term in abstract:
            score += 2.0; reasons.append(f"abstract:{term}")
        elif term and term in subjects:
            score += 1.0; reasons.append(f"subject:{term}")
    if folded and folded in title:
        score += 3.0; reasons.append("title:exact phrase")
    # 扩式词并计（中文原查询在英文行上恒低分时的补正；英文原查询时扩式为空自动跳过）
    _en_terms = [t.casefold() for t in _LATIN_RE.findall(english_expansion_for_query(text))]
    for term in dict.fromkeys(_en_terms):
        if term in terms:
            continue
        if term and term in title:
            score += 5.0; reasons.append(f"title-expanded:{term}")
        elif term and term in abstract:
            score += 2.0; reasons.append(f"abstract-expanded:{term}")
        elif term and term in subjects:
            score += 1.0; reasons.append(f"subject-expanded:{term}")
    try:
        from identifier import extract_identifiers_from_row
        ids = extract_identifiers_from_row(row)
        if folded and folded in set(ids.values()):
            score += 100.0; reasons.append("identifier:exact match")
    except ImportError:
        pass
    return score, reasons


# 相关性规则版本（改规则必须改版本，跨次可比对前提）
RELEVANCE_SCORE_VERSION = "argo-academic-relevance-1"


def annotate_academic_rows(rows: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """给学术行打相关性分（单义）与稳定 record_id；不改动原 score（融合分）。

    排序由调用方按 relevance_score 稳定排序（record_id 破平局）；本函数只标注。
    """
    try:
        from identifier import stable_record_id
    except ImportError:
        stable_record_id = None  # type: ignore[assignment]
    for row in rows:
        if not isinstance(row, dict):
            continue
        score, reasons = relevance_score_row(row, query)
        row["relevance_score"] = score
        row["ranking_reasons"] = reasons
        row["score_version"] = RELEVANCE_SCORE_VERSION
        if stable_record_id is not None and not row.get("record_id"):
            row["record_id"] = stable_record_id(row)
    return rows
