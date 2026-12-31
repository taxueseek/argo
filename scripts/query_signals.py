#!/usr/bin/env python3
"""query_signals.py — 查询改写与「结果够不够」的判定。"""
from __future__ import annotations
import re
from typing import Any
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_LATIN_WORD_RE = re.compile(r"[a-z0-9]+")
_INTENT_STOPWORDS = frozenset({"how", "what", "why", "when", "where", "which", "who", "the", "and", "or", "for", "with", "without", "vs", "versus", "to", "of", "in", "on", "at", "by", "from", "about", "is", "are", "best", "top", "good", "guide", "tutorial", "recommend", "怎么", "如何", "什么", "为什么", "哪些", "哪个", "推荐", "教程"})
def _query_terms(query: str) -> list[str]:
    q = (query or "").lower()
    terms: list[str] = []
    for seg in _CJK_RUN_RE.findall(q):
        if len(seg) >= 2 and seg not in _INTENT_STOPWORDS: terms.append(seg)
    for word in _LATIN_WORD_RE.findall(q):
        if len(word) >= 2 and word not in _INTENT_STOPWORDS: terms.append(word)
    seen: set[str] = set()
    out: list[str] = []
    for term in terms:
        if term not in seen: seen.add(term); out.append(term)
    return out
def cjk_term_covered(term: str, text: str) -> bool:
    """CJK 词项**覆盖**判定：整串命中，或二元组命中占比 >= 50%（聚合覆盖守卫口径）。

    整串子串匹配对长词太脆：「第十一批集采」对不上「第十一批药品集采」，数字粘连的
    「年新能源汽车销量数据」对不上无「年」前缀的正文；二元组覆盖允许少量插入/缺失，
    阈值沿用 _term_covered 既有口径。只用于「多条结果合计是否覆盖查询」的聚合判定
    （_discriminative_coverage_ok）；单词命中/噪声门请改用 cjk_term_hit——把 50%
    覆盖当单词命中，会让「固态电池」命中「液态电池」（2/3 二元组相同）这类形近实体。
    词项与文本都应已转小写（CJK 无大小写）。
    """
    if term in text: return True
    if len(term) < 3: return False
    grams = [term[i:i + 2] for i in range(len(term) - 1)]
    return sum(1 for g in grams if g in text) * 2 >= len(grams)


# 数字后粘连的量词（「2026年新能源汽车销量数据」的「年」）：年份被正文省掉不算未命中。
# 「年度/年份/年化/年代」是词根不是量词，不剥。
_LEADING_YEAR_GLUE_RE = re.compile(r"^\d{4}年(?![度份化代])")
_FUZZY_HIT_MIN_CHARS = 6   # 短词（<=5 字）必须整串命中，容忍插入只给长词
_INSERTION_SLACK = 2       # 长词容忍中间插入至多 2 个字符（如「第十一批[药品]集采」）


def _subsequence_in_window(term: str, text: str, slack: int = _INSERTION_SLACK) -> bool:
    """term 是否为 text 中某个「长度 <= len(term)+slack」窗口的子序列（只容忍中间插入）。"""
    n = len(term)
    if n == 0 or n > len(text):
        return False
    for start in range(len(text) - n + 1):
        end = start + n + slack
        pos = start
        for ch in term:
            found = text.find(ch, pos, end)
            if found == -1:
                break
            pos = found + 1
        else:
            return True
    return False


def cjk_term_hit(term: str, text: str) -> bool:
    """CJK 词项**单词命中**判定（噪声门相关性 / feed 词项过滤的唯一真源）。

    精度优先：命中条件为下列之一
    1. 整串子串命中；
    2. 剥掉粘连年份量词后整串命中（「2026年新能源汽车销量数据」对「新能源汽车销量数据发布」）；
    3. 6 字以上的长词允许中间插入至多 2 个字符（「第十一批[药品]集采」）。

    短词与替换/删除型差异（固态电池 vs 液态电池、北京烤鸭 vs 上海烤鸭）不算命中——
    那属于 cjk_term_covered 的聚合覆盖口径，不能拿来当单词命中。
    """
    if not term or not text:
        return False
    if term in text:
        return True
    core = _LEADING_YEAR_GLUE_RE.sub("", term)
    if core != term and core and core in text:
        return True
    if len(core) < _FUZZY_HIT_MIN_CHARS:
        return False
    return _subsequence_in_window(core, text)
def _term_covered(term: str, text: str, tokens: set[str] | None = None) -> bool:
    if _CJK_RUN_RE.fullmatch(term):
        return cjk_term_covered(term, text)
    if tokens is None:
        try:
            from tfidf_router import tokenize
            tokens = set(tokenize(text))
        except ImportError:
            return term in text
    if term in tokens: return True
    return len(term) >= 4 and any(tok.startswith(term) for tok in tokens)
def _discriminative_coverage_ok(results: list[dict[str, Any]], query: str, *, _pre_full_tokens: list[tuple[str, set[str]]] | None = None) -> bool:
    terms = _query_terms(query)
    if len(terms) < 2: return True
    if _pre_full_tokens is not None:
        for text, tokens in _pre_full_tokens:
            if sum(1 for term in terms if _term_covered(term, text, tokens)) >= 2: return True
        return False
    try:
        from tfidf_router import tokenize
    except ImportError:
        return True  # 分词不可用不设卡（与 query_coverage_ok 同一 fail-open）
    for r in results:
        if not isinstance(r, dict): continue
        text = f"{r.get('title') or ''} {r.get('snippet') or ''}".lower(); tokens = set(tokenize(text)); covered = sum(1 for term in terms if _term_covered(term, text, tokens))
        if covered >= 2: return True
    return False
def apply_query_rewrite(query: str) -> tuple[str, dict | None]:
    """统一查询改写逻辑，返回 (改写后的查询, 改写结果字典)。"""
    try:
        from query_rewriter import rewrite_query as do_rewrite
        result = do_rewrite(query)
        if result["rewritten"] and result["confidence"] >= 0.7: return result["rewritten"], result
    except ImportError:
        pass  # query_rewriter 模块不可用，使用原查询
    except Exception as e:
        import logging
        logging.getLogger("unified_search").debug(f"查询改写跳过: {type(e).__name__}")
    return query, None
def results_sufficient(results: list[dict[str, Any]], mode: str = "auto", min_results: int | None = None, query: str = "", *, domain: str | None = None) -> bool: return _sufficient_internal(results, mode, min_results, query, domain=domain)
def cumulative_sufficient(raw_results: dict[str, list[dict[str, Any]]], mode: str = "auto", min_results: int | None = None, query: str = "", *, domain: str | None = None) -> bool:
    """跨引擎累计结果是否已够（wave-2 提前终止判定）。"""
    merged: list[dict[str, Any]] = []
    for res in raw_results.values():
        if not res: continue
        merged.extend(r for r in res if isinstance(r, dict) and "error" not in r)
    return _sufficient_internal(merged, mode, min_results, query, domain=domain)
def is_query_echo(results: list[dict[str, Any]], query: str) -> bool:
    """这批结果是否是「查询词回声」——上游把整句当单词去查，返回查询中"""
    if not query or not query.strip() or not results: return False
    try:
        from tfidf_router import tokenize
    except ImportError:
        return False  # 分词不可用不判（fail-open）
    q_set = set(tokenize(query))
    if len(q_set) < 4: return False
    if len(results) < 3: return False
    covered_terms: set[str] = set()
    for r in results:
        if isinstance(r, dict): covered_terms |= (q_set & set(tokenize(r.get("title") or "")))
    return len(covered_terms) == 1
def query_coverage_ok(results: list[dict[str, Any]], query: str, *, strict: bool = False) -> bool:
    """查询-结果词面覆盖守卫（fast/auto 早停质量门槛）。"""
    if not query or not query.strip(): return True
    try:
        from tfidf_router import tokenize
    except ImportError:
        return True  # 分词不可用不设卡（fail-open）
    q_set = set(tokenize(query))
    if not q_set: return True
    title_tok_sets: list[set[str]] = []
    full_tok_pairs: list[tuple[str, set[str]]] = []
    for r in results:
        if not isinstance(r, dict): continue
        t_str = r.get("title") or ""; s_str = r.get("snippet") or ""; t_set = set(tokenize(t_str)); s_set = set(tokenize(s_str)) if s_str else set(); title_tok_sets.append(t_set)
        full_tok_pairs.append((f"{t_str} {s_str}".lower(), t_set | s_set))
    single_token_titles = sum(1 for ts in title_tok_sets if len(ts) <= 1)
    if (len(results) >= 3 and len(q_set) >= 3 and single_token_titles * 2 > len(results)): return False
    if len(q_set) >= 4 and len(results) >= 3:
        covered_title_terms: set[str] = set()
        for ts in title_tok_sets: covered_title_terms |= (q_set & ts)
        if len(covered_title_terms) == 1: return False
    if not _discriminative_coverage_ok(results, query, _pre_full_tokens=full_tok_pairs): return False
    covered = sum(1 for _, f_set in full_tok_pairs if q_set & f_set)
    if strict: return covered > len(results) / 2
    return covered >= max(1, (len(results) + 1) // 2)
def result_relevance(query: str, results: list[dict[str, Any]], top_k: int = 3) -> float | None:
    """单个引擎这次结果的相关度代理 ∈ [0,1]；**拿不到信号时返回 None**。"""
    if not query or not query.strip(): return None
    try:
        from tfidf_router import tokenize
    except ImportError:
        return None  # 分词不可用 → 无信号（fail-open，不影响主路径）
    q_set = set(tokenize(query))
    if not q_set:
        return None  # 查询无内容词元（纯符号）→ 无法判定
    scored: list[float] = []
    for r in results:
        if not isinstance(r, dict) or "error" in r: continue
        text = f"{r.get('title') or ''} {r.get('snippet') or ''}"; d_set = set(tokenize(text))
        if not d_set:
            scored.append(0.0)  # 有结果却零词元：结构化源常见，计为不相关
            continue
        scored.append(len(q_set & d_set) / len(q_set))
        if len(scored) >= top_k: break
    if not scored:
        return None  # 无有效结果（全部 error / 空列表）→ 无信号
    return sum(scored) / len(scored)
def score_clarity_ok(results: list[dict[str, Any]]) -> bool:
    """无标注 QPP 信号（2026-09-16）：结果分平坦且数量仅达下限时拒绝早停。"""
    scores: list[float] = []
    for r in results:
        try:
            v = r.get("score")
            if v is None: continue
            v = float(v)
        except (TypeError, ValueError):
            continue
        scores.append(v)
    if len(scores) < 2:
        return True  # 信号不可用：fail-open
    mean = sum(scores) / len(scores)
    if mean <= 0: return True
    var = sum((s - mean) ** 2 for s in scores) / len(scores); std = var ** 0.5
    return (std / mean) > 0.02  # 变异系数 ≤2% 视为平坦（实测占位分全等=0）
def _authority_level_of(r: dict[str, Any]) -> int | None:
    for key in ("authority_level", "upstream_authority"):
        value = r.get(key)
        if value in (None, ""): continue
        try:
            level = int(float(str(value).strip()))
        except (TypeError, ValueError):
            continue
        if 0 <= level <= 4: return level
    return None
def _sufficient_internal(results: list[dict[str, Any]], mode: str, min_results: int | None, query: str = "", *, domain: str | None = None) -> bool:
    try:
        from serp_guard import drop_shell_urls as _drop_shells
    except ImportError:
        _drop_shells = None  # 守卫不可用 → 壳不过滤（fail-open，与模块容错一致）
    goods: list[dict[str, Any]] = [r for r in results if isinstance(r, dict) and "error" not in r]
    if _drop_shells is not None: goods = _drop_shells(goods)
    if not goods: return False
    with_snippet = sum(1 for r in goods if (r.get("snippet") or r.get("title") or "").strip()); authority_max = None
    for r in goods:
        level = _authority_level_of(r)
        if level is not None and (authority_max is None or level > authority_max): authority_max = level
    if min_results is not None:
        try:
            need = max(1, int(min_results))
        except (TypeError, ValueError):
            need = 1
        need_snip = 1 if need <= 2 else max(2, need - 1); ok = len(goods) >= need and with_snippet >= min(need_snip, len(goods))
        if not ok:
            return False
        if len(goods) > need or score_clarity_ok(goods):
            # 计数达标且分数不平坦仍须过词面覆盖，但只拦「多条零交集网页行」：
            # 实测泰语天气查询中 byted 的 3 条英文网页行零泰语词交集却在
            # min_results=1 下触发早停、把领队 open_meteo 取消掉，结构化天气行
            # 反而拿不到。结构化/答案型源（worldbank 等数值行）词面天然零交集，
            # 单条不得拦（既有契约 test_min_results_answer_type_untouched）；
            # 故仅当 ≥3 条且覆盖判负时拒停，继续等下一引擎。仅限 weather_query：
            # 其余域的 min_results 契约是纯计数（合成行/结构化数值行天然零词面
            # 交集，全量回归 test_tail_completion 即为反例），不得在此加覆盖关。
            if domain == "weather_query" and len(goods) >= 3 and query and query.strip() and not query_coverage_ok(goods, query):
                return False
            return True
        return False
    threshold = 2 if mode == "fast" else 3
    if authority_max is not None and authority_max >= 3: need = max(2, threshold - 1); return (len(goods) >= need and with_snippet >= 1 and query_coverage_ok(goods, query))
    ok = len(goods) >= threshold and with_snippet >= (1 if mode == "fast" else 2); strict = authority_max in (None, 0)
    # QPP 平坦守卫只在「恰达下限 + 无权威信号」时生效：
    # 恰达下限且分数全等、无任何权威标注时，结果排序不可信，继续等下一引擎；
    # 有权威标注（≥1）时分数平坦多为上游占位分，不应阻断早停——
    # 此前该守卫对所有恰达下限结果生效，把「已够」拖成「等满第二引擎」（实测 p50 +1.5–2.0s）。
    at_floor_flat = len(goods) == threshold and authority_max in (None, 0) and not score_clarity_ok(goods)
    return ok and query_coverage_ok(goods, query, strict=strict) and not at_floor_flat
