#!/usr/bin/env python3
"""recovery.py — 空结果错误恢复决策树（P0-002）"""
from __future__ import annotations
import json, re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional
from cjk_tokens import signal_tokens
import engine_states
from except_sets import OPT_IMPORT, STATE_BENIGN
_BACKENDS_DIR = Path(__file__).parent.parent / "backends"
_SYNONYMS_PATH = _BACKENDS_DIR / "query_synonyms_cn.json"
_STOPWORDS_CN = {"的", "了", "呢", "吧", "啊", "呀", "吗", "哦", "嘛", "些", "个", "请问", "怎么", "如何", "一下", "帮我", "我想", "想要", "关于", "有关", "求", "跪求", "谁知道", "有没有", "是不是"}
_STOPWORDS_EN = {"the", "a", "an", "of", "for", "to", "please", "how", "what"}
_TAIL_MODIFIERS = re.compile(r"(?:(?<![\w.\-/])\d{4}(?![\d.\-])年?(?:度)?|\b\d{1,2}月|" r"最新|最全|详细|完整|全面|(?<!\d)(?:2020|2021|2022|2023|2024|2025|2026)(?!\d)|" r"知乎|贴吧|论坛|大全|汇总|排行榜|一览|数据|报告|统计|分析|趋势)")
_ATOM_RE = re.compile(
    r"\b10\.\d{4,9}/[^\s\"'“”「」]+"                  # DOI
    r"|\bCVE-\d{4}-\d{4,}\b"                           # CVE 编号
    r"|\b(?:[A-Z]{2,6}/[A-Z]{1,3}|RFC|ISO|IEC|IEEE|GB|GJB|JIS|DIN|ASTM|ANSI|PEP|ECMA)"
    r"[ \t]?\d{2,6}(?:[.:\-]\d+)*"
    r"|\bv?\d+(?:\.\d+){1,3}\b"                        # 版本号、章节号
    r"|(?<!\d)\d{5,}(?!\d)"                             # 长数字代码（股票代码等）
)
_QUOTE_CHARS = re.compile(r'["\'“”‘’「」『』]')
_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]|[a-zA-Z0-9]+")
_EN_WORD = re.compile(r"\b[a-zA-Z]{3,}\b")
@dataclass
class RecoveryStep:
    """单个恢复尝试。"""
    level: str            # L1 / L2 / L3 / L4
    strategy: str         # relax / synonym / switch_engine / translate
    query: str
    engines: list[str]
    reason: str
@dataclass
class RecoveryResult:
    """恢复执行的最终结构化结论（写入顶层 recovery 字段）。"""
    triggered: bool = False
    recovered: bool = False
    level_used: str | None = None
    strategy_used: str | None = None
    steps_tried: list[dict[str, Any]] = field(default_factory=list)
    final_query: str | None = None
    note: str = ""
    def to_dict(self) -> dict[str, Any]: return {"triggered": self.triggered, "recovered": self.recovered, "level_used": self.level_used, "strategy_used": self.strategy_used, "steps_tried": self.steps_tried, "final_query": self.final_query, "note": self.note}
_synonyms_cache: dict[str, Any] | None = None
def _load_synonyms() -> dict[str, Any]:
    global _synonyms_cache
    if _synonyms_cache is not None: return _synonyms_cache
    if not _SYNONYMS_PATH.exists():
        _synonyms_cache = {"synonyms": {}, "en_to_cn": {}}
        return _synonyms_cache
    try:
        data = json.loads(_SYNONYMS_PATH.read_text(encoding="utf-8"))
        _synonyms_cache = {"synonyms": data.get("synonyms", {}), "en_to_cn": data.get("en_to_cn", {})}
    except (json.JSONDecodeError, OSError):
        _synonyms_cache = {"synonyms": {}, "en_to_cn": {}}
    return _synonyms_cache
def _relax_plain(segment: str) -> list[str]: seg = _TAIL_MODIFIERS.sub(" ", segment); seg = re.sub(r"(?<=\s)[年月](?=\s|$)|^([年月]\s+)", " ", seg); return [t for t in re.findall(r"[\u4e00-\u9fffA-Za-z0-9]+", seg) if t.lower() not in _STOPWORDS_EN and t not in _STOPWORDS_CN]
def relax_query(query: str) -> str:
    """L1：去引号 / 去停用词 / 去过长尾修饰与孤立年份时间词。"""
    q = _QUOTE_CHARS.sub(" ", query)
    kept: list[str] = []
    pos = 0
    for m in _ATOM_RE.finditer(q):
        kept.extend(_relax_plain(q[pos:m.start()]))
        kept.append(m.group(0)); pos = m.end()
    kept.extend(_relax_plain(q[pos:]))
    relaxed = " ".join(kept).strip(); return relaxed or re.sub(r"\s+", " ", q).strip() or query
_STRUCTURED_RELAX_ORDER: list[tuple[str, re.Pattern]] = [
    ("exclude", re.compile(r"(?<![A-Za-z0-9])\-\S+")),
    ("heat",    re.compile(r"(?:min_faves|min_retweets|min_replies|min_rt|min_followers):\d+")),
    ("media",   re.compile(r"filter:[A-Za-z]+")),
    ("lang",    re.compile(r"lang:[A-Za-z\-]+")),
    ("date",    re.compile(r"(?:since|until):\S+")),
    ("account", re.compile(r"(?:from|to|via|list|repo|site|subreddit|user|org|is|label|author|assignee|milestone|comments|in|points|file|extension|path|filename):\S+")),
    ("phrase",  re.compile(r'"[^"]+"')),
]
def structured_relax_steps(query: str, max_steps: int = 6) -> list[str]:
    """按结构化语法逐层放宽，返回「从最保留到最宽」的候选查询序列。"""
    if not query or not isinstance(query, str): return []
    steps: list[str] = []
    cur = query
    for _name, pat in _STRUCTURED_RELAX_ORDER:
        if not pat.search(cur): continue
        if _name == "phrase":
            relaxed = pat.sub(lambda m: m.group(0)[1:-1], cur)  # 去引号保留词
        else:
            relaxed = pat.sub(" ", cur)
        relaxed = re.sub(r"\s+", " ", relaxed).strip()
        if relaxed and relaxed != cur and relaxed != query: steps.append(relaxed); cur = relaxed
        if len(steps) >= max_steps: break
    return steps
def strip_structured(query: str) -> str:
    """剥掉平台结构化字段，只保留核心关键词（供语义/通用引擎使用）。"""
    if not query or not isinstance(query, str): return query
    cur = query
    for _name, pat in _STRUCTURED_RELAX_ORDER:
        if _name in ("exclude", "phrase"): continue
        if pat.search(cur): cur = pat.sub(" ", cur)
    cur = _QUOTE_CHARS.sub(" ", cur)  # 去引号保留词
    cur = re.sub(r"\s+", " ", cur).strip(); return cur or query
def synonym_expand(query: str) -> Optional[str]:
    """L2：将查询中命中的词替换为首个同义词。无命中返回 None。"""
    table = _load_synonyms()["synonyms"]
    for term, syns in table.items():
        if term in query and syns: return query.replace(term, syns[0])
    return None
try:
    from engine_policy import GENERAL_FREE_FALLBACK as _GENERAL_FREE_COMBO  # noqa: E402
except ImportError:
    _GENERAL_FREE_COMBO = ["anysearch", "duckduckgo", "local_bing", "local_baidu", "wikipedia"]
_RECOVERY_SAFE_FAMILIES = frozenset({"web_general", "knowledge"})
def _engine_family(name: str) -> str:
    try:
        from engine_families import family_of
        try:
            from config import get_engines
            spec = (get_engines() or {}).get(name)
        except Exception:
            spec = None
        return family_of(name, spec)
    except Exception:
        return "web_general"
def _recovery_engine_allowed(eng: str, tried_families: set[str]) -> bool: fam = _engine_family(eng); return fam in _RECOVERY_SAFE_FAMILIES or fam in tried_families
_HEALTH_BENIGN = STATE_BENIGN
_SPEC_LOAD_BENIGN: tuple[type[Exception], ...] = OPT_IMPORT + STATE_BENIGN
def order_candidates_by_health(candidates: list[str], breaker: Any = None) -> list[str]:
    """按熔断健康度过滤并重排候选：跳过不可调度源，将 suspected_stale 沉底。"""
    if breaker is None or not candidates: return list(candidates)
    healthy: list[str] = []
    stale: list[str] = []
    for eng in candidates:
        try:
            allowed = (breaker.is_dispatchable(eng) if hasattr(breaker, "is_dispatchable") else breaker.allow(eng)[0])
        except _HEALTH_BENIGN:
            allowed = True
        if not allowed: continue
        is_stale = False
        try:
            if hasattr(breaker, "status"): is_stale = bool((breaker.status(eng) or {}).get("suspected_stale"))
        except _HEALTH_BENIGN:
            is_stale = False
        (stale if is_stale else healthy).append(eng)
    return healthy + stale
def _filter_retryable_engines(engines: list[str], breaker: Any, mode: str) -> list[str]:
    if not engines: return []
    out: list[str] = []
    for eng in engines:
        try:
            from quota import get_quota_manager
            if not get_quota_manager().is_available(eng, mode=mode): continue
        except STATE_BENIGN:  # 侧信道：quota 不可读时不拦截（fail-open 保持原行为）
            pass
        try:
            allowed = (breaker.is_dispatchable(eng) if hasattr(breaker, "is_dispatchable") else breaker.allow(eng)[0]) if breaker is not None else True
        except _HEALTH_BENIGN:
            allowed = True
        if allowed: out.append(eng)
    return out
def _retryable_engines(engines: list[str], breaker: Any, mode: str) -> list[str]:
    if not engines: return engines
    return _filter_retryable_engines(engines, breaker=breaker, mode=mode) or list(engines)
def _dynamic_general_candidates(enabled: set[str] | None, mode: str, lang: str, score_fn: Any = None) -> list[str]:
    base = list(_GENERAL_FREE_COMBO)
    if not base: return []
    if enabled is None: return base
    pool = list(base)
    if enabled:
        try:
            from config import get_engines
            specs = get_engines() or {}
        except _SPEC_LOAD_BENIGN:
            specs = {}
        free_only = mode in ("fast", "budget")
        for eng in sorted(enabled):
            if eng in pool: continue
            spec = specs.get(eng) or {}
            if spec.get("explicit_only"): continue
            cost = str(spec.get("cost_tier") or "free").lower()
            if free_only and cost != "free": continue
            if not free_only and cost == "paid": continue
            if _engine_family(eng) == "web_general": pool.append(eng)
    try:
        from source_selection import rank_general_candidates
        ranked = rank_general_candidates(pool, enabled=enabled, mode=mode, lang=lang, score_fn=score_fn)
        if ranked: seen = set(ranked); return ranked + [e for e in pool if e not in seen]
    except _SPEC_LOAD_BENIGN:
        return pool
    return pool
def pick_alternative_engines(tried: list[str], engines_fallback: list[str] | None, enabled: set[str] | None = None, max_n: int = 2, mode: str = "auto", lang: str = "", breaker: Any = None, score_fn: Any = None) -> list[str]:
    """L3：挑选未尝试过的备选引擎。"""
    tried_set = set(tried); tried_families = {_engine_family(e) for e in tried}
    picks: list[str] = []
    def _try_add(eng: str) -> bool:
        if eng in tried_set or eng in picks: return False
        if enabled is not None and eng not in enabled: return False
        if not _recovery_engine_allowed(eng, tried_families): return False
        picks.append(eng); return len(picks) >= max_n
    if engines_fallback:
        explicit_general = [e for e in engines_fallback if _engine_family(e) == "web_general"]
        for eng in order_candidates_by_health(explicit_general, breaker=breaker):
            if _try_add(eng): return picks
    general_pool = order_candidates_by_health(_dynamic_general_candidates(enabled, mode=mode, lang=lang, score_fn=score_fn), breaker=breaker)
    for eng in general_pool:
        if _try_add(eng): return picks
    _same_fam: list[str] = list(engines_fallback or [])
    try:
        from engine_families import family_candidates
        for _fam in sorted(tried_families):  # set 迭代序不定，候选顺序必须确定
            for _e in family_candidates(_fam, "*", enabled=enabled, mode=mode):
                if _e not in _same_fam: _same_fam.append(_e)
    except Exception:
        pass
    for eng in order_candidates_by_health(_same_fam, breaker=breaker):
        if _engine_family(eng) in tried_families and _try_add(eng): return picks
    for eng in order_candidates_by_health(list(engines_fallback or []), breaker=breaker):
        if _try_add(eng): return picks
    return picks
_CROSS_LANG_ENGINES = ["anysearch", "local_bing", "wikipedia"]
_CN_BASELINE_ENGINES = ["local_bing", "anysearch", "bocha"]
_CROSS_LANG_SIGNAL = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af\u0400-\u04ff\u0e00-\u0e7f" r"\u0600-\u06ff\u0590-\u05ff\u0370-\u03ff\u0900-\u097f]")
def _is_non_latin_script(query: str) -> bool: return bool(_CROSS_LANG_SIGNAL.search(query))
def translate_heuristic(query: str) -> Optional[str]:
    """L4：从中文/日韩查询抽英文 token 组新查询；或用同义表做中→英映射。"""
    en_tokens = [w for w in _EN_WORD.findall(query)]
    mapped: list[str] = []
    table = _load_synonyms()["synonyms"]
    for term, syns in table.items():
        if term in query:
            for s in syns:
                if s.isascii(): mapped.append(s); break
    combined = []
    for t in en_tokens + mapped:
        if t not in combined: combined.append(t)
    if not combined: return None
    return " ".join(combined)
def cross_lang_query(query: str, primary_lang: str = "") -> tuple[Optional[str], str]:
    """跨语言回退：构造补搜查询与引擎组合。"""
    if not query: return None, ""
    non_latin = _is_non_latin_script(query)
    if primary_lang:
        if primary_lang in ("en", "latin") and not non_latin: return None, ""
        if primary_lang == "mixed" and not non_latin: return None, ""
    elif not non_latin: return None, ""
    return query, ",".join(_CROSS_LANG_ENGINES)
def baseline_cross_query(query: str, primary_lang: str = "", prefer: list[str] | None = None) -> tuple[Optional[str], str]:
    """中英基线补搜：英文主查询零结果时，若偏好含 zh，用中文源再试原文。"""
    if not query: return None, ""
    lang = primary_lang
    if not lang:
        try:
            from lang_detect import detect_language
            lang = detect_language(query)
        except ImportError:
            lang = "en"
    if lang not in ("en", "latin"): return None, ""
    if _is_non_latin_script(query): return None, ""
    prefs = prefer
    if prefs is None:
        try:
            from lang_pref import prefer_langs
            prefs = prefer_langs(query_lang=lang)
        except ImportError:
            prefs = ["zh", "en"]
    if "zh" not in (prefs or []): return None, ""
    return query, ",".join(_CN_BASELINE_ENGINES)
def build_recovery_plan(query: str, tried_engines: list[str], engines_fallback: list[str] | None = None, enabled: set[str] | None = None, mode: str = "auto", max_level: str | None = None, breaker: Any = None) -> list[RecoveryStep]:
    """构造有序恢复步骤（L1→L5）。"""
    steps: list[RecoveryStep] = []
    base_engines = list(tried_engines) or ["anysearch"]; primary_lang = ""
    try:
        from lang_detect import detect_language
        primary_lang = detect_language(query)
    except ImportError:
        pass
    prefer: list[str] = []
    try:
        from lang_pref import prefer_langs
        prefer = prefer_langs(query_lang=primary_lang)
    except ImportError:
        prefer = ["zh", "en"]
    _has_fallback = bool(engines_fallback) or len(tried_engines) > 1; relaxed = relax_query(query); structured_steps = [rq for rq in structured_relax_steps(query, max_steps=4) if rq != query]
    alt = pick_alternative_engines(tried_engines, engines_fallback, enabled, mode=mode, lang=primary_lang, breaker=breaker)
    if structured_steps:
        for rq in structured_steps: steps.append(RecoveryStep(level=engine_states.RECOVERY_LEVEL_L1, strategy="drop_syntax", query=rq, engines=base_engines, reason="结构化语法放宽（按「排除→热度→媒体→语言→日期→账号→短语」撤一类条件）"))
    elif alt: steps.append(RecoveryStep(level=engine_states.RECOVERY_LEVEL_L3, strategy="switch_engine", query=relaxed or query, engines=alt, reason=f"切换未试引擎: {','.join(alt)}"))
    if relaxed and relaxed != query and _has_fallback: steps.append(RecoveryStep(level=engine_states.RECOVERY_LEVEL_L1, strategy="relax", query=relaxed, engines=base_engines, reason="去停用词/引号/尾修饰后重试"))
    syn = synonym_expand(query)
    if syn and syn != query: steps.append(RecoveryStep(level=engine_states.RECOVERY_LEVEL_L2, strategy="synonym", query=syn, engines=base_engines, reason="同义词替换重试"))
    if structured_steps and alt: steps.append(RecoveryStep(level=engine_states.RECOVERY_LEVEL_L3, strategy="switch_engine", query=relaxed or query, engines=alt, reason=f"切换未试引擎: {','.join(alt)}"))
    if mode != "fast":
        cross_q, cross_engines = cross_lang_query(query, primary_lang=primary_lang)
        if cross_engines:
            cross_list = order_candidates_by_health(cross_engines.split(","), breaker=breaker) or cross_engines.split(",")
            steps.append(RecoveryStep(level=engine_states.RECOVERY_LEVEL_L4, strategy="cross_lang", query=cross_q or query, engines=cross_list, reason="跨语言回退：非英文主语言用通用源补搜"))
        base_q, base_engines_s = baseline_cross_query(query, primary_lang=primary_lang, prefer=prefer)
        if base_engines_s:
            eng_list = [e for e in base_engines_s.split(",") if enabled is None or e in enabled]; eng_list = order_candidates_by_health(eng_list, breaker=breaker)
            if not eng_list: eng_list = base_engines_s.split(",")
            steps.append(RecoveryStep(level=engine_states.RECOVERY_LEVEL_L4, strategy="baseline_zh", query=base_q or query, engines=eng_list, reason="中英基线：英文主查询零结果，偏好含 zh 时补中文源"))
        trans = translate_heuristic(query)
        if trans and trans.lower() != query.lower():
            trans_engines = pick_alternative_engines([], None, enabled, max_n=2, mode=mode, lang="en", breaker=breaker) or ["duckduckgo", "wikipedia"]
            steps.append(RecoveryStep(level=engine_states.RECOVERY_LEVEL_L4, strategy="translate", query=trans, engines=trans_engines, reason="中英互译启发式重试"))
    if mode == "fast": steps = [s for s in steps if s.level in engine_states.RECOVERY_FAST_LEVELS]
    if max_level:
        cut = engine_states.recovery_level_tier(max_level)
        if cut is None: return []
        filtered = [s for s in steps if (tier := engine_states.recovery_level_tier(s.level)) is not None and tier <= cut]
        if not filtered and cut >= 1 and alt: filtered = [RecoveryStep(level=engine_states.RECOVERY_LEVEL_L3, strategy="switch_engine", query=relaxed or query, engines=alt[:1], reason=f"低复杂度单源兜底: {alt[0]}")]
        steps = filtered
    filtered_pairs = [(_step, _filter_retryable_engines(_step.engines, breaker=breaker, mode=mode)) for _step in steps]; has_healthy_primary = any(alive and _step.level != engine_states.RECOVERY_LEVEL_L4 for _step, alive in filtered_pairs)
    if has_healthy_primary:
        out_steps: list[RecoveryStep] = []
        for _step, alive in filtered_pairs:
            if alive: _step.engines = alive; out_steps.append(_step)
        return out_steps
    for _step, alive in filtered_pairs: _step.engines = alive or list(_step.engines)
    if steps: return steps
    # 甲：自动封顶（max_level 为 L1 以上）或健康过滤把计划清空时，给一条已试引擎
    # 放宽查询的最小兜底，不再以「无可用恢复策略」直接放弃（与全失败 fail-open
    # 原表同口径）。显式 L0「不生成任何放宽步骤」的 fail-closed 意图（test_p0_v25
    # 锁定）不得被兜底绕过：仅当封顶 tier ≥ L1（0）时生效。
    if max_level and (engine_states.recovery_level_tier(max_level) or 0) < 0: return []
    fb_engines = _retryable_engines(base_engines, breaker=breaker, mode=mode)
    return [RecoveryStep(level=engine_states.RECOVERY_LEVEL_L1, strategy="relax", query=relaxed or query, engines=fb_engines, reason=f"空计划兜底: 已试引擎放宽查询（{','.join(fb_engines[:3])}）")]
_REC_SIGNAL_STOP = {"the", "a", "an", "of", "for", "to", "in", "on", "at", "is", "are", "was", "were", "how", "what", "which", "when", "where", "whom", "whose", "why", "who", "and", "or", "with", "from", "that", "this", "year", "years", "founded", "founding", "headquarters", "please", "latest", "about", "请问", "怎么", "如何", "关于", "有关", "年份", "时间", "成立", "创办", "创立", "总部", "职能", "简介", "最新", "详细"}
def _result_has_query_signal(query: str, item: dict[str, Any]) -> bool:
    if not query or not isinstance(item, dict): return False
    blob = f"{item.get('title', '')} {item.get('snippet', '')} {item.get('url', '')}".lower()
    if not blob.strip(): return False
    keys = signal_tokens(query, stop=_REC_SIGNAL_STOP)
    if not keys:
        return True  # 无可用信号时不拦
    return any(k in blob for k in keys)
def run_recovery(query: str, tried_engines: list[str], executor: Callable[[str, list[str]], list[dict[str, Any]]], engines_fallback: list[str] | None = None, enabled: set[str] | None = None, mode: str = "auto", max_level: str | None = None, breaker: Any = None) -> tuple[list[dict[str, Any]], RecoveryResult]:
    """执行恢复决策树，返回 (结果列表, 结构化 RecoveryResult)。"""
    result = RecoveryResult(triggered=True, final_query=query); plan = build_recovery_plan(query, tried_engines, engines_fallback, enabled, mode, max_level=max_level, breaker=breaker)
    if not plan: result.note = "无可用恢复策略"; return [], result
    for step in plan:
        try:
            hits = executor(step.query, step.engines)
        except Exception as e:  # 显式记录执行异常，不静默
            result.steps_tried.append({"level": step.level, "strategy": step.strategy, "query": step.query, "engines": step.engines, "outcome": f"executor-error: {type(e).__name__}"})
            continue
        goods = [r for r in (hits or []) if isinstance(r, dict) and "error" not in r and _result_has_query_signal(step.query, r)]
        result.steps_tried.append({"level": step.level, "strategy": step.strategy, "query": step.query, "engines": step.engines, "outcome": f"{len(goods)} results"})
        if goods: result.recovered = True; result.level_used = step.level; result.strategy_used = step.strategy; result.final_query = step.query; result.note = f"经 {step.level}/{step.strategy} 恢复成功"; return goods, result
    result.note = "所有恢复策略均无结果"; return [], result
if __name__ == "__main__":
    import sys
    tests = sys.argv[1:] if len(sys.argv) > 1 else ['"贵州茅台" 2025 最新财报 详细', "英伟达 财报 请问怎么看", "React 教程 入门"]
    for q in tests:
        print(f"原始: {q}")
        print(f"  L1 放宽: {relax_query(q)}")
        print(f"  L2 同义: {synonym_expand(q)}")
        print(f"  L4 译词: {translate_heuristic(q)}")
        plan = build_recovery_plan(q, ["anysearch"], ["duckduckgo", "wikipedia"], mode="auto")
        for s in plan: print(f"  [{s.level}] {s.strategy}: q='{s.query}' engines={s.engines}")
        print("-" * 60)
