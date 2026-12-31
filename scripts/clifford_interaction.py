#!/usr/bin/env python3
"""clifford_interaction.py — CliffordNet 几何代数多轨交互引擎（零外部依赖）。

基于 CliffordNet (arXiv:2601.06793v2) 的核心数学机制，将几何积
    uv = u · v + u ∧ v
映射到 Argo 多轨并行研究与子智能体协同：
  1. 双尺度上下文（Local-Global Duality）：
     C_i = ΔH_i + β · C_glo，其中 ΔH_i = C_loc(H_i) - H_i 为离散拉普拉斯高通差分，
     C_glo = (1/K) Σ H_k 为全局语义平均场。
  2. 稀疏滚动环交互（Sparse Rolling on Z_K，严格 O(K·|S|) 线性复杂度）：
     - 内积 u · v（Coherence / 各向异性扩散）：度量跨轨语义一致性、提取交叉印证核心，
       并捕获「URL 不同但内容同质」的语义同质化。
     - 外积 u ∧ v（Wedge / 几何力矩）：度量正交信息增益，检测同实体下的跨轨数值/极性张力，
       并为补漏子代理生成正交旋转探索方向。
  3. 门控几何残差（GGR / No-FFN 压缩）：
     按「相关性 × (一致性 + 正交新颖度)」给来源与发现打信息密度分，
     为综合阶段与后续子代理提供 O(1) 紧凑上下文包，避免全量堆叠导致的上下文膨胀。
"""
from __future__ import annotations

import math
import os
import re
from collections import Counter
from typing import Any

# 默认阈值（可通过环境变量覆盖）
DEFAULT_COHERENCE_MAX = 0.72
DEFAULT_GLOBAL_BETA = 0.5
DEFAULT_NUMERIC_DIVERGENCE = 0.25

_STOPWORDS = frozenset({
    "is", "in", "on", "of", "to", "by", "as", "at", "an", "be", "or", "it", "we", "do", "no", "so", "up", "if",
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "had", "not", "but", "can", "will", "about", "into", "more",
    "than", "also", "been", "being", "its", "their", "they", "them", "which",
    "when", "what", "where", "who", "how", "why", "all", "any", "each", "other",
    "some", "such", "only", "very", "just", "over", "under", "between", "after",
    "before", "during", "through", "using", "used", "based", "http", "https",
    "www", "com", "org", "net", "html", "pdf", "news", "report", "source",
    "的", "了", "在", "是", "和", "与", "及", "对", "为", "中", "上", "下",
    "有", "不", "也", "就", "都", "而", "被", "将", "把", "等", "于", "或",
    "但", "并", "以", "由", "从", "到", "可", "能", "会", "这", "那", "其",
    "我们", "他们", "通过", "进行", "相关", "主要", "包括", "显示", "表示",
})

_LATIN_RE = re.compile(r"[a-z][a-z0-9_+-]{1,24}")
_CJK_SEQ_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_NUM_UNIT_RE = re.compile(
    r"(?<![a-zA-Z0-9.])(\d+(?:,\d{3})*(?:\.\d+)?)\s*"
    r"(%|％|亿美元|亿元|万元|亿|万|千|倍|ms|s|秒|分钟|小时|天|年|次|个|家|款|%|b|bn|billion|m|mn|million|k|gb|mb|tb|tok/s|tps|fps)?",
    re.IGNORECASE,
)

_POS_POLARITY_RE = re.compile(
    r"(?:领先|增长|上升|突破|显著优于|高于|支持|证实|成立|通过|盈利|正向|推荐|outperform|surpass|increase|growth|higher|confirmed|verified|beats|superior|gain)",
    re.IGNORECASE,
)
_NEG_POLARITY_RE = re.compile(
    r"(?:下滑|下降|衰退|失败|落后|低于|驳斥|证伪|否认|亏损|风险|不足|缺陷|质疑|decline|decrease|drop|fail|lower|refute|falsif|denied|deficit|worse|inferior|flaw|risk)",
    re.IGNORECASE,
)

_UNIT_SCALE: dict[str, tuple[str, float]] = {
    "%": ("pct", 1.0),
    "％": ("pct", 1.0),
    "亿美元": ("usd", 1e8),
    "billion": ("amount", 1e9),
    "bn": ("amount", 1e9),
    "b": ("amount", 1e9),
    "million": ("amount", 1e6),
    "mn": ("amount", 1e6),
    "m": ("amount", 1e6),
    "k": ("amount", 1e3),
    "亿元": ("cny", 1e8),
    "万元": ("cny", 1e4),
    "亿": ("count", 1e8),
    "万": ("count", 1e4),
    "千": ("count", 1e3),
    "ms": ("time_ms", 1.0),
    "s": ("time_ms", 1000.0),
    "秒": ("time_ms", 1000.0),
    "倍": ("ratio", 1.0),
    "gb": ("bytes_mb", 1024.0),
    "mb": ("bytes_mb", 1.0),
    "tb": ("bytes_mb", 1024.0 * 1024.0),
}


def clifford_enabled() -> bool:
    """Clifford 几何交互开关（默认开；ARGO_CLIFFORD_INTERACTION=0 退回旧逻辑）。"""
    raw = str(os.environ.get("ARGO_CLIFFORD_INTERACTION", "1") or "1").strip().lower()
    return raw not in ("0", "false", "no", "off", "disable", "disabled")


def coherence_threshold() -> float:
    raw = str(os.environ.get("ARGO_CLIFFORD_COHERENCE_MAX", "") or "").strip()
    if raw:
        try:
            v = float(raw)
            if 0.1 <= v <= 0.99:
                return v
        except ValueError:
            pass
    return DEFAULT_COHERENCE_MAX


def tokenize(text: str) -> list[str]:
    """轻量双语词元化：英文词 + 中文 2-gram，过滤停用词。"""
    if not text:
        return []
    low = text.lower()
    tokens: list[str] = []
    for m in _LATIN_RE.findall(low):
        if m not in _STOPWORDS:
            tokens.append(m)
    for seq in _CJK_SEQ_RE.findall(text):
        if len(seq) <= 4 and seq not in _STOPWORDS:
            tokens.append(seq)
        # 2-gram 保证中文短语匹配鲁棒性
        for i in range(len(seq) - 1):
            bg = seq[i:i + 2]
            if bg not in _STOPWORDS:
                tokens.append(bg)
    return tokens


def _track_text(row: dict[str, Any]) -> str:
    parts: list[str] = []
    if row.get("summary"):
        parts.append(str(row["summary"]))
    for f in row.get("findings") or []:
        parts.append(str(f))
    for s in row.get("sources") or []:
        if isinstance(s, dict):
            parts.append(str(s.get("title") or ""))
            parts.append(str(s.get("claim") or ""))
            parts.append(str(s.get("excerpt") or ""))
    return " ".join(p for p in parts if p)


def _source_text(src: dict[str, Any]) -> str:
    return " ".join(
        str(src.get(k) or "") for k in ("title", "claim", "excerpt") if src.get(k)
    )


def _build_tfidf_vectors(texts: list[str]) -> tuple[list[dict[str, float]], dict[str, float]]:
    """构建 L2 归一化稀疏 TF-IDF 特征向量，返回 (vectors, idf_map)。"""
    n = len(texts)
    if n == 0:
        return [], {}
    doc_tfs: list[Counter[str]] = []
    df: Counter[str] = Counter()
    for t in texts:
        toks = tokenize(t)
        c = Counter(toks)
        doc_tfs.append(c)
        for k in c:
            df[k] += 1
    idf: dict[str, float] = {
        term: math.log((n + 1.0) / (cnt + 1.0)) + 1.0
        for term, cnt in df.items()
    }
    vecs: list[dict[str, float]] = []
    for c in doc_tfs:
        if not c:
            vecs.append({})
            continue
        raw = {term: (1.0 + math.log(cnt)) * idf[term] for term, cnt in c.items()}
        norm = math.sqrt(sum(v * v for v in raw.values()))
        if norm > 1e-12:
            vecs.append({k: v / norm for k, v in raw.items()})
        else:
            vecs.append({})
    return vecs, idf


def _vectorize_with_idf(text: str, idf: dict[str, float]) -> dict[str, float]:
    toks = tokenize(text)
    if not toks:
        return {}
    c = Counter(toks)
    default_idf = math.log(2.0) + 1.0
    raw = {term: (1.0 + math.log(cnt)) * idf.get(term, default_idf) for term, cnt in c.items()}
    norm = math.sqrt(sum(v * v for v in raw.values()))
    return {k: v / norm for k, v in raw.items()} if norm > 1e-12 else {}


def _dot(u: dict[str, float], v: dict[str, float]) -> float:
    if not u or not v:
        return 0.0
    if len(u) > len(v):
        u, v = v, u
    return sum(val * v.get(k, 0.0) for k, val in u.items())


def _norm(u: dict[str, float]) -> float:
    return math.sqrt(sum(val * val for val in u.values()))


def _normalize(u: dict[str, float]) -> dict[str, float]:
    n = _norm(u)
    return {k: val / n for k, val in u.items()} if n > 1e-12 else {}


def _add_scaled(a: dict[str, float], b: dict[str, float], scale_b: float = 1.0) -> dict[str, float]:
    out = dict(a)
    for k, val in b.items():
        nv = out.get(k, 0.0) + val * scale_b
        if abs(nv) > 1e-12:
            out[k] = nv
        elif k in out:
            del out[k]
    return out


def clifford_geometric_product(
    u: dict[str, float],
    v: dict[str, float],
    *,
    top_k: int = 5,
) -> dict[str, Any]:
    """计算两特征向量间的 Clifford 几何积分解 uv = u·v + u∧v。

    返回：
      - coherence: u·v ∈ [0, 1]（标量内积，对齐/共识强度）
      - wedge_norm: ||u∧v|| = sqrt(max(0, 1 - (u·v)^2)) = sin(θ)（外积双向量模长，正交张力）
      - aligned_terms: 内积贡献最高的前 top_k 个共识词元
      - u_orthogonal_terms: u 相对 v 的正交边缘词元（u_⊥v = u - (u·v)v 的主分量）
      - v_orthogonal_terms: v 相对 u 的正交盲区词元（v_⊥u = v - (u·v)u 的主分量）
    """
    if not u or not v:
        return {
            "coherence": 0.0,
            "wedge_norm": 1.0 if (u or v) else 0.0,
            "aligned_terms": [],
            "u_orthogonal_terms": sorted(u, key=u.get, reverse=True)[:top_k],  # type: ignore[arg-type]
            "v_orthogonal_terms": sorted(v, key=v.get, reverse=True)[:top_k],  # type: ignore[arg-type]
        }
    coh = max(0.0, min(1.0, _dot(u, v)))
    wedge = math.sqrt(max(0.0, 1.0 - coh * coh))

    aligned_scores = {k: u[k] * v[k] for k in u if k in v}
    aligned_terms = [k for k, _ in sorted(aligned_scores.items(), key=lambda x: -x[1])[:top_k]]

    # 正交分量投影：u_⊥v = u - (u·v)v，仅保留正向突出维度
    u_perp = {k: val - coh * v.get(k, 0.0) for k, val in u.items()}
    u_orth = [k for k, val in sorted(u_perp.items(), key=lambda x: -x[1]) if val > 0.05][:top_k]

    v_perp = {k: val - coh * u.get(k, 0.0) for k, val in v.items()}
    v_orth = [k for k, val in sorted(v_perp.items(), key=lambda x: -x[1]) if val > 0.05][:top_k]

    return {
        "coherence": round(coh, 4),
        "wedge_norm": round(wedge, 4),
        "aligned_terms": aligned_terms,
        "u_orthogonal_terms": u_orth,
        "v_orthogonal_terms": v_orth,
    }


def _extract_numeric_claims(row: dict[str, Any]) -> list[dict[str, Any]]:
    """提取轨道内带上下文锚点与归一化单位的数值主张，用于跨轨张力检测。"""
    claims: list[dict[str, Any]] = []
    sources = row.get("sources") or []
    tid = str(row.get("track_id") or "")
    for idx, s in enumerate(sources):
        if not isinstance(s, dict):
            continue
        text = _source_text(s)
        if not text:
            continue
        skey = str(s.get("key") or f"{tid}#src{idx + 1}")
        title = str(s.get("title") or "")[:80]
        for m in _NUM_UNIT_RE.finditer(text):
            raw_num = m.group(1).replace(",", "")
            raw_unit = (m.group(2) or "").strip()
            try:
                val = float(raw_num)
            except ValueError:
                continue
            # 跳过明显年份（1900-2099 无单位）与极小序号
            if not raw_unit and 1900 <= val <= 2099 and val == int(val):
                continue
            if not raw_unit and val < 2:
                continue
            unit_key, scale = _UNIT_SCALE.get(raw_unit.lower(), (raw_unit.lower() or "plain", 1.0))
            if unit_key == "plain":
                # 无单位数字容易误报（如版本号、页码），仅在带单位时做跨轨数值冲突判定
                continue
            start = max(0, m.start() - 48)
            end = min(len(text), m.end() + 48)
            ctx_tokens = set(tokenize(text[start:end]))
            if not ctx_tokens:
                continue
            claims.append({
                "track_id": tid,
                "source_key": skey,
                "title": title,
                "raw": f"{m.group(1)}{raw_unit}",
                "value": val * scale,
                "unit_family": unit_key,
                "ctx_tokens": ctx_tokens,
            })
    return claims


def _polarity_signal(text: str) -> int:
    pos = len(_POS_POLARITY_RE.findall(text))
    neg = len(_NEG_POLARITY_RE.findall(text))
    if pos >= 2 and pos >= neg * 2:
        return 1
    if neg >= 2 and neg >= pos * 2:
        return -1
    return 0


def _detect_pair_tensions(
    row_a: dict[str, Any],
    row_b: dict[str, Any],
    gp: dict[str, Any],
    claims_a: list[dict[str, Any]],
    claims_b: list[dict[str, Any]],
    numeric_divergence: float = DEFAULT_NUMERIC_DIVERGENCE,
) -> list[dict[str, Any]]:
    """在环相邻轨道对之间，利用内积锚点 + 外积张力识别跨轨数值与极性冲突。"""
    tensions: list[dict[str, Any]] = []
    tid_a = str(row_a.get("track_id") or "")
    tid_b = str(row_b.get("track_id") or "")
    seen_pairs: set[tuple[str, str, str]] = set()

    # 1. 同单位簇 + 同上下文实体锚点下的数值分歧
    for ca in claims_a:
        for cb in claims_b:
            if ca["unit_family"] != cb["unit_family"]:
                continue
            shared_ctx = ca["ctx_tokens"] & cb["ctx_tokens"]
            if len(shared_ctx) < 2:
                continue
            va, vb = ca["value"], cb["value"]
            denom = max(abs(va), abs(vb), 1e-9)
            rel_diff = abs(va - vb) / denom
            if rel_diff < numeric_divergence:
                continue
            anchor = " ".join(sorted(shared_ctx)[:3])
            sig = (ca["unit_family"], ca["raw"], cb["raw"])
            if sig in seen_pairs:
                continue
            seen_pairs.add(sig)
            tensions.append({
                "kind": "numeric_conflict",
                "track_a": tid_a,
                "track_b": tid_b,
                "source_a": ca["source_key"],
                "source_b": cb["source_key"],
                "entity": anchor,
                "value_a": ca["raw"],
                "value_b": cb["raw"],
                "rel_diff": round(rel_diff, 3),
                "coherence": gp["coherence"],
                "wedge_norm": gp["wedge_norm"],
                "detail": (
                    f"跨轨数值张力（{tid_a} vs {tid_b}）：围绕「{anchor}」，"
                    f"[{ca['source_key']}] 给出 {ca['raw']}，而 [{cb['source_key']}] 给出 {cb['raw']} "
                    f"（偏差 {rel_diff * 100:.0f}%，wedge={gp['wedge_norm']:.2f}）"
                ),
            })
            if len(tensions) >= 2:
                break
        if len(tensions) >= 2:
            break

    # 2. 同主题高共享锚点但极性相反（正向断言 vs 负向证伪）
    if not tensions and gp["aligned_terms"] and gp["wedge_norm"] >= 0.45:
        pol_a = _polarity_signal(_track_text(row_a))
        pol_b = _polarity_signal(_track_text(row_b))
        if pol_a != 0 and pol_b != 0 and pol_a == -pol_b:
            anchor = " ".join(gp["aligned_terms"][:3])
            src_a = (row_a.get("sources") or [{}])[0].get("key") or tid_a
            src_b = (row_b.get("sources") or [{}])[0].get("key") or tid_b
            tensions.append({
                "kind": "polarity_conflict",
                "track_a": tid_a,
                "track_b": tid_b,
                "source_a": str(src_a),
                "source_b": str(src_b),
                "entity": anchor,
                "coherence": gp["coherence"],
                "wedge_norm": gp["wedge_norm"],
                "detail": (
                    f"跨轨极性张力（{tid_a} vs {tid_b}）：围绕「{anchor}」结论方向相反"
                    f"（[{src_a}] 与 [{src_b}]，wedge={gp['wedge_norm']:.2f}），需补证核实边界条件"
                ),
            })

    return tensions


def analyze_tracks_clifford(
    results: list[dict[str, Any]],
    *,
    question: str = "",
    shifts: tuple[int, ...] = (1, 2),
    beta_global: float = DEFAULT_GLOBAL_BETA,
    coherence_max: float | None = None,
) -> dict[str, Any]:
    """对多轨研究结果执行 Clifford 几何交互分析（严格 O(K·|S|) 复杂度）。

    返回完整几何交互报告，包含：
      - enabled, track_count, shifts, complexity
      - mean_coherence, max_coherence, mean_wedge_norm, semantic_homogenized
      - coherence_core: 全局共识锚点词
      - saturated_terms: 过度同质化的高频共识词（供差异化重跑正交避让）
      - ring_interactions: 稀疏环交互明细
      - track_profiles: 每轨的局部拉普拉斯 ΔH 强度、全局对齐度、正交盲区词
      - wedge_tensions: 自动发现的跨轨数值/极性冲突列表
      - ggr_source_scores: 每条来源的门控几何残差（GGR）信息密度分
    """
    thr_coh = coherence_threshold() if coherence_max is None else float(coherence_max)
    valid = [r for r in (results or []) if not r.get("error") and (r.get("sources") or r.get("findings") or r.get("summary"))]
    k = len(valid)
    if k < 2:
        return {
            "enabled": True,
            "track_count": k,
            "shifts": [],
            "complexity": f"O({k})",
            "mean_coherence": 0.0,
            "max_coherence": 0.0,
            "mean_wedge_norm": 0.0,
            "coherence_threshold": thr_coh,
            "semantic_homogenized": False,
            "coherence_core": [],
            "saturated_terms": [],
            "ring_interactions": [],
            "track_profiles": {},
            "wedge_tensions": [],
            "ggr_source_scores": {},
        }

    # 有效稀疏环步长（避免 K<=3 时重复对）
    eff_shifts = tuple(sorted({s % k for s in shifts if 0 < (s % k) < k}))
    if not eff_shifts:
        eff_shifts = (1,)

    texts = [_track_text(r) for r in valid]
    vecs, idf = _build_tfidf_vectors(texts)

    # 1. 全局平均场 C_glo = (1/K) Σ H_k
    glo_raw: dict[str, float] = {}
    for v in vecs:
        glo_raw = _add_scaled(glo_raw, v, 1.0 / k)
    c_glo = _normalize(glo_raw)

    # 2. 稀疏滚动环交互（O(K·|S|)）
    ring_interactions: list[dict[str, Any]] = []
    seen_undirected: set[tuple[int, int]] = set()
    claims_by_idx = [_extract_numeric_claims(r) for r in valid]
    wedge_tensions: list[dict[str, Any]] = []
    coherences: list[float] = []
    wedges: list[float] = []
    aligned_counter: Counter[str] = Counter()

    for i in range(k):
        for s in eff_shifts:
            j = (i + s) % k
            pair_key = (min(i, j), max(i, j))
            if pair_key in seen_undirected:
                continue
            seen_undirected.add(pair_key)
            gp = clifford_geometric_product(vecs[i], vecs[j], top_k=5)
            coherences.append(gp["coherence"])
            wedges.append(gp["wedge_norm"])
            for t in gp["aligned_terms"]:
                aligned_counter[t] += 1
            ring_interactions.append({
                "shift": s,
                "track_a": str(valid[i].get("track_id") or f"track-{i + 1}"),
                "track_b": str(valid[j].get("track_id") or f"track-{j + 1}"),
                **gp,
            })
            pair_tensions = _detect_pair_tensions(
                valid[i], valid[j], gp, claims_by_idx[i], claims_by_idx[j]
            )
            wedge_tensions.extend(pair_tensions)

    # 3. 每轨局部-全局双尺度画像（C_i = ΔH_i + β·C_glo）
    track_profiles: dict[str, dict[str, Any]] = {}
    for i, row in enumerate(valid):
        tid = str(row.get("track_id") or f"track-{i + 1}")
        # 局部邻域平均 C_loc(H_i)
        loc_raw: dict[str, float] = {}
        for s in eff_shifts:
            loc_raw = _add_scaled(loc_raw, vecs[(i + s) % k], 1.0 / len(eff_shifts))
        # 离散拉普拉斯高通差分 ΔH_i = C_loc(H_i) - H_i
        delta_h = _add_scaled(loc_raw, vecs[i], -1.0)
        # 混合双尺度场 C_i = ΔH_i + β·C_glo
        hybrid_c = _normalize(_add_scaled(delta_h, c_glo, beta_global))
        gp_glo = clifford_geometric_product(vecs[i], c_glo, top_k=5)
        gp_hyb = clifford_geometric_product(vecs[i], hybrid_c, top_k=5)
        track_profiles[tid] = {
            "global_coherence": gp_glo["coherence"],
            "global_wedge_norm": gp_glo["wedge_norm"],
            "laplacian_energy": round(_norm(delta_h), 4),
            "unique_edge_terms": gp_glo["u_orthogonal_terms"],
            "blind_spot_terms": gp_hyb["v_orthogonal_terms"],
            "aligned_core_terms": gp_glo["aligned_terms"],
        }

    # 4. 门控几何残差（GGR）来源信息密度打分
    q_vec = _vectorize_with_idf(question, idf) if question else {}
    ggr_source_scores: dict[str, dict[str, float]] = {}
    for row in valid:
        for src in row.get("sources") or []:
            if not isinstance(src, dict):
                continue
            skey = str(src.get("key") or src.get("url") or "")
            if not skey:
                continue
            svec = _vectorize_with_idf(_source_text(src), idf)
            coh_g = max(0.0, min(1.0, _dot(svec, c_glo)))
            wedge_nov = math.sqrt(max(0.0, 1.0 - coh_g * coh_g))
            q_align = max(0.0, min(1.0, _dot(svec, q_vec))) if q_vec else 0.5
            base_rel = float(src.get("relevance")) if src.get("relevance") is not None else max(0.35, q_align)
            # GGR 密度：相关性 × 几何完整性（既奖励共识印证，又显著奖励正交新颖信息）
            ggr_density = round(base_rel * (0.45 * coh_g + 0.55 * wedge_nov + 0.15), 4)
            ggr_source_scores[skey] = {
                "ggr_density": ggr_density,
                "coherence": round(coh_g, 4),
                "wedge_novelty": round(wedge_nov, 4),
            }

    mean_coh = round(sum(coherences) / len(coherences), 4) if coherences else 0.0
    max_coh = round(max(coherences), 4) if coherences else 0.0
    mean_wedge = round(sum(wedges) / len(wedges), 4) if wedges else 0.0
    semantic_homogenized = bool(coherences and mean_coh >= thr_coh)

    coherence_core = [t for t, _ in sorted(c_glo.items(), key=lambda x: -x[1])[:6]]
    saturated_terms = [t for t, cnt in aligned_counter.most_common(6) if cnt >= 2] or coherence_core[:4]

    return {
        "enabled": True,
        "track_count": k,
        "shifts": list(eff_shifts),
        "complexity": f"O({k}*{len(eff_shifts)})",
        "mean_coherence": mean_coh,
        "max_coherence": max_coh,
        "mean_wedge_norm": mean_wedge,
        "coherence_threshold": thr_coh,
        "semantic_homogenized": semantic_homogenized,
        "coherence_core": coherence_core,
        "saturated_terms": saturated_terms,
        "ring_interactions": ring_interactions,
        "track_profiles": track_profiles,
        "wedge_tensions": wedge_tensions[:6],
        "ggr_source_scores": ggr_source_scores,
    }


def plan_clifford_followups(
    analysis: dict[str, Any],
    question: str,
    tracks: list[dict[str, Any]] | None = None,
    *,
    max_tracks: int = 2,
    existing_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """基于 Clifford 外积张力（Wedge Torque）与正交盲区，生成靶向补漏/核验轨道。"""
    limit = max(0, int(max_tracks))
    if limit == 0 or not analysis or not analysis.get("enabled"):
        return []
    seen = set(existing_ids or ())
    out: list[dict[str, Any]] = []
    q_clean = (question or "").strip()
    by_id = {str(t.get("id") or ""): t for t in (tracks or [])}

    # 1. 优先为跨轨数值/极性张力生成「外积对账轨道」（Wedge Reconciliation）
    for idx, t in enumerate(analysis.get("wedge_tensions") or []):
        if len(out) >= limit:
            break
        fid = f"wedge-reconcile-{idx + 1}"
        if fid in seen:
            continue
        seen.add(fid)
        entity = str(t.get("entity") or "").strip()
        q_part = f"{q_clean[:80]} {entity} 官方 一手 核实 口径".strip()[:200]
        out.append({
            "id": fid,
            "title": f"外积张力核验：{entity or t.get('track_a')}",
            "question": q_part,
            "rationale": (
                f"Clifford wedge reconciliation ({t.get('kind')}): "
                f"{str(t.get('detail') or '')[:160]}"
            ),
            "depends_on": [],
            "clifford_mode": "wedge_reconcile",
        })

    # 2. 若仍有余量，为「低正交贡献 / 存在明显盲区」的轨道生成「正交旋转补漏轨道」
    profiles = analysis.get("track_profiles") or {}
    sorted_profiles = sorted(
        profiles.items(),
        key=lambda item: (float(item[1].get("global_wedge_norm") or 0.0), -len(item[1].get("blind_spot_terms") or [])),
    )
    for tid, prof in sorted_profiles:
        if len(out) >= limit:
            break
        blind_terms = list(prof.get("blind_spot_terms") or [])[:3]
        if not blind_terms or float(prof.get("global_coherence") or 0.0) < 0.65:
            continue
        fid = f"{tid}-wedge-orth"
        if fid in seen:
            continue
        seen.add(fid)
        base = by_id.get(tid, {})
        title = base.get("title") or tid
        orth_kw = " ".join(blind_terms)
        item: dict[str, Any] = {
            "id": fid,
            "title": f"正交盲区补证：{title}",
            "question": f"{q_clean[:90]} {orth_kw}".strip()[:200],
            "rationale": (
                f"Clifford orthogonal rotation: track {tid} over-aligned with global field "
                f"(coherence={prof.get('global_coherence')}); rotating into wedge blind spot [{orth_kw}]."
            ),
            "depends_on": [],
            "clifford_mode": "wedge_orthogonal",
        }
        if base.get("intent"):
            item["intent"] = str(base["intent"])
        if base.get("engines_boost"):
            item["engines_boost"] = list(base["engines_boost"])
        out.append(item)

    return out


def build_worker_context_packet(
    analysis: dict[str, Any],
    track_id: str = "",
) -> str:
    """为 Stage 2+ 或补漏子智能体构造 O(1) 紧凑 Clifford 邻域上下文包（避免全量堆叠）。"""
    if not analysis or not analysis.get("enabled") or int(analysis.get("track_count") or 0) < 2:
        return ""
    lines = [
        "Clifford Geometric Context (O(1) local-global summary; do not repeat saturated consensus):"
    ]
    core = analysis.get("coherence_core") or []
    if core:
        lines.append(f"- Global Coherence Core (u·v already established): {', '.join(core[:6])}")
    tensions = analysis.get("wedge_tensions") or []
    if tensions:
        lines.append("- Active Cross-Track Wedge Tensions (u∧v conflicts to verify):")
        for t in tensions[:3]:
            lines.append(f"  * {t.get('detail')}")
    prof = (analysis.get("track_profiles") or {}).get(track_id)
    if prof and prof.get("blind_spot_terms"):
        lines.append(
            f"- Orthogonal Wedge Direction (explore these under-covered angles): "
            f"{', '.join(prof['blind_spot_terms'][:5])}"
        )
    return "\n".join(lines)


def build_synthesis_brief(analysis: dict[str, Any]) -> dict[str, Any]:
    """为综合阶段生成紧凑的几何交互摘要（No-FFN 压缩视图）。"""
    if not analysis or not analysis.get("enabled"):
        return {}
    return {
        "complexity": analysis.get("complexity", "O(K)"),
        "mean_coherence": analysis.get("mean_coherence", 0.0),
        "mean_wedge_norm": analysis.get("mean_wedge_norm", 0.0),
        "semantic_homogenized": bool(analysis.get("semantic_homogenized")),
        "coherence_core": list(analysis.get("coherence_core") or [])[:6],
        "wedge_tensions": [
            {
                "kind": t.get("kind"),
                "tracks": [t.get("track_a"), t.get("track_b")],
                "sources": [t.get("source_a"), t.get("source_b")],
                "entity": t.get("entity"),
                "detail": t.get("detail"),
            }
            for t in (analysis.get("wedge_tensions") or [])[:6]
        ],
    }


def attach_source_keys(
    results: list[dict[str, Any]],
    url_to_key: dict[str, str],
    canon_fn: Any,
) -> list[dict[str, Any]]:
    """将账本键回写到轨道来源副本，供 Clifford 最终几何交互精确引用 [S1]/[S5]。"""
    out: list[dict[str, Any]] = []
    for r in results:
        k_srcs = [
            {**s, "key": url_to_key.get(canon_fn(s.get("url") or ""), s.get("key") or "")}
            if s.get("url") else dict(s)
            for s in (r.get("sources") or [])
        ]
        out.append({**r, "sources": k_srcs})
    return out


def clifford_gate_warnings(
    clifford: dict[str, Any] | None,
    homogenization: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    """把 Clifford 外积张力与语义同质化信号映射为质量门禁告警列表。"""
    if not clifford or not clifford.get("enabled"):
        return []
    out: list[dict[str, str]] = []
    tensions = clifford.get("wedge_tensions") or []
    if tensions:
        out.append({
            "id": "cross_track_wedge_tension",
            "detail": f"Clifford 外积检测到 {len(tensions)} 处跨轨张力/数值或极性分歧（如：{tensions[0].get('detail', '')[:120]}），结论上限封顶 medium。",
        })
    url_homog = bool(homogenization and (homogenization.get("homogenized") or homogenization.get("detected")))
    if clifford.get("semantic_homogenized") and not url_homog:
        out.append({
            "id": "semantic_track_homogenization",
            "detail": f"Clifford 内积检测到跨轨语义高度同质（mean_coherence={float(clifford.get('mean_coherence') or 0.0):.2f} >= {float(clifford.get('coherence_threshold') or 0.72):.2f}），虽 URL 不同但信息增量有限。",
        })
    return out
