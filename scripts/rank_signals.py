#!/usr/bin/env python3
"""rank_signals.py — 相关性/完整性算子与 SEO 对抗信号（纯函数层）。"""
from __future__ import annotations
import math, os, re
from functools import lru_cache
from typing import Any
from urllib.parse import urlparse
try:
    from engine_env import get_env
except ImportError:  # pragma: no cover - 独立导入时的兜底
    def get_env(name):
        if isinstance(name, str): return os.environ.get(name)
        for n in name:
            v = os.environ.get(n)
            if v: return v
        return None
def _env_flag(name: str, default: bool = True) -> bool:
    try:
        from engine_env import env_flag
        return env_flag(name, default=default)
    except ImportError:
        v = os.environ.get(name)
        if v is None or not v.strip(): return default
        return v.strip().lower() not in ("0", "off", "no", "false", "disable", "disabled")
CJK_STOPCHARS: frozenset[str] = frozenset("的了是和与或在有为被把对从到就都也还很更最之其此这那一个" "个们我你他她它上下中里外前后时和及等所可能够会要" "怎幺么样如选哪个多少何呢吗吧啊哦呀嘛")
_WORD_RE = re.compile(r"[a-zA-Z0-9]+")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
@lru_cache(maxsize=1024)
def _units_frozen(low: str) -> tuple[str, ...]:
    units: list[str] = []
    for run in _CJK_RUN_RE.findall(low):
        kept = [ch for ch in run if ch not in CJK_STOPCHARS]
        if len(kept) == 1:
            units.append(kept[0])       # 单字残段：补一个单元，避免整段丢失
        else:
            units.extend(kept[i] + kept[i + 1] for i in range(len(kept) - 1))
    units.extend(_WORD_RE.findall(low)); return tuple(units)
def relevance_units(text: str) -> list[str]:
    """相关性比对单元（有序、含重复）：CJK 字符二元组 + 小写拉丁/数字词。"""
    return list(_units_frozen((text or "").lower()))
_LOW_SPECIFICITY_CHARS = frozenset("官方面格价推荐怎么选择多少最新实测指南教程对比分析报告规模市场评测网载招岗哪何用行全别样书字")
_LOW_SPECIFICITY_WORDS = frozenset({"best", "guide", "review", "reviews", "price", "pricing", "tutorial", "official", "vs", "comparison", "download", "free", "salary", "hiring", "cost"})
def _is_low_specificity_unit(u: str) -> bool:
    if u in _LOW_SPECIFICITY_WORDS: return True
    if u.isdigit() and len(u) == 4 and (u.startswith("19") or u.startswith("20")): return True
    if len(u) >= 2 and all(c in _LOW_SPECIFICITY_CHARS for c in u): return True
    return False
def _coverage(units: set[str], title: str, snippet: str) -> tuple[float, float]:
    if not units: return 0.0, 0.0
    t_units = set(relevance_units(title)); s_units = set(relevance_units(snippet)); anchors = {u for u in units if not _is_low_specificity_unit(u)}
    if not anchors or len(anchors) == len(units): t_cov = len(units & t_units) / len(units); s_cov = len(units & s_units) / len(units); return t_cov, s_cov
    w_anchor = 1.0; w_mod = 0.35; total_w = len(anchors) * w_anchor + (len(units) - len(anchors)) * w_mod
    def _calc(doc_set: set[str]) -> float:
        a_hits = len(anchors & doc_set); m_hits = len((units - anchors) & doc_set); cov = (a_hits * w_anchor + m_hits * w_mod) / total_w
        if a_hits == 0: cov *= 0.25
        return min(1.0, cov)
    return _calc(t_units), _calc(s_units)
def keyword_density(text: str, units: set[str], doc_units: list[str] | None = None) -> float:
    """查询词密度：命中单元数 / 文档单元总数（0-1）。"""
    if not units or not text: return 0.0
    if doc_units is None: doc_units = relevance_units(text)
    if not doc_units: return 0.0
    hits = sum(1 for u in doc_units if u in units); return hits / len(doc_units)
STUFFING_DENSITY_THRESHOLD = 0.22
STUFFING_DENSITY_FLOOR = 0.35
STUFFING_MIN_UNITS = 20
_KW_STREAM_MIN_SPACES = 2
def _looks_like_keyword_stream(snippet: str) -> bool:
    if not snippet: return False
    if re.search(r"[。，、！？；：,.!?;:]", snippet): return False
    return snippet.count(" ") + snippet.count("　") >= _KW_STREAM_MIN_SPACES
def stuffing_density_penalty(title: str, snippet: str, units: set[str]) -> float:
    """按整体关键词密度给堆砌折扣（≤1，只降不升）。"""
    if not units or not (title or snippet): return 1.0
    doc_units = relevance_units(title or "")
    if snippet: doc_units.extend(relevance_units(snippet))
    if len(doc_units) < STUFFING_MIN_UNITS: return 1.0
    if _looks_like_keyword_stream(snippet or ""): return 1.0
    density = keyword_density(title or snippet, units, doc_units)
    if density < STUFFING_DENSITY_THRESHOLD: return 1.0
    span = 0.60 - STUFFING_DENSITY_THRESHOLD; severity = min(1.0, (density - STUFFING_DENSITY_THRESHOLD) / span); return round(1.0 - (1.0 - STUFFING_DENSITY_FLOOR) * severity, 4)
def title_stuffing_penalty(title: str, units: set[str]) -> float:
    """标题堆砌惩罚：同一查询单元在标题里重复出现时的折扣系数。"""
    if not units or not title: return 1.0
    t_units_list = relevance_units(title)
    if not t_units_list: return 1.0
    hits = sum(1 for u in t_units_list if u in units)
    if hits <= len(units): return 1.0
    excess = hits / max(len(units), 1); return round(max(0.35, 1.0 - 0.30 * (excess - 1.0)), 4)
def _relevance_and_penalty(query_units: set[str], title: str, snippet: str) -> tuple[float, float]:
    """覆盖率分与堆砌惩罚一次算出：供 score_relevance 与 BM25 混合共用同一 penalty 实例。"""
    if not query_units: return 0.5, 1.0
    t_cov, s_cov = _coverage(query_units, title, snippet); raw = 0.65 * t_cov + 0.35 * s_cov
    penalty = min(title_stuffing_penalty(title, query_units), stuffing_density_penalty(title, snippet, query_units)); return round(min(1.0, raw * penalty), 4), penalty
def score_relevance(query_units: set[str], title: str, snippet: str) -> float:
    """相关性：查询单元在 title/snippet 的覆盖率 × 标题/密度堆砌惩罚。"""
    return _relevance_and_penalty(query_units, title, snippet)[0]
_BM25_K1 = 1.5
_BM25_B = 0.0
_BM25F_TITLE_WEIGHT = 3.0
_BM25F_SNIPPET_WEIGHT = 1.0
_BM25_DEFAULT_DOMAINS = frozenset({"academic", "medical"})
_BM25_LONG_QUERY_DOMAINS = frozenset({"tech", "docs", "code", "english_tech", "programming", "finance", "legal"})
_BM25_LONG_QUERY_MIN_UNITS = 4
def relevance_bm25_enabled(domain: str | None = None, *, query_units: set[str] | None = None) -> bool:
    """按域默认 + 环境变量覆盖：显式 =1/=0 优先；未设时 academic/medical 常开，tech/docs 长查询（>=4 单元）自启。"""
    try:
        raw = get_env("ARGO_RELEVANCE_BM25")
    except Exception:
        raw = os.environ.get("ARGO_RELEVANCE_BM25")
    if raw is not None and str(raw).strip() != "": return str(raw).strip().lower() not in ("0", "off", "no", "false", "disable", "disabled")
    dom = (domain or "general").strip().lower()
    if dom in _BM25_DEFAULT_DOMAINS: return True
    return dom in _BM25_LONG_QUERY_DOMAINS and query_units is not None and len(query_units) >= _BM25_LONG_QUERY_MIN_UNITS
def bm25_relevance_scores(query: str, docs: list[tuple[str, str]], *, query_units: set[str] | None = None) -> list[float]:
    """对一批文档算**零拷贝字段加权 BM25F 相关度**，归一化到 [0,1]。"""
    n_docs = len(docs)
    if n_docs == 0: return []
    units = query_units if query_units is not None else set(_units_frozen((query or "").lower()))
    if not units: return [0.0] * n_docs
    doc_tfs: list[dict[str, float]] = []
    doc_lens: list[float] = []
    df: dict[str, int] = {}
    for title, snippet in docs:
        t_units = _units_frozen((title or "").lower()); s_units = _units_frozen((snippet or "").lower()); dl = len(t_units) * _BM25F_TITLE_WEIGHT + len(s_units) * _BM25F_SNIPPET_WEIGHT; doc_lens.append(dl)
        tf: dict[str, float] = {}
        for u in t_units:
            if u in units: tf[u] = tf.get(u, 0.0) + _BM25F_TITLE_WEIGHT
        for u in s_units:
            if u in units: tf[u] = tf.get(u, 0.0) + _BM25F_SNIPPET_WEIGHT
        for u in tf: df[u] = df.get(u, 0) + 1
        doc_tfs.append(tf)
    avgdl = sum(doc_lens) / n_docs
    if avgdl <= 0 or not df: return [0.0] * n_docs
    idf = {u: math.log(1.0 + (n_docs - n + 0.5) / (n + 0.5)) for u, n in df.items()}
    raw: list[float] = []
    for tf, dl in zip(doc_tfs, doc_lens):
        if not tf: raw.append(0.0); continue
        score = 0.0; norm_base = _BM25_K1 * (1.0 - _BM25_B + _BM25_B * dl / avgdl)
        for u, f in tf.items():
            w = idf.get(u)
            if w: score += w * (f * (_BM25_K1 + 1.0)) / (f + norm_base)
        raw.append(score)
    peak = max(raw) if raw else 0.0
    if peak <= 0: return [0.0] * n_docs
    return [round(s / peak, 4) for s in raw]
def apply_bm25_relevance(query: str, docs: list[tuple[str, str]], *, query_units: set[str] | None = None, weight: float = 0.6) -> list[float]:
    """把 BM25F 分与覆盖率分混合；BM25 侧同受堆砌惩罚与 Anchor Gate 约束。"""
    q_units = set(query_units) if query_units is not None else set(_units_frozen((query or "").lower())); scored = [_relevance_and_penalty(q_units, t, s) for t, s in docs]; from_coverage = [c for c, _p in scored]
    if weight <= 0: return from_coverage
    bm = bm25_relevance_scores(query, docs, query_units=q_units)
    if not any(b > 0 for b in bm): return from_coverage
    w = max(0.0, min(1.0, weight)); anchors = {u for u in q_units if not _is_low_specificity_unit(u)}
    out: list[float] = []
    for (t, s), (c, pen), b in zip(docs, scored, bm):
        if b > 0:
            if anchors:
                t_u = _units_frozen((t or "").lower()); s_u = _units_frozen((s or "").lower())
                if not any(u in anchors for u in t_u) and not any(u in anchors for u in s_u): pen *= 0.25
            b *= pen
        out.append(round(min(1.0, (1.0 - w) * c + w * b), 4))
    return out
def ranking_relevance_scores(query: str, docs: list[tuple[str, str]], *, query_units: set[str] | None = None, domain: str = "general") -> list[float] | None:
    """精排相关性维度单一取值入口：BM25 关返回 None（回退覆盖率），"""
    q_units = query_units if query_units is not None else set(_units_frozen((query or "").lower()))
    base = apply_bm25_relevance(query, docs, query_units=q_units) if relevance_bm25_enabled(domain, query_units=q_units) else None
    from loop_rerank import maybe_refine_scores
    return maybe_refine_scores(query, docs, base, q_units, relevance_units, lambda qu, t, s: score_relevance(qu, t, s))
COMPLETENESS_IDEAL_TITLE_CHARS = (8, 40)
_STRUCTURE_MARK_RE = None
_TITLE_SEP_RE = None
def title_quality_term(title: str) -> float:
    """标题质量项（0.2-1.0）：长度规范度 × 分隔式堆砌惩罚。"""
    global _TITLE_SEP_RE
    t = (title or "").strip()
    if not t: return 0.0
    tlen = len(t); lo, hi = COMPLETENESS_IDEAL_TITLE_CHARS
    if tlen < lo: length_term = tlen / lo
    elif tlen <= hi: length_term = 1.0
    else:
        length_term = max(0.2, 1.0 - 0.2 * ((tlen - hi) / 10.0))
    if _TITLE_SEP_RE is None: _TITLE_SEP_RE = re.compile(r"[，,、|｜;；【】\[\]]")
    segs = len([s for s in _TITLE_SEP_RE.split(t) if s.strip()]); sep_term = 1.0 if segs <= 2 else max(0.5, 1.0 - 0.12 * (segs - 2)); return max(0.2, length_term * sep_term)
def score_completeness(title: str, snippet: str) -> float:
    """完整性：QSDM 式信息/噪声比（标题质量 + 实义密度 + 数字密度 + 结构）。"""
    global _STRUCTURE_MARK_RE
    if _STRUCTURE_MARK_RE is None: _STRUCTURE_MARK_RE = re.compile(r"(?:^|\n)\s*(?:\d+[.、)]|[一二三四五六七八九十][.、)]|[-*•])" r"|(?:是指|定义为|包括|分为|例如|比如|综上|因此|however|defined as|such as)", re.I)
    s = snippet or ""; title_term = title_quality_term(title); stripped = "".join(s.split())
    if not stripped: density_term = 0.0; digit_term = 0.0; struct_term = 0.0
    else:
        substantive = sum(1 for c in stripped if c.isalnum()); density_term = substantive / len(stripped); digits = sum(1 for c in stripped if c.isdigit()); dr = digits / len(stripped)
        if dr == 0:
            digit_term = 0.35          # 无数字：信息量偏低但不等于低质
        elif dr <= 0.15: digit_term = 1.0
        elif dr <= 0.30: digit_term = 0.7
        else:
            digit_term = 0.4
        struct_term = 1.0 if _STRUCTURE_MARK_RE.search(s) else 0.4
    return round(min(1.0, 0.35 * title_term + 0.30 * density_term + 0.20 * digit_term + 0.15 * struct_term), 4)
from collections import OrderedDict
_DOMAIN_PENALTY_CACHE: OrderedDict[tuple, dict[str, float]] = OrderedDict()
_DOMAIN_PENALTY_CACHE_MAX = 128
def domain_penalty_enabled() -> bool:
    """域级聚合惩罚开关：ARGO_DOMAIN_CONCENTRATION=0 关闭。"""
    return _env_flag("ARGO_DOMAIN_CONCENTRATION")
def host_of(url: str) -> str:
    """取规范化 host（www 折叠为裸域）。"""
    if not url: return ""
    try:
        host = urlparse(url).netloc.lower().split(":", 1)[0]
    except Exception:
        return ""
    return host[4:] if host.startswith("www.") else host
def domain_concentration_penalty(results: list[dict[str, Any]]) -> dict[str, float]:
    """按「同一域名的占比」给出惩罚系数（乘子 ≤1，只降不升）。"""
    if not results: return {}
    cache_key = tuple(str(r.get("url") or "") for r in results if isinstance(r, dict))
    if not cache_key: return {}
    cached = _DOMAIN_PENALTY_CACHE.get(cache_key)
    if cached is not None: _DOMAIN_PENALTY_CACHE.move_to_end(cache_key); return cached
    from collections import Counter
    counts: Counter = Counter()
    for url in cache_key:
        host = host_of(url)
        if host: counts[host] += 1
    total = sum(counts.values())
    if total < 3 or not counts:
        if len(_DOMAIN_PENALTY_CACHE) >= _DOMAIN_PENALTY_CACHE_MAX: _DOMAIN_PENALTY_CACHE.popitem(last=False)
        _DOMAIN_PENALTY_CACHE[cache_key] = {}; return {}
    if len(counts) == 1:
        if len(_DOMAIN_PENALTY_CACHE) >= _DOMAIN_PENALTY_CACHE_MAX: _DOMAIN_PENALTY_CACHE.popitem(last=False)
        _DOMAIN_PENALTY_CACHE[cache_key] = {}; return {}
    penalty: dict[str, float] = {}
    for host, n in counts.items():
        share = n / total
        if share <= 0.5: continue
        penalty[host] = round(1.0 - 0.25 * (share - 0.5) / 0.5, 4)
    if len(_DOMAIN_PENALTY_CACHE) >= _DOMAIN_PENALTY_CACHE_MAX: _DOMAIN_PENALTY_CACHE.popitem(last=False)
    _DOMAIN_PENALTY_CACHE[cache_key] = penalty; return penalty
_SCORE_FLOORS_CACHE: dict[str, dict[str, dict[str, float]]] | None = None
def cross_domain_homogeneity_enabled() -> bool:
    """跨域同质惩罚开关：ARGO_CROSS_DOMAIN_HOMOGENEITY=0 关闭。"""
    return _env_flag("ARGO_CROSS_DOMAIN_HOMOGENEITY")
def _result_content_sig(r: dict[str, Any]) -> str: parts = [str(r.get("title") or ""), str(r.get("snippet") or "")]; return " ".join(p for p in parts if p).strip()
def cross_domain_homogeneity_penalty(results: list[dict[str, Any]], similarity_threshold: float = 0.82, min_cluster: int = 3) -> dict[str, float]:
    """同质内容簇降权系数（按 url 索引，乘子 ∈ [0.45, 1.0]，要求 ≥2 个不同 host）。"""
    if not results: return {}
    try:
        similarity_threshold = float(similarity_threshold); min_cluster = int(min_cluster)
    except (TypeError, ValueError):
        return {}
    if not (0.0 < similarity_threshold <= 1.0) or min_cluster < 2: return {}
    try:
        from cache_similarity import _MINHASH_PERM, _signature
    except Exception:
        return {}
    rows: list[tuple[str, tuple[int, ...], str]] = []  # (host, minhash_sig, url)
    for r in results:
        if not isinstance(r, dict): continue
        host = host_of(r.get("url") or ""); sig_text = _result_content_sig(r)
        if not host or len(sig_text) < 40: continue
        mh = _signature(sig_text)
        if mh: rows.append((host, mh, str(r.get("url") or "")))
    n = len(rows)
    if n < min_cluster: return {}
    k = _MINHASH_PERM; min_hits = math.ceil(similarity_threshold * k - 1e-12); index_slots = max(1, min(k, k - min_hits + 1))
    buckets: list[dict[int, list[int]]] = [{} for _ in range(index_slots)]
    for idx, (_, mh, _) in enumerate(rows):
        for s in range(index_slots): buckets[s].setdefault(mh[s], []).append(idx)
    mates = [0] * n
    for i in range(n):
        host_i, mh_i, _ = rows[i]
        cands: set[int] = set()
        for s in range(index_slots):
            for j in buckets[s][mh_i[s]]:
                if j > i: cands.add(j)
        for j in cands:
            if rows[j][0] == host_i: continue
            mh_j = rows[j][1]
            if sum(1 for a, b in zip(mh_i, mh_j) if a == b) >= min_hits: mates[i] += 1; mates[j] += 1
    penalty: dict[str, float] = {}
    for i, (_, _, aurl) in enumerate(rows):
        if mates[i] + 1 < min_cluster: continue
        severity = min(1.0, (mates[i] + 1 - min_cluster) / float(max(min_cluster, 1))); penalty[aurl] = round(1.0 - 0.55 * severity, 4)
    return penalty
def combined_source_penalties(results: list[dict[str, Any]]) -> tuple[dict[str, float], dict[str, float]]:
    """两个来源侧惩罚的合取：返回 (按 host 的域级系数, 按 url 的跨域同质系数)。"""
    domain_pen: dict[str, float] = (domain_concentration_penalty(results) if domain_penalty_enabled() else {})
    cross_pen: dict[str, float] = (cross_domain_homogeneity_penalty(results) if cross_domain_homogeneity_enabled() else {})
    return domain_pen, cross_pen
def domain_score_floors() -> dict[str, dict[str, dict[str, float]]]:
    """域级源保底分（config.yaml 各域的 score_floors），进程内缓存。"""
    global _SCORE_FLOORS_CACHE
    if _SCORE_FLOORS_CACHE is None:
        try:
            from config import load_config
            floors: dict[str, dict[str, dict[str, float]]] = {}
            for d in (load_config().get("domains") or []):
                if isinstance(d, dict) and d.get("score_floors"): floors[d["name"]] = {str(src): dict(fl) for src, fl in d["score_floors"].items() if isinstance(fl, dict)}
            _SCORE_FLOORS_CACHE = floors
        except Exception:
            _SCORE_FLOORS_CACHE = {}
    return _SCORE_FLOORS_CACHE
def authority_level(authority_score: Any, upstream_authority: Any = None) -> int:
    """0-4 离散权威等级；上游原生 0-4 优先，-1/不可解析回退自有映射。"""
    if upstream_authority not in (None, ""):
        try:
            v = int(float(str(upstream_authority).strip()))
            if 0 <= v <= 4: return v
        except (TypeError, ValueError):
            pass  # 上游值不可解析（含 -1 未知）→ 走自有映射
    try:
        s = float(authority_score)
    except (TypeError, ValueError):
        return 0
    if s >= 0.85: return 4
    if s >= 0.7: return 3
    if s >= 0.5: return 2
    if s >= 0.3: return 1
    return 0
_RF_FUZZ: Any = None
_RF_TRIED = False
_SITE_SUFFIX_RE = None
def normalize_title_suffix(title: str) -> str:
    """剥掉结尾的站归属后缀（「X - 知乎」→「X」）；无后缀原样返回。"""
    global _SITE_SUFFIX_RE
    if not title: return title
    if _SITE_SUFFIX_RE is None:
        import re as _re
        _SITE_SUFFIX_RE = _re.compile(r"\s*[-_|·—–:：]\s*" r"(知乎|知乎专栏|百度百家号|腾讯新闻|网易|新浪|搜狐|头条|简书|CSDN|掘金|" r"博客园|oschina|开源中国|bilibili|哔哩哔哩|微信公众号|微信|微博|小红书|" r"豆瓣|贴吧|虎嗅|36氪|少数派)" r"[一-龥A-Za-z]{0,6}\s*$")
    return _SITE_SUFFIX_RE.sub("", title)
def _rf_token_set_ratio(a: str, b: str) -> float:
    global _RF_FUZZ, _RF_TRIED
    if not _RF_TRIED:
        _RF_TRIED = True
        try:
            from rapidfuzz import fuzz as _fuzz
            _RF_FUZZ = _fuzz.token_set_ratio
        except Exception:
            _RF_FUZZ = None
    if _RF_FUZZ is None: return -1.0
    try:
        return float(_RF_FUZZ(a, b)) / 100.0
    except Exception:
        return -1.0
def fuzzy_dedupe_config(band_lo: float = 0.55, threshold: float = 0.88) -> tuple[bool, float, float]:
    """一次解析模糊去重配置，供整个候选池复用，避免内层循环反复读环境文件。"""
    if not _env_flag("ARGO_DEDUP_FUZZY"): return False, band_lo, threshold
    try:
        band = float(get_env("ARGO_DEDUP_FUZZY_BAND") or band_lo); thr = float(get_env("ARGO_DEDUP_FUZZY_THR") or threshold)
    except (TypeError, ValueError):
        band, thr = band_lo, threshold
    return True, band, thr
def fuzzy_near_dup(sig_a: str, sig_b: str, minhash_sim: float, band_lo: float = 0.55, threshold: float = 0.88, *, config: tuple[bool, float, float] | None = None) -> bool:
    """近似命中带内的模糊近重复判定（minhash 未过阈值时的第二判据）。"""
    if not sig_a or not sig_b: return False
    enabled, band, thr = config if config is not None else fuzzy_dedupe_config(band_lo, threshold)
    if not enabled or not (band <= minhash_sim < thr): return False
    return _rf_token_set_ratio(sig_a, sig_b) >= thr
def upstream_score_boost(row: dict[str, Any]) -> float:
    """对显式带正数 upstream_score 的结果给微幅有界加权，无该字段时返回 0.0。"""
    us = row.get("upstream_score")
    if isinstance(us, (int, float)) and not isinstance(us, bool) and us > 0: return min(0.05, math.log10(float(us) + 1.0) * 0.015)
    return 0.0
