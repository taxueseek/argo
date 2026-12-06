#!/usr/bin/env python3
"""rank_signals.py — 相关性/完整性算子与 SEO 对抗信号（纯函数层）。

2026-09-27 从 search_rank.py 拆出（该文件因本次改造触及 1000 行硬上限）。
拆分理由不是「文件太长」，而是**职责本就独立**：本模块只回答「这条结果
与该查询有多匹配、这份内容有多可信」，不碰融合、去重、语言偏好、截断等
排序流程——那些留在 search_rank.py。两者是「打分」与「调度」的分工。

设计约束（与 search_rank 一致）：
  - 零外部依赖，只用 stdlib + re，单次调用微秒级
  - 纯函数；唯一的进程内记忆是分词结果缓存（同一字符串重复切词，值不变）
  - 所有开关走 ARGO_* 环境变量，默认开启，=0 退回旧行为

文献依据见 research/argo-低质内容检测调研.md；实证数据见
tests/test_relevance_cjk.py 的用例注释。
"""
from __future__ import annotations

import math
import os
import re
from functools import lru_cache
from typing import Any
from urllib.parse import urlparse

try:
    from engine_env import get_env
except ImportError:  # pragma: no cover - 独立导入时的兜底
    def get_env(name):
        if isinstance(name, str):
            return os.environ.get(name)
        for n in name:
            v = os.environ.get(n)
            if v:
                return v
        return None


def _env_flag(name: str, default: bool = True) -> bool:
    """读 ARGO_* 开关：未设置取 default，=0/off/no/false 判 False。"""
    try:
        v = get_env(name)
    except Exception:
        v = os.environ.get(name)
    if v is None or str(v).strip() == "":
        return default
    return str(v).strip().lower() not in ("0", "off", "no", "false", "disable", "disabled")


# 中文停用字：高频但无区分度。内容信号模块（content_signals._ZH_STOPCHARS）
# 有一份同表副本——刻意独立维护以避开反向依赖（search_rank / rank_signals
# 在 import 链上游），两表分叉由 tests/test_relevance_cjk.py 的一致性用例发现。
CJK_STOPCHARS: frozenset[str] = frozenset(
    "的了是和与或在有为被把对从到就都也还很更最之其此这那一个"
    "个们我你他她它上下中里外前后时和及等所可能够会要"
    "怎幺么样如选哪个多少何呢吗吧啊哦呀嘛"
)


# ── 相关性算子（2026-09-27 重写）─────────────────────────────────────────────
#
# 旧实现把查询与文档都按「中文单字」切分后算覆盖率，三个结构性缺陷：
#
#   1. **关键词堆砌得分更高**。「颈椎病 枕头 推荐」切成 颈/椎/病/枕/头/推/荐
#      七个单字后，堆砌标题「颈椎枕头推荐_颈椎病枕头怎么选_枕头推荐颈椎病」
#      能全覆盖拿 0.650，而正常表述「颈椎病患者如何选择合适的枕头」只有
#      0.464 —— 奖励的正是内容农场唯一要刷的指标。
#   2. **单字命中即得分**。任何含「股」「价」二字的页面，在「贵州茅台股价」
#      这个查询上白拿 2/6 覆盖率，而「贵州」「茅台」作为一个词与单字「价」
#      等权。
#   3. **堆砌的长标题反而拉低不了分**。覆盖率的分母是查询 token 数、不惩罚
#      文档侧的冗余，所以「把查询词重复十遍」与「自然用一次」同分。
#
# 新算子：查询侧取**字符二元组（CJK）+ 小写词（拉丁数字）**，文档侧同样
# 处理，用**非对称覆盖率**（分母只算查询单元）。停用字不参与，避免
# 「怎么选」这类无信息词撑起分数。堆砌由 _title_stuffing_penalty 单独处理。

_WORD_RE = re.compile(r"[a-zA-Z0-9]+")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_LEGACY_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]|[a-zA-Z0-9]+")


@lru_cache(maxsize=1024)
def _units_frozen(low: str) -> tuple[str, ...]:
    """已小写文本的单元序列。一次精排对同一标题/摘要会切 5 次以上，缓存后值不变。"""
    units: list[str] = []
    for run in _CJK_RUN_RE.findall(low):
        # 先剔停用字再取 bigram：否则「怎么选枕头」里的字会与相邻字组成
        # bigram 混进单元集合。
        kept = [ch for ch in run if ch not in CJK_STOPCHARS]
        if len(kept) == 1:
            units.append(kept[0])       # 单字残段：补一个单元，避免整段丢失
        else:
            units.extend(kept[i] + kept[i + 1] for i in range(len(kept) - 1))
    units.extend(_WORD_RE.findall(low))
    return tuple(units)


def relevance_units(text: str) -> list[str]:
    """相关性比对单元（有序、含重复）：CJK 字符二元组 + 小写拉丁/数字词。

    返回新 list，不是 set：堆砌检测要数重复次数。与 serp_guard 同口径但
    不共享实现（那边不 import 本模块，避免冷启动把精排拉进来）。
    """
    return list(_units_frozen((text or "").lower()))


_LOW_SPECIFICITY_CHARS = frozenset(
    "官方面格价推荐怎么选择多少最新实测指南教程对比分析报告规模市场评测网载招岗哪何用行全别样书字"
)
_LOW_SPECIFICITY_WORDS = frozenset({
    "best", "guide", "review", "reviews", "price", "pricing", "tutorial", "official",
    "vs", "comparison", "download", "free", "salary", "hiring", "cost",
})


def _is_low_specificity_unit(u: str) -> bool:
    if u in _LOW_SPECIFICITY_WORDS:
        return True
    if u.isdigit() and len(u) == 4 and (u.startswith("19") or u.startswith("20")):
        return True
    if len(u) >= 2 and all(c in _LOW_SPECIFICITY_CHARS for c in u):
        return True
    return False


def relevance_v2_enabled() -> bool:
    """相关性算子开关：ARGO_RELEVANCE_V2=0 退回旧单字覆盖率。"""
    return _env_flag("ARGO_RELEVANCE_V2")


def _coverage(units: set[str], title: str, snippet: str) -> tuple[float, float]:
    """返回 (title 覆盖率, snippet 覆盖率)。

    支持意图修饰词轻量级降权（IDF/特异度锚点感知）：
    核心实体/技术锚点赋予全权重 1.0，泛意图修饰单元赋予较低权重 0.35。
    当查询中存在核心锚点时，若文档完全缺失所有核心锚点（仅命中修饰词），
    施加 Anchor Gate 惩罚，避免内容农场靠修饰词虚高。
    """
    if not units:
        return 0.0, 0.0
    t_units = set(relevance_units(title))
    s_units = set(relevance_units(snippet))

    anchors = {u for u in units if not _is_low_specificity_unit(u)}
    if not anchors or len(anchors) == len(units):
        t_cov = len(units & t_units) / len(units)
        s_cov = len(units & s_units) / len(units)
        return t_cov, s_cov

    w_anchor = 1.0
    w_mod = 0.35
    total_w = len(anchors) * w_anchor + (len(units) - len(anchors)) * w_mod

    def _calc(doc_set: set[str]) -> float:
        a_hits = len(anchors & doc_set)
        m_hits = len((units - anchors) & doc_set)
        cov = (a_hits * w_anchor + m_hits * w_mod) / total_w
        if a_hits == 0:
            cov *= 0.25
        return min(1.0, cov)

    return _calc(t_units), _calc(s_units)


def keyword_density(text: str, units: set[str],
                    doc_units: list[str] | None = None) -> float:
    """查询词密度：命中单元数 / 文档单元总数（0-1）。

    **这个量与「命中次数」是不同的事，是本模块 2026-09-27 最重要的修正。**

    原先只按「命中次数 / 查询单元数」判堆砌，那个体现在两个真实场景上都错：

    ① 触底太早。原惩罚下限 0.35，而实测堆砌样本普遍是 **5-8 倍**超额——
       5 倍时惩罚正好触底，于是「5 倍堆砌」和「20 倍堆砌」拿到同一个系数。
       内容农场只会越刷越多，不会刚好停在惩罚拐点上。

    ② 更根本的是：只看**标题**会漏掉正文堆砌，而只看**次数**会误杀正常文。
       实测把正文并进来算「次数」：11 条 stuffing 样本里能罚到 7 条，
       但 4 条正常 SEO 长文也被罚 3 条（专家评测/步骤文/FAQ 都会在每段
       复述主题词，这很正常）。**次数分不出好坏，密度可以。**

    标定数据（tests/golden/lowquality_calibration.json，25 条对照）：

        整体密度 AUC = 0.896   ← 本仓现有信号里最强（clickbait 0.685）
        正文密度 AUC = 0.753
        标题密度 AUC = 0.698

    阈值取 **0.22** 而非 F1 最优点 0.08：0.08 虽 F1=0.839，但会误杀全部
    4 条 SEO 对照组（正常文章本来就会提查询词）。0.22 是**零误杀前提下
    的 F1 最优**（TP=9 / FP=0 / FN=5）。宁可漏放也不误伤：误伤的是正常
    内容农场式 SEO 优化站，漏放的还有来源侧信号兜着。
    """
    if not units or not text:
        return 0.0
    if doc_units is None:
        doc_units = relevance_units(text)
    if not doc_units:
        return 0.0
    hits = sum(1 for u in doc_units if u in units)
    return hits / len(doc_units)


# 关键词密度惩罚的门槛与下限（标定得出，见 keyword_density 的 docstring）
STUFFING_DENSITY_THRESHOLD = 0.22
STUFFING_DENSITY_FLOOR = 0.35

# 密度判据的**最小文档长度**（以相关性单元计）。与 serp_guard 的
# _MIN_QUERY_TOKENS 同一条纪律：比率型判据在分母太小时必然失真。
# 实测踩到的例子：标题「讨论：某技术选型」+ snippet「短」（1 个字），
# 合并单元只有 5 个而命中 3 个 → 密度 0.60，越过 0.22 阈值，
# 于是一条正常的共识条目被当成堆砌压掉，挤掉了多引擎共识排序
# （tests/test_ranking_contract.py 的不变式 2 当场变红）。
# 短 snippet 是 SERP 的常态（各家摘要长度不一），不是农场特征，故按长度
# 豁免而不是调高阈值——调高阈值会连带放过真正的短堆砌页
# （标定集里 stuff_low_query_echo 的 snippet 就很短）。
STUFFING_MIN_UNITS = 20

# 「关键词流」判据：空格分隔的词条串。
#
# 只看 **snippet**，不看合并文本——实测金标用例的标题是
# 「青藏高原 形成成因：板块 碰撞 的 结果」，标题里有「：」，拿合并文本判
# 会因为这一个标点而整条豁免掉，守卫直接失效（第一版就踩了这个）。
# 真正说明问题的是**摘要**：SERP 摘要被上游抽成词条时才会出现
# 「零标点 + 多空格」，而标题里的标点与摘要的抽取方式无关。
_KW_STREAM_MIN_SPACES = 2


def _looks_like_keyword_stream(snippet: str) -> bool:
    """摘要是否是被抽成词条的形态（多空格、零标点）。"""
    if not snippet:
        return False
    if re.search(r"[。，、！？；：,.!?;:]", snippet):
        return False
    return snippet.count(" ") + snippet.count("　") >= _KW_STREAM_MIN_SPACES


def stuffing_density_penalty(title: str, snippet: str,
                            units: set[str]) -> float:
    """按整体关键词密度给堆砌折扣（≤1，只降不升）。

    判据用 **title + snippet 合并后的整体密度**，不是标题密度：农场页的
    堆砌主要发生在正文（标题被 SEO 插件限长），而正常长文的高密度来自
    「每个小节都在讲这个主题」——那是内容的合理形态。
    """
    if not units or not (title or snippet):
        return 1.0
    # 空格把标题和摘要隔开，二元组不跨字段。拼接后再切与两段单元的
    # 多重集相同，密度只看次数，所以直接接起来，不再扫第三遍整段。
    doc_units = relevance_units(title or "")
    if snippet:
        doc_units.extend(relevance_units(snippet))
    # 长度不足不判：比率型判据在分母太小时必然失真（见 STUFFING_MIN_UNITS）
    if len(doc_units) < STUFFING_MIN_UNITS:
        return 1.0
    # 「关键词流」形态不判：SERP 摘要常被上游抽成空格分隔的词条
    # （实测金标用例「青藏高原 形成成因 印度 板块 与 欧亚 板块 碰撞 隆起」）。
    # 这种文本的每个 token 都是查询词，密度天然接近 1.0——但那是**上游抽取
    # 方式**的产物，不是内容农场特征。判它错等于惩罚所有被抽成词条的正常
    # 来源（金标 floor MRR 1.0 → 0.5 就是这么掉的）。
    if _looks_like_keyword_stream(snippet or ""):
        return 1.0
    density = keyword_density(title or snippet, units, doc_units)
    if density < STUFFING_DENSITY_THRESHOLD:
        return 1.0
    # 密度 0.22 → ×1.0（不罚），线性降到 0.60 → ×0.35（地板）。
    # 0.60 是实测最高的两条（query_echo 0.833、punctuation_spray 0.947）
    # 之外的稳健上限，地板 0.35 与旧实现一致，避免一次改太多。
    span = 0.60 - STUFFING_DENSITY_THRESHOLD
    severity = min(1.0, (density - STUFFING_DENSITY_THRESHOLD) / span)
    return round(1.0 - (1.0 - STUFFING_DENSITY_FLOOR) * severity, 4)


def title_stuffing_penalty(title: str, units: set[str]) -> float:
    """标题堆砌惩罚：同一查询单元在标题里重复出现时的折扣系数。

    内容农场的标题形态是「颈椎枕头推荐_颈椎病枕头怎么选_枕头推荐颈椎病」——
    查询单元全部命中，但重复了五六遍。覆盖率看不见这种堆砌（分子封顶在
    查询单元数），所以必须单独量「文档侧冗余」：命中次数 / 查询单元数。

    ⚠️ 2026-09-27 降级说明：本函数只按**标题**算，且下限 0.35 会在 5 倍
    超额时就触底。扩充标定集后实测：
      - 只看标题会漏掉「标题正常、正文堆砌」的形态；
      - 放宽下限会连带误杀正常长文（次数罚不出好坏，见 keyword_density）。
    故它的角色从「主判据」降为「标题这一处的补充」，整体密度判据见
    stuffing_density_penalty。保留本函数是因为标题堆砌是独立可解释的信号，
    且在「同一域刷标题」的场景下仍有效。
    """
    if not units or not title:
        return 1.0
    t_units_list = relevance_units(title)
    if not t_units_list:
        return 1.0
    hits = sum(1 for u in t_units_list if u in units)
    if hits <= len(units):
        return 1.0
    excess = hits / max(len(units), 1)
    return round(max(0.35, 1.0 - 0.30 * (excess - 1.0)), 4)


def score_relevance(query_units: set[str], title: str, snippet: str, *, _v2: bool | None = None) -> float:
    """相关性：查询单元在 title/snippet 的覆盖率 × 标题堆砌惩罚。

    非对称覆盖率——分母只算查询侧单元，文档侧的冗长不摊薄分数（这是
    「长文档天然占优」的对立面）。堆砌由 title_stuffing_penalty 单独处理。
    """
    if not query_units:
        return 0.5
    if not (relevance_v2_enabled() if _v2 is None else _v2):
        # 逃生门：旧单字覆盖率。注意调用方需相应地传单字集合
        # （见 search_rank.local_five_dim_rerank 的开关分支）。
        t_tokens = set(_LEGACY_TOKEN_RE.findall((title or "").lower()))
        s_tokens = set(_LEGACY_TOKEN_RE.findall((snippet or "").lower()))
        title_cov = len(query_units & t_tokens) / len(query_units)
        snip_cov = len(query_units & s_tokens) / len(query_units)
        return round(min(1.0, 0.65 * title_cov + 0.35 * snip_cov), 4)
    t_cov, s_cov = _coverage(query_units, title, snippet)
    raw = 0.65 * t_cov + 0.35 * s_cov
    # 两个堆砌判据取**更严**的一个（min），不是相乘：相乘会双重折同一类
    # 滥用（同一份文本既标题堆砌又高密度时白吃两次罚），且让「两个信号
    # 都不强但都沾边」的情形过度惩罚。取 min 的语义是「哪条判据更确信
    # 这是滥用，就用哪条」。
    penalty = min(title_stuffing_penalty(title, query_units),
                  stuffing_density_penalty(title, snippet, query_units))
    return round(min(1.0, raw * penalty), 4)


# ── 语料级 BM25 相关性（2026-11-29 新增，ARGO_RELEVANCE_BM25）────────────────
#
# 为什么需要第二个相关性算子：`score_relevance` 是**覆盖率**型——
# `0.65×title_cov + 0.35×snip_cov`，分母只算查询单元。它解决了「长文档天然
# 占优」（旧单字口径的病灶），但代价是**丢掉了 TF 与 IDF 两件事**：
#
#   1. 没有 TF 饱和：「asyncio」在一个标题里出现一次与出现五次同分。真实
#      检索里重复是有信息的，只是收益递减（k1 饱和正是为此）。
#   2. 没有 IDF：查询里每个单元的权重相同。而「Python asyncio 事件循环
#      最佳实践」这一句里，「asyncio」的鉴别力远高于「最佳」。
#
# 后果是**同分泛滥**：覆盖率是离散的（命中 2/5 单元 ⇒ 0.4），一次搜索的
# 二十条结果里常常有一大批同分，排序退化成由 authority/freshness 决定，
# 相关性那一维实际没参与决策。实测「Python asyncio 事件循环 最佳实践」
# 首条 relevance=0.3083，而覆盖更全的官方文档并不因此胜出。
#
# 为什么在这里重写而不是 import sub-skills/local-search/bm25.py：
# 那个模块的 `tokenize` 是 CJK bigram **不剔停用字**、且带「位次先验混合」，
# 它的 rerank() 是为「本地结果只有位次没有可信分」设计的。网络路径已经有
# RRF 分与共识先验（见 `_consensus_prior`），再把位次混进来是重复计分。
# 这里只需要它的**纯 BM25 部分**，且切词必须与本模块 `relevance_units`
# 同口径——否则同一个查询在两个维度里被切成不同的词，对不齐。
#
# 口径：Lucene 式 IDF（小语料非负），k1=1.5；b 取 0（不做长度归一）。
# 语料 = 本次搜索的**全部候选**（一次搜索就是一个语料），N 与 avgdl 由它算。
# 这样「同一个词在本次结果里普遍出现」会自动降权，不需要维护停用词表。

# ── 实测定案（2026-11-30 二次复核：5 条 web 判例 → 270 条开放人工 qrels）──
# n=5 撑不住结论，改用 BEIR 人工 qrels 扩样本（scripts/build_relevance_fixture.py；数据只留
# ~/.cache/argo-beir/，候选池按词覆盖率取避免自证）：
#   SciFact 78 条：coverage 0.6059 → b=0 0.7140（+17.8%），b=0.5 0.7169
#   NFCorpus 105 条：coverage 0.5192 → b=0 0.5312（+2.3%），b=0.75 0.5338
# 结论分域：academic/medical 是摘要型短文档，默认开（b=0，两个集都正且不赌长度归一）；
# 通用 web 6 条判例仍 0.8939 < 0.8981，维持关，不拿学术增益赌 web；显式开关覆盖域默认。

_BM25_K1 = 1.5
_BM25_B = 0.0
_BM25F_TITLE_WEIGHT = 3.0
_BM25F_SNIPPET_WEIGHT = 1.0
_BM25_DEFAULT_DOMAINS = frozenset({"academic", "medical"})


def relevance_bm25_enabled(domain: str | None = None) -> bool:
    """按域默认 + 环境变量覆盖：显式 =1/=0 优先；未设时 academic/medical 开。"""
    try:
        raw = get_env("ARGO_RELEVANCE_BM25")
    except Exception:
        raw = os.environ.get("ARGO_RELEVANCE_BM25")
    if raw is not None and str(raw).strip() != "":
        return str(raw).strip().lower() not in (
            "0", "off", "no", "false", "disable", "disabled")
    return (domain or "general").strip().lower() in _BM25_DEFAULT_DOMAINS


def bm25_relevance_scores(
    query: str,
    docs: list[tuple[str, str]],
    *,
    query_units: set[str] | None = None,
) -> list[float]:
    """对一批文档算**零拷贝字段加权 BM25F 相关度**，归一化到 [0,1]。

    ``docs`` 是 `(title, snippet)` 列表，返回与之等长的分数列表。
    直接复用 `_units_frozen` 缓存元组按字段权重（title × 3.0 + snippet × 1.0）
    累计伪词频，避免构造 `t * 3 + s` 中间列表与二次全表扫描。
    """
    n_docs = len(docs)
    if n_docs == 0:
        return []

    units = query_units if query_units is not None else set(_units_frozen((query or "").lower()))
    if not units:
        return [0.0] * n_docs

    # 单遍提取各文档的查询词加权词频（BM25F）与文档频率，零列表拷贝
    doc_tfs: list[dict[str, float]] = []
    doc_lens: list[float] = []
    df: dict[str, int] = {}
    for title, snippet in docs:
        t_units = _units_frozen((title or "").lower())
        s_units = _units_frozen((snippet or "").lower())
        dl = len(t_units) * _BM25F_TITLE_WEIGHT + len(s_units) * _BM25F_SNIPPET_WEIGHT
        doc_lens.append(dl)
        tf: dict[str, float] = {}
        for u in t_units:
            if u in units:
                tf[u] = tf.get(u, 0.0) + _BM25F_TITLE_WEIGHT
        for u in s_units:
            if u in units:
                tf[u] = tf.get(u, 0.0) + _BM25F_SNIPPET_WEIGHT
        for u in tf:
            df[u] = df.get(u, 0) + 1
        doc_tfs.append(tf)

    avgdl = sum(doc_lens) / n_docs
    if avgdl <= 0 or not df:
        return [0.0] * n_docs

    idf = {
        u: math.log(1.0 + (n_docs - n + 0.5) / (n + 0.5))
        for u, n in df.items()
    }

    raw: list[float] = []
    for tf, dl in zip(doc_tfs, doc_lens):
        if not tf:
            raw.append(0.0)
            continue
        score = 0.0
        norm_base = _BM25_K1 * (1.0 - _BM25_B + _BM25_B * dl / avgdl)
        for u, f in tf.items():
            w = idf.get(u)
            if w:
                score += w * (f * (_BM25_K1 + 1.0)) / (f + norm_base)
        raw.append(score)

    peak = max(raw) if raw else 0.0
    if peak <= 0:
        return [0.0] * n_docs
    return [round(s / peak, 4) for s in raw]


def apply_bm25_relevance(
    query: str,
    docs: list[tuple[str, str]],
    *,
    query_units: set[str] | None = None,
    weight: float = 0.6,
) -> list[float]:
    """把 BM25F 分与覆盖率分混合；BM25 侧同受堆砌惩罚与 Anchor Gate 约束。"""
    q_units = set(query_units) if query_units is not None else set(_units_frozen((query or "").lower()))
    from_coverage = [score_relevance(q_units, t, s) for t, s in docs]
    if weight <= 0:
        return from_coverage
    bm = bm25_relevance_scores(query, docs, query_units=q_units)
    if not any(b > 0 for b in bm):
        return from_coverage
    w = max(0.0, min(1.0, weight))
    anchors = {u for u in q_units if not _is_low_specificity_unit(u)}
    out: list[float] = []
    for (t, s), c, b in zip(docs, from_coverage, bm):
        if b > 0:
            pen = min(title_stuffing_penalty(t, q_units),
                      stuffing_density_penalty(t, s, q_units))
            if anchors:
                t_u = _units_frozen((t or "").lower())
                s_u = _units_frozen((s or "").lower())
                if not any(u in anchors for u in t_u) and not any(u in anchors for u in s_u):
                    pen *= 0.25
            b *= pen
        out.append(round(min(1.0, (1.0 - w) * c + w * b), 4))
    return out


def ranking_relevance_scores(query: str, docs: list[tuple[str, str]], *,
                             query_units: set[str] | None = None,
                             domain: str = "general",
                             ) -> list[float] | None:
    """精排相关性维度单一取值入口：V2 逃生门关或 BM25 关返回 None（回退覆盖率），
    开时返回混合分；ARGO_LOOP_RERANK=1 时对 1-pass 相关性做进程内双遍对比精炼。"""
    if not relevance_v2_enabled():
        return None
    base = apply_bm25_relevance(query, docs, query_units=query_units) if relevance_bm25_enabled(domain) else None
    from loop_rerank import maybe_refine_scores
    return maybe_refine_scores(
        query, docs, base, query_units, relevance_units,
        lambda qu, t, s: score_relevance(qu, t, s, _v2=True),
    )


# ── 完整性维度（2026-09-27 重写：QSDM 信息/噪声比）───────────────────────────
#
# 旧实现 0.6×snippet 长度 + 0.2×有数字 + 0.2×有标题。长度占大头，而「把
# 摘要写长、塞进数字」正是内容农场唯一需要刷的指标——实测 SEO 软文得
# 0.556、正经来源只得 0.239（2.3 倍反向激励）。
#
# 换成 Bendersky/Croft/Diao, WSDM 2011（QSDM）的质量特征族。选它的理由：
# 该论文的核心结果是这套特征**在几乎无 spam 的 GOV2 上也显著有效**
# （MRR +8%、nDCG@5 +9%、Wikipedia 页检索率 5 倍），说明它抓的是普适的
# 文档质量而非可被针对性绕过的「spam 特征」。
#
# 论文要求特征「线性时间可算、可 aggregate」，以下全部满足。

COMPLETENESS_IDEAL_TITLE_CHARS = (8, 40)

_STRUCTURE_MARK_RE = None
_TITLE_SEP_RE = None


def completeness_v2_enabled() -> bool:
    """完整性算子开关：ARGO_COMPLETENESS_V2=0 退回旧长度启发式。"""
    return _env_flag("ARGO_COMPLETENESS_V2")


def title_quality_term(title: str) -> float:
    """标题质量项（0.2-1.0）：长度规范度 × 分隔式堆砌惩罚。

    两道独立扣分正交叠加：
      ① 长度：<8 字信息不足、>40 字快速衰减（论文实测长标题更可能是 spam）
      ② 分隔符：标题被切成 3 段以上短语 → SEO 堆砌形态
    自然标题两项都不触发。
    """
    global _TITLE_SEP_RE
    t = (title or "").strip()
    if not t:
        return 0.0
    tlen = len(t)
    lo, hi = COMPLETENESS_IDEAL_TITLE_CHARS
    if tlen < lo:
        length_term = tlen / lo
    elif tlen <= hi:
        length_term = 1.0
    else:
        # 超出每 10 字扣 0.2，下限 0.2（比初版 20 字/0.15 更陡）
        length_term = max(0.2, 1.0 - 0.2 * ((tlen - hi) / 10.0))

    if _TITLE_SEP_RE is None:
        # 中文逗号/顿号/竖线/分号/方括号 + 英文逗号/竖线
        _TITLE_SEP_RE = re.compile(r"[，,、|｜;；【】\[\]]")
    segs = len([s for s in _TITLE_SEP_RE.split(t) if s.strip()])
    # 2 段以内视为自然；3 段起每多一段扣 0.12，下限 0.5
    sep_term = 1.0 if segs <= 2 else max(0.5, 1.0 - 0.12 * (segs - 2))

    return max(0.2, length_term * sep_term)


def score_completeness(title: str, snippet: str, *, _v2: bool | None = None) -> float:
    """完整性：QSDM 式信息/噪声比（标题质量 + 实义密度 + 数字密度 + 结构）。"""
    if not (completeness_v2_enabled() if _v2 is None else _v2):
        length = len(snippet or "")
        length_score = min(length / 200.0, 1.0)
        has_digit = 1.0 if any(c.isdigit() for c in (snippet or "")) else 0.0
        has_title = 1.0 if (title or "").strip() else 0.0
        return round(min(1.0, 0.6 * length_score + 0.2 * has_digit + 0.2 * has_title), 4)

    global _STRUCTURE_MARK_RE
    if _STRUCTURE_MARK_RE is None:
        # 可读性/结构标记：列表、序号、定义、对比、步骤（中英）
        _STRUCTURE_MARK_RE = re.compile(
            r"(?:^|\n)\s*(?:\d+[.、)]|[一二三四五六七八九十][.、)]|[-*•])"
            r"|(?:是指|定义为|包括|分为|例如|比如|综上|因此|however|defined as|such as)",
            re.I,
        )

    s = snippet or ""
    title_term = title_quality_term(title)

    # 实义密度（fracVisText 的文本级近似）：去空白后非标点字符占比
    stripped = "".join(s.split())
    if not stripped:
        density_term = 0.0
        digit_term = 0.0
        struct_term = 0.0
    else:
        substantive = sum(1 for c in stripped if c.isalnum())
        density_term = substantive / len(stripped)

        # 数字密度**归一化**：有数字只是入场券，占比过多（堆砌「10款/20款/
        # 90%/5000元」的软文话术）同样扣分。2%-15% 为合理区间。
        digits = sum(1 for c in stripped if c.isdigit())
        dr = digits / len(stripped)
        if dr == 0:
            digit_term = 0.35          # 无数字：信息量偏低但不等于低质
        elif dr <= 0.15:
            digit_term = 1.0
        elif dr <= 0.30:
            digit_term = 0.7
        else:
            digit_term = 0.4

        struct_term = 1.0 if _STRUCTURE_MARK_RE.search(s) else 0.4

    return round(min(1.0, 0.35 * title_term + 0.30 * density_term
                     + 0.20 * digit_term + 0.15 * struct_term), 4)


# ── 域级聚合惩罚（2026-09-27 新增）───────────────────────────────────────────
#
# 仿 Google Helpful Content Update 的 site-wide 信号。现有 authority 只看
# 域名查表，**不看在这次查询里这个域名实际返回了什么**。实测「空气净化器
# 推荐」返回 5 条结果全部来自 zhuanlan.zhihu.com，且标题清一色是
# 「2026年9月最新实测」「自费5000元实测20款」的软文形态。
#
# 本函数是该思想在**单次查询粒度**上的落地（argo 无跨查询的站点级统计）：
# 只惩罚「高度集中」的情形（单一域名占比过半），正常的多结果场景不触发。
#
# 与 MMR/新颖性的分工：新颖性按**内容**去冗余（bigram 相似度），本函数按
# **来源**去集中，两者正交——同一个域名可以发多篇不同内容（都被压），
# 同一篇内容也可以跨多个域名转载（由 minhash + novelty 负责）。

# 进程内缓存：纯函数（只读输入列表），同进程内重复调用共享结果。
# 键用 tuple(urls) 而非整个列表——列表不可哈希，且 url 序列足以区分不同结果集。
# 用 OrderedDict 实现 LRU，上限 128 条防止无界增长（一次搜索最多几十个 URL，
# 128 足够覆盖同进程内的重复调用）。
from collections import OrderedDict
_DOMAIN_PENALTY_CACHE: OrderedDict[tuple, dict[str, float]] = OrderedDict()
_DOMAIN_PENALTY_CACHE_MAX = 128


def domain_penalty_enabled() -> bool:
    """域级聚合惩罚开关：ARGO_DOMAIN_CONCENTRATION=0 关闭。"""
    return _env_flag("ARGO_DOMAIN_CONCENTRATION")


def host_of(url: str) -> str:
    """取规范化 host（www 折叠为裸域）。"""
    if not url:
        return ""
    try:
        host = urlparse(url).netloc.lower().split(":", 1)[0]
    except Exception:
        return ""
    return host[4:] if host.startswith("www.") else host


def domain_concentration_penalty(results: list[dict[str, Any]]) -> dict[str, float]:
    """按「同一域名的占比」给出惩罚系数（乘子 ≤1，只降不升）。

    返回 {host: factor}；不触发时返回空表（调用方据此完全跳过，保证
    「无惩罚时与旧实现逐位一致」这条既有纪律）。

    2026-09-27 加 lru_cache：纯函数（只读输入列表），同进程内重复调用
    （rerank / selection / evidence 打分）共享结果。键用 (tuple(urls),) 而非
    整个列表——列表不可哈希，且 url 序列足以区分不同结果集。
    """
    if not results:
        return {}
    # 缓存键：只取 url 列表（可哈希），避免整个 dict 列表不可哈希的问题
    cache_key = tuple(str(r.get("url") or "") for r in results if isinstance(r, dict))
    if not cache_key:
        return {}
    cached = _DOMAIN_PENALTY_CACHE.get(cache_key)
    if cached is not None:
        # LRU：命中时移到末尾（最新使用）
        _DOMAIN_PENALTY_CACHE.move_to_end(cache_key)
        return cached
    from collections import Counter
    counts: Counter = Counter()
    for url in cache_key:
        host = host_of(url)
        if host:
            counts[host] += 1
    total = sum(counts.values())
    if total < 3 or not counts:
        # 结果太少时占比噪声太大（2 条里 1 条就是 50%），不判定
        if len(_DOMAIN_PENALTY_CACHE) >= _DOMAIN_PENALTY_CACHE_MAX:
            _DOMAIN_PENALTY_CACHE.popitem(last=False)
        _DOMAIN_PENALTY_CACHE[cache_key] = {}
        return {}
    if len(counts) == 1:
        # 全部结果来自同一域名：这不是「某站从多源里占榜」，而是「本次召回
        # 本来就只有一个来源」（单引擎查询、或该域确实是唯一相关源）。
        # 罚它等于对所有单源结果无条件降权——既打不出多样性（没有别的源
        # 可让位），又破坏了「无融合信息时与旧实现确定性」这条既有不变式
        # （由 tests/test_ranking_contract.py 锁定）。故只在**多域并存**时判定。
        if len(_DOMAIN_PENALTY_CACHE) >= _DOMAIN_PENALTY_CACHE_MAX:
            _DOMAIN_PENALTY_CACHE.popitem(last=False)
        _DOMAIN_PENALTY_CACHE[cache_key] = {}
        return {}
    penalty: dict[str, float] = {}
    for host, n in counts.items():
        share = n / total
        if share <= 0.5:
            continue
        # 占比过半起罚：0.5 → 1.0（不罚），1.0 → 0.75（满罚 25%）
        # 用意是「打散占榜」而非「删除结果」——同域仍可按内容质量排序。
        penalty[host] = round(1.0 - 0.25 * (share - 0.5) / 0.5, 4)
    # LRU 写入：超限时淘汰最久未使用的条目
    if len(_DOMAIN_PENALTY_CACHE) >= _DOMAIN_PENALTY_CACHE_MAX:
        _DOMAIN_PENALTY_CACHE.popitem(last=False)
    _DOMAIN_PENALTY_CACHE[cache_key] = penalty
    return penalty


# ── 域级源保底分（config.yaml 声明驱动）─────────────────────────────────────

_SCORE_FLOORS_CACHE: dict[str, dict[str, dict[str, float]]] | None = None


# ── 跨域内容同质（2026-09-27 新增）────────────────────────────────────────────
#
# 补 Google「Scaled content abuse」政策（2024-03 起）对应的信号：
#   "Creating many pages where the content makes little or no sense..."
#   "Scraping feeds... including through automated transformations like
#    synonymizing, translating, or other obfuscation techniques"
#
# 与上面 domain_concentration_penalty 的分工（两者正交，不是加强关系）：
#   - 域级惩罚管「**一个**站占榜」：同一 host 占比过半
#   - 本信号管「**很多**站各发一篇同款」：host 各不相同、内容高度相似
# 后者正是前者的结构性盲区：几十个小站发同一篇软文时，每个 host 都只占
# 1/N，域级惩罚一条都不触发。
#
# 为什么这条比继续在内容上加信号更值得做：ACL 2024「AI News Content
# Farms Are Easy to Make and Hard to Detect」(arXiv 2406.12128) 的结论是
# 内容农场对**基于内容**的检测器天然鲁棒——改写成本极低。来源侧的证据
# （同一批内容出现在互不相干的域名下）不随改写而消失，判别力更稳。
#
# 复用 search_rank._content_similarity（minhash + Jaccard 兜底）而非另造
# 指纹：同一套口径，避免「去重用一套、惩罚用另一套」导致的自相矛盾——
# 同一对内容不会既被判为近重复而删除、又被判为不相似而不罚。


def cross_domain_homogeneity_enabled() -> bool:
    """跨域同质惩罚开关：ARGO_CROSS_DOMAIN_HOMOGENEITY=0 关闭。"""
    return _env_flag("ARGO_CROSS_DOMAIN_HOMOGENEITY")


def _result_content_sig(r: dict[str, Any]) -> str:
    """结果的内容签名：title + snippet。取不到就返回空串（不参与判定）。"""
    parts = [str(r.get("title") or ""), str(r.get("snippet") or "")]
    return " ".join(p for p in parts if p).strip()


def cross_domain_homogeneity_penalty(
    results: list[dict[str, Any]],
    similarity_threshold: float = 0.82,
    min_cluster: int = 3,
) -> dict[str, float]:
    """同质内容簇降权系数（按 url 索引，乘子 ∈ [0.45, 1.0]，要求 ≥2 个不同 host）。"""
    if not results:
        return {}
    try:
        similarity_threshold = float(similarity_threshold)
        min_cluster = int(min_cluster)
    except (TypeError, ValueError):
        return {}
    if not (0.0 < similarity_threshold <= 1.0) or min_cluster < 2:
        return {}

    # 鸽巢无损索引：K 维 MinHash ≥ min_hits 相等 → 前 (K-min_hits+1) 维至少 1 维相等
    try:
        from cache_similarity import _MINHASH_PERM, _signature
    except Exception:
        return {}

    rows: list[tuple[str, tuple[int, ...], str]] = []  # (host, minhash_sig, url)
    for r in results:
        if not isinstance(r, dict):
            continue
        host = host_of(r.get("url") or "")
        sig_text = _result_content_sig(r)
        if not host or len(sig_text) < 40:
            continue
        mh = _signature(sig_text)
        if mh:
            rows.append((host, mh, str(r.get("url") or "")))

    n = len(rows)
    if n < min_cluster:
        return {}

    k = _MINHASH_PERM
    min_hits = math.ceil(similarity_threshold * k - 1e-12)
    index_slots = max(1, min(k, k - min_hits + 1))
    buckets: list[dict[int, list[int]]] = [{} for _ in range(index_slots)]
    for idx, (_, mh, _) in enumerate(rows):
        for s in range(index_slots):
            buckets[s].setdefault(mh[s], []).append(idx)

    mates = [0] * n
    for i in range(n):
        host_i, mh_i, _ = rows[i]
        cands: set[int] = set()
        for s in range(index_slots):
            for j in buckets[s][mh_i[s]]:
                if j > i:
                    cands.add(j)
        for j in cands:
            if rows[j][0] == host_i:
                continue
            mh_j = rows[j][1]
            if sum(1 for a, b in zip(mh_i, mh_j) if a == b) >= min_hits:
                mates[i] += 1
                mates[j] += 1

    penalty: dict[str, float] = {}
    for i, (_, _, aurl) in enumerate(rows):
        if mates[i] + 1 < min_cluster:
            continue
        severity = min(1.0, (mates[i] + 1 - min_cluster) / float(max(min_cluster, 1)))
        penalty[aurl] = round(1.0 - 0.55 * severity, 4)
    return penalty


def combined_source_penalties(results: list[dict[str, Any]]) -> tuple[
        dict[str, float], dict[str, float]]:
    """两个来源侧惩罚的合取：返回 (按 host 的域级系数, 按 url 的跨域同质系数)。

    合并成一个入口有两个理由：
      - 调用点（search_rank）只关心「把所有来源侧惩罚都算出来」，不必知道
        现在有几类、各自的键是什么——再加一类惩罚时不必改调用点；
      - 开关判断也收在这里，调用点不再出现 if/else 分支。

    两类惩罚键不同（host vs url）故分开返回，调用点各自查各自的表。
    """
    domain_pen: dict[str, float] = (
        domain_concentration_penalty(results) if domain_penalty_enabled() else {})
    cross_pen: dict[str, float] = (
        cross_domain_homogeneity_penalty(results)
        if cross_domain_homogeneity_enabled() else {})
    return domain_pen, cross_pen


def domain_score_floors() -> dict[str, dict[str, dict[str, float]]]:
    """域级源保底分（config.yaml 各域的 score_floors），进程内缓存。

    这些分值是「域对源的先验信任」，属于引擎/域声明而非排序算法——
    此前硬编码在 local_five_dim_rerank 里，每接一个新源都可能要改排序
    代码（2026-09-13 审查 P1-2）。声明形态：

      score_floors:
        sina_quote: {relevance: 1.0, authority: 0.85, freshness: 0.85}

    生效时机：relevance 在相关性评分后立即生效；authority/freshness 仅在
    evidence 评分可用时生效（无 evidence 时两维本就恒 0.5，保底无意义，
    与旧实现逐位一致）。源匹配按「/」切分成员判断（rrf 合并源
    "local_bing/sina_quote" 也要吃到保底）。
    """
    global _SCORE_FLOORS_CACHE
    if _SCORE_FLOORS_CACHE is None:
        try:
            from config import load_config
            floors: dict[str, dict[str, dict[str, float]]] = {}
            for d in (load_config().get("domains") or []):
                if isinstance(d, dict) and d.get("score_floors"):
                    floors[d["name"]] = {
                        str(src): dict(fl)
                        for src, fl in d["score_floors"].items()
                        if isinstance(fl, dict)
                    }
            _SCORE_FLOORS_CACHE = floors
        except Exception:
            _SCORE_FLOORS_CACHE = {}
    return _SCORE_FLOORS_CACHE


# ── 离散权威等级（0-4） ──────────────────────────────────────────────────────
#
# 对齐 DeepSeek Search 的 authority 语义（0-4，≥3 极权威，-1 未知）。为什么
# 需要这一层：连续 authority 分对 Agent 是弱信号——不知道该在哪切；离散等级
# 才能直接当闸门用（≥3 才进事实链）。与既有 authority_tier
# （high/medium/low/very_low）同源不同形：tier 是内部排序语义，level 是对外
# 可解释语义，两者共用同一条 authority 连续分，不产生第二套评分。

def authority_level(authority_score: Any, upstream_authority: Any = None) -> int:
    """0-4 离散权威等级；上游原生 0-4 优先，-1/不可解析回退自有映射。

    自有映射阈值按 2026-10-17 实测分布校准（score_authority 在真实 URL 上
    的输出）：官方/一手（gov/arxiv/mdn/github/eastmoney）0.85-1.0 → 4；
    知名第三方（百科/优质站）0.7-0.85 → 3；一般可信 0.5-0.7 → 2；UGC/低可信
    0.3-0.5 → 1；SERP/跳转链/未知 <0.3 → 0。
    """
    if upstream_authority not in (None, ""):
        try:
            v = int(float(str(upstream_authority).strip()))
            if 0 <= v <= 4:
                return v
        except (TypeError, ValueError):
            pass  # 上游值不可解析（含 -1 未知）→ 走自有映射
    try:
        s = float(authority_score)
    except (TypeError, ValueError):
        return 0
    if s >= 0.85:
        return 4
    if s >= 0.7:
        return 3
    if s >= 0.5:
        return 2
    if s >= 0.3:
        return 1
    return 0


# ── 模糊近重复判定（rapidfuzz，可选依赖）─────────────────────────────────────
#
# 背景（2026-10-16 实测）：minhash_dedupe 的字符集 Jaccard 对「同文换站后缀/
# 语序」的内容对给分低（「X - 知乎」vs「X | 知乎专栏」，token 集合差一个后缀
# 词），实测 15 个真实结果池漏合 3 条跨站镜像条目。rapidfuzz token_set_ratio
# 补这一带；只在其 minhash 分落在 [band_lo, threshold) 的近似命中带内启用
# ——带外不调（实测每查询 0-6 次调用、<2.5ms；全量逐对 800 条要 2.34s，
# 热路径付不起，故必须有这道闸）。
#
# 形态与 curl_cffi 一致：可选依赖，缺失时静默回退纯 minhash 判定
# （本函数返回 False，调用方行为与接入前逐位一致）；ARGO_DEDUP_FUZZY=0 可
# 整体关闭。阈值可用 ARGO_DEDUP_FUZZY_THR / ARGO_DEDUP_FUZZY_BAND 覆盖。

_RF_FUZZ: Any = None
_RF_TRIED = False


# ── 标题站后缀归一化（零依赖）───────────────────────────────────────────────
#
# 跨站同文对的差异几乎全是结尾的站归属后缀（「- 知乎」「| 知乎专栏」
# 「_百度百家号」）：不剥掉时字符集 Jaccard 被一个后缀词拉低（真重复对
# minhash 实测 0.375-0.75，都不过 0.85 阈值）。剥掉再算 minhash，同文对
# 相似度自然升过阈值——不需要第二套相似度度量。
#
# 边界（2026-10-16 实测）：只剥「结尾处 分隔符+已知站名(+≤6 字尾缀)」，
# 「我在知乎的日子」「CSDN 编程指北」这类站名在中间/开头的不动；
# 纯「- 知乎」标题剥为空（无内容可留，交由后续空签判据处理）。

_SITE_SUFFIX_RE = None


def normalize_title_suffix(title: str) -> str:
    """剥掉结尾的站归属后缀（「X - 知乎」→「X」）；无后缀原样返回。"""
    global _SITE_SUFFIX_RE
    if not title:
        return title
    if _SITE_SUFFIX_RE is None:
        import re as _re
        _SITE_SUFFIX_RE = _re.compile(
            r"\s*[-_|·—–:：]\s*"
            r"(知乎|知乎专栏|百度百家号|腾讯新闻|网易|新浪|搜狐|头条|简书|CSDN|掘金|"
            r"博客园|oschina|开源中国|bilibili|哔哩哔哩|微信公众号|微信|微博|小红书|"
            r"豆瓣|贴吧|虎嗅|36氪|少数派)"
            r"[一-龥A-Za-z]{0,6}\s*$"
        )
    return _SITE_SUFFIX_RE.sub("", title)


def _rf_token_set_ratio(a: str, b: str) -> float:
    """懒加载 rapidfuzz 的 token_set_ratio（×100 归一到 0-1）；缺失返回 -1。"""
    global _RF_FUZZ, _RF_TRIED
    if not _RF_TRIED:
        _RF_TRIED = True
        try:
            from rapidfuzz import fuzz as _fuzz
            _RF_FUZZ = _fuzz.token_set_ratio
        except Exception:
            _RF_FUZZ = None
    if _RF_FUZZ is None:
        return -1.0
    try:
        return float(_RF_FUZZ(a, b)) / 100.0
    except Exception:
        return -1.0


def fuzzy_near_dup(sig_a: str, sig_b: str, minhash_sim: float,
                   band_lo: float = 0.55, threshold: float = 0.88) -> bool:
    """近似命中带内的模糊近重复判定（minhash 未过阈值时的第二判据）。

    minhash_sim 是调用方已算出的字符集相似度；落在 [band_lo, threshold)
    才继续问 rapidfuzz，低于 band_lo 直接 False（省掉绝大部分逐对调用）。
    rapidfuzz 缺失、开关关闭、判据异常，一律 False（回退纯 minhash 语义）。
    """
    if not sig_a or not sig_b:
        return False
    if not _env_flag("ARGO_DEDUP_FUZZY"):
        return False
    try:
        band = float(get_env("ARGO_DEDUP_FUZZY_BAND") or band_lo)
        thr = float(get_env("ARGO_DEDUP_FUZZY_THR") or threshold)
    except (TypeError, ValueError):
        band, thr = band_lo, threshold
    if not (band <= minhash_sim < thr):
        return False
    return _rf_token_set_ratio(sig_a, sig_b) >= thr


def upstream_score_boost(row: dict[str, Any]) -> float:
    """对显式带正数 upstream_score 的结果给微幅有界加权，无该字段时返回 0.0。"""
    us = row.get("upstream_score")
    if isinstance(us, (int, float)) and not isinstance(us, bool) and us > 0:
        return min(0.05, math.log10(float(us) + 1.0) * 0.015)
    return 0.0
