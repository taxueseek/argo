#!/usr/bin/env python3
"""search_rank.py — 排序、去重与融合后处理（纯函数层）。"""
from __future__ import annotations
import json, os, re, time
from typing import Any
import engine_states  # 状态词表唯一真源（2026-11-09 收口）
from engine_env import env_flag, get_env
from url_canon import canonical_url as _canonical_url_impl
from except_sets import IO_BENIGN, SHAPE_BENIGN  # 收窄词汇表（2026-11-13 裸吞收口）
_QUERY_SIMILARITY = None
def _resolve_query_similarity():
    global _QUERY_SIMILARITY
    if _QUERY_SIMILARITY is None:
        try:
            from cache import query_similarity as _fn
        except ImportError:
            return None
        _QUERY_SIMILARITY = _fn
    return _QUERY_SIMILARITY
from rank_signals import (  # noqa: E402,F401
    CJK_STOPCHARS as _CJK_STOPCHARS,
    combined_source_penalties as _combined_source_penalties,
    cross_domain_homogeneity_enabled as _cross_domain_homogeneity_enabled,
    cross_domain_homogeneity_penalty as _cross_domain_homogeneity_penalty,
    domain_concentration_penalty as _domain_concentration_penalty,
    domain_penalty_enabled as _domain_penalty_enabled,
    authority_level,
    domain_score_floors as _domain_score_floors,
    fuzzy_near_dup,
    fuzzy_dedupe_config,
    normalize_title_suffix,
    host_of as _host_of,
    ranking_relevance_scores as _ranking_relevance_scores,
    relevance_units as _relevance_units,
    score_completeness as _score_completeness,
    score_relevance as _score_relevance,
    title_stuffing_penalty as _title_stuffing_penalty,
    upstream_score_boost as _upstream_score_boost,
)
_CJK_OR_WORD = None
def _canonical_url(url: str) -> str: return _canonical_url_impl(url)
_ENGINE_FUSION_WEIGHTS: dict[str, float] = {
    "wikipedia": 1.4, "wikidata": 1.4, "zh_wikipedia": 1.4, "baidu_baike": 1.3,
    "arxiv": 1.3, "openalex": 1.3, "crossref": 1.3, "semantic_scholar": 1.3,
    "dblp": 1.3, "europepmc": 1.3, "pubmed": 1.3, "google_scholar": 1.3,
    "pubchem": 1.3, "uniprot": 1.3, "rcsb_pdb": 1.3,
    "github": 1.2, "pypi": 1.2, "npm": 1.2, "crates": 1.2, "mdn": 1.2,
    "stackoverflow": 1.1, "imdb": 1.2, "thesportsdb": 1.2, "itunes": 1.2,
    "finviz": 1.2, "sina_quote": 1.2, "tencent_quote": 1.2, "eastmoney": 1.2,
    "fred": 1.3, "worldbank": 1.3, "nbs_stats": 1.3, "eurostat": 1.3, "fx_rate": 1.2, "frankfurter": 1.2,
    "core": 1.3, "openreview": 1.3, "zenodo": 1.2, "datacite": 1.2,
    "sec_edgar": 1.3, "federal_register": 1.3, "eu_opendata": 1.3,
    "egov_law": 1.3, "openstd": 1.3, "who_gho": 1.3, "usgs": 1.3, "nasa_cmr": 1.3,
    "dshopen": 1.2, "deepseek1024": 1.2, "dsh_hub": 1.15,  # DSH 插件目录三源（答案型；理由见 config.yaml dsh_plugin_search.score_floors）
    "duckduckgo": 1.0, "local_bing": 1.0, "local_duckduckgo": 1.0,
    "local_google": 1.0, "anysearch": 1.05, "byted": 1.1, "bocha": 1.0,
    "bocha_ai": 1.3,  # 垂直结构化模态卡（实时值）
    "brave": 1.0, "uapi": 1.0, "local_search": 1.0, "octen": 1.0,
    "gdelt": 1.0, "opencorporates": 1.2, "google_patents": 1.2,
    "twitter": 0.7, "reddit": 0.7, "xiaohongshu": 0.7, "bilibili": 0.7,
    "weibo": 0.7, "v2ex": 0.8, "zhihu": 0.8, "hackernews": 0.8, "zhihu_hot": 0.8,
    "baidu_hot": 0.8, "toutiao_hot": 0.8, "bilibili_hot": 0.8,
}
_rel_factor_cache: dict[str, tuple[float, float]] = {}
_REL_FACTOR_TTL = 30.0
_MAX_CACHE_SIZE = 256
def _evict_cache(cache: dict, now: float) -> None:
    if len(cache) < _MAX_CACHE_SIZE: return
    expired = [k for k, v in cache.items() if v[1] <= now]
    for k in expired: del cache[k]
    if len(cache) >= _MAX_CACHE_SIZE:
        sorted_keys = sorted(cache.keys(), key=lambda k: cache[k][1])
        for k in sorted_keys[:len(cache) - _MAX_CACHE_SIZE + 1]: del cache[k]
_weight_cache: dict[tuple[str, str], tuple[float, float]] = {}
def _single_reliability(engine: str) -> float:
    now = time.time(); cached = _rel_factor_cache.get(engine)
    if cached and cached[1] > now: return cached[0]
    factor = 1.0
    try:
        from circuit_breaker import get_breaker
        st = get_breaker().status(engine); state = st.get("state")
        if state == engine_states.BREAKER_DISABLED: factor = 0.5
        elif state == engine_states.BREAKER_OPEN: factor = 0.7
        elif state == engine_states.BREAKER_HALF_OPEN:  # 半开探测中：轻降权
            factor = 0.85
        failures = int(st.get("failures") or 0)
        if failures >= 5: factor = min(factor, 0.8)
        if st.get("suspected_stale"): factor = min(factor, 0.7)
    except Exception:
        factor = 1.0
    _evict_cache(_rel_factor_cache, now); _rel_factor_cache[engine] = (factor, now + _REL_FACTOR_TTL); return factor
def _engine_weight(source: str, lang: str | None = None) -> float:
    if not source: return 1.0
    ck = (str(source), lang or ""); now = time.time(); ent = _weight_cache.get(ck)
    if ent is not None and ent[1] > now: return ent[0]
    parts = [p.strip() for p in str(source).split("/") if p.strip()]
    if not parts: return 1.0
    static = max([_ENGINE_FUSION_WEIGHTS.get(p, 1.0) for p in parts]); rel = min([_single_reliability(p) for p in parts]); out = static * rel; adjusted = True
    if lang:
        try:
            from lang_capability import score_adjust
            adj = max([score_adjust(p, lang) for p in parts] or [1.0]); out *= adj
        except Exception:
            adjusted = False
    out = round(out, 3)
    if adjusted: _evict_cache(_weight_cache, now); _weight_cache[ck] = (out, now + _REL_FACTOR_TTL)
    return out
def invalidate_engine_weight_cache() -> None:
    """清空 _engine_weight 结果缓存。"""
    _weight_cache.clear()
def _rrf_weighted_default() -> bool:
    from engine_env import env_flag
    return env_flag("ARGO_RRF_WEIGHTED", default=True)
def rrf_merge(ranked_lists: list[list[dict[str, Any]]], k: int = 60, weighted: bool | None = None, lang: str | None = None) -> list[dict[str, Any]]:
    """Reciprocal Rank Fusion 合并多引擎结果，保留 consensus_engines。"""
    if weighted is None: weighted = _rrf_weighted_default()
    if not weighted:
        from rrf_classic import rrf_classic
        return rrf_classic(ranked_lists, k=k, lang=lang, _canonical_url=_canonical_url_impl)
    from caliber_isolation import merge_by_caliber
    return merge_by_caliber(ranked_lists, k=k, weighted=weighted, lang=lang, _canonical_url=_canonical_url_impl, _engine_weight=_engine_weight)
def _content_similarity(a: str, b: str) -> float:
    if not a or not b: return 0.0
    _sim_fn = _resolve_query_similarity()   # cache 不可用时返回 None
    if _sim_fn is not None:
        try:
            return float(_sim_fn(a, b))
        except Exception as e:
            import logging
            logging.getLogger("unified_search").debug(f"query 相似度计算跳过: {type(e).__name__}")
    import re as _re
    sa, sb = set(_re.findall(r"[\u4e00-\u9fff]|[a-zA-Z0-9]+", a.lower())), set(_re.findall(r"[\u4e00-\u9fff]|[a-zA-Z0-9]+", b.lower()))
    if not sa or not sb: return 0.0
    return len(sa & sb) / len(sa | sb) if sa | sb else 0.0
def _content_sig(r: dict[str, Any]) -> str: title = normalize_title_suffix(r.get("title", "") or ""); return f"{title} {r.get('snippet', '') or ''}".strip()
def _url_data_key(url: str) -> tuple[str, str, str]:
    from urllib.parse import urlparse
    parsed = urlparse(url)
    return parsed.netloc, parsed.path, parsed.query
def _distinct_data_rows(ka: str, kb: str) -> bool:
    na, pa, qa = _url_data_key(ka); nb, pb, qb = _url_data_key(kb)
    return (na, pa) == (nb, pb) and qa != qb
_RERANK_POOL_FACTOR = 3
_RERANK_POOL_MIN = 15
def _rerank_pool_limit(max_results: int) -> int: return max(max_results * _RERANK_POOL_FACTOR, _RERANK_POOL_MIN)
def minhash_dedupe(results: list[dict[str, Any]], threshold: float = 0.85, enabled: bool | None = None, max_keep: int | None = None) -> tuple[list[dict[str, Any]], int]:
    """结果级近重复去重（SimHash O(1) 剪枝 + MinHash/rapidfuzz 复核，ARGO_MINHASH_DEDUPE=0 关）。"""
    if enabled is None: enabled = env_flag("ARGO_MINHASH_DEDUPE")
    if not enabled or not results or len(results) <= 1: return results, 0
    try:
        thr = float(os.environ.get("ARGO_MINHASH_THRESHOLD", str(threshold))); threshold = max(0.5, min(0.98, thr))
    except SHAPE_BENIGN:
        pass
    pool = sorted(results, key=lambda r: (float(r.get("score", 0) or 0), float(r.get("selection", 0) or 0)), reverse=True)
    kept: list[dict[str, Any]] = []
    from pipeline_stages import simhash64
    kept_keys: list[tuple[str, tuple[str, str, str], int | None]] = []
    fuzzy_config = fuzzy_dedupe_config()
    removed = 0
    for r in pool:
        if max_keep is not None and len(kept) >= max_keep: break
        sig = _content_sig(r); rkey = _canonical_url(r.get("url", "")); rdata = _url_data_key(rkey); rhash = simhash64(sig) if len(sig) >= 40 else None; is_dup = False
        for ks, ku, kh in kept_keys:
            if rdata[:2] == ku[:2] and rdata[2] != ku[2]: continue
            if rhash is not None and kh is not None and (rhash ^ kh).bit_count() > 22: continue
            _sim = _content_similarity(sig, ks)
            if _sim >= threshold or fuzzy_near_dup(sig, ks, _sim, config=fuzzy_config): is_dup = True; break
        if is_dup: removed += 1; r["_near_dup"] = True
        else:
            kept.append(r); kept_keys.append((sig, rdata, rhash))
    return kept, removed
def deduplicate_by_url(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """URL 去重（归一化键）。"""
    seen: set[str] = set()
    out = []
    for r in results:
        key = (_canonical_url(r.get("url", "")) or (f"title:{r.get('title', '')}" if r.get("title") else "") or (f"card:{r.get('card_type', '')}" if r.get("card_type") else "") or f"anon:{len(out)}")
        if key not in seen: seen.add(key); out.append(r)
    return out
_LANG_SCRIPT: dict[str, tuple[str, str | None]] = {
    "ja": (r"[\u3040-\u30ff]", None),                      # 平假名 / 片假名
    "ko": (r"[\uac00-\ud7af]", None),                      # 谚文音节
    "zh": (r"[\u4e00-\u9fff]", r"[\u3040-\u30ff\uac00-\ud7af]"),  # CJK，且非日/韩
    "ru": (r"[\u0400-\u04ff]", None),                      # 西里尔
    "el": (r"[\u0370-\u03ff]", None),                      # 希腊
    "ar": (r"[\u0600-\u06ff]", None),                      # 阿拉伯
    "he": (r"[\u0590-\u05ff]", None),                      # 希伯来
    "th": (r"[\u0e00-\u0e7f]", None),                      # 泰
    "hi": (r"[\u0900-\u097f]", None),                      # 天城文
}
def _lang_prefer_rerank(results: list[dict[str, Any]], primary_lang: str | None) -> list[dict[str, Any]]:
    if not results: return results
    spec = _LANG_SCRIPT.get(primary_lang or "")
    if not spec: return results
    hit_src, excl_src = spec; pat = re.compile(hit_src); excl = re.compile(excl_src) if excl_src else None
    def _key(r: dict[str, Any]) -> int:
        hay = f"{r.get('title', '')} {r.get('snippet', '')}"
        if not pat.search(hay): return 1
        if excl is not None and excl.search(hay): return 1
        return 0
    keys = [_key(r) for r in results]
    if not any(k == 0 for k in keys): return results
    return sorted(results, key=_key)
_RERANK_BREAKER_KEY = "rerank:bocha"
def _rerank_breaker():
    try:
        from circuit_breaker import get_breaker
        return get_breaker()
    except Exception:
        return None
def _note_rerank_failure(breaker, category: str, detail: str) -> None:
    if breaker is None: return
    try:
        breaker.record_failure(_RERANK_BREAKER_KEY, kind="error", attribution={"category": category, "reason": "语义精排端点不可用", "detail": detail})
    except IO_BENIGN + SHAPE_BENIGN:
        pass
def rerank_results(query: str, results: list[dict[str, Any]], top_n: int = 10, timeout: float = 5) -> tuple[list[dict[str, Any]], str]:
    """使用博查语义排序模型对搜索结果二次精排。"""
    if not results or len(results) <= 1: return results, engine_states.RERANK_SKIPPED_SHORT
    api_key = get_env(["ARGO_BOCHA_API_KEY", "BOCHA_API_KEY"])
    if not api_key: return results, engine_states.RERANK_SKIPPED_NO_KEY
    try:
        from quota import get_quota_manager
        if get_quota_manager().is_remote_exhausted("bocha"): return results, engine_states.RERANK_SKIPPED_QUOTA
    except Exception as e:
        import logging
        logging.getLogger("unified_search").debug(f"quota 联动检查跳过（fail-open）: {type(e).__name__}")
    breaker = _rerank_breaker()
    if breaker is not None:
        try:
            allowed, _reason = breaker.allow(_RERANK_BREAKER_KEY)
        except Exception:
            allowed = True
        if not allowed: return results, engine_states.RERANK_SKIPPED_CIRCUIT_OPEN
    documents = []
    for r in results: doc_text = f"{r.get('title', '')} {r.get('snippet', '')}".strip(); documents.append(doc_text or "empty")
    import urllib.request
    from net_proxy import open_url  # 出口调度唯一入口（issue #13 同类修复）
    payload = json.dumps({"model": "gte-rerank", "query": query, "documents": documents[:50], "top_n": min(top_n, len(documents)), "return_documents": False}).encode("utf-8")
    req = urllib.request.Request("https://api.bocha.cn/v1/rerank", data=payload, headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"})
    try:
        with open_url(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if breaker is not None:
                try:
                    breaker.record_success(_RERANK_BREAKER_KEY)
                except IO_BENIGN + SHAPE_BENIGN:
                    pass
            rerank_results_list = data.get("data", {}).get("results", [])
            if not rerank_results_list: return results, engine_states.RERANK_FALLBACK
            scored = []
            for rr in rerank_results_list:
                idx = rr.get("index", -1); score = rr.get("relevance_score", 0)
                if 0 <= idx < len(results): item = dict(results[idx]); orig_score = item.get("score", 0) or 0; item["score"] = round(score * 0.7 + orig_score * 0.3, 4); scored.append(item)
            if scored:
                scored.sort(key=lambda x: x.get("score", 0), reverse=True)
                return scored[:top_n], engine_states.RERANK_OK
    except urllib.error.HTTPError as e:
        cat = "rate_limited" if e.code == 429 else "auth"; _note_rerank_failure(breaker, cat, f"HTTP {e.code}"); return results, engine_states.RERANK_FALLBACK
    except (urllib.error.URLError, json.JSONDecodeError, OSError) as e:
        _note_rerank_failure(breaker, "network", f"{type(e).__name__}: {e}")
        return results, engine_states.RERANK_FALLBACK
    return results, engine_states.RERANK_FALLBACK
def _tokens(text: str) -> list[str]:
    global _CJK_OR_WORD
    if _CJK_OR_WORD is None:
        import re as _re
        _CJK_OR_WORD = _re.compile(r"[\u4e00-\u9fff]|[a-zA-Z0-9]+")
    return [t for t in _CJK_OR_WORD.findall((text or "").lower())]
def _bigrams(tokens: list[str]) -> set[str]: return {f"{tokens[i]}_{tokens[i+1]}" for i in range(len(tokens) - 1)}
def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b: return 0.0
    inter = len(a & b)
    if inter == 0: return 0.0
    return inter / (len(a) + len(b) - inter)
def _consensus_prior(results: list[dict[str, Any]]) -> list[float]:
    priors: list[float] = []
    raw = [float(r.get("_rrf_score", 0.0) or 0.0) for r in results]; peak = max(raw) if raw else 0.0
    from caliber_isolation import caliber_of
    for r, rrf in zip(results, raw):
        rrf_norm = (rrf / peak) if peak > 0 else 0.0; cons_engs = r.get("consensus_engines") or []; cons = len(cons_engs); cons_norm = min(max(cons - 1, 0), 3) / 3.0
        if cons >= 2 and len({caliber_of(e) for e in cons_engs if e}) >= 2: cons_norm = min(1.0, cons_norm + 0.15)
        priors.append(0.5 * rrf_norm + 0.5 * cons_norm)
    return priors
def local_five_dim_rerank(query: str, results: list[dict[str, Any]], domain: str = "general", top_n: int = 10, context_terms: list[str] | tuple[str, ...] | set[str] | None = None) -> list[dict[str, Any]]:
    """本地五维精排（无 Bocha Key / fallback 时保底）。"""
    if not results: return results
    def _src_has(source: str, name: str) -> bool: return name in str(source).split("/")
    W_PRIOR = 0.12; _BASE = 1.0 - W_PRIOR; is_tech = domain in ("tech_deep", "code_search", "local_code", "academic")
    if is_tech: w = {"relevance": 0.40 * _BASE, "authority": 0.20 * _BASE, "freshness": 0.20 * _BASE, "completeness": 0.15 * _BASE, "novelty": 0.05 * _BASE}
    else:
        w = {"relevance": 0.30 * _BASE, "authority": 0.30 * _BASE, "freshness": 0.20 * _BASE, "completeness": 0.15 * _BASE, "novelty": 0.05 * _BASE}
    _priors = _consensus_prior(results)
    try:
        from evidence import score_authority, score_freshness
        _has_evidence = True
    except ImportError:
        _has_evidence = False
    query_tokens = set(_relevance_units(query)); ctx_raw = " ".join(str(t) for t in context_terms if t) if context_terms else ""
    ctx_tokens = (set(_relevance_units(ctx_raw)) - query_tokens) if ctx_raw else set(); floors = _domain_score_floors().get(domain, {}); domain_penalty, _xh = _combined_source_penalties(results)
    _relevance_scores = _ranking_relevance_scores(query, [(r.get("title", "") or "", r.get("snippet", "") or "") for r in results], query_units=query_tokens, domain=domain); enriched = []
    for _i, r in enumerate(results):
        title, snippet = r.get("title", "") or "", r.get("snippet", "") or ""; url, source = r.get("url", "") or "", r.get("source", "") or ""
        relevance = (_relevance_scores[_i] if _relevance_scores is not None else _score_relevance(query_tokens, title, snippet))
        if ctx_tokens: relevance = min(1.0, relevance + 0.35 * _score_relevance(ctx_tokens, title, snippet))
        for _src, fl in floors.items():
            if "relevance" in fl and _src_has(source, _src): relevance = max(relevance, fl["relevance"])
        if _has_evidence:
            try:
                authority = float(score_authority(url, source, query).get("score", 0.5))
            except Exception:
                authority = 0.5
            try:
                freshness = float(score_freshness(r).get("score", 0.5))
            except Exception:
                freshness = 0.5
            for _src, fl in floors.items():
                if not _src_has(source, _src): continue
                if "authority" in fl: authority = max(authority, fl["authority"])
                if "freshness" in fl: freshness = max(freshness, fl["freshness"])
        else:
            authority, freshness = 0.5, 0.5
        completeness = _score_completeness(title, snippet)
        enriched.append({"r": r, "title": title, "relevance": relevance, "authority": authority, "freshness": freshness, "completeness": completeness, "bg": _bigrams(_tokens(title)), "prior": _priors[_i]})
    pool = enriched[:]
    for e in pool:
        e["_static4"] = (w["relevance"] * e["relevance"] + w["authority"] * e["authority"] + w["freshness"] * e["freshness"] + w["completeness"] * e["completeness"] + _upstream_score_boost(e["r"]))
        _pf = domain_penalty.get(_host_of(e["r"].get("url") or ""))
        if _pf is not None and _pf < 1.0: e["_static4"] *= _pf; e["_domain_factor"] = _pf
        _xf = _xh.get(e["r"].get("url") or "")
        if _xf is not None and _xf < 1.0: e["_static4"] *= _xf; e["_cross_domain_factor"] = _xf
        e["_ub"] = e["_static4"] + w["novelty"] + W_PRIOR * e["prior"]
    if 0 < top_n < len(pool):
        l_k = sorted((e["_static4"] for e in pool), reverse=True)[top_n - 1]; kept = [e for e in pool if e["_ub"] >= l_k]
        if len(kept) < len(pool): pool = kept
    ranked: list[dict[str, Any]] = []
    selected_bigrams: set[str] = set()
    w_nov = w["novelty"]
    target_n = top_n if top_n > 0 else len(pool)
    while pool and len(ranked) < target_n:
        best_idx, best_score, best_novelty = 0, -1.0, 1.0
        sel_len = len(selected_bigrams)
        if sel_len == 0:
            for i, e in enumerate(pool):
                score = e["_ub"]
                if score > best_score: best_idx, best_score, best_novelty = i, score, 1.0
        else:
            for i, e in enumerate(pool):
                if e["_ub"] <= best_score: continue
                bg = e["bg"]
                if not bg:
                    novelty = 1.0
                else:
                    inter = len(bg & selected_bigrams)
                    novelty = 1.0 - (inter / (len(bg) + sel_len - inter)) if inter else 1.0
                score = e["_static4"] + w_nov * novelty + W_PRIOR * e["prior"]
                if score > best_score: best_idx, best_score, best_novelty = i, score, novelty
        chosen = pool.pop(best_idx); r = chosen["r"]; r["score"] = round(best_score, 4)
        r["rerank_dims"] = {"relevance": chosen["relevance"], "authority": round(chosen["authority"], 4), "freshness": round(chosen["freshness"], 4), "completeness": chosen["completeness"], "novelty": round(best_novelty, 4), "prior": round(chosen["prior"], 4)}
        _df = chosen.get("_domain_factor")
        if _df is not None: r["rerank_dims"]["domain_concentration"] = _df
        _xdf = chosen.get("_cross_domain_factor")
        if _xdf is not None: r["rerank_dims"]["cross_domain_homogeneity"] = _xdf
        selected_bigrams |= chosen["bg"]
        ranked.append(r)
    return ranked[:top_n]
def _apply_consensus_and_sort(merged: list[dict[str, Any]], max_results: int) -> list[dict[str, Any]]:
    merged.sort(key=lambda r: abs(r.get("score", 0) or 0), reverse=True)
    return merged[:max(0, int(max_results or 0))]
def _attach_selection_signals(merged: list[dict[str, Any]], mode: str, depth: str) -> None:
    if not merged or mode == "fast" or depth == "fast": return
    try:
        from evidence import score_authority, score_freshness, score_traceability
        from content_signals import score_evidence_density
        for r in merged:
            url = r.get("url", ""); source = r.get("source", ""); title = r.get("title", "") or ""; snippet = r.get("snippet", "") or ""
            auth = score_authority(url, source); fresh = score_freshness(r); dens = score_evidence_density(snippet, title); selection = auth["score"]
            if auth.get("is_serp"): selection = min(selection, 0.15)
            cons = r.get("consensus_engines") or []
            if len(cons) >= 2 and not auth.get("is_serp"): selection = min(1.0, selection * (1.0 + 0.1 * min(len(cons) - 1, 2)))
            absorption = dens["absorption_score"]
            orig = float(next((v for v in (r.get("score"),) if v not in (None, "")), 0.5))  # 哨兵判空：显式 0 分不得膨胀成 0.5
            r["authority"] = auth["score"]; r["authority_tier"] = auth["tier"]; r["authority_level"] = authority_level(auth["score"], r.get("upstream_authority")); r["freshness"] = fresh["score"]
            r["selection"] = round(selection, 3); r["absorption"] = round(absorption, 3)
            r["evidence_flags"] = {"has_numbers": dens["has_numbers"], "has_comparison": dens["has_comparison"], "has_definition": dens["has_definition"], "is_serp": bool(auth.get("is_serp")), "consensus": len(cons)}
            trace = score_traceability(r); r["traceability"] = trace["score"]; r["credibility_fast"] = round(selection * 0.35 + absorption * 0.30 + fresh["score"] * 0.15 + orig * 0.10 + trace["score"] * 0.10, 3)
    except ImportError:
        pass
    except Exception as e:
        import logging
        logging.getLogger("unified_search").debug(f"可信度评分跳过: {type(e).__name__}")
def _align_facts_safe(merged: list[dict[str, Any]], mode: str, depth: str) -> dict[str, Any] | None:
    if not merged: return None
    try:
        from fact_align import align_facts
        raw = align_facts(merged, min_results=3, mode=mode, depth=depth)
        if raw is None: return None
        corroborated = raw.get("fact_corroborated", [])[:10]
        conflicts = raw.get("fact_conflicts", [])[:10]
        for c in conflicts:
            for v in c.get("values", []):
                if len(v.get("domains", [])) > 5: v["domains"] = v["domains"][:5]
        return {"enabled": raw.get("enabled", True), "fact_conflicts": conflicts, "fact_corroborated": corroborated, "stats": raw.get("stats", {}), "truncated": bool(len(raw.get("fact_corroborated", [])) > 10 or len(raw.get("fact_conflicts", [])) > 10)}
    except ImportError:
        return None  # fact_align 模块不可用
    except Exception as e:
        import logging
        logging.getLogger("unified_search").debug(f"事实交叉标记跳过: {type(e).__name__}")
        return None
def _domain_matches(host: str, domain: str) -> bool: return host == domain or host.endswith("." + domain)
def filter_results_by_domains(results: list[Any] | None, include_domains: list[str] | None = None, exclude_domains: list[str] | None = None) -> tuple[list[Any], str | None]:
    """域名后置过滤（引擎无关，融合排序之后执行）。"""
    inc = [str(d).strip().lower() for d in (include_domains or []) if str(d).strip()]; exc = [str(d).strip().lower() for d in (exclude_domains or []) if str(d).strip()]
    if not inc and not exc: return results or [], None
    kept: list[Any] = []
    dropped = 0
    for r in results or []:
        host = ""
        if isinstance(r, dict):
            try:
                from urllib.parse import urlparse as _up
                host = (_up(r.get("url", "") or "").hostname or "").lower()
            except Exception:
                host = ""
        if inc and not any(_domain_matches(host, d) for d in inc): dropped += 1; continue
        if any(_domain_matches(host, d) for d in exc): dropped += 1; continue
        kept.append(r)
    note = f"domain filter: kept {len(kept)}, dropped {dropped}"
    return kept, note
_RERANK_DEGRADED_STATUSES = engine_states.RERANK_DEGRADED_STATUSES
