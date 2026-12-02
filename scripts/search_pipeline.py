#!/usr/bin/env python3
"""search_pipeline.py — 融合后加工：把「多引擎结果」变成「可交付结果」。

## 为什么单独成模块

execute_search 里，dispatch（打网络）与「融合后加工」（纯本地，13 个阶段）是两种
性质完全不同的工作：前者关心并发/超时/熔断，后者关心过滤、去重、排序、标注。
后者有 354 行、9 个计时段、6 个漏斗计数，混在网络编排里时，读一次「为什么这条
结果被剔掉了」要穿过整条调度链。

## 两概念的状态模型（这是本模块存在的理由）

加工阶段的输入输出曾经散成 28 个外层局部量 + 21 个写回量。现在只有两个概念：

  - `_SearchRequest`：**请求侧**，进入加工后不再改变（查询、档位、时间窗、
    钩子、计时句柄）；
  - `_SearchRun`：**运行侧**，被阶段逐步改写的累加量（结果集、各类剔除计数、
    精排状态、漏斗、缓存载荷）。

阶段函数签名统一为 `(req, run) -> run`。要加一个阶段时，只需在 run 上加一个
字段，不必再往 execute_search 的局部量里塞东西——那条路径正是当初把
execute_search 撑到 724 行的原因。

## 边界

本模块**不打网络**（唯一例外是 D6 macro 证据下限与空结果恢复树，它们通过
`req.run_one` / `req.ingest` 钩子回到调度层执行）。判据：本文件不 import
http_client / engines_base / engine_dispatch。
"""

from __future__ import annotations

from search_types import slot_record as dataclass, slot_field as field, slot_replace as replace
from typing import Any

# 模块级曾有一行 `import logging`，而本模块 7 处 `logging.getLogger(...)`
# 全部是 debug 级别、且全仓从未把 unified_search 的 level 调离默认 WARNING
# ——也就是说它们默认永不产生输出，代价却是把 traceback → dataclasses →
# inspect → _colorize（CPython 3.13+ 实测 14.6 ms / 87 个模块）拖进
# `import search` 的必经之路。search.py 在模块级导入本模块，所以每次 argo
# 调用（含纯缓存命中的那一档）都要付这笔钱去买一个从不打字的 logger。
#
# 修法沿用 search_output.py / argo_engine_registry.py 的既定模式：一处按需
# 取 logger 的小函数，模块级不留任何绑定。绝不能改成就地 `import logging`
# ——那会与下面 `except` 块内的局部导入形成遮蔽，重演 search_output 里那次
# UnboundLocalError。
def _log(message: str) -> None:
    """默认静默的调试出口；仅在真正需要记录时才引入 logging。"""
    import logging
    logging.getLogger("unified_search").debug(message)

from bounded_run import run_bounded
from cache_guard import attempt_cache_write, should_record_adaptive
from engine_env import env_flag
from variant_recall import augment_with_variants, responded_engines
from phrase_filter import apply_phrase_filter, extract_phrases
from except_sets import OPT_IMPORT, SHAPE_BENIGN, STATE_BENIGN
from postprocess_signals import apply_tfidf_polish, detect_number_conflict
from search_attribution import usage_log_attribution, is_synthetic_run
from search_output import _collect_errors, _slow_query_ttl, build_funnel
from serp_kill_log import clean_engine_lists
from search_rank import (
    _LANG_SCRIPT,
    _RERANK_DEGRADED_STATUSES,
    _align_facts_safe,
    _apply_consensus_and_sort,
    _attach_selection_signals,
    _lang_prefer_rerank,
    _rerank_pool_limit,
    deduplicate_by_url,
    local_five_dim_rerank,
    minhash_dedupe,
    rerank_results,
    rrf_merge,
)
from search_types import Stage
# 状态词表唯一真源：精排结局 / 缓存层级（2026-11-09 收口）
import engine_states
from stage_timing import tick as _tick, tock as _tock
from time_utils import apply_time_window as _apply_time_window
from time_utils import sort_results_by_time as _sort_results
from time_utils import weather_chronological


@dataclass(frozen=True)
class _SearchRequest:
    """请求侧输入：进入加工后不再改变（请求参数、派生查询、钩子、计时句柄）。"""

    query: str
    decision: dict[str, Any]
    engines: list[str]
    engines_combo: list[str]
    domain: str
    mode: str
    depth: str
    timeout: int
    max_results: int
    retrieval_query: str
    parallel: bool
    eff_timeout: float
    exclude_terms: list[str]
    qu: Any
    since_iso: str | None
    until_iso: str | None
    since_ts: float | None
    until_ts: float | None
    time_aware: bool
    skip_cache: bool
    timing: Any
    on_progress: Any
    sort: str
    cache: Any
    engine_label: str
    cache_engine_key: Any
    emit_usage_log: Any
    breaker: Any
    # 引擎级垂直域/子域（CLI --domain/--sub_domain）。此前这两个开关被
    # argparse 接下、SKILL.md 与 usage.md 都写进了用法，却没有任何一层读取
    # 它们——请求照发、结果照回，只是 `domain` 参数根本没到引擎，于是
    # 「限定金融域」静默退化成通用搜索。`domain` 字段（上方）是**路由域**，
    # 与这里的引擎入参同名不同义，刻意不合并。
    engine_domain: str | None = None
    engine_sub_domain: str | None = None


@dataclass(frozen=True)
class _SearchRun:
    """运行侧状态：被阶段逐步改写（`replace` 返回新实例）。

    字段分三组：结果集（raw_results / engine_outcomes / merged）、加工累加量
    （各类剔除计数、精排状态、漏斗、缓存载荷）、调度产出（engine_latency /
    预算与墙钟账 / 计时句柄与钩子）。
    """

    raw_results: dict[str, list[dict[str, Any]]]
    engine_outcomes: list[dict[str, Any]]
    merged: list[dict[str, Any]]
    minhash_removed: int = 0
    image_dup_removed: int = 0
    image_dropped: dict[str, int] = field(default_factory=dict)
    excluded_count: int = 0
    time_filtered: int = 0
    time_filter_warning: str | None = None
    recovery_info: dict[str, Any] | None = None
    rank_method: str = "none"
    reranker_status: str = engine_states.RERANK_SKIPPED_SHORT
    local_rerank_on: bool = False
    fact_alignment: dict[str, Any] | None = None
    number_conflict: dict[str, Any] | None = None
    noise_dropped: list[dict[str, Any]] = field(default_factory=list)
    funnel: dict[str, Any] | None = None
    result_payload: dict[str, Any] | None = None
    quota_batch: Any = None
    tk_fusion: float = 0.0
    run_one: Any = None
    ingest: Any = None
    engine_latency: dict[str, float] = field(default_factory=dict)
    wasted_ms: int = 0
    useful_ms: int = 0
    dispatch_tail: dict[str, int] = field(default_factory=dict)
    early_stopped: bool = False
    # 早停弃置且仍存活的 (engine, holder, now_fn)：finalize 交给
    # tail_completion 后台收割。纯数据字段，不改变任何既有阶段的行为。
    stranded: tuple = ()
    budget_used_ms: int | None = None
    budget_total_ms: int | None = None
    elapsed: int = 0


# 兜底补搜的候选顺序。anysearch 在前是因为它对日/韩这类通用查询的召回
# 实测最好；local_bing 次之（带 setlang 的本地 SERP）；再往后是各语言的
# 通用源，都不行时至少还有 wikipedia 这类必定有结果的百科。
#
# 2026-09-27：删去 duckduckgo——engine_policy 已记录「2026-09-07：duckduckgo
# 移出」（本机出口网络层阻断，无客户端解法）。留着它不会真调到死源
# （_fallback_candidates 用 available 过滤），但 ja/ko 零结果兜底会白白
# 少一个候选位，而 tests/test_noise_gate_fallback.py 的 available 集合手写
# 包含它，死引用没有任何测试能发现。
_FALLBACK_ENGINES: tuple[str, ...] = (
    "anysearch", "local_bing", "wikipedia", "octen",
)


def _fallback_candidates(already: set[str], available: set[str],
                         breaker: Any = None, mode: str = "auto",
                         lang: str = "") -> list[str]:
    """噪声门清空结果后的兜底引擎：动态排序通用池，跳过已试/不可用/熔断源，沉底破位源。

    收窄用 OPT_IMPORT + STATE_BENIGN 具名集合拼装（except_sets）：现编元组漏
    KeyError 的事故 2026-11-29 实测穿透（探针注入直达本函数的调用链）。
    """
    try:
        from general_pool import ranked_general
        pool = ranked_general(available, mode=mode, lang=lang)
    except OPT_IMPORT + STATE_BENIGN:
        pool = []
    ordered = pool + [e for e in _FALLBACK_ENGINES if e not in pool]
    cands = [e for e in ordered if e not in already and e in available]
    try:
        from recovery import order_candidates_by_health
        cands = order_candidates_by_health(cands, breaker=breaker)
    except OPT_IMPORT + STATE_BENIGN:
        return cands[:2]
    return cands[:2]


def postprocess(req: _SearchRequest, run: _SearchRun, hooks: Any) -> _SearchRun:
    """融合后加工：13 个阶段，顺序即契约（过滤 → 去重 → 软排 → 精排 → 标注）。

    hooks 只用于两处需要回到调度层的动作（D6 macro 补搜、空结果恢复树）——
    入口按值传入，见 search_entry 的 _SearchHooks 说明。
    """
    engine_search = hooks.engine_search
    available_engines = hooks.available_engines
    query = req.query
    decision = req.decision
    engines = req.engines
    engines_combo = req.engines_combo
    domain = req.domain
    mode = req.mode
    depth = req.depth
    timeout = req.timeout
    max_results = req.max_results
    exclude_terms = req.exclude_terms
    qu = req.qu
    since_iso = req.since_iso
    until_iso = req.until_iso
    since_ts = req.since_ts
    until_ts = req.until_ts
    time_aware = req.time_aware
    skip_cache = req.skip_cache
    timing = req.timing
    on_progress = req.on_progress
    _tk_fusion = run.tk_fusion
    _run_one = run.run_one
    _ingest = run.ingest
    _emit_usage = req.emit_usage_log
    quota_batch = run.quota_batch
    breaker = req.breaker
    raw_results = run.raw_results
    engine_outcomes = run.engine_outcomes
    merged = run.merged

    # 融合输入派生（原先在 execute_search 里，属于加工的第一步）
    # 去 error 与 SERP 守卫同源：缓存命中的结果也要过同一道门（issue #18）。
    clean_lists = clean_engine_lists(raw_results, query)

    # 查询主语言：噪声门与语言能力加权共用同一个判定（唯一来源，
    # 避免两处各自算导致行为漂移）。
    _q_lang_for_fusion = (
        ((decision or {}).get("features") or {}).get("primary_lang") or None
    )



    # ── 多语言噪声门（result_lang）─────────────────────────────────────
    # 实测问题：引擎在非支持语言下会返回「成功但不相关」的结果——
    # juejin 在阿拉伯语查询下返回 10 条、相关度 0.00（全是通用热帖），
    # 却报告 status=ok。这类噪声混进 RRF 融合会污染最终结果。
    #
    # 判定不依赖「猜测查询语言」：用结果自身的书写系统（Unicode 码位，
    # 确定性）+ 查询词元命中率。语言不符且相关度低 → 判为噪声并剔除。
    #
    # 只在「查询语言可判定且非中英」时启用：中英是 argo 的主战场，
    # 现有引擎面足够宽，过早过滤会误伤（如英文查询命中中文优质内容）。
    _noise_dropped: list[dict[str, Any]] = []
    try:
        from result_lang import assess_results as _assess_lang
        # 「非中英才启用噪声门」的白名单从 lang_pref 单一真源派生
        # （BASELINE_LANGS + WEAK_QUERY_LANGS）：此前这里是第四处硬编码
        # ("zh", "en", "mixed", "other", "")——新增受追踪语言要改三处的
        # bug 类别，门禁只锁住了两处，这条一直在暗处。
        from lang_pref import BASELINE_LANGS, WEAK_QUERY_LANGS
        _baseline_or_weak = frozenset(BASELINE_LANGS) | WEAK_QUERY_LANGS
        _q_lang = _q_lang_for_fusion
        if _q_lang and _q_lang not in _baseline_or_weak:
            _kept = []
            for _lst in clean_lists:
                if not _lst:
                    continue
                _eng = _lst[0].get("_engine") or _lst[0].get("source") or "?"
                _a = _assess_lang(query, _lst, expected_lang=_q_lang)
                if _a["verdict"] == "noise":
                    _noise_dropped.append({
                        "engine": _eng, "lang": _a["lang"],
                        "relevance": _a["relevance"],
                        "reason": (_a["reasons"][0] if _a.get("reasons")
                                   else "low relevance"),
                    })
                    continue
                _kept.append(_lst)
            clean_lists = _kept
    except Exception as _e:  # 噪声门是质量增强，失败不得拖垮主流程
        import logging as _lg
        _lg.getLogger("unified_search.search").debug(f"噪声门跳过: {_e}")

    # ── 噪声门兜底：非中英查询下门清空了全部结果时补搜 ────────────────
    # 实测 bug：`argo search "プロンプト エンジニアリング"` 返回 count=0
    # 而 errors=[]。链路是——路由派给 qiita（TF-IDF 0.683）→ qiita 的
    # `?query=` 对日语召回极差、静默降级 → 噪声门**正确**判定 noise 并丢弃
    # → combo 里的 anysearch 因早停被 cancelled → merged 空、errors 空。
    #
    # 噪声门没错（qiita 确实在降级），错的是清空之后没有兜底：同文件 D6
    # 分支早就为 macro_data 域做了「结构化源覆盖不足就追加通用引擎」，噪声
    # 门这条路却没有对应机制，于是一次静默降级被放大成零结果且无任何线索。
    #
    # 只补搜、不复活：被噪声门丢掉的列表绝不回填（否则噪声门形同虚设），
    # 兜底的结果来自**另外的引擎**，仍要过 RRF 与后续的精排/去重。
    if not clean_lists and _noise_dropped:
        try:
            _fb = _fallback_candidates(
                already=set(raw_results.keys()),
                available=set(available_engines()),
                breaker=breaker,
                mode=mode,
            )
            for _eng in _fb:
                _e2, _res2, _out2, _lat2 = _run_one(_eng)
                _ingest(_e2, _res2, _out2, _lat2)
                _goods2 = [r for r in _res2
                           if isinstance(r, dict) and "error" not in r]
                if _goods2:
                    clean_lists.append(_goods2)
        except Exception as _e2:  # 兜底是最后一道保底，失败不得反噬主流程
            import logging as _lg2
            _lg2.getLogger("unified_search.search").debug(f"噪声门兜底跳过: {_e2}")

    # ── multi-query 变体召回波（Step 1，本体在 variant_recall.py）───────────
    # 只补主波应答过的引擎，全灭则不触发（2026-11-30 实测：引擎全超时后仍被直调，占 55% 墙钟）。
    clean_lists, _variant_recalled = augment_with_variants(
        req, engine_search, clean_lists, max_results, ok_engines=responded_engines(engine_outcomes, engines))

    if len(clean_lists) > 1:
        merged = rrf_merge(clean_lists, lang=_q_lang_for_fusion)
    elif clean_lists:
        merged = deduplicate_by_url(clean_lists[0])
        # 单引擎也补 consensus
        for r in merged:
            eng = r.get("_engine") or r.get("source") or ""
            if eng:
                r.setdefault("consensus_engines", [eng])
    else:
        merged = []

    merged, _phrase_dropped = apply_phrase_filter(merged, extract_phrases(query))  # Step 3 短语精确过滤（仅查询含引号短语时触发）
    # ── D6：macro_data 域证据下限（事实核查防单源）─────────────────────
    # deep 研究场景下结果 <2 条说明结构化源未覆盖该查询：追加通用保底引擎
    # 补证据，避免「单引擎单结果」被事实核查 / 融合阶段当作答案；补搜结果
    # 一并进 RRF，consensus 维度天然加权。
    #
    # depth 只判 "deep"：--depth 的 choices 是 fast|balanced|deep，"research"
    # 永远不会出现（2026-09-27 清掉的半死条件）。候选表里的 duckduckgo
    # 同样清掉——engine_policy 已记录它 2026-09-07 移出，留着只会让
    # 「这个引擎还在不在」没有单一答案。
    if (domain == "macro_data" and merged and len(merged) < 2
            and depth == "deep"):
        _done = set(raw_results.keys())
        _cands = [
            e for e in ("anysearch", "local_bing")
            if e not in _done
            and e in set(available_engines())
            and (breaker is None or (
                breaker.is_dispatchable(e) if hasattr(breaker, "is_dispatchable")
                else breaker.allow(e)[0]))
        ]
        _extra_lists = []
        for _eng in _cands[:2]:
            _e, _res, _out, _lat = _run_one(_eng)
            _ingest(_e, _res, _out, _lat)
            _goods = [r for r in _res if isinstance(r, dict) and "error" not in r]
            if _goods:
                _extra_lists.append(_goods)
        if _extra_lists:
            merged = rrf_merge([merged] + _extra_lists)

    # 配额记账：整批一次写入文件（同一次搜索的 N 个引擎合并为一次写）。
    # 必须放在 D6 补搜之后：那是最后一个 _ingest 调用点，flush 提前会让
    # 补搜引擎的记账永远落不了盘（2026-09-13 审查实锤）。
    _tock(timing, "fusion", _tk_fusion)
    _tk_dedupe = _tick(timing)
    # ── P0：过滤 SERP/跳转 URL（搜索结果页、baidu.com/link 等不可当信源正文）──
    # 漏斗第 4 格必须**在 SERP 过滤之前**取值。此前取值点在下面 minhash 之后
    # （:366），于是 SERP 丢弃的条目被算进「跨引擎去重」那格的损耗里：
    # 实测 `local_bing` 返回 10 条全是裸 bing.com/search、全部被 SERP 过滤掉，
    # 漏斗报的是 `returned 11 → deduped 0`，把人指向「去重削没了」——而
    # 去重根本无辜（ARGO_MINHASH_DEDUPE=0 时照样归零）。funnel_collapse 会
    # 回答「结果在 deduped 归零 = 被当重复削掉」，那个归因在这里是错的，
    # 而它恰是 0 结果的首要诊断入口。
    _funnel_deduped = len(merged)
    if merged:
        try:
            from serp_guard import is_unusable_row as _is_unusable_row  # SERP + 内容农场，标定见 test_content_farm_guard.py
            # url_kind: none（issue #29 口径 B）：spec 显式声明条目不以 url 为身份，缺 url 的题录/语义片段不再被当壳页整批吞；serp_dropped 丢弃落账见 build_funnel docstring
            merged = [r for r in merged if not _is_unusable_row(r)]
        except ImportError:
            pass  # serp_guard 不可用时跳过（本地五维 rerank 已对 SERP 降权）
    _funnel_serp_dropped = _funnel_deduped - len(merged)

    # ── minhash 近重复去重（结果级，RRF 后 / SERP 后）─────────────────────
    # max_keep 与下方放宽截断同源：去重只需要保证「前 N 条非重复」正确，
    # 因为多出来的条目下一行就被截掉了。不设上限时是 O(结果数²) 的两两比较。
    _pool_limit = _rerank_pool_limit(max_results)
    minhash_removed = 0
    if merged and len(merged) > 1:
        try:
            deduped, minhash_removed = minhash_dedupe(merged, max_keep=_pool_limit)
            merged = deduped
        except Exception as _e:
            _log(f"minhash 去重跳过: {type(_e).__name__}")
    # ── 图片级去重（文本去重之后，图片粒度）─────────────────────────────
    # 上面两道去重都只看页面（URL/标题/正文），对图本身无感知：同一素材在
    # 不同 CDN 上的 URL 不同、标题也可能不同，两道都判不出来——实测
    # 「雪景 壁纸」的结果里存在同一张图占两位的情况。这里按图片直链归一键
    # 补一刀。放在文本去重之后：文本重复量大且比较便宜，先削一批再比图片。
    image_dup_removed = 0
    if merged and len(merged) > 1:
        try:
            from image_ops import deduplicate_images as _dedupe_images
            merged, image_dup_removed = _dedupe_images(merged)
        except Exception as _e:
            _log(f"图片去重跳过: {type(_e).__name__}")
    _tock(timing, "dedupe", _tk_dedupe)
    # 三个子段各自计时，**不能共用一个 tick**：
    # `filter`（否定词 + 时间窗过滤）是纯本地遍历；`recovery` 是**网络调用**
    # （域路由零结果时的救援链，见下）；`rerank` 是纯本地重排。此前三者共用
    # 一个 tick 且整个挂在 "rerank" 名下，实测「python 怎么读csv」的 rerank
    # 阶段报 706ms（占全查询 40%），而真正的重排只用 3.6ms——那 700ms 是恢复
    # 链打的一次 anysearch。`--explain-timing` 的全部价值就是回答「瓶颈在哪」，
    # 报错桶等于把人指向错误的优化对象。
    _tk_filter = _tick(timing)

    # ── P2：多语言语言偏好软排序（属目标语言书写系统的结果前置，软排不删除）──
    # 判据在 search_rank._LANG_SCRIPT 这张表里；此处只问「该语言被追踪吗」。
    # 原先这里是 `_p_lang in ("ja", "ko")`，与 rerank 入口、噪声门构成三处
    # 各自独立的硬编码闸门，于是 zh 被三处同时排除（详见 search_rank 注释）。
    try:
        _p_lang = ((decision or {}).get("features") or {}).get("primary_lang")
        if _p_lang in _LANG_SCRIPT:
            merged = _lang_prefer_rerank(merged, _p_lang)
    except OPT_IMPORT + SHAPE_BENIGN:  # 软排序增强，任何失败按「不排序」处理
        pass

    # ── 视频模式/时长过滤（--video / --min-duration）──
    # 必须在 _pool_limit 截断之前：--video 的候选池同时混着 anysearch 的
    # 网页结果，若先截 top-N 再过滤，B 站结果可能整批落在池外（实测
    # --video --min-duration 600 时 6 条 B 站结果在过滤前就被截掉，只剩
    # 1 条 YouTube）。先过滤再截断，池里才都是候选视频。
    video_filtered = 0
    duration_filtered = 0
    duration_unknown = 0
    _video_only = bool((decision or {}).get("video_only"))
    _min_d = (decision or {}).get("min_duration")
    _max_d = (decision or {}).get("max_duration")
    if merged and (_video_only or _min_d is not None or _max_d is not None):
        from video_meta import filter_duration, filter_video_results
        if _video_only:
            merged, video_filtered = filter_video_results(merged)
        if _min_d is not None or _max_d is not None:
            merged, duration_filtered, duration_unknown = filter_duration(
                merged, _min_d, _max_d)
        _log(f"视频过滤：非视频 {video_filtered}，时长不符 {duration_filtered}，"
             f"时长未知保留 {duration_unknown}")

    # 放宽截断：rerank 阶段看到 _pool_limit 条，最终输出再截断 max_results
    merged = merged[:_pool_limit]

    # ── P0-001：按 exclude_terms 过滤（否定约束）──
    excluded_count = 0
    if merged and exclude_terms:
        kept = []
        low_terms = [t.lower() for t in exclude_terms if t]
        for r in merged:
            hay = f"{r.get('title', '')} {r.get('snippet', '')} {r.get('url', '')}".lower()
            if any(t in hay for t in low_terms):
                excluded_count += 1
                continue
            kept.append(r)
        merged = kept

    # ── 时间窗结果后过滤保底 ──
    # 仅当组合内含带时间能力引擎时执行：无时间字段引擎的结果没有可滤对象，
    # 跳过遍历省开销；语义上与缓存键隔离保持一致（7d/30d 共享同一缓存内容）。
    time_filtered = 0
    if time_aware and (since_ts is not None or until_ts is not None) and merged:
        merged, time_filtered = _apply_time_window(merged, since_ts, until_ts)
        if time_filtered:
            _log(
                f"时间窗后过滤剔除 {time_filtered} 条（since={since_iso}, until={until_iso}）")
    # 漏斗第 5 格：否定词过滤 + 时间窗过滤之后（见 build_funnel）
    _funnel_filtered = len(merged)
    _tock(timing, "filter", _tk_filter)

    # ── 图片可用性过滤（仅图片检索域）─────────────────────────────────
    # 只在 image_search 这种「用户要的就是图」的查询上启用：普通网页搜索的结果
    # 也可能带 image_url（正文配图），图小不构成丢弃整篇文章的理由。判据与阈值见
    # image_ops。以图搜图的条目是出处页（pixiv/bgm），按分辨率判它们全数不合格，
    # 故显式只点反搜图引擎时跳过。剔除明细进 image_dropped 供诊断。
    image_dropped: dict[str, int] = {}
    from plan import REVERSE_IMAGE_ENGINES, URL_INPUT_ENGINES  # plan 模块级拖 argparse，热路径外导入
    _reverse_scope = bool(engines) and set(engines) <= REVERSE_IMAGE_ENGINES
    if merged and domain == "image_search" and not _reverse_scope:
        try:
            from image_ops import filter_usable_images as _filter_imgs
            merged, image_dropped = _filter_imgs(merged)
        except Exception as _e:
            _log(f"图片可用性过滤跳过: {type(_e).__name__}")

    # D5：时间窗空操作告警——用户指定了时间窗，组合内含时间能力引擎，
    # 但结果没有任何 published_at（下推缺失/源端未返回）：
    # `--since/--until` 实际未生效（宽松策略保留无时间字段条目，
    # time_filtered 恒 0）。透传 warning 而非静默降级。
    # 组合内不含时间能力引擎时是已知常态，不重复告警。
    time_filter_warning: str | None = None
    if time_aware and (since_ts is not None or until_ts is not None) and merged:
        if not any(r.get("published_at") for r in merged):
            time_filter_warning = (
                f"引擎未返回 published_at，时间窗 {since_iso or '任意'} ~ "
                f"{until_iso or '任意'} 未实际过滤"
            )

    # ── P0-002：空结果错误恢复决策树 ──
    recovery_info: dict[str, Any] | None = None
    # 复杂度门控：低复杂度查询只允许低成本放宽（L1/L2），
    # 禁用高价多源/跨语言（L3/L4）——简单问题不搞多轮，省 token。
    _max_rec_level: str | None = None
    try:
        from query_enhance import complexity_gate
        if qu is not None and complexity_gate(query, qu) == "low":
            _max_rec_level = "L2"
    except OPT_IMPORT + SHAPE_BENIGN:  # 门控判定失败按「不限制放宽档位」处理
        pass
    _tk_recovery = _tick(timing)
    _recovery_engines: set[str] = set()
    # 查询词回声（2026-10-17 实锤）：有结果但整批退化时同样要恢复——`if not merged`
    # 只看「有没有结果」，不看「是不是垃圾」。判据见 query_signals.is_query_echo。
    try:
        from postprocess_signals import echo_recovery_needed as _echo_needed
        _echo_triggered = _echo_needed(merged, query, domain=domain)
    except OPT_IMPORT + SHAPE_BENIGN:  # 守卫不可用不设卡（fail-open）
        _echo_triggered = False
    # 视频/时长模式不做恢复链：恢复链会跨域补搜普通网页，补进来的结果要么被
    # video_only 过滤掉（白付一轮网络），要么绕过时长过滤（带回已筛掉的长/短视频）。
    # 0 条就直接返回空，条件由调用方自己放宽。
    _video_scope = (_video_only or _min_d is not None or _max_d is not None)
    _url_extract_only = bool(engines) and set(engines) <= URL_INPUT_ENGINES  # 目标就是那一条，替身网页不是它
    if (not merged or _echo_triggered) and not _video_scope and not _url_extract_only:
        from recovery_runner import run_pipeline_recovery
        _dk = {k: v for k in ("domain", "sub_domain") if (v := getattr(req, "engine_" + k, None))}
        merged, _rec_info = run_pipeline_recovery(
            query=query,
            merged=merged,
            raw_results=raw_results,
            decision=decision,
            engines=engines,
            available_engines_fn=available_engines,
            max_results=max_results,
            max_rec_level=_max_rec_level,
            echo_triggered=_echo_triggered,
            primary_grace_s=float(hooks.primary_grace_s or 0.0),
            timeout=timeout,
            depth=depth,
            mode=mode,
            since_iso=since_iso,
            until_iso=until_iso,
            skip_cache=skip_cache,
            quota_batch=quota_batch,
            engine_search_fn=engine_search,
            emit_usage_fn=_emit_usage,
            recovery_engines_set=_recovery_engines,
            engine_domain_extra=_dk,
        )
        if _rec_info:
            recovery_info = _rec_info

    # 配额记账落盘：整批一次写入文件（同一次搜索的 N 个引擎合并为一次写）。
    # 位置是契约：必须在**最后一个 quota add 点**之后。D6 补搜走后，
    # 恢复链（_recovery_executor 里同样 quota_batch.add）是最后一个——
    # 它走的不是 dispatch 的 _run_one（全仓唯一的记账入口），不单独补一行
    # add，恢复段消耗的远端额度就不进本地账本：get_remaining_ratio 高估
    # 剩余 → 路由继续派发 → 上游 429/10406，而配额状态机看不到任何迹象
    # （2026-09-27 审查实锤，与「配额自愈闭环」的设计目标直接矛盾）。
    quota_batch.flush()

    # Reranker：ARGO_LOCAL_RERANK 开关（0 关闭本地五维保底；默认 1 开启）
    _tock(timing, "recovery", _tk_recovery)
    _tk_rerank = _tick(timing)
    local_rerank_on = env_flag("ARGO_LOCAL_RERANK")
    reranker_status = engine_states.RERANK_SKIPPED_SHORT
    rank_method = "none"
    if mode == "fast" or depth == "fast" or domain == "hot_trending":
        reranker_status = engine_states.RERANK_SKIPPED_FAST
    elif merged and len(merged) > 1:
        merged, reranker_status = rerank_results(query, merged, top_n=len(merged))
        if reranker_status == engine_states.RERANK_OK:
            rank_method = "bocha"

    if local_rerank_on and domain != "hot_trending" and merged and len(merged) > 1 and \
            reranker_status in _RERANK_DEGRADED_STATUSES:
        try:
            merged = local_five_dim_rerank(query, merged, domain=domain,
                                           top_n=max_results)
            rank_method = "local_five_dim"
        except Exception as e:
            _log(
                f"本地五维 rerank 跳过: {type(e).__name__}")
    if domain != "hot_trending":
        merged, rank_method, _tfidf_ran = apply_tfidf_polish(
            query, merged, max_results, mode, reranker_status, rank_method, _log)
    else:
        _tfidf_ran = False
    if not local_rerank_on and reranker_status in _RERANK_DEGRADED_STATUSES \
            and not _tfidf_ran:
        rank_method = "none"

    _tock(timing, "rerank", _tk_rerank)
    _tk_signals = _tick(timing)

    # ── site:/-site: 后置过滤（query_operators 契约）──
    # 放在恢复链与精排之后、截断之前：既不会把「站点化结果为空」误当
    # 0 结果触发一轮白跑的恢复链，也保证截断后仍有 max_results 条。
    site_filtered = 0
    _site_ops = (decision or {}).get("operators") or {}
    _site_include = list(_site_ops.get("sites") or [])
    _site_exclude = list(_site_ops.get("exclude_sites") or [])
    if merged and (_site_include or _site_exclude):
        try:
            from query_operators import filter_results_by_sites
            merged, site_filtered = filter_results_by_sites(
                merged, _site_include, _site_exclude)
        except OPT_IMPORT + SHAPE_BENIGN:
            # 过滤器不可用不拦：保持原始结果，比静默清空安全。
            site_filtered = 0

    if merged:
        if domain == "hot_trending":
            from postprocess_signals import interleave_by_source
            merged = interleave_by_source(merged, max_results)
        else:
            merged = _apply_consensus_and_sort(merged, max_results)
        # 天气结果按时间序收口：当前天气在前，逐日预报升序。放在最终截断
        # 之后，避免五维 rerank 的新颖性把最远一天顶到最前（见函数 docstring）。
        # 显式 `--engine open_meteo` 时 domain 会被置成 general，所以判据同时
        # 看域、引擎列表与结果来源，不能只认 domain。
        _weather_scope = (
            domain == "weather_query"
            or "open_meteo" in (engines or [])
            or (bool(merged) and all(r.get("source") == "open_meteo" for r in merged))
        )
        if _weather_scope:
            merged = weather_chronological(merged)

    _attach_selection_signals(merged, mode, depth)

    # ── P0-004：关键事实交叉标记（仅 deep/auto 且结果 ≥3；fast 跳过）──
    fact_alignment: dict[str, Any] | None = _align_facts_safe(merged, mode, depth)

    # 数字交叉验证信号（方案 A；实现与开关在 postprocess_signals）。
    # 只 deep/auto 且结果 ≥3 时启用（函数内部门控），前 10 条做 O(n) 正则
    # 对比（<1ms）；有分歧时 values[i] 与 sources[i] 同序配对，进 payload
    # 供调用方决定是否 fetch 原文核对。
    number_conflict = detect_number_conflict(query, merged, mode, depth, _log)

    _tock(timing, "signals", _tk_signals)
    _tk_cache_write = _tick(timing)

    if on_progress:
        on_progress(Stage.MERGING, {"count": len(merged)})

    # 阶段漏斗账（见 build_funnel）。在写缓存之前算一次、两处消费：
    # 既进 result_payload（缓存命中时它随存档一起返回，否则命中路径的漏斗会
    # 缺席——而「缺席」比数字更容易被误读成「没数据」），也进本次输出。
    # 此处 len(merged) 已等于最终条数：_apply_consensus_and_sort 在上一步已按
    # max_results 截断，而 _sort_results 只重排、不改长度。
    funnel = build_funnel(
        len(engines),
        # 「实际发起调用」= 编排层跑过的引擎 ∪ 恢复链补调的引擎。
        # 此前只数 engine_outcomes/raw_results，恢复段走的不是 dispatch、
        # 两条都不进 → 实测「python 怎么读csv」报出 routed 2 → called 2 →
        # returned 5：两个引擎交出了 5 条结果，而真凶（恢复链打的 anysearch）
        # 在漏斗里根本不存在。漏斗的全部用途就是定位塌陷点，一个会漏掉真凶的
        # 漏斗比没有更危险。
        len({o.get("engine") for o in engine_outcomes if o.get("engine")}
            | set(raw_results) | _recovery_engines),
        sum(1 for items in raw_results.values() if isinstance(items, list)
            for it in items
            if isinstance(it, dict) and "error" not in it),
        _funnel_deduped, _funnel_filtered, len(merged), serp_dropped=_funnel_serp_dropped,
    )

    result_payload = {
        "results": merged,
        "engines_used": list(raw_results.keys()),
        # 产出这批结果的**那次运行**的组合与理由，随载荷一起存。
        #
        # 缓存键改成请求身份后，同一查询的两次运行可以路由到不同组合，而命中
        # 时本次路由根本没执行。不存这两个字段的话，命中响应只能报本次路由，
        # 那是一个没跑过的计划，还会与同样来自缓存的 engines_used /
        # engine_outcomes 自相矛盾（2026-09-19）。约 100 字节/条，换来缓存
        # 条目自描述。旧条目没有这两个键，命中路径回退到本次路由（原行为）。
        "engines": list(engines),
        "engines_combo": list(engines_combo),
        "route_reason": decision.get("reason"),
        "domain": domain,
        "engine_outcomes": engine_outcomes,
        "time_filtered": time_filtered,
        "time_filter_warning": time_filter_warning,
        "noise_dropped": _noise_dropped,
        "funnel": funnel,
    }
    # 只有真的用了视频/时长过滤才输出这三个账；普通搜索不塞无意义的 0
    # （输出契约：不适用就整个键缺席）。
    if _video_only or _min_d is not None or _max_d is not None:
        result_payload.update(
            video_filtered=video_filtered,
            duration_filtered=duration_filtered,
            duration_unknown=duration_unknown,
        )
    if _site_include or _site_exclude:
        result_payload["site_filter"] = {
            "sites": _site_include, "exclude_sites": _site_exclude,
        }
        result_payload["site_filtered"] = site_filtered
    result_payload.update(variant_recalled=_variant_recalled, phrase_dropped=_phrase_dropped)  # 观测补账：均不在漏斗 returned 口径内

    return replace(
        run,
        merged=merged,
        minhash_removed=minhash_removed,
        image_dup_removed=image_dup_removed,
        image_dropped=image_dropped,
        excluded_count=excluded_count,
        time_filtered=time_filtered,
        time_filter_warning=time_filter_warning,
        recovery_info=recovery_info,
        rank_method=rank_method,
        reranker_status=reranker_status,
        local_rerank_on=local_rerank_on,
        fact_alignment=fact_alignment,
        number_conflict=number_conflict,
        noise_dropped=_noise_dropped,
        funnel=funnel,
        result_payload=result_payload,
    )

def finalize(req: _SearchRequest, run: _SearchRun, hooks: Any) -> dict[str, Any]:
    """收尾：写缓存 → 自适应记账 → 语言偏好 → 装配对外响应。

    与 postprocess 的分工：那里决定「结果是什么」，这里决定「怎么对外说」
    （缓存写入、学习器记账、漏斗/计时/信源的字段形态）。签名同样只吃两个
    状态对象——execute_search 里不再有一串需要手工搬运的局部量。

    hooks 只用于 `get_cost_factor`：测试靠 patch 它把成本系数钉成常数，
    按值传入才能让补丁生效（见 search_entry._SearchHooks）。
    """
    get_cost_factor = hooks.get_cost_factor
    query = req.query
    decision = req.decision
    engines = req.engines
    engines_combo = req.engines_combo
    domain = req.domain
    mode, depth = req.mode, req.depth
    max_results = req.max_results
    timing, on_progress = req.timing, req.on_progress
    sort, cache = req.sort, req.cache
    engine_label, cache_engine_key = req.engine_label, req.cache_engine_key
    skip_cache = req.skip_cache
    merged = run.merged
    raw_results = run.raw_results
    engine_outcomes = run.engine_outcomes
    engine_latency = run.engine_latency
    minhash_removed = run.minhash_removed
    image_dup_removed = run.image_dup_removed
    image_dropped = run.image_dropped
    excluded_count = run.excluded_count
    time_filtered = run.time_filtered
    time_filter_warning = run.time_filter_warning
    recovery_info = run.recovery_info
    rank_method = run.rank_method
    reranker_status = run.reranker_status
    local_rerank_on = run.local_rerank_on
    fact_alignment = run.fact_alignment
    number_conflict = run.number_conflict
    _noise_dropped = run.noise_dropped
    funnel = run.funnel
    result_payload = run.result_payload
    wasted_ms, useful_ms = run.wasted_ms, run.useful_ms
    dispatch_tail = run.dispatch_tail
    early_stopped = run.early_stopped
    budget_used_ms, budget_total_ms = run.budget_used_ms, run.budget_total_ms
    elapsed = run.elapsed
    exclude_terms = req.exclude_terms
    _tk_cache_write = _tick(timing)
    # 写 combo 缓存：空结果短 TTL / 时效 cap 由 cache.set 处理。
    #
    # 守卫拒绝（登录态 / 上游退化）只该取消**这次写入**，不该取消这次查询。
    # 2026-09-27 实锤：`Apple Inc 10-K annual report 2025` 命中 sec_edgar
    # 拿到 Apple 的 CIK 归档页（1 条相关 + 4 条全文检索噪音），批内多数
    # relevance=0 触发退化守卫，异常穿透到 CLI 顶层——traceback 退出，已检索
    # 到的结果连同响应一起丢弃。守卫的意图是「别固化」而不是「别返回」。
    cache_write_skip: str | None = None
    if not skip_cache:
        effective_ttl = None
        if merged and elapsed > 2000:
            # 慢查询略延长缓存：省的是「同一查询再付一次慢网」的钱。
            effective_ttl = _slow_query_ttl(cache.resolve_ttl(domain, query=query),
                                            elapsed)
        cache_write_skip = attempt_cache_write(
            lambda: cache.set(
                query, cache_engine_key, max_results, result_payload,
                domain=domain, ttl=effective_ttl, mode=mode, depth=depth,
                # 恢复成功的批次标记给写侧：整批退化时降级短 TTL 而非硬拒
                # （硬拒会让重复查询重付 dispatch+恢复链全程，cache.set 注释）。
                recovered=bool((recovery_info or {}).get("recovered")),
            ),
            context="finalize.cache_set",
        )
    _tock(timing, "cache_write", _tk_cache_write)

    # 自适应学习（单事务批量写入 + cache_guard 统一状态态过滤）
    try:
        import contextlib
        from adaptive import get_learner, marginal_contribution, scenario_of
        learner = get_learner()
        _outcome_of = {o.get("engine"): o
                       for o in engine_outcomes if isinstance(o, dict)}
        _batch_ctx = learner.batch() if hasattr(learner, "batch") else contextlib.nullcontext()
        _shares = marginal_contribution(merged, max_results, [e for e, r in raw_results.items() if r])  # 终榜边际贡献，见 adaptive
        with _batch_ctx:
            for eng, res in raw_results.items():
                outcome = _outcome_of.get(eng)
                if not should_record_adaptive(outcome, res):
                    continue
                st = (outcome or {}).get("status")
                success = bool(res and any(isinstance(r, dict) and "error" not in r for r in res))
                # 空结果说明查询与源不匹配而非源故障，单独统计不拉低成功率（见 adaptive.get_score）。
                empty = (not success) and st in (
                    engine_states.OUTCOME_NO_RESULTS,
                    engine_states.OUTCOME_NO_RESULTS_CACHED)
                latency = engine_latency.get(eng, elapsed / max(len(raw_results), 1))
                cost = get_cost_factor(eng)
                quality = _shares.get(eng) if success else None
                learner.record(eng, success=success, latency_ms=latency,
                               cost=0.0 if cost >= 0.85 else 0.001, empty=empty,
                               quality=quality, **scenario_of(decision))
    except ImportError:
        pass
    except Exception as e:
        _log(f"自适应学习记录跳过: {type(e).__name__}")

    # 早停后台补全（2026-10-25）：弃置引擎的交付不再丢弃，宽限内完成的
    # 记学习器真实成绩 + 合并写 L2 缓存（ARGO_TAIL_COMPLETE_S 控制，0=关）。
    # 放在缓存写与学习记账之后：补全读的是刚写的主缓存条目；主响应已定，
    # 这里的一切都是锦上添花，异常 fail-open。
    if run.stranded:
        try:
            from tail_completion import hand_off
            hand_off(run.stranded, query=query,
                     cache_engine_key=cache_engine_key,
                     max_results=max_results, domain=domain,
                     mode=mode, depth=depth, decision=decision,
                     skip_cache=skip_cache, cache_instance=cache)
        except Exception as e:
            _log(f"后台补全移交跳过: {type(e).__name__}")

    # 语言偏好：记录本轮查询语 + 输出观测快照（默认中英 + 系统 + 习惯）
    lang_pref_info: dict[str, Any] | None = None
    try:
        from lang_pref import record_query_lang, lang_pref_snapshot
        feats = decision.get("features") or {}
        q_lang = feats.get("primary_lang") or ""
        if not q_lang:
            try:
                from lang_detect import detect_language
                q_lang = detect_language(query)
            except ImportError:
                q_lang = ""
        if q_lang:
            record_query_lang(q_lang)
        lang_pref_info = lang_pref_snapshot(query_lang=q_lang)
    except ImportError:
        pass
    except Exception as e:
        _log(
            f"语言偏好记录跳过: {type(e).__name__}")

    if on_progress:
        on_progress(Stage.DONE, {"count": len(merged), "elapsed_ms": elapsed})

    # 使用日志：每次非缓存搜索一条总账（stats 命令的数据源）。query 截断 60
    # 字符（与 recovery 流同一脱敏纪律）；记录失败静默，绝不拖累主路径。
    # 取自 req 而非局部别名：_emit_usage 是 postprocess 的局部变量，
    # 本函数（finalize）不在其作用域内，直接引用会 NameError。
    if req.emit_usage_log is not None and not is_synthetic_run(raw_results):
        try:
            # 归因走 search_attribution；合成引擎（基准/混沌）整条不入日志。
            req.emit_usage_log("query", {
                "query": (query[:60] if query else query),
                "count": len(merged),
                "elapsed_ms": round(elapsed),
                "engines_used": list(raw_results.keys())[:8],
                # 曾写 top_urls（头部 5 条结果 URL，「留作采纳回放地基」）。实测
                # 全仓零消费者：stats_cli 只读 count/elapsed_ms/engines_used/query，
                # 该字段却占 query 流 26.8% 体积（3121 个 URL / 213 KB），且
                # 9c60ded 又在同一行追加 engine_results，越堆越胖。日志只记有人
                # 读的事实；真要回放从 --archive 落盘，别在每条查询里带全文。
                **usage_log_attribution(engine_latency, engine_outcomes=engine_outcomes, decision=decision),
                # errors 计数由 usage_log_attribution 给出（调度跳过落 engine_skips，不算错误）
                "recovered": bool(recovery_info.get("recovered")) if recovery_info else False,
                "early_stopped": bool(early_stopped),
                "depth": depth, "mode": mode, "domain": domain,
                # 观测补字段（2026-11-28）：max_results 是缓存键维度之一，
                # skip_cache 旁路（watch 快照/评测夹具）是「同键应命中却未命中」
                # 的主体——缺这两个字段，命中率审计只能靠代理键近似。
                "max_results": max_results,
                "skip_cache": bool(skip_cache),
            })
        except SHAPE_BENIGN:
            pass

    tfidf_scores = decision.get("tfidf_scores", [])
    if tfidf_scores and all(s.get("score", 0) == 0 for s in tfidf_scores):
        tfidf_scores = []

    # 排序在返回前、写缓存后：缓存内容保持 score 序（缓存键/内容不受 sort 影响），
    # sort 只改变本次展示顺序；缓存命中路径在 return 前同样处理，两路径行为一致。
    out_results = _sort_results(merged, sort)

    out: dict[str, Any] = {
        "query": query, "engine": engine_label, "engines": engines,
        "engines_combo": engines_combo, "cached": False,
        "domain": domain, "elapsed_ms": elapsed,
        "tfidf_scores": tfidf_scores,
        "route_reason": decision.get("reason"),
        "results": out_results,
        "count": len(out_results), "engines_used": list(raw_results.keys()),
        "errors": _collect_errors(raw_results, engine_outcomes),
        "engine_outcomes": engine_outcomes,
        # 阶段漏斗账：0 结果时用它定位塌在哪一层（见 build_funnel）
        "funnel": funnel,
        # 多语言噪声门：被剔除的引擎及原因（可观测，便于定位「为什么少了几个源」）
        "noise_dropped": _noise_dropped,
        "wasted_engine_ms": wasted_ms,
        "early_stopped": early_stopped,
        "reranker": reranker_status,
        "rank_method": rank_method,
        "minhash_removed": minhash_removed,
        "image_dup_removed": image_dup_removed,
        "image_dropped": image_dropped or None,
        "local_rerank_on": local_rerank_on,
        "recovery": recovery_info,
        "fact_alignment": fact_alignment,
        "number_conflict": number_conflict,
        "exclude_terms": exclude_terms,
        "excluded_count": excluded_count,
        "time_filtered": time_filtered,
        "time_filter_warning": time_filter_warning,
        # 缓存被写入守卫拒绝时记下类别名（如 DegradedCacheRejected）。
        # 这次结果照常返回，但下次不会命中缓存——没有这个字段，使用者只会
        # 看到「同一个查询每次都很慢」，且无从知道原因是守卫在拒写。
        "cache_write_skip": cache_write_skip,
        "mode": mode, "depth": depth,
        "login_hint": decision.get("login_hint"),
    }
    # site:/-site: 过滤账（随缓存一起回放，命中时也能说明「为什么少了 N 条」）。
    if result_payload.get("site_filter") is not None:
        out["site_filter"] = result_payload["site_filter"]
        out["site_filtered"] = result_payload.get("site_filtered", 0)
    # 视频/时长过滤账：用于解释「--min-duration 后为什么只剩 N 条」，
    # duration_unknown 明确告诉调用方有多少条没有时长、未被严格过滤。
    for _key in ("video_filtered", "duration_filtered", "duration_unknown"):
        if _key in result_payload:
            out[_key] = result_payload[_key]
    if lang_pref_info is not None:
        out["lang_pref"] = lang_pref_info
    if timing is not None:
        # 并发效率：dispatch 是墙钟，engine_latency 之和是各引擎各自耗时。
        # 比值远小于引擎数说明并发没排满（或某个慢源独占尾部），是判断
        # 「该加并发还是该摘慢源」的直接依据。
        eng_sum = sum(engine_latency.values())
        out["timing"] = timing.summary()
        out["timing"]["elapsed_ms"] = elapsed
        out["timing"]["dispatch"] = {
            # 墙钟/尾等待/弃置的口径真源见 dispatch_result.py；useful + wasted 与
            # wall 没有恒等式（2026-10-10 起），不要再按恒等式读仪表。
            "wall_ms": budget_used_ms,
            "engines_run": len(engine_latency),
            "engine_sum_ms": eng_sum,
            "parallel_efficiency": (round(eng_sum / budget_used_ms, 2)
                                    if budget_used_ms else None),
            "useful_ms": useful_ms,
            "wasted_ms": wasted_ms,
            **dispatch_tail,
            "early_stopped": early_stopped,
        }
        if budget_total_ms is not None:
            # 预算消耗额：fast/auto 有总预算，deep 无（键缺席即「无预算」）。
            # timing 在 agent 档保留，预算可见性随答案一起到达。
            out["timing"]["budget"] = {"used_ms": budget_used_ms,
                                       "total_ms": budget_total_ms}
    return out
