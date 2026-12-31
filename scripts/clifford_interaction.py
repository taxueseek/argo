#!/usr/bin/env python3
"""clifford_interaction.py — CliffordNet 几何代数多轨与子智能体交互引擎 v2（零外部依赖）。

严格对照论文 CliffordNet: All You Need is Geometric Algebra (arXiv:2601.06793v2)：
- 双尺度上下文（§3.4 / §3.7）：C_loc 经邻域平滑后取差分（λ=1 Differential Mode）：
      C_diff = C_loc - λ·H，C_glo = mean_k(H_k)，C = C_diff + β·C_glo（Hybrid）。
- 稀疏移位几何积（§3.5 Eq.9–11）：在维度 D 的特征环 Z_D 上取稀疏指数步长 S_dot / S_wedge
  （解耦拓扑，对应论文 §6 Decoupled Sampling），对每对轨道 (H, C) 与步长 s：
      D_s(c) = SiLU( H_c · C_{(c+s)%D} )               —— 一致性门控（内积）
      W_s(c) = H_c · C_{(c+s)%D} - C_c · H_{(c+s)%D}    —— 严格反对称双向量（外积力矩）
  复杂度 O(|pairs| · D · |S|)，轨道环按 Z_K 稀疏邻域采样。
- GGR 门控几何残差（§3.6 Eq.13）：以 gate(H, H_geo) = sigmoid(...) 调制内积与外积分量，
  计算来源信息密度分 ggr_density，真实参与上下文包与综合简报的锚点排序。
- 口径级外积张力：数值冲突须同时满足「同指标、同单位族、同时间窗、同测算性质（实际/预测/目标）」，
  并排除区间上下限；极性冲突带否定词感知。支持解耦 S_dot / S_wedge 与 inner-only 消融。
"""
from __future__ import annotations

import math
import os
import re
from collections import Counter
from typing import Any

from clifford_claims import (  # noqa: F401  (re-export for backwards-compatible callers/tests)
    DEFAULT_NUMERIC_DIVERGENCE, _extract_numeric_claims, _detect_pair_tensions,
    _reconcile_tensions, _track_text, _source_text, tokenize, _STOPWORDS,
)
DEFAULT_COHERENCE_MAX = 0.68
DEFAULT_GLOBAL_BETA = 0.5
RING_DIM = 64

_CJK_SEQ_RE = re.compile(r"[\u4e00-\u9fff]+")
_LATIN_RE = re.compile(r"[a-z][a-z0-9_+-]{1,24}")
_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")
_STOP_CHARS = set("的了在是和与及对为中上有不也就都而被将等或但并以为从到可能这那我其")

def clifford_enabled() -> bool:
    """Clifford 几何交互开关（默认开；ARGO_CLIFFORD_INTERACTION=0 退回旧逻辑）。"""
    raw = str(os.environ.get("ARGO_CLIFFORD_INTERACTION", "1") or "1").strip().lower()
    return raw not in ("0", "false", "no", "off", "disable", "disabled")


def team_roles_enabled() -> bool:
    """角色化子智能体团队开关（默认开；ARGO_CLIFFORD_TEAM=0 退回无角色分工的旧派发）。"""
    raw = str(os.environ.get("ARGO_CLIFFORD_TEAM", "1") or "1").strip().lower()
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


def _fnv1a(text: str) -> int:
    h = 0x811C9DC5
    for b in text.encode("utf-8"):
        h ^= b
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h


def _content_chars(text: str) -> set[str]:
    return {ch for ch in _CJK_CHAR_RE.findall(text or "") if ch not in _STOP_CHARS}


def _build_tfidf_vectors(texts: list[str]) -> tuple[list[dict[str, float]], dict[str, float]]:
    n = len(texts)
    if n == 0:
        return [], {}
    doc_tfs: list[Counter[str]] = []
    df: Counter[str] = Counter()
    for t in texts:
        c = Counter(tokenize(t))
        doc_tfs.append(c)
        for k in c:
            df[k] += 1
    idf = {term: math.log((n + 1.0) / (cnt + 1.0)) + 1.0 for term, cnt in df.items()}
    vecs: list[dict[str, float]] = []
    for c in doc_tfs:
        raw = {term: (1.0 + math.log(cnt)) * idf[term] for term, cnt in c.items()}
        norm = math.sqrt(sum(v * v for v in raw.values()))
        vecs.append({k: v / norm for k, v in raw.items()} if norm > 1e-12 else {})
    return vecs, idf


def _vectorize_with_idf(text: str, idf: dict[str, float]) -> dict[str, float]:
    c = Counter(tokenize(text))
    if not c:
        return {}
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


def _project_ring(vec: dict[str, float], dim: int = RING_DIM) -> list[float]:
    """把稀疏词元向量投影到 Z_D 特征环槽位（FNV-1a 确定性映射，Python/JS 对等）。"""
    ring = [0.0] * dim
    for term, val in vec.items():
        ring[_fnv1a(term) % dim] += val
    n = math.sqrt(sum(x * x for x in ring))
    return [x / n for x in ring] if n > 1e-12 else ring


def _roll(arr: list[float], s: int) -> list[float]:
    d = len(arr)
    return [arr[(i + s) % d] for i in range(d)] if d else []


def _silu(x: float) -> float:
    if x < -20.0:
        return x * math.exp(x)
    if x > 20.0:
        return x
    return x / (1.0 + math.exp(-x))


def _shifted_components(h_ring: list[float], c_ring: list[float], shifts: tuple[int, ...]) -> tuple[list[float], list[float]]:
    """论文 Eq.11 稀疏移位实现：D_s = SiLU(H⊙T_s(C))，W_s = H⊙T_s(C) - T_s(H)⊙C。"""
    d = len(h_ring)
    dot_parts: list[float] = []
    wedge_parts: list[float] = []
    for s in shifts:
        cr = _roll(c_ring, s)
        hr = _roll(h_ring, s)
        for i in range(d):
            prod = h_ring[i] * cr[i]
            dot_parts.append(_silu(prod))
            wedge_parts.append(prod - c_ring[i] * hr[i])
    return dot_parts, wedge_parts


def clifford_geometric_product(u: dict[str, float], v: dict[str, float], *, top_k: int = 5, shifts: tuple[int, ...] = (1, 2, 4)) -> dict[str, Any]:
    """稀疏移位几何积分解 uv = u·v + u∧v（coherence 内积、wedge_norm 移位双向量谱、wedge_torque 有向力矩）。"""
    aligned_scores = {k: u[k] * v[k] for k in u.keys() & v.keys()}
    aligned_terms = [k for k, _ in sorted(aligned_scores.items(), key=lambda x: (-x[1], x[0]))[:top_k]]
    coh = max(0.0, min(1.0, _dot(u, v)))

    u_perp = sorted(((k, u[k] - coh * v.get(k, 0.0)) for k in u), key=lambda x: (-x[1], x[0]))
    v_perp = sorted(((k, v[k] - coh * u.get(k, 0.0)) for k in v), key=lambda x: (-x[1], x[0]))
    u_orth_top = [k for k, val in u_perp if val > 0.05][:top_k]
    v_orth_top = [k for k, val in v_perp if val > 0.05][:top_k]

    if not u or not v:
        return {
            "coherence": round(coh, 4), "wedge_norm": 1.0 if (u or v) else 0.0, "wedge_torque": 0.0,
            "aligned_terms": aligned_terms,
            "u_orthogonal_terms": sorted(u, key=lambda k: -u[k])[:top_k],
            "v_orthogonal_terms": sorted(v, key=lambda k: -v[k])[:top_k],
        }

    u_ring, v_ring = _project_ring(u), _project_ring(v)
    _, w_uv = _shifted_components(u_ring, v_ring, shifts)
    wn = math.sqrt(sum(x * x for x in w_uv) / max(1, len(w_uv)))
    u_only = sum(max(0.0, val) ** 2 for _, val in u_perp)
    v_only = sum(max(0.0, val) ** 2 for _, val in v_perp)
    torque = (math.sqrt(u_only) - math.sqrt(v_only)) / (math.sqrt(u_only) + math.sqrt(v_only) + 1e-9)

    return {
        "coherence": round(coh, 4),
        "wedge_norm": round(min(1.0, wn * 8.0), 4),
        "wedge_torque": round(torque, 4),
        "aligned_terms": aligned_terms,
        "u_orthogonal_terms": u_orth_top,
        "v_orthogonal_terms": v_orth_top,
    }


def _semantic_pair_coherence(text_a: str, text_b: str, vec_a: dict[str, float], vec_b: dict[str, float]) -> float:
    """语义一致性：词元余弦 + 中文内容字 Dice。同质判断另行使用信息增量比。"""
    cos_c = max(0.0, min(1.0, _dot(vec_a, vec_b)))
    ch_a, ch_b = _content_chars(text_a), _content_chars(text_b)
    dice = (2.0 * len(ch_a & ch_b)) / max(1, len(ch_a) + len(ch_b)) if (ch_a and ch_b) else 0.0
    return round(min(1.0, 0.55 * cos_c + 0.45 * dice), 4)


def _shared_anchors(text_a: str, text_b: str, min_len: int = 3) -> list[str]:
    """提取两段文本间长度 >= min_len 的极大中文公共子串与完整英文词，过滤被更长锚点包含的子串。

    例如「储能电芯技术路线」与「储能电芯主要技术路线」共享锚点为「储能电芯」「技术路线」，
    不会产出「术路」「线以」等 2-gram 碎片。
    """
    common: set[str] = set()
    # 中文连续片段的 >=3 子串交集
    seq_a = _CJK_SEQ_RE.findall(text_a or "")
    seq_b = _CJK_SEQ_RE.findall(text_b or "")
    grams_a: set[str] = set()
    for seq in seq_a:
        for L in range(min_len, min(10, len(seq)) + 1):
            for k in range(len(seq) - L + 1):
                grams_a.add(seq[k:k + L])
    for seq in seq_b:
        for L in range(min_len, min(10, len(seq)) + 1):
            for k in range(len(seq) - L + 1):
                g = seq[k:k + L]
                if g in grams_a:
                    common.add(g)
    # 去停用词首尾
    cleaned = [g for g in common if g not in _STOPWORDS and not any(ch in g for ch in ("的", "是", "和", "与", "及", "在"))]
    # 极大子串：不被其他更长公共子串包含
    maximal = [g for g in cleaned if not any(o != g and g in o for o in cleaned)]
    # 英文完整词交集
    en_a = {w for w in tokenize(text_a) if re.fullmatch(r"[a-z][a-z0-9_+-]+", w)}
    en_b = {w for w in tokenize(text_b) if re.fullmatch(r"[a-z][a-z0-9_+-]+", w)}
    en_shared = [w for w in (en_a & en_b) if len(w) >= 3]
    out = sorted(maximal, key=lambda x: (-len(x), x)) + sorted(en_shared, key=lambda x: (-len(x), x))
    # 进一步去冗余：若已选长锚点包含短英文/短词则跳过
    final: list[str] = []
    for t in out:
        if any(t in f and t != f for f in final):
            continue
        final.append(t)
        if len(final) >= 12:
            break
    return final


def _own_anchors(text: str, others_text: str, top_k: int = 6) -> list[str]:
    """提取当前文本独有的完整短语与英文词（不产半句滑窗碎片）。

    中文只在虚词/标点边界切自然短语块（长度 3~10 且未出现在其他轨道中）；
    若自然块过长，用已知核心名词后缀词表（阻抗/良率/电解质/正极/干法电极等）锚定完整技术词。
    """
    from clifford_team import clean_query_terms
    # 核心领域词候选（≥4 字的复合技术/商业词），只要独占当前轨道就保留
    domain_terms = [
        "界面阻抗", "锂枝晶", "硫化物", "氧化物", "干法电极", "湿法工艺", "量产成本", "能量密度", "循环寿命",
        "毛利率", "净利率", "市场份额", "产能利用率", "固态电池", "储能电芯", "磷酸铁锂", "三元正极",
        "碳酸锂价格", "原材料成本", "固态电解质", "正极材料", "负极材料", "隔膜涂覆", "设备投资", "良率提升",
        "渗透率", "出货量", "资本开支", "供应链", "价格战", "关税壁垒",
    ]
    own_d: list[str] = []
    for dt in domain_terms:
        if dt in text and dt not in others_text:
            own_d.append(dt)

    seqs = _CJK_SEQ_RE.findall(text or "")
    cands: set[str] = set(own_d)
    for seq in seqs:
        # 按虚词与连词严格切分自然短语
        for piece in re.split(r"[的是为在和与及以将对于把被不也很更最或而但了]+", seq):
            piece = piece.strip()
            if 3 <= len(piece) <= 10 and piece not in others_text and piece not in _STOPWORDS:
                # 若 piece 本身包含某个 domain_term 且更长，取 domain_term 优先；否则保留完整自然块
                hit_dt = next((dt for dt in domain_terms if dt in piece), None)
                if hit_dt:
                    cands.add(hit_dt)
                else:
                    cands.add(piece)
    maximal = sorted(
        [c for c in cands if not any(o != c and c in o for o in cands)],
        key=lambda x: (0 if x in own_d else 1, -len(x), x),
    )
    en_words = [w for w in clean_query_terms(tokenize(text), limit=30) if re.fullmatch(r"[a-z][a-z0-9_+-]+", w) and w not in others_text.lower()]
    final: list[str] = []
    for t in maximal + en_words:
        if not any(t in f for f in final):
            final.append(t)
        if len(final) >= top_k:
            break
    return final




def _extract_period_local(text: str) -> str:
    m = re.search(r"(?<![\d.])((?:19|20)\d{2})\s*年?", text or "")
    return m.group(1) if m else ""


def _pair_information_overlap(text_a: str, text_b: str) -> tuple[float, float]:
    """返回 (联合信息重合度, 词集覆盖度)，纯英文用英文词干 Dice/Jaccard，中文用公共锚点+内容字 Dice。"""
    from clifford_team import clean_query_terms
    ca, cb = _content_chars(text_a), _content_chars(text_b)
    char_dice = (2.0 * len(ca & cb)) / max(1, len(ca) + len(cb)) if (ca and cb) else 0.0

    anchors = _shared_anchors(text_a, text_b)
    a_chars: set[str] = set()
    for anc in anchors:
        a_chars.update(_CJK_CHAR_RE.findall(anc))
    anchor_cov = len(a_chars) / max(1, min(len(ca), len(cb))) if (ca and cb and a_chars) else 0.0

    en_a = {w for w in clean_query_terms(tokenize(text_a), limit=80) if re.fullmatch(r"[a-z][a-z0-9_+-]{2,}", w)}
    en_b = {w for w in clean_query_terms(tokenize(text_b), limit=80) if re.fullmatch(r"[a-z][a-z0-9_+-]{2,}", w)}
    en_inter = len(en_a & en_b)
    en_min_cov = en_inter / max(1, min(len(en_a), len(en_b))) if (en_a and en_b) else 0.0
    en_jacc = en_inter / max(1, len(en_a | en_b))

    cjk_present = min(len(ca), len(cb)) >= 10
    if not cjk_present:
        score = 0.55 * en_min_cov + 0.45 * en_jacc
        return round(score, 4), round(en_min_cov, 4)
    # 中文文本：无英文词时 en 项用 char_dice 代替（避免纯中文无英文时被 0 拉低）
    en_part = en_jacc if (en_a and en_b) else char_dice
    score = 0.32 * char_dice + 0.38 * anchor_cov + 0.30 * en_part
    return round(min(1.0, score), 4), round(anchor_cov, 4)




def _select_ring_pairs(k: int, shifts: tuple[int, ...]) -> list[tuple[int, int, int]]:
    """在轨道环 Z_K 上按稀疏步长采样；K≤4 时覆盖全部无序对，避免漏掉跨轨冲突。"""
    if k < 2:
        return []
    if k <= 4:
        return [(i, j, (j - i) % k) for i in range(k) for j in range(i + 1, k)]
    s_set = sorted({s % k for s in shifts if 0 < (s % k) < k}) or [1]
    pairs: list[tuple[int, int, int]] = []
    seen: set[tuple[int, int]] = set()
    for i in range(k):
        for s in s_set:
            j = (i + s) % k
            key = (min(i, j), max(i, j))
            if key in seen or key[0] == key[1]:
                continue
            seen.add(key)
            pairs.append((i, j, s))
    half = k // 2
    for i in range(k):
        j = (i + half) % k
        key = (min(i, j), max(i, j))
        if key not in seen and key[0] != key[1]:
            seen.add(key)
            pairs.append((i, j, half))
    return pairs


def analyze_tracks_clifford(
    results: list[dict[str, Any]],
    *,
    question: str = "",
    shifts: tuple[int, ...] = (1, 2, 4),
    beta_global: float = DEFAULT_GLOBAL_BETA,
    coherence_max: float | None = None,
    s_dot: tuple[int, ...] | None = None,
    s_wedge: tuple[int, ...] | None = None,
    inner_only: bool = False,
) -> dict[str, Any]:
    """对多轨研究结果执行论文对齐的 Clifford 几何交互分析（支持 S_dot/S_wedge 解耦与消融）。"""
    thr_coh = coherence_threshold() if coherence_max is None else float(coherence_max)
    valid = [
        r for r in (results or [])
        if not r.get("error") and (r.get("sources") or r.get("findings") or r.get("summary"))
    ]
    k = len(valid)
    s_dot_eff = tuple(s_dot) if s_dot else (1, 2, 4)
    s_wedge_eff = tuple(s_wedge) if s_wedge is not None else (1, 3, 8)
    base = {
        "enabled": True, "shifts": list(shifts),
        "s_dot": list(s_dot_eff), "s_wedge": list(s_wedge_eff), "inner_only": bool(inner_only),
        "mode": "inner" if inner_only else "full",
    }
    if k < 2:
        return {
            **base, "track_count": k, "complexity": f"O({k})",
            "mean_coherence": 0.0, "max_coherence": 0.0, "mean_wedge_norm": 0.0,
            "mean_wedge_torque": 0.0, "complementarity": 0.0,
            "coherence_threshold": thr_coh, "semantic_homogenized": False,
            "homogenized_pairs": [], "coherence_core": [], "saturated_terms": [],
            "ring_interactions": [], "track_profiles": {}, "wedge_tensions": [],
            "resolved_tensions": [], "ggr_source_scores": {},
        }

    ring_pairs = _select_ring_pairs(k, tuple(shifts))
    texts = [_track_text(r) for r in valid]
    vecs, idf = _build_tfidf_vectors(texts)

    glo_raw: dict[str, float] = {}
    for v in vecs:
        glo_raw = _add_scaled(glo_raw, v, 1.0 / k)
    c_glo = _normalize(glo_raw)

    ring_interactions: list[dict[str, Any]] = []
    claims_by_idx = [_extract_numeric_claims(r) for r in valid]
    raw_tensions: list[dict[str, Any]] = []
    coherences: list[float] = []
    wedges: list[float] = []
    aligned_counter: Counter[str] = Counter()
    homogenized_pairs: list[dict[str, Any]] = []

    for i, j, s in ring_pairs:
        gp = clifford_geometric_product(vecs[i], vecs[j], top_k=5, shifts=s_dot_eff)
        if s_wedge_eff != s_dot_eff and not inner_only:
            _, w_dec = _shifted_components(_project_ring(vecs[i]), _project_ring(vecs[j]), tuple(s_wedge_eff))
            gp["wedge_norm"] = round(min(1.0, math.sqrt(sum(x * x for x in w_dec) / max(1, len(w_dec))) * 8.0), 4)
        sem_coh = _semantic_pair_coherence(texts[i], texts[j], vecs[i], vecs[j])
        gp["shifted_inner_coherence"] = gp["coherence"]
        gp["coherence"] = sem_coh
        coherences.append(sem_coh)
        wedges.append(0.0 if inner_only else gp["wedge_norm"])
        for t in gp["aligned_terms"]:
            aligned_counter[t] += 1
        pair_tid_a = str(valid[i].get("track_id") or f"track-{i + 1}")
        pair_tid_b = str(valid[j].get("track_id") or f"track-{j + 1}")
        ring_interactions.append({"shift": s, "track_a": pair_tid_a, "track_b": pair_tid_b, **gp})
        pair_ov, w_cov = _pair_information_overlap(texts[i], texts[j])
        # 信息重叠 >= 0.62 且词覆盖 >= 0.50 判定为同质（纯重合、非互补），或语义一致性极高
        # 互斥时间窗或不同核心指标（如 2023 vs 2024 营收）本身就是正交增量，不算语义同质
        ya, yb = _extract_period_local(texts[i]), _extract_period_local(texts[j])
        distinct_periods = bool(ya and yb and ya != yb)
        if not distinct_periods and (pair_ov >= 0.62 and w_cov >= 0.52):
            homogenized_pairs.append({"track_a": pair_tid_a, "track_b": pair_tid_b, "coherence": max(sem_coh, pair_ov), "info_overlap": pair_ov})

    buckets: dict[tuple[str, str, str, str], list[tuple[int, dict[str, Any]]]] = {}
    for idx, clist in enumerate(claims_by_idx):
        for c in clist:
            keys = {(c["unit_family"], c["metric"], c["period"] or "*", c["basis"])}
            if c["period"]:
                keys.add((c["unit_family"], c["metric"], "*", c["basis"]))
            for bkey in keys:
                buckets.setdefault(bkey, []).append((idx, c))

    pair_gp_cache: dict[tuple[int, int], dict[str, Any]] = {}
    seen_pair_claim: set[tuple[int, int, str, str]] = set()
    is_reconcile_idx = {
        idx for idx, r in enumerate(valid)
        if str(r.get("track_id") or "").startswith("wedge-reconcile")
        or str(r.get("track_id") or "").endswith(("-followup", "-gap"))
        or r.get("clifford_mode") in ("wedge_reconcile", "gap_followup")
    }
    for items in buckets.values():
        for a_pos in range(len(items)):
            i, ca = items[a_pos]
            for b_pos in range(a_pos + 1, len(items)):
                j, cb = items[b_pos]
                if i == j or i in is_reconcile_idx or j in is_reconcile_idx:
                    continue  # 核验轨引用数值不与其他轨/其他核验轨循环互判冲突
                lo, hi = (ca, cb) if i < j else (cb, ca)
                i0, j0 = min(i, j), max(i, j)
                ck = (i0, j0, lo["raw"] + str(lo["value"]), hi["raw"] + str(hi["value"]))
                if ck in seen_pair_claim:
                    continue
                seen_pair_claim.add(ck)
                pair_key = (i0, j0)
                if pair_key not in pair_gp_cache:
                    gp_t = clifford_geometric_product(vecs[i0], vecs[j0], top_k=5, shifts=s_dot_eff)
                    gp_t["coherence"] = _semantic_pair_coherence(texts[i0], texts[j0], vecs[i0], vecs[j0])
                    pair_gp_cache[pair_key] = gp_t
                raw_tensions.extend(_detect_pair_tensions(valid[i0], valid[j0], pair_gp_cache[pair_key], [lo], [hi]))

    for i in range(k):
        for j in range(i + 1, k):
            ta, tb = str(valid[i].get("track_id") or f"track-{i + 1}"), str(valid[j].get("track_id") or f"track-{j + 1}")
            gp_t = next((r for r in ring_interactions if r["track_a"] == ta and r["track_b"] == tb), None)
            if gp_t is None:
                gp_t = clifford_geometric_product(vecs[i], vecs[j], top_k=5, shifts=s_dot_eff)
                gp_t["coherence"] = _semantic_pair_coherence(texts[i], texts[j], vecs[i], vecs[j])
            raw_tensions.extend(t for t in _detect_pair_tensions(valid[i], valid[j], gp_t, [], []) if t["kind"] == "polarity_conflict")

    dedup_tensions: dict[str, dict[str, Any]] = {}
    for t in raw_tensions:
        vals = sorted([str(t.get("value_a")), str(t.get("value_b"))])
        dkey = f"{t['kind']}|{t.get('metric') or ''}|{vals[0]}|{vals[1]}" if t["kind"] == "numeric_conflict" else f"{t['kind']}|{t['entity']}"
        if dkey not in dedup_tensions:
            dedup_tensions[dkey] = t
    all_active, resolved = _reconcile_tensions(list(dedup_tensions.values()), results or [])
    all_active.sort(key=lambda t: -float(t.get("rel_diff") or 0.8))
    wedge_tensions = all_active[:6]

    track_profiles: dict[str, dict[str, Any]] = {}
    for i, row in enumerate(valid):
        tid = str(row.get("track_id") or f"track-{i + 1}")
        loc_raw: dict[str, float] = {}
        for ni in ((i - 1) % k, (i + 1) % k):
            loc_raw = _add_scaled(loc_raw, vecs[ni], 0.5)
        c_loc = _normalize(_add_scaled(loc_raw, vecs[i], 1.0))
        delta_h = _add_scaled(c_loc, vecs[i], -1.0)
        hybrid_c = _normalize(_add_scaled(delta_h, c_glo, beta_global))
        gp_glo = clifford_geometric_product(vecs[i], c_glo, top_k=5, shifts=s_wedge_eff)
        gp_hyb = clifford_geometric_product(vecs[i], hybrid_c, top_k=5, shifts=s_wedge_eff)
        # 本轨独有完整锚点：在其他轨道中未出现的 >=3 字中文子串或英文词
        others_text = " ".join(texts[j] for j in range(k) if j != i)
        unique_words = _own_anchors(texts[i], others_text, top_k=6)
        blind_from_global = [t for t in gp_glo["v_orthogonal_terms"] if len(t) >= 3 or ("\u4e00" <= t[0] <= "\u9fff" and len(t) >= 2)][:5]
        track_profiles[tid] = {
            "global_coherence": gp_glo["coherence"],
            "global_wedge_norm": gp_glo["wedge_norm"],
            "global_wedge_torque": gp_glo["wedge_torque"],
            "laplacian_energy": round(_norm(delta_h), 4),
            "unique_edge_terms": unique_words,
            "blind_spot_terms": blind_from_global,
            "aligned_core_terms": gp_glo["aligned_terms"],
            "hybrid_coherence": gp_hyb["coherence"],
        }

    q_vec = _vectorize_with_idf(question, idf) if question else {}
    ggr_source_scores: dict[str, dict[str, float]] = {}
    for i, row in enumerate(valid):
        for src in row.get("sources") or []:
            if not isinstance(src, dict):
                continue
            skey = str(src.get("key") or src.get("url") or "")
            if not skey:
                continue
            svec = _vectorize_with_idf(_source_text(src), idf)
            coh_g = max(0.0, min(1.0, _dot(svec, c_glo)))
            nov_g = math.sqrt(max(0.0, 1.0 - coh_g * coh_g))
            q_align = max(0.0, min(1.0, _dot(svec, q_vec))) if q_vec else 0.5
            rel = float(src["relevance"]) if src.get("relevance") is not None else max(0.35, min(1.0, q_align + 0.25))
            conf_bonus = {"high": 0.12, "medium": 0.05}.get(str(src.get("confidence") or "").lower(), 0.0)
            z = 1.6 * coh_g + 1.8 * nov_g + 1.2 * q_align + conf_bonus * 5 - 1.0
            alpha = 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z))))
            if inner_only:
                density = round(rel * (0.35 + 0.65 * coh_g), 4)
            else:
                h_mix = 0.45 * coh_g + 0.55 * min(1.0, 0.5 * coh_g + 0.8 * nov_g)
                density = round(min(1.0, rel * (0.25 + 0.95 * alpha * h_mix) + conf_bonus * 0.4), 4)
            ggr_source_scores[skey] = {
                "ggr_density": density, "gate_alpha": round(alpha, 4),
                "coherence": round(coh_g, 4), "wedge_novelty": round(min(1.0, nov_g), 4),
            }

    mean_coh = round(sum(coherences) / len(coherences), 4) if coherences else 0.0
    max_coh = round(max(coherences), 4) if coherences else 0.0
    mean_wedge = round(sum(wedges) / len(wedges), 4) if wedges else 0.0
    homog_share = len(homogenized_pairs) / max(1, len(ring_pairs))
    # 语义同质化：均值内积超阈值，或高重叠轨道对占比过半且整体正交新增信息低
    semantic_homogenized = bool(coherences and (mean_coh >= thr_coh or (homog_share >= 0.5 and mean_coh >= thr_coh * 0.62)))

    coherence_core = [t for t, _ in sorted(c_glo.items(), key=lambda x: (-x[1], x[0]))[:6]]
    saturated_terms = [t for t, cnt in aligned_counter.most_common(6) if cnt >= 2] or coherence_core[:4]

    return {
        **base,
        "track_count": k,
        "shifts": sorted({p[2] for p in ring_pairs}),
        "complexity": f"O({k}*S*D)",
        "mean_coherence": mean_coh, "max_coherence": max_coh,
        "mean_wedge_norm": mean_wedge,
        "mean_wedge_torque": round(sum(r["wedge_torque"] for r in ring_interactions) / len(ring_interactions), 4) if ring_interactions else 0.0,
        "complementarity": round(1.0 - mean_coh, 4),
        "coherence_threshold": thr_coh,
        "semantic_homogenized": semantic_homogenized,
        "homogenized_pairs": homogenized_pairs[:6],
        "coherence_core": coherence_core,
        "saturated_terms": saturated_terms,
        "ring_interactions": ring_interactions,
        "track_profiles": track_profiles,
        "wedge_tensions": wedge_tensions,
        "resolved_tensions": resolved[:6],
        "ggr_source_scores": ggr_source_scores,
    }


def _unique_full_terms(vec: dict[str, float], all_vecs: list[dict[str, float]], self_idx: int, top_k: int = 5) -> list[str]:
    """选出相对其他轨道增益最大的完整词元，剔除 2-gram 碎片与虚词切片。"""
    from clifford_team import clean_query_terms
    scored = []
    for term, val in vec.items():
        if len(term) < 2 or term.isdigit():
            continue
        global_mass = sum(v.get(term, 0.0) for j, v in enumerate(all_vecs) if j != self_idx) / max(1, len(all_vecs) - 1)
        gain = val - global_mass
        if gain > 0.02:
            scored.append((term, gain))
    scored.sort(key=lambda x: (-x[1], x[0]))
    candidates = clean_query_terms([t for t, _ in scored], limit=top_k * 3)
    chosen: list[str] = []
    for term in candidates:
        if any(len(prev) > len(term) and term in prev for prev in chosen):
            continue
        chosen.append(term)
        if len(chosen) >= top_k:
            break
    return chosen


def plan_clifford_followups(
    analysis: dict[str, Any],
    question: str,
    tracks: list[dict[str, Any]] | None = None,
    *,
    max_tracks: int = 2,
    existing_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """基于外积张力（Wedge Torque）与正交盲区生成可直接检索的补漏轨道。

    外积张力核验优先；同质轨道的正交差异化补证最多 1 条，避免挤占离题/失败 gaps 预算。
    """
    limit = max(0, int(max_tracks))
    if limit == 0 or not analysis or not analysis.get("enabled"):
        return []
    seen = set(existing_ids or ())
    out: list[dict[str, Any]] = []
    q_clean = (question or "").strip()
    by_id = {str(t.get("id") or ""): t for t in (tracks or [])}
    from clifford_team import clean_query_terms, role_for_track, role_prompt_directive

    for idx, t in enumerate(analysis.get("wedge_tensions") or []):
        if len(out) >= limit:
            break
        fid = f"wedge-reconcile-{idx + 1}"
        if fid in seen:
            continue
        seen.add(fid)
        entity = str(t.get("entity") or "").strip()
        query = _build_reconcile_query(q_clean, t)
        role = "quant_auditor" if t.get("kind") == "numeric_conflict" else "falsifier"
        item: dict[str, Any] = {
            "id": fid,
            "title": f"外积张力核验：{(entity or str(t.get('track_a')))[:40]}",
            "question": query,
            "rationale": f"Clifford wedge reconciliation ({t.get('kind')}): {str(t.get('detail') or '')[:160]}",
            "depends_on": [],
            "role": role,
            "role_directive": role_prompt_directive(role),
            "clifford_mode": "wedge_reconcile",
            "tension_ref": {"kind": t.get("kind"), "source_a": t.get("source_a"), "source_b": t.get("source_b")},
        }
        base = by_id.get(str(t.get("track_a"))) or {}
        if base.get("intent") and role == "quant_auditor":
            item["intent"] = base["intent"]
        out.append(item)

    profiles = analysis.get("track_profiles") or {}
    sem_homog = bool(analysis.get("semantic_homogenized"))
    orth_budget = 1 if (sem_homog or limit >= 3) else 0
    if orth_budget and len(out) < limit:
        for t in (analysis.get("homogenized_pairs") or []):
            if len(out) >= limit or orth_budget <= 0:
                break
            tid = str(t.get("track_b") or t.get("track_a") or "")
            base = by_id.get(tid) or by_id.get(str(t.get("track_a"))) or {}
            fid = f"{tid or 'track'}-wedge-orth"
            if not tid or fid in seen:
                continue
            prof = profiles.get(tid) or {}
            kw_list = clean_query_terms(prof.get("unique_edge_terms") or prof.get("blind_spot_terms") or [], limit=3)
            if not kw_list:
                continue
            seen.add(fid)
            orth_budget -= 1
            base_q = str(base.get("question") or q_clean)
            kw_str = " ".join(kw_list)
            query = (
                f"{q_clean[:50]} {kw_str} 边界条件 替代路线".strip()
                if sem_homog else f"{base_q[:100]} {kw_str}".strip()
            )[:200]
            item2: dict[str, Any] = {
                "id": fid,
                "title": f"正交差异化补证：{str(base.get('title') or tid)[:40]}",
                "question": query,
                "rationale": f"Clifford orthogonal rotation (coherence={t.get('coherence')}): rotating into [{', '.join(kw_list)}].",
                "depends_on": [],
                "role": role_for_track(base) if base else "deep_reader",
                "clifford_mode": "wedge_orthogonal",
            }
            if base.get("intent"):
                item2["intent"] = base["intent"]
            out.append(item2)

    return out


def _core_subject_query(q_clean: str) -> str:
    """从多子句研究问题提炼核心主体短语（<=20字），避免整串长问题塞进补漏检索式。"""
    head = re.split(r"[（(？?，,。；;：:、]|量产进展|技术瓶颈|商业化进展", q_clean or "", maxsplit=1)[0].strip()
    if len(head) > 20:
        parts = [p for p in re.split(r"[\s和与及]+", head) if len(p) >= 2]
        head = parts[0][:20] if parts else head[:20]
    return head or (q_clean or "")[:18].strip()


def _build_reconcile_query(q_clean: str, t: dict[str, Any]) -> str:
    metric = str(t.get("metric") or "")
    metric_zh = {
        "gross_margin": "毛利率", "net_margin": "净利率", "revenue": "营收", "net_profit": "净利润",
        "market_size": "市场规模", "market_share": "市场份额", "capacity": "产能", "cost": "成本",
        "price": "价格", "latency": "延迟", "accuracy": "准确率", "yield": "良率",
    }.get(metric, "")
    period = str(t.get("period") or "")
    subject = _core_subject_query(q_clean)
    va, vb = str(t.get("value_a") or ""), str(t.get("value_b") or "")
    num_part = f"{va} {vb}".strip() if (t.get("kind") == "numeric_conflict" and va and vb and len(va) <= 12 and len(vb) <= 12) else ""
    parts = [subject, metric_zh or "", period, num_part, "口径", "说明"]
    seen_w: list[str] = []
    for p in parts:
        p = str(p or "").strip()
        if p and p not in seen_w:
            seen_w.append(p)
    return " ".join(seen_w)[:160]


def build_worker_context_packet(
    analysis: dict[str, Any],
    track_id: str = "",
    *,
    role: str = "",
    sources: list[dict[str, Any]] | None = None,
    max_chars: int = 1100,
) -> str:
    """为下一阶段/补漏子智能体构造紧凑的双尺度几何上下文包（共识 + 张力 + 正交方向 + GGR 锚点）。"""
    if not analysis or not analysis.get("enabled") or int(analysis.get("track_count") or 0) < 2:
        return ""
    lines = [
        "Clifford Geometric Context (dual-scale O(K·|S|) interaction; avoid saturated consensus, resolve wedge tensions, pursue orthogonal blind spots):"
    ]
    core = analysis.get("coherence_core") or []
    if core:
        lines.append(f"- Global Coherence Core (u·v already established, do not re-search from scratch): {', '.join(core[:6])}")
    tensions = analysis.get("wedge_tensions") or []
    if tensions:
        lines.append("- Active Cross-Track Wedge Tensions (u∧v conflicts requiring primary-caliber verification):")
        for t in tensions[:3]:
            lines.append(f"  * {str(t.get('detail'))[:240]}")
    resolved = analysis.get("resolved_tensions") or []
    if resolved:
        lines.append(f"- Already Explained Tensions ({len(resolved)}): use their reconciled scope conditions rather than re-flagging as unresolved.")
    prof = (analysis.get("track_profiles") or {}).get(track_id)
    if prof and prof.get("blind_spot_terms"):
        lines.append(f"- Orthogonal Wedge Direction for {track_id} (explore under-covered angles): {', '.join(prof['blind_spot_terms'][:5])}")
    if sources and analysis.get("ggr_source_scores"):
        scores = analysis["ggr_source_scores"]
        ranked = sorted(
            ((s, scores.get(str(s.get("key") or s.get("url") or ""), {}).get("ggr_density", 0.0))
             for s in sources if isinstance(s, dict) and (s.get("key") or s.get("url"))),
            key=lambda x: -x[1],
        )
        picks = []
        for s, d in ranked:
            sk = s.get("key") or s.get("url")
            title = str(s.get("title") or "")[:60]
            if d > 0 and title:
                picks.append(f"[{sk}] {title} (GGR={d:.2f})")
            if len(picks) >= 4:
                break
        if picks:
            lines.append("- GGR High-Density Evidence Anchors (verify full text first): " + "; ".join(picks))
    if role:
        from clifford_team import role_prompt_directive
        lines.append(f"- Team Role Directive ({role}): {role_prompt_directive(role)}")
    return "\n".join(lines)[:max_chars]


def build_synthesis_brief(analysis: dict[str, Any]) -> dict[str, Any]:
    """综合阶段紧凑视图（含活跃张力、已消解张力数与 GGR 高密度来源排序）。"""
    if not analysis or not analysis.get("enabled"):
        return {}
    ggr = analysis.get("ggr_source_scores") or {}
    top_ev = sorted(
        ((k, v.get("ggr_density", 0.0)) for k, v in ggr.items() if str(k).startswith("S")),
        key=lambda x: (-x[1], x[0]),
    )[:8]
    return {
        "complexity": analysis.get("complexity", "O(K·S·D)"),
        "mean_coherence": analysis.get("mean_coherence", 0.0),
        "mean_wedge_norm": analysis.get("mean_wedge_norm", 0.0),
        "complementarity": analysis.get("complementarity", 0.0),
        "semantic_homogenized": bool(analysis.get("semantic_homogenized")),
        "coherence_core": list(analysis.get("coherence_core") or [])[:6],
        "top_ggr_sources": [{"key": k, "ggr_density": round(float(d), 4)} for k, d in top_ev],
        "wedge_tensions": [
            {
                "kind": t.get("kind"), "tracks": [t.get("track_a"), t.get("track_b")],
                "sources": [t.get("source_a"), t.get("source_b")], "entity": t.get("entity"),
                "status": t.get("status", "active"), "detail": t.get("detail"),
            }
            for t in (analysis.get("wedge_tensions") or [])[:6]
        ],
        "resolved_tensions_count": len(analysis.get("resolved_tensions") or []),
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
    """把未消解的 Clifford 外积张力与语义同质化信号映射为质量门禁告警列表。"""
    if not clifford or not clifford.get("enabled"):
        return []
    out: list[dict[str, str]] = []
    active_tensions = [
        t for t in (clifford.get("wedge_tensions") or [])
        if t.get("status", "active") == "active"
    ]
    if active_tensions:
        out.append({
            "id": "cross_track_wedge_tension",
            "detail": f"Clifford 外积检测到 {len(active_tensions)} 处未消解跨轨口径/极性张力（如：{active_tensions[0].get('detail', '')[:120]}），结论上限封顶 medium。",
        })
    url_homog = bool(homogenization and (homogenization.get("homogenized") or homogenization.get("detected")))
    if clifford.get("semantic_homogenized") and not url_homog:
        out.append({
            "id": "semantic_track_homogenization",
            "detail": f"Clifford 内积检测到跨轨语义高度同质（mean_coherence={float(clifford.get('mean_coherence') or 0.0):.2f} >= {float(clifford.get('coherence_threshold') or 0.68):.2f}），虽 URL 不同但信息增量有限。",
        })
    return out
