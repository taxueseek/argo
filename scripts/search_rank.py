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
    "local_google": 1.0, "anysearch": 1.05, "byted": 1.1, "byted_global": 1.1, "bocha": 1.0,
    "bocha_ai": 1.3,  # 垂直结构化模态卡（实时值）
    "yuanbao": 1.15, "deepseek_search": 1.15, "keenable": 1.1, "keenable_free": 1.05,
    "exa": 1.15, "tavily": 1.1, "parallel": 1.15, "seltz": 1.05, "you": 1.05, "contextdev": 1.05,
    "brave": 1.0, "uapi": 1.0, "local_search": 1.0, "octen": 1.0,
    "gdelt": 1.0, "opencorporates": 1.2, "google_patents": 1.2,
    "twitter": 0.7, "reddit": 0.7, "xiaohongshu": 0.7, "bilibili": 0.7,
    "weibo": 0.7, "v2ex": 0.8, "zhihu": 0.8, "zhihu_global": 0.9, "hackernews": 0.8, "zhihu_hot": 0.8,
    "baidu_hot": 0.8, "toutiao_hot": 0.8, "bilibili_hot": 0.8,
    "wechat_mp": 1.5,  # 公众号域专用直连（只在该域出现）：公众号文章优先于泛网页
}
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
    from engine_state_view import breaker_reliability
    return breaker_reliability(engine)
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
    """清空 _engine_weight 与熔断可靠度结果缓存。"""
    _weight_cache.clear()
    from engine_state_view import invalidate_reliability_cache
    invalidate_reliability_cache()
def _rrf_weighted_default() -> bool:
    from engine_env import env_flag
    return env_flag("ARGO_RRF_WEIGHTED", default=True)
def rrf_merge(ranked_lists: list[list[dict[str, Any]]], k: int = 60, weighted: bool | None = None, lang: str | None = None, caliber_weights: dict[str, float] | None = None) -> list[dict[str, Any]]:
    """Reciprocal Rank Fusion 合并多引擎结果，保留 consensus_engines。"""
    if weighted is None: weighted = _rrf_weighted_default()
    if not weighted:
        from rrf_classic import rrf_classic
        return rrf_classic(ranked_lists, k=k, lang=lang, _canonical_url=_canonical_url_impl)
    from caliber_isolation import merge_by_caliber
    return merge_by_caliber(ranked_lists, k=k, weighted=weighted, lang=lang, _canonical_url=_canonical_url_impl, _engine_weight=_engine_weight, caliber_weights=caliber_weights)
def _content_similarity(a: str, b: str) -> float:
    if not a or not b: return 0.0
    _sim_fn = _resolve_query_similarity()   # cache 不可用时返回 None
    if _sim_fn is not None:
        try:
            return float(_sim_fn(a, b))
        except Exception as e:
            import logging
            logging.getLogger("unified_search").debug(f"query 相似度计算跳过: {type(e).__name__}")
    from text_fingerprint import jaccard_similarity
    return jaccard_similarity(a, b)
def _content_sig(r: dict[str, Any]) -> str: title = normalize_title_suffix(r.get("title", "") or ""); return f"{title} {r.get('snippet', '') or ''}".strip()
def _url_data_key(url: str) -> tuple[str, str, str]:
    sep = url.find("://")
    if sep > 0 and ";" not in url:
        scheme = url[:sep]
        if scheme[0].isalpha() and all(c.isalnum() or c in "+-." for c in scheme):
            rest = url[sep + 3 :]
            hash_pos = rest.find("#")
            if hash_pos != -1:
                rest = rest[:hash_pos]
            q_pos = rest.find("?")
            query = rest[q_pos + 1 :] if q_pos != -1 else ""
            head = rest[:q_pos] if q_pos != -1 else rest
            slash = head.find("/")
            if slash == -1:
                return head, "", query
            return head[:slash], head[slash:], query
    from urllib.parse import urlparse
    parsed = urlparse(url)
    return parsed.netloc, parsed.path, parsed.query
_RERANK_POOL_FACTOR = 3
_RERANK_POOL_MIN = 15
def _rerank_pool_limit(max_results: int) -> int: return max(max_results * _RERANK_POOL_FACTOR, _RERANK_POOL_MIN)
def minhash_dedupe(results: list[dict[str, Any]], threshold: float = 0.85, enabled: bool | None = None, max_keep: int | None = None) -> tuple[list[dict[str, Any]], int]:
    """结果级近重复去重（SimHash + 精确鸽巢 LSH 索引 + MinHash/rapidfuzz 复核，ARGO_MINHASH_DEDUPE=0 关）。"""
    if enabled is None: enabled = env_flag("ARGO_MINHASH_DEDUPE")
    if not enabled or not results or len(results) <= 1: return results, 0
    try:
        thr = float(os.environ.get("ARGO_MINHASH_THRESHOLD", str(threshold))); threshold = max(0.5, min(0.98, thr))
    except SHAPE_BENIGN:
        pass
    pool = sorted(results, key=lambda r: (float(r.get("score", 0) or 0), float(r.get("selection", 0) or 0)), reverse=True)
    kept: list[dict[str, Any]] = []
    from pipeline_stages import simhash64
    fuzzy_config = fuzzy_dedupe_config()
    fuzzy_on, fuzzy_band, _fuzzy_thr = fuzzy_config
    sim_fn = _resolve_query_similarity()
    use_pigeonhole = False
    minhash_sig_fn = None
    min_hits = 0
    probe_lanes = 0
    if sim_fn is not None:
        try:
            import _argo_rank_bridge  # noqa: F401
            from argo_rank.primitives.similarity import MINHASH_PERM, minhash_signature, query_similarity as _default_qsim
            if sim_fn is _default_qsim:
                import math as _math
                min_sim = min(threshold, fuzzy_band) if fuzzy_on else threshold
                min_hits = _math.ceil(min_sim * MINHASH_PERM - 1e-12)
                if 1 <= min_hits <= MINHASH_PERM:
                    use_pigeonhole = True
                    minhash_sig_fn = minhash_signature
                    probe_lanes = max(1, min(MINHASH_PERM, MINHASH_PERM - min_hits + 1))
        except ImportError:
            pass
    kept_keys: list[list[Any]] = []
    buckets: list[dict[int, list[int]]] = [{} for _ in range(probe_lanes)] if use_pigeonhole else []
    removed = 0
    for r in pool:
        if max_keep is not None and len(kept) >= max_keep: break
        sig = _content_sig(r); rkey = _canonical_url(r.get("url", "")); rdata = _url_data_key(rkey); is_dup = False
        if use_pigeonhole and minhash_sig_fn is not None:
            mh = minhash_sig_fn(sig) if sig else ()
            rhash: int | None = None
            rhash_computed = False
            if mh:
                seen_idx: set[int] = set()
                for lane in range(probe_lanes):
                    cand_list = buckets[lane].get(mh[lane])
                    if not cand_list:
                        continue
                    for idx in cand_list:
                        if idx in seen_idx:
                            continue
                        seen_idx.add(idx)
                        kentry = kept_keys[idx]
                        ks, ku, kmh = kentry[0], kentry[1], kentry[3]
                        if rdata[:2] == ku[:2] and rdata[2] != ku[2]: continue
                        hits = (
                            (mh[0] == kmh[0]) + (mh[1] == kmh[1]) + (mh[2] == kmh[2]) + (mh[3] == kmh[3])
                            + (mh[4] == kmh[4]) + (mh[5] == kmh[5]) + (mh[6] == kmh[6]) + (mh[7] == kmh[7])
                        )
                        if hits < min_hits:
                            continue
                        if not rhash_computed:
                            rhash = simhash64(sig) if len(sig) >= 40 else None
                            rhash_computed = True
                        if kentry[2] is False:
                            kentry[2] = simhash64(ks) if len(ks) >= 40 else None
                        kh = kentry[2]
                        if rhash is not None and kh is not None and (rhash ^ kh).bit_count() > 22: continue
                        _sim = hits * 0.125
                        if _sim >= threshold or (fuzzy_on and fuzzy_near_dup(sig, ks, _sim, config=fuzzy_config)):
                            is_dup = True; break
                    if is_dup:
                        break
            if is_dup:
                removed += 1; r["_near_dup"] = True
            else:
                new_idx = len(kept)
                kept.append(r); kept_keys.append([sig, rdata, (rhash if rhash_computed else False), mh])
                if mh:
                    for lane in range(probe_lanes):
                        buckets[lane].setdefault(mh[lane], []).append(new_idx)
        else:
            rhash = simhash64(sig) if len(sig) >= 40 else None
            for kentry in kept_keys:
                ks, ku, kh = kentry[0], kentry[1], kentry[2]
                if rdata[:2] == ku[:2] and rdata[2] != ku[2]: continue
                if rhash is not None and kh is not None and (rhash ^ kh).bit_count() > 22: continue
                _sim = _content_similarity(sig, ks)
                if _sim >= threshold or fuzzy_near_dup(sig, ks, _sim, config=fuzzy_config): is_dup = True; break
            if is_dup: removed += 1; r["_near_dup"] = True
            else:
                kept.append(r); kept_keys.append([sig, rdata, rhash, ()])
    return kept, removed
def _weak_title_year_key(row: dict[str, Any]) -> str:
    """弱回退键：规范化标题 + 年份（两者俱全才产键）。

    PubMed 页（PMID）与 PMC 页（PMCID 或 DOI）标识符字面不对齐、外部映射
    无法在线求得时，靠标题年份兜底：Nature 同理（标题须与任意强 ID 比对后
    才合并）。无年份的泛标题不产键，避免普通网页同题误并。
    """
    title = str(row.get("title") or "").strip().casefold()
    year = str(row.get("published_at") or row.get("year") or "")[:4]
    if not title or not (year.isdigit() and len(year) == 4):
        return ""
    norm = " ".join("".join(ch if ch.isalnum() else " " for ch in title).split())
    return f"ty:{norm}|{year}" if norm else ""


def deduplicate_by_url(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """强 ID 优先去重，回退 URL 归一化键（方案甲）。

    同一论文在 PubMed 页、PMC 页、doi.org 页下 URL 各异但 DOI/PMID 相同——
    URL 键必然漏合并（基线实测同 DOI 三条并列）。现先按强标识符
    （doi/pmid/pmcid/arxiv_id/openalex_id/semantic_scholar_id/nct_id）合并，
    保留首条为主条并回填 sources（来源引擎名按源隔离，不合成引用总数）；
    次级弱键为标题加年份（两行标识符不相交且不冲突时合并，PMID 页与带 DOI
    的 PMC 页同篇即此情形）；其余回退原 URL 键，行为与改前一致。
    引用数按源分开存 citation_counts，不相加、不覆盖。
    """
    try:
        from identifier import extract_identifiers_from_row
    except ImportError:
        extract_identifiers_from_row = None  # type: ignore[assignment]
    out: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    key_to_idx: dict[str, int] = {}
    ty_to_idx: dict[str, int] = {}
    def _ids_no_conflict(a_ids: dict[str, str], b_ids: dict[str, str]) -> bool:
        return all(a_ids.get(f) in (None, v) for f, v in b_ids.items())
    for r in results:
        if not isinstance(r, dict):
            out.append(r); continue
        ids = extract_identifiers_from_row(r) if extract_identifiers_from_row else {}
        hit_idx: int | None = None
        for _f, _v in ids.items():
            _k = f"{_f}:{_v}"
            if _k in key_to_idx:
                hit_idx = key_to_idx[_k]; break
        if hit_idx is None:
            _tyk = _weak_title_year_key(r)
            if _tyk and _tyk in ty_to_idx:
                _cand = out[ty_to_idx[_tyk]]
                _cand_ids = extract_identifiers_from_row(_cand) if extract_identifiers_from_row else {}
                if _ids_no_conflict(_cand_ids, ids):
                    hit_idx = ty_to_idx[_tyk]
        if hit_idx is not None:
            keep = out[hit_idx]
            src = r.get("source") or r.get("_engine") or ""
            srcs = list(keep.get("sources") or ([keep.get("source")] if keep.get("source") else []))
            if src and src not in srcs: srcs.append(src)
            if srcs: keep["sources"] = srcs
            recs = list(keep.get("source_records") or [])
            recs.append({"source": src or None, "url": r.get("url") or "", "identifiers": ids})
            keep["source_records"] = recs
            for _f, _v in ids.items():
                if _f not in keep or not keep.get(_f): keep[_f] = _v
            keep.setdefault("citation_counts", {})
            if r.get("upstream_authority") not in (None, "") and src:
                keep["citation_counts"].setdefault(src, r.get("upstream_authority"))
            for _f, _v in ids.items():
                key_to_idx.setdefault(f"{_f}:{_v}", hit_idx)
            _tyk2 = _weak_title_year_key(r)
            if _tyk2: ty_to_idx.setdefault(_tyk2, hit_idx)
            continue
        key = (_canonical_url(r.get("url", "")) or (f"title:{r.get('title', '')}" if r.get("title") else "") or (f"card:{r.get('card_type', '')}" if r.get("card_type") else "") or f"anon:{len(out)}")
        if key in seen_urls: continue
        seen_urls.add(key)
        idx = len(out); out.append(r)
        for _f, _v in ids.items():
            key_to_idx.setdefault(f"{_f}:{_v}", idx)
        _tyk3 = _weak_title_year_key(r)
        if _tyk3: ty_to_idx.setdefault(_tyk3, idx)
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
_LANG_SCRIPT_COMPILED: dict[str, tuple[re.Pattern[str], re.Pattern[str] | None]] = {
    lang: (re.compile(hit_src), re.compile(excl_src) if excl_src else None)
    for lang, (hit_src, excl_src) in _LANG_SCRIPT.items()
}
def _lang_prefer_rerank(results: list[dict[str, Any]], primary_lang: str | None) -> list[dict[str, Any]]:
    if not results: return results
    compiled = _LANG_SCRIPT_COMPILED.get(primary_lang or "")
    if not compiled: return results
    pat, excl = compiled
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
    head = results[:50]
    documents = []
    for r in head: doc_text = f"{r.get('title', '')} {r.get('snippet', '')}".strip(); documents.append(doc_text or "empty")
    import urllib.request
    from net_proxy import open_url  # 出口调度唯一入口（issue #13 同类修复）
    payload = json.dumps({"model": "gte-rerank", "query": query, "documents": documents, "top_n": min(top_n, len(documents)), "return_documents": False}).encode("utf-8")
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
            seen_idx: set[int] = set()
            for rr in rerank_results_list:
                idx = rr.get("index", -1); score = rr.get("relevance_score", 0)
                if 0 <= idx < len(head): item = dict(head[idx]); orig_score = item.get("score", 0) or 0; item["score"] = round(score * 0.7 + orig_score * 0.3, 4); item["_semantic_score"] = round(float(score), 6); scored.append(item); seen_idx.add(idx)
            if scored:
                scored.sort(key=lambda x: x.get("score", 0), reverse=True)
                tail = [r for i, r in enumerate(head) if i not in seen_idx] + list(results[50:])
                return (scored + tail)[:top_n], engine_states.RERANK_OK
    except urllib.error.HTTPError as e:
        cat = "rate_limited" if e.code == 429 else "auth"; _note_rerank_failure(breaker, cat, f"HTTP {e.code}"); return results, engine_states.RERANK_FALLBACK
    except (urllib.error.URLError, json.JSONDecodeError, OSError) as e:
        _note_rerank_failure(breaker, "network", f"{type(e).__name__}: {e}")
        return results, engine_states.RERANK_FALLBACK
    return results, engine_states.RERANK_FALLBACK
def _consensus_prior(results: list[dict[str, Any]], *, cluster_sizes: dict[int, int] | None = None) -> list[float]:
    import _argo_rank_bridge  # noqa: F401
    from argo_rank.rank.five_dim import consensus_prior
    from caliber_isolation import caliber_of
    return consensus_prior(results, caliber_fn=caliber_of, cluster_sizes=cluster_sizes)


def local_five_dim_rerank(
    query: str,
    results: list[dict[str, Any]],
    domain: str = "general",
    top_n: int = 10,
    context_terms: list[str] | tuple[str, ...] | set[str] | None = None,
    *,
    explain: bool = False,
    syndication_clusters_out: dict[int, tuple[int, int]] | None = None,
) -> list[dict[str, Any]]:
    """本地五维精排（桥接 argo_rank.rank.five_dim_greedy_rerank + 意图 Profile + 通稿独立性闭环）。"""
    if not results:
        return results
    import _argo_rank_bridge  # noqa: F401
    from argo_rank.rank.five_dim import detect_syndication_clusters, five_dim_greedy_rerank
    from argo_rank.rank.profiles import infer_rank_profile

    def _src_has(source: str, name: str) -> bool:
        return name in str(source).split("/")

    W_PRIOR = 0.12
    _BASE = 1.0 - W_PRIOR
    v2_on = env_flag("ARGO_RANK_V2", default=True)
    if v2_on:
        profile = infer_rank_profile(query, domain)
        w = None
        clusters = detect_syndication_clusters(results)
        cluster_sizes = {idx: info[1] for idx, info in clusters.items()} if clusters else None
    else:
        profile = None
        is_tech = domain in ("tech_deep", "code_search", "local_code", "academic")
        if is_tech:
            w = {"relevance": 0.40 * _BASE, "authority": 0.20 * _BASE, "freshness": 0.20 * _BASE, "completeness": 0.15 * _BASE, "novelty": 0.05 * _BASE}
        else:
            w = {"relevance": 0.30 * _BASE, "authority": 0.30 * _BASE, "freshness": 0.20 * _BASE, "completeness": 0.15 * _BASE, "novelty": 0.05 * _BASE}
        clusters = {}
        cluster_sizes = None
    priors = _consensus_prior(results, cluster_sizes=cluster_sizes)
    try:
        from evidence import score_authority, score_freshness
        _has_evidence = True
    except ImportError:
        _has_evidence = False
    query_tokens = set(_relevance_units(query))
    ctx_raw = " ".join(str(t) for t in context_terms if t) if context_terms else ""
    ctx_tokens = (set(_relevance_units(ctx_raw)) - query_tokens) if ctx_raw else set()
    floors = _domain_score_floors().get(domain, {})
    domain_penalty, cross_homog = _combined_source_penalties(results)
    rel_scores = _ranking_relevance_scores(
        query,
        [(r.get("title", "") or "", r.get("snippet", "") or "") for r in results],
        query_units=query_tokens,
        domain=domain,
    )
    prepared: list[dict[str, Any]] = []
    for idx, r in enumerate(results):
        title, snippet = r.get("title", "") or "", r.get("snippet", "") or ""
        url, source = r.get("url", "") or "", r.get("source", "") or ""
        relevance = rel_scores[idx] if rel_scores is not None else _score_relevance(query_tokens, title, snippet)
        if ctx_tokens:
            relevance = min(1.0, relevance + 0.35 * _score_relevance(ctx_tokens, title, snippet))
        for _src, fl in floors.items():
            if "relevance" in fl and _src_has(source, _src):
                relevance = max(relevance, fl["relevance"])
        if _has_evidence:
            try:
                _auth_obj = score_authority(url, source, query)
                r["_auth_cache"] = _auth_obj
                authority = float(_auth_obj.get("score", 0.5))
            except Exception:
                authority = 0.5
            try:
                _fresh_obj = score_freshness(r)
                r["_fresh_cache"] = _fresh_obj
                freshness = float(_fresh_obj.get("score", 0.5))
            except Exception:
                freshness = 0.5
            for _src, fl in floors.items():
                if not _src_has(source, _src):
                    continue
                if "authority" in fl:
                    authority = max(authority, fl["authority"])
                if "freshness" in fl:
                    freshness = max(freshness, fl["freshness"])
        else:
            authority, freshness = 0.5, 0.5
        completeness = _score_completeness(title, snippet)
        penalty_factor = 1.0
        penalty_details: dict[str, float] = {}
        df = domain_penalty.get(_host_of(url))
        if df is not None and df < 1.0:
            penalty_factor *= df
            penalty_details["domain_concentration"] = df
        xf = cross_homog.get(url)
        if xf is not None and xf < 1.0:
            penalty_factor *= xf
            penalty_details["cross_domain_homogeneity"] = xf
        entry = dict(r)
        entry["relevance"] = relevance
        entry["authority"] = authority
        entry["freshness"] = freshness
        entry["completeness"] = completeness
        entry["prior"] = priors[idx]
        entry["upstream_boost"] = _upstream_score_boost(r)
        entry["penalty_factor"] = penalty_factor
        sem_raw = r.get("_semantic_score", r.get("semantic_score"))
        if sem_raw is not None:
            entry["semantic_score"] = sem_raw
        if penalty_details:
            entry["penalty_details"] = penalty_details
        prepared.append(entry)
    ranked = five_dim_greedy_rerank(
        prepared,
        top_n=top_n,
        weights=w,
        prior_weight=W_PRIOR,
        profile=profile,
        syndication_aware=v2_on,
        precomputed_clusters=clusters,
        syndication_clusters_out=syndication_clusters_out,
        explain=explain,
    )
    for item in ranked:
        for k in ("relevance", "prior", "upstream_boost", "penalty_factor", "semantic_score", "_semantic_score"):
            item.pop(k, None)
    return ranked
def _apply_consensus_and_sort(merged: list[dict[str, Any]], max_results: int) -> list[dict[str, Any]]:
    merged.sort(key=lambda r: abs(r.get("score", 0) or 0), reverse=True)
    return merged[:max(0, int(max_results or 0))]
def _attach_selection_signals(merged: list[dict[str, Any]], mode: str, depth: str) -> None:
    if not merged: return
    if mode == "fast" or depth == "fast":
        # local_five_dim_rerank 在 depth="fast" 下会写入内部缓存字段，早退前必须清掉防泄漏进公开 JSON 与 SQLite 缓存。
        for r in merged:
            if isinstance(r, dict):
                r.pop("_auth_cache", None)
                r.pop("_fresh_cache", None)
        return
    try:
        from evidence import score_authority, score_freshness, score_traceability
        from content_signals import score_evidence_density
        for r in merged:
            url = r.get("url", ""); source = r.get("source", ""); title = r.get("title", "") or ""; snippet = r.get("snippet", "") or ""
            auth = r.pop("_auth_cache", None) or score_authority(url, source); fresh = r.pop("_fresh_cache", None) or score_freshness(r); dens = score_evidence_density(snippet, title); selection = auth["score"]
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
    """域名后置过滤（引擎无关，融合排序之后执行；兼容粘贴完整 URL/路径前缀）。"""
    from query_operators import filter_results_by_sites, site_parts
    inc = [site_parts(d)[1] for d in (include_domains or []) if site_parts(d)[1]]
    exc = [site_parts(d)[1] for d in (exclude_domains or []) if site_parts(d)[1]]
    if not inc and not exc: return results or [], None
    kept, dropped = filter_results_by_sites(list(results or []), inc, exc)
    note = f"domain filter: kept {len(kept)}, dropped {dropped}"
    return kept, note
_RERANK_DEGRADED_STATUSES = engine_states.RERANK_DEGRADED_STATUSES
