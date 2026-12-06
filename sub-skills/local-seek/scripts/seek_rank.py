#!/usr/bin/env python3
"""seek_rank.py — local-seek 的内容命中相关度重排（BM25F + BM25+，零依赖）。"""
from __future__ import annotations
import math
import os
import re
import sys
from collections import Counter
_CJK_RUN = r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+"
_RUN_RE = re.compile(r"[A-Za-z0-9]+|" + _CJK_RUN)
_CAMEL_RE = re.compile(r"[a-z]+|[0-9]+|[A-Z](?=[a-z])[a-z]*|[A-Z]+(?![a-z])")
_CJK_ONLY_RE = re.compile("^" + _CJK_RUN + "$")
last_graph_error: str | None = None
_graph_error_warned: set[str] = set()
_K1 = 1.5
_DELTA = 1.0          # BM25+ 下界（Lv & Zhai 2011）
_ACRONYM_BONUS = 3.5  # 驼峰/下划线首字母缩写命中加成（如 hrc 匹配 HedgedRacingCache）
_FIELDS = (("name", 2.0, 0.3), ("dir", 0.6, 0.3), ("line", 1.0, 0.75))
_TOPIC_PRIOR_WEIGHT = 1.2
_PHRASE_BONUS = 3.0
_PHRASE_BONUS_CAP = 6.0
_NAME_PHRASE_BONUS = 4.0  # 文件名直接命中查询短语时的定位加成
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+.*$")
_HEADING_BONUS = 3.5
_MD_EXTS = (".md", ".mdx", ".markdown")
_DEF_RE = re.compile(
    r"^\s*(?:(?:async|pub|export|public|private|protected|static|inline|const)\s+)*"
    r"(?:def|class|fn|func|struct|interface|enum|type|trait|mod)\s+([A-Za-z_]\w*)"
    r"|^\s*([A-Za-z_][A-Za-z0-9_]{1,})\s*(?::\s*[^=]+)?=\s*[^=]"
)
_DEF_BONUS = 4.5
_DEF_SYM_BONUS = 3.0
_ZH_EN_ALIASES: dict[str, tuple[str, ...]] = {
    "\u672c\u5730": ("local",),
    "\u641c\u7d22": ("search", "seek"),
    "\u68c0\u7d22": ("search", "seek"),
    "\u805a\u5408": ("search", "v3", "merge"),
    "\u7f13\u5b58": ("cache",),
    "\u8bed\u4e49": ("similarity", "semantic"),
    "\u8def\u7531": ("route", "router"),
    "\u6392\u5e8f": ("rank", "sort"),
    "\u91cd\u6392": ("rerank", "rank"),
    "\u566a\u58f0": ("noise",),
    "\u62fc\u97f3": ("pinyin",),
    "\u8bc1\u636e": ("evidence",),
    "\u6293\u53d6": ("fetch", "crawl"),
    "\u7194\u65ad": ("breaker", "circuit"),
    "\u914d\u7f6e": ("config",),
    "\u56fe\u7247": ("image",),
    "\u95e8\u7981": ("gate",),
    "\u6e32\u67d3": ("render",),
    "\u89c6\u9891": ("video",),
    "\u5b57\u5e55": ("subtitle", "caption"),
    "\u7ec4\u4ef6": ("component",),
    "\u63a5\u53e3": ("interface", "api"),
    "\u7ebf\u7a0b": ("thread",),
    "\u5185\u5b58": ("memory",),
    "\u65e5\u5fd7": ("log", "logging"),
    "\u90e8\u7f72": ("deploy",),
    "\u7f51\u7edc": ("network",),
    "\u4ee3\u7406": ("proxy",),
    "\u8ba4\u8bc1": ("auth", "token"),
    "\u6570\u636e\u5e93": ("database", "db"),
    "\u5e76\u53d1": ("concurrency", "parallel", "concurrent"),
    "\u9650\u6d41": ("ratelimit", "throttle", "rate_limit"),
    "\u8d85\u65f6": ("timeout", "deadline"),
    "\u91cd\u8bd5": ("retry", "backoff"),
    "\u5f02\u6b65": ("async", "await", "future"),
    "\u961f\u5217": ("queue", "mq"),
    "\u7d22\u5f15": ("index", "fts", "indexing"),
    "\u5411\u91cf": ("vector", "embedding"),
    "\u6743\u91cd": ("weight", "priority"),
    "\u9608\u503c": ("threshold", "limit"),
    "\u5ef6\u8fdf": ("latency", "delay"),
    "\u541e\u5410": ("throughput", "tps"),
    "\u6743\u9650": ("permission", "auth", "rbac"),
    "\u52a0\u5bc6": ("encrypt", "crypto", "cipher"),
    "\u89e3\u6790": ("parse", "parser"),
    "\u5e8f\u5217": ("serialize", "json"),
    "\u8fdb\u7a0b": ("process", "daemon", "worker"),
    "\u9501": ("lock", "mutex"),
    "\u8c03\u5ea6": ("dispatch", "schedule", "scheduler"),
    "\u964d\u7ea7": ("fallback", "degrade"),
    "\u6062\u590d": ("recovery", "heal", "reclaim"),
    "\u53bb\u91cd": ("dedup", "dedupe"),
    "\u65f6\u6548": ("freshness", "timestamp"),
    "\u6743\u5a01": ("authority", "trust"),
    "\u914d\u989d": ("quota", "limit"),
    "\u6570\u636e": ("data", "storage"),
    "\u5b9a\u65f6": ("cron", "timer", "schedule"),
    "\u7b56\u7565": ("policy", "strategy"),
    "\u6307\u6807": ("metrics", "metric"),
    "\u7ec8\u7aef": ("terminal", "cli"),
    "\u5929\u6c14": ("weather",),
    "\u97f3\u4e50": ("music",),
    "\u7535\u5f71": ("movie",),
    "\u6cd5\u5f8b": ("law",),
    "\u6cd5\u89c4": ("law",),
    "\u8bba\u6587": ("paper", "scholar"),
    "\u65b0\u95fb": ("news",),
    "\u884c\u60c5": ("quote",),
    "\u5730\u7406": ("geo",),
}
_ROW_COORD_WEIGHT = 5.0

def _split_camel(run: str) -> list[str]:
    """驼峰与字母数字细分：BM25Okapi → bm / 25 / bm25 / okapi；bm25 → bm / 25。"""
    if (run.isalpha() and run.islower()) or run.isdigit(): return []
    parts = [m.group(0).lower() for m in _CAMEL_RE.finditer(run)]
    if len(parts) <= 1: return []
    out = list(parts)
    for i in range(len(parts) - 1):
        if parts[i].isalpha() and parts[i + 1].isdigit():
            merged = parts[i] + parts[i + 1]
            if merged != run.lower():
                out.append(merged)
    return out

def _tokens(text: str, *, camel: bool = False) -> list[str]:
    """T1 切词；camel=True 时对每个 ASCII 段追加驼峰细分词。"""
    out: list[str] = []
    for m in _RUN_RE.finditer(text):
        run = m.group(0)
        if run.isascii():
            out.append(run.lower())
            if camel:
                out.extend(_split_camel(run))
        elif len(run) == 1:
            out.append(run)
        else:
            out.extend(run[i:i + 2] for i in range(len(run) - 1))
    return out

def _term_stem(w: str) -> str:
    """轻量英文词干归一：剥离常见复数与时态后缀（长度 >= 4 时生效，纯规则零依赖）。"""
    if len(w) < 4 or not w.isascii() or not w.isalpha(): return w
    if w.endswith("ies") and len(w) >= 5: return w[:-3] + "y"
    if w.endswith("es") and len(w) >= 5 and w[-3] in "shxz": return w[:-2]
    if w.endswith("s") and not w.endswith("ss") and len(w) >= 4: return w[:-1]
    if w.endswith("ing") and len(w) >= 6:
        base = w[:-3]
        if len(base) >= 3 and base[-1] == base[-2]: return base[:-1]
        return base
    if w.endswith("ed") and len(w) >= 5:
        base = w[:-2]
        if len(base) >= 3 and base[-1] == base[-2]: return base[:-1]
        return base
    return w

def _acronyms_of(name: str) -> set[str]:
    """提取文件名/标识符的首字母缩写与内嵌缩写段（如 HedgedRacingCache -> hrc, cache_key_vdom -> ckv, FTS5Index -> fts）。"""
    name_clean = name.rsplit(".", 1)[0]; runs = _CAMEL_RE.findall(name_clean); out = set()
    if len(runs) >= 2:
        acr = "".join(r[0].lower() for r in runs if r and r[0].isalpha())
        if 2 <= len(acr) <= 8:
            out.add(acr)
    for r in runs:
        if r.isupper() and 2 <= len(r) <= 8:
            out.add(r.lower())
    return out

def _row_fields(fp: str, text: str) -> dict[str, Counter]:
    """一行命中在三字段下的词频表。fp 无目录段时 dir 为空表。"""
    fp = fp.rstrip("/"); dirpart, _, name = fp.rpartition("/")
    fields = {"name": Counter(_tokens(name, camel=True)), "dir": Counter(_tokens(dirpart, camel=True)), "line": Counter(_tokens(text or "", camel=True))}
    return fields

def rrf_scores(n_items: int, ranked_lists: list[tuple[list[int], float]], k: int = 60) -> list[float]:
    """Reciprocal Rank Fusion (Cormack et al., SIGIR 2009)：无量纲多路融合。"""
    fused = [0.0] * n_items
    for indices, weight in ranked_lists:
        if weight <= 0.0: continue
        for rank, idx in enumerate(indices, start=1):
            fused[idx] += weight / (k + rank)
    return fused

def rank_rows(rows: list[tuple[str, int, str]], raw_query: str,
              boost_fn=None, *,
              graph_scores: dict[str, float] | None = None,
              use_rrf: bool = True) -> list[tuple[str, int, str]]:
    """BM25F 重排：返回相关度降序的新列表（并列分按 (路径, 行号) 升序）。"""
    q_tf = Counter(_tokens(raw_query or "", camel=True))
    if not q_tf or not rows: return rows
    q_eff: dict[str, float] = {k: float(v) for k, v in q_tf.items()}
    for qt in list(q_tf):
        for en in _ZH_EN_ALIASES.get(qt, ()):
            if en not in q_eff: q_eff[en] = 0.65
    for qt in list(q_tf):
        stem = _term_stem(qt)
        if stem != qt and stem not in q_eff and len(stem) >= 3: q_eff[stem] = 0.55
    q_acronyms = {qt for qt in q_tf if 2 <= len(qt) <= 8 and qt.isalpha() and qt.isascii()}; phrases = [m.group(0).lower()
               for m in re.finditer(r"[A-Za-z0-9_\-+#.]{3,}|" + _CJK_RUN,
                                    raw_query or "")]
    phrases = list(dict.fromkeys(phrases)); row_fields = [_row_fields(fp, txt) for fp, _ln, txt in rows]; n_rows = len(row_fields)
    avgdl: dict[str, float] = {}
    for f, _w, _b in _FIELDS:
        total = sum(sum(row_fields[i][f].values()) for i in range(n_rows)); avgdl[f] = (total / n_rows) or 1.0
    file_hits: Counter = Counter(fp for fp, _ln, _txt in rows)
    df: dict[str, Counter] = {f: Counter() for f, _w, _b in _FIELDS}
    for f, _w, _b in _FIELDS:
        f_df = df[f]
        for f_tf in row_fields:
            for term in f_tf[f]:
                f_df[term] += 1
    scores: list[float] = []
    n_q_primary = max(len(q_tf), 1)
    for i, f_tf in enumerate(row_fields):
        total = 0.0
        for f, w, b in _FIELDS:
            tf_map = f_tf[f]
            if not tf_map: continue
            dl = sum(tf_map.values()); norm = _K1 * (1.0 - b + b * dl / avgdl[f]); f_df = df[f]
            for qt, qtf in q_eff.items():
                tf = tf_map.get(qt)
                if not tf: continue
                idf = math.log(1.0 + (n_rows - f_df[qt] + 0.5) / (f_df[qt] + 0.5)); sat = (tf * (_K1 + 1.0)) / (tf + norm); total += w * qtf * (sat + _DELTA) * idf
        fp = rows[i][0]; total += _TOPIC_PRIOR_WEIGHT * math.log1p(file_hits[fp])
        if q_acronyms:
            fname = fp.rsplit("/", 1)[-1]
            if _acronyms_of(fname) & q_acronyms: total += _ACRONYM_BONUS
        row_voc = set(f_tf["name"]) | set(f_tf["dir"]) | set(f_tf["line"]); covered = sum(1.0 for qt in q_tf if qt in row_voc or any(en in row_voc for en in _ZH_EN_ALIASES.get(qt, ())))
        if covered > 1.0: total += _ROW_COORD_WEIGHT * (covered / n_q_primary)
        if phrases:
            low_line = (rows[i][2] or "").lower(); fp_low = (fp or "").lower(); name_low = fp_low.rpartition("/")[2] or fp_low; name_hits = sum(1 for ph in phrases if ph in name_low); line_hits = sum(1 for ph in phrases if ph in low_line)
            total += min(name_hits, 2) * _NAME_PHRASE_BONUS + min(line_hits, 2) * _PHRASE_BONUS
            if line_hits >= 2:
                hit_pos = [low_line.find(ph) for ph in phrases if ph in low_line]
                if max(hit_pos) - min(hit_pos) <= 10:
                    total += 2.5  # 多词紧邻跨度加成（Min-Span Proximity）
        raw_line = rows[i][2] or ""; fp_low = (fp or "").lower()
        if fp_low.endswith(_MD_EXTS) and _HEADING_RE.match(raw_line) and f_tf["line"]:
            if any(qt in f_tf["line"] for qt in q_eff): total += _HEADING_BONUS
        m_def = _DEF_RE.match(raw_line)
        if m_def and f_tf["line"] and any(qt in f_tf["line"] for qt in q_eff):
            total += _DEF_BONUS; sym = (m_def.group(1) or m_def.group(2) or "").lower()
            if sym and any(qt in sym for qt in q_eff): total += _DEF_SYM_BONUS
        if boost_fn is not None:
            try:
                total += boost_fn(fp)
            except Exception:
                pass  # 注入的加成失败不拖累打分本体
        scores.append(total)
    by_fp: dict[str, list[int]] = {}
    for idx, (fp, _ln, _txt) in enumerate(rows):
        by_fp.setdefault(fp, []).append(idx)
    for idxs in by_fp.values():
        if len(idxs) >= 2:
            line_nums = sorted((rows[idx][1], idx) for idx in idxs if rows[idx][1] > 0)
            for j in range(len(line_nums) - 1):
                if line_nums[j + 1][0] - line_nums[j][0] <= 4:
                    idx_a, idx_b = line_nums[j][1], line_nums[j + 1][1]; scores[idx_a] += 1.5; scores[idx_b] += 1.5
    for idxs in by_fp.values():
        if len(idxs) > 2:
            idxs.sort(key=lambda idx: (-scores[idx], rows[idx][1]))
            for rank_in_file, idx in enumerate(idxs[2:], start=2):
                scores[idx] /= (1.0 + 0.35 * (rank_in_file - 1))
    global last_graph_error
    if use_rrf and len(by_fp) >= 2:
        if graph_scores is None and os.environ.get("ARGO_SEEK_GRAPH_PAGERANK", "1") != "0":
            try:
                import seek_graph
                graph_scores = seek_graph.rank_files_by_pagerank(list(by_fp.keys())); last_graph_error = None
            except Exception as exc:
                graph_scores = None
                last_graph_error = f"{type(exc).__name__}: {exc}"
                if last_graph_error not in _graph_error_warned:
                    _graph_error_warned.add(last_graph_error)
                    print(f"[seek_rank] graph pagerank 失败回退: {last_graph_error}",
                          file=sys.stderr)
        if graph_scores and any(v > 0.0 for v in graph_scores.values()):
            content_rank = sorted(range(n_rows), key=lambda i: (-scores[i], rows[i][0], rows[i][1]))
            graph_rank = sorted(range(n_rows), key=lambda i: (-graph_scores.get(rows[i][0], 0.0), -scores[i], rows[i][0], rows[i][1]))
            fused = rrf_scores(n_rows, [(content_rank, 1.0), (graph_rank, 0.22)])
            order = sorted(range(n_rows), key=lambda i: (-fused[i], -scores[i], rows[i][0], rows[i][1]))
            return [rows[i] for i in order]
    order = sorted(range(n_rows),
                   key=lambda i: (-scores[i], rows[i][0], rows[i][1]))
    return [rows[i] for i in order]
