#!/usr/bin/env python3
"""tfidf_router.py — Unified Search v2 TF-IDF 语义路由引擎"""
from __future__ import annotations
import json, math, re
from collections import Counter
from pathlib import Path
from typing import Optional
import argo_paths as _paths
SKILL_DIR = Path(__file__).parent.parent
BACKENDS_DIR = SKILL_DIR / "backends"
DOMAIN_PROFILES_PATH = BACKENDS_DIR / "domain_profiles.json"
_CJK_SINGLE_CHAR = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_THAI_RUN_RE = re.compile(r"^[\u0e00-\u0e7f]+$")
_TOKEN_PATTERN = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]" r"|[\u0e00-\u0e7f]+" r"|[a-zA-Z0-9\u00c0-\u024f\u1e00-\u1eff\u0400-\u04ff" r"\u0600-\u06ff\u0590-\u05ff\u0370-\u03ff\u0900-\u097f]+")
def tokenize(text: str) -> list[str]:
    """多语种分词：CJK 单字 + 泰语 2-gram + 西里尔/阿拉伯/希伯来/希腊/天城文/拉丁扩展词。"""
    tokens: list[str] = []
    for match in _TOKEN_PATTERN.finditer(text.lower()):
        token = match.group()
        if len(token) == 1:
            if _CJK_SINGLE_CHAR.match(token): tokens.append(token)
            continue
        if _THAI_RUN_RE.match(token):
            if len(token) <= 8: tokens.append(token)
            if len(token) > 2: tokens.extend(token[i:i + 2] for i in range(len(token) - 1))
        else:
            tokens.append(token)
    return tokens
def tokenize_with_bigrams(text: str) -> list[str]:
    """分词 + 二元组，捕捉短语信息。"""
    unigrams = tokenize(text); bigrams = [f"{unigrams[i]}_{unigrams[i+1]}" for i in range(len(unigrams) - 1)]; return unigrams + bigrams
class TfidfVectorizer:
    """轻量 TF-IDF 向量化器，不需要 sklearn。"""
    def __init__(self):
        self.idf: dict[str, float] = {}
        self.vocab: set[str] = set()
    def fit(self, documents: list[str]) -> None:
        """从文档集合计算 IDF。"""
        df: Counter = Counter()
        total = len(documents)
        for doc in documents:
            tokens = set(tokenize_with_bigrams(doc)); self.vocab.update(tokens)
            for token in tokens: df[token] += 1
        for token, count in df.items(): self.idf[token] = math.log((total + 1) / (count + 1)) + 1
    def transform(self, text: str, *, sublinear: bool = False) -> dict[str, float]:
        """把文本转为 TF-IDF 向量（查询侧可选 sublinear BM25 词频饱和抑制重复词劫持）。"""
        tokens = tokenize_with_bigrams(text); tf = Counter(tokens); total = len(tokens) if tokens else 1
        if not sublinear: return {token: (count / total) * self.idf[token] for token, count in tf.items() if token in self.idf}
        return {token: (((2.2 * count) / (1.2 + count)) / total) * self.idf[token] for token, count in tf.items() if token in self.idf}
def cosine_similarity(vec_a: dict[str, float], vec_b: dict[str, float]) -> float:
    """两个稀疏向量的余弦相似度（按较短向量遍历避免全集交集构造）。"""
    if not vec_a or not vec_b: return 0.0
    short, long_v = (vec_a, vec_b) if len(vec_a) <= len(vec_b) else (vec_b, vec_a); dot = sum(v * long_v[k] for k, v in short.items() if k in long_v)
    if dot == 0.0: return 0.0
    norm_a = math.sqrt(sum(v * v for v in vec_a.values())); norm_b = math.sqrt(sum(v * v for v in vec_b.values()))
    if norm_a == 0 or norm_b == 0: return 0.0
    return dot / (norm_a * norm_b)
_quota_state_cache: dict | None = None
_quota_state_mtime: float = -1.0
_cost_profiles_cache: dict | None = None
_cost_profiles_mtime: float = -1.0
def _load_quota_state() -> dict:
    global _quota_state_cache, _quota_state_mtime
    quota_path = _paths.state_path("quota.json")
    try:
        mtime = quota_path.stat().st_mtime
    except OSError:
        return {}
    if _quota_state_cache is not None and mtime == _quota_state_mtime: return _quota_state_cache
    try:
        data = json.loads(quota_path.read_bytes())
    except (json.JSONDecodeError, OSError):
        data = {}
    _quota_state_cache = data if isinstance(data, dict) else {}; _quota_state_mtime = mtime; return _quota_state_cache
def _quota_ratio(engine: str, quota_state: dict, profiles: dict | None = None) -> float:
    info = quota_state.get(engine) or {}; profile = (profiles if profiles is not None else _load_cost_profiles()).get(engine) or {}; limit = profile.get("limit")
    if not isinstance(limit, (int, float)) or limit <= 0: limit = info.get("limit")
    if limit is None or limit <= 0: return 1.0
    used = info.get("used", 0) or 0; return max(0.0, float(limit - used) / float(limit))
def _load_cost_profiles() -> dict:
    global _cost_profiles_cache, _cost_profiles_mtime
    tiers_path = BACKENDS_DIR / "quota_profiles.json"
    try:
        mtime = tiers_path.stat().st_mtime
    except OSError:
        return {}
    if _cost_profiles_cache is not None and mtime == _cost_profiles_mtime: return _cost_profiles_cache
    try:
        data = json.loads(tiers_path.read_bytes())
    except (json.JSONDecodeError, OSError):
        data = {}
    _cost_profiles_cache = data if isinstance(data, dict) else {}; _cost_profiles_mtime = mtime; return _cost_profiles_cache
_cost_factor_tiers: dict | None = None
def _cost_factor(engine: str, profiles: dict | None = None) -> float:
    global _cost_factor_tiers
    if profiles is None: profiles = _load_cost_profiles()
    profile = profiles.get(engine, {})
    if not isinstance(profile, dict): return 1.0
    tier = profile.get("cost_tier", "free")
    if _cost_factor_tiers is None:
        try:
            from config import _COST_FACTOR_BY_TIER
            _cost_factor_tiers = _COST_FACTOR_BY_TIER
        except Exception:
            _cost_factor_tiers = {}
    return _cost_factor_tiers.get(tier, 1.0)
class SemanticRouter:
    """TF-IDF 语义路由引擎（v2 增强版）。"""
    def __init__(self):
        self.vectorizer = TfidfVectorizer()
        self.engine_names: list[str] = []
        self.engine_vectors: dict[str, dict[str, float]] = {}
        self.boost_keywords: dict[str, dict[str, float]] = {}
        self.boost_combos: dict[str, dict[str, float]] = {}
        self._postings: dict[str, list[tuple[str, float]]] = {}
        self._boost_kw_norm: dict[str, list[tuple[str, str, float]]] = {}
        self._boost_combo_norm: dict[str, list[tuple[str, tuple[str, ...], float]]] = {}
        self._loaded = False
        self._profiles_mtime: float = 0.0
    def _ensure_loaded(self) -> None:
        if self._loaded:
            try:
                mtime = DOMAIN_PROFILES_PATH.stat().st_mtime
                if mtime == self._profiles_mtime: return
            except OSError:
                return
            self._loaded = False; self.engine_names.clear(); self.engine_vectors.clear(); self.boost_keywords.clear(); self.boost_combos.clear()
            self._postings.clear(); self._boost_kw_norm.clear(); self._boost_combo_norm.clear()
        if not DOMAIN_PROFILES_PATH.exists(): self._loaded = True; self._profiles_mtime = 0.0; return
        try:
            st = DOMAIN_PROFILES_PATH.stat()
        except OSError:
            self._loaded = True; self._profiles_mtime = 0.0; return
        cache_sig = (1, str(DOMAIN_PROFILES_PATH), st.st_mtime_ns, st.st_size); cache_path = None
        try:
            import os, pickle
            cache_root = os.environ.get("ARGO_STATE_DIR", "").strip() or os.path.join(os.environ.get("XDG_CACHE_HOME", "").strip() or os.path.expanduser("~/.cache"), "unified-search"); cache_path = Path(cache_root) / "tfidf_router.pkl"
            if cache_path.exists():
                blob = pickle.loads(cache_path.read_bytes())
                if isinstance(blob, tuple) and len(blob) == 9 and blob[0] == cache_sig:
                    (_, self.engine_names, self.engine_vectors, self.boost_keywords, self.boost_combos, self._postings, self._boost_kw_norm, self._boost_combo_norm, self.vectorizer) = blob
                    self._profiles_mtime = st.st_mtime; self._loaded = True; return
        except Exception:
            pass
        try:
            profiles = json.loads(DOMAIN_PROFILES_PATH.read_bytes())
        except (json.JSONDecodeError, OSError):
            self._loaded = True; self._profiles_mtime = 0.0; return
        corpus = []
        for name, profile in profiles.items():
            if name.startswith("_"): continue
            self.engine_names.append(name); b_kw = profile.get("boost_keywords", {}); b_cb = profile.get("boost_combos", {}); self.boost_keywords[name] = b_kw; self.boost_combos[name] = b_cb
            self._boost_kw_norm[name] = [(kw, kw.lower(), weight - 1.0) for kw, weight in b_kw.items()]; self._boost_combo_norm[name] = [(combo, tuple(w.lower() for w in combo.split()), bonus) for combo, bonus in b_cb.items()]
            corpus.append(" ".join(profile.get("documents", [])))
        if corpus:
            self.vectorizer.fit(corpus)
            postings: dict[str, list[tuple[str, float]]] = {}
            for i, name in enumerate(self.engine_names):
                vec = self.vectorizer.transform(corpus[i]); self.engine_vectors[name] = vec; norm = math.sqrt(sum(v * v for v in vec.values()))
                if norm > 0:
                    inv_n = 1.0 / norm
                    for tok, val in vec.items(): postings.setdefault(tok, []).append((name, val * inv_n))
            self._postings = postings
        self._profiles_mtime = st.st_mtime; self._loaded = True
        if cache_path is not None:
            try:
                import pickle
                cache_path.parent.mkdir(parents=True, exist_ok=True); tmp = cache_path.with_suffix(".pkl.tmp")
                tmp.write_bytes(pickle.dumps((cache_sig, self.engine_names, self.engine_vectors, self.boost_keywords, self.boost_combos, self._postings, self._boost_kw_norm, self._boost_combo_norm, self.vectorizer), protocol=pickle.HIGHEST_PROTOCOL))
                tmp.replace(cache_path)
            except Exception:
                pass
    def _score_engine(self, name: str, q_lower: str, sim: float,
                      quota_aware: bool, quota_state: dict, cost_profiles: dict) -> tuple[float, str]:
        parts = []; boost = 1.0; hit_kws = []; kw_entries = self._boost_kw_norm.get(name)
        if kw_entries is not None:
            for kw, kw_low, delta in kw_entries:
                if kw_low in q_lower: boost += delta; hit_kws.append(kw)
        else:
            for kw, weight in self.boost_keywords.get(name, {}).items():
                if kw.lower() in q_lower: boost += weight - 1.0; hit_kws.append(kw)
        if hit_kws: parts.append(f"boost关键词:{','.join(hit_kws)}")
        hit_combos = []; combo_entries = self._boost_combo_norm.get(name)
        if combo_entries is not None:
            for combo, words_low, bonus in combo_entries:
                if all(w in q_lower for w in words_low): boost += bonus; hit_combos.append(combo)
        else:
            for combo, bonus in self.boost_combos.get(name, {}).items():
                if all(w.lower() in q_lower for w in combo.split()): boost += bonus; hit_combos.append(combo)
        if hit_combos: parts.append(f"combo:{','.join(hit_combos)}")
        final_score = sim * boost; cf = _cost_factor(name, cost_profiles)
        if cf < 1.0: final_score *= cf; parts.append(f"cost={cf}")
        if quota_aware and quota_state:
            qr = _quota_ratio(name, quota_state, cost_profiles)
            if qr < 0.2:
                final_score *= qr * 2
                parts.append(f"配额紧张({qr:.0%})")
            elif qr < 0.5:
                final_score *= 0.5 + qr
                parts.append(f"配额偏低({qr:.0%})")
        reason = f"sim={sim:.3f}" + (f", {', '.join(parts)}" if parts else "")
        return round(final_score, 4), reason
    def route(self, query: str, top_k: int = 3, quota_aware: bool = True) -> list[tuple[str, float, str]]:
        """路由查询到最匹配的引擎（AC-IGTR 倒排稀疏张量积 + 信息增益特异性共振）。"""
        self._ensure_loaded()
        if not self.engine_names: return [("anysearch", 0.0, "无领域文档，回退 AnySearch")]
        query_vec = self.vectorizer.transform(query, sublinear=True); q_norm = math.sqrt(sum(v * v for v in query_vec.values())) if query_vec else 0.0
        sim_by_eng: dict[str, float] = {}
        if q_norm > 0.0 and self._postings:
            inv_qn = 1.0 / q_norm
            for tok, qv in query_vec.items():
                posts = self._postings.get(tok)
                if not posts: continue
                q_unit = qv * inv_qn
                for eng_name, e_unit in posts: sim_by_eng[eng_name] = sim_by_eng.get(eng_name, 0.0) + q_unit * e_unit
        quota_state = _load_quota_state() if quota_aware else {}; cost_profiles = _load_cost_profiles()
        q_lower = query.lower()  # 一次即可，避免每个引擎重复 lower
        use_postings = bool(self._postings)
        # 零相似度引擎分数恒为 0：只对 sim 非零的引擎算分，零分条目按需惰性补齐。
        pos: dict[int, tuple[str, float, str]] = {}
        for idx, name in enumerate(self.engine_names):
            sim = sim_by_eng.get(name, 0.0) if use_postings else cosine_similarity(query_vec, self.engine_vectors.get(name, {}))
            if sim:
                pos[idx] = (name, *self._score_engine(name, q_lower, sim, quota_aware, quota_state, cost_profiles))
        ranked = sorted(((entry[1], idx, entry) for idx, entry in pos.items()), key=lambda x: (-x[0], x[1]))
        if len(ranked) >= top_k and ranked[top_k - 1][0] > 0:
            return [(entry[0], score, entry[2]) for score, _, entry in ranked[:top_k]]
        out = [(score, idx, entry) for score, idx, entry in ranked if score > 0][:top_k]
        if len(out) < top_k:
            zeros = []
            for idx, name in enumerate(self.engine_names):
                if len(out) + len(zeros) >= top_k: break
                entry = pos.get(idx)
                if entry is None:
                    zeros.append((0.0, idx, (name, 0.0, None)))
                elif entry[1] == 0:
                    zeros.append((0.0, idx, entry))
            out.extend(zeros)
        if len(out) < top_k:
            negs = [(score, idx, entry) for score, idx, entry in ranked if score < 0]
            out.extend(negs[:top_k - len(out)])
        result = []
        for score, _, entry in out:
            name, sc, reason = entry
            if reason is None:
                sc, reason = self._score_engine(name, q_lower, 0.0, quota_aware, quota_state, cost_profiles)
            result.append((name, sc, reason))
        return result

    def should_parallel(self, query: str, scores: list[tuple[str, float, str]]) -> bool:
        """判断是否需要多路并行搜索。"""
        research_signals = ["分析", "研究", "格局", "趋势", "深度", "全面", "详细", "research", "analysis", "comprehensive", "deep", "对比", "评测", "推荐", "review", "comparison"]
        if any(kw in query.lower() for kw in research_signals): return True
        if not scores or scores[0][1] < 0.15: return True
        if len(scores) >= 2 and scores[0][1] > 0:
            gap = (scores[0][1] - scores[1][1]) / scores[0][1]
            if gap < 0.2: return True
        return False
_router: Optional[SemanticRouter] = None
def get_router() -> SemanticRouter:
    global _router
    if _router is None: _router = SemanticRouter()
    return _router
def semantic_route(query: str, top_k: int = 3) -> list[tuple[str, float, str]]:
    """便捷函数：语义路由。"""
    return get_router().route(query, top_k=top_k)
if __name__ == "__main__":
    import sys
    test_queries = sys.argv[1:] if len(sys.argv) > 1 else ["英伟达最新财报", "Python 异步编程最佳实践", "2026年AI芯片行业竞争格局", "美联储加息对股市影响", "笔记本电脑推荐 2026", "小米汽车销量", "latest AI research papers", "transformer attention mechanism paper", "北京旅游攻略", "基金定投策略"]
    router = get_router()
    print(f"{'查询':<35} {'最优引擎':<12} {'分数':<8} {'Top-3':<35}")
    print("-" * 100)
    for q in test_queries:
        scores = router.route(q, top_k=3); best = scores[0] if scores else ("?", 0, "")
        top3 = ", ".join(f"{n}:{s:.3f}" for n, s, _ in scores[:3])
        print(f"{q:<35} {best[0]:<12} {best[1]:<8.4f} {top3:<35}")
