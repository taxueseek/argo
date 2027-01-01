#!/usr/bin/env python3
"""查询操作符契约门禁：能力表 ↔ 编译器双向对拍 + 入口归一 + 结果回显。

三件事：
  1. OPERATOR_PUSHDOWN 与 compile_provider_params 的实际产出必须一致（表里写了
     却编译不出 → 路由/文档骗人；编译能产出却没登记 → 能力表漏报）；
  2. site: 冒号后的空白在入口归一（用户照文档写 site:gov.cn，也常写成 site: gov.cn，
     Google 文档明确说带空格不生效——不让一个空格把整条约束退化成检索词）；
  3. 结果里看得见「谁原生下推了、谁只是后置过滤」。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR.parent / "scripts") not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR.parent / "scripts"))

PROBE_OPS = {
    "sites": ["example.com"], "exclude_sites": ["spam.example.com"],
    "exclude_terms": ["广告"], "filetypes": ["pdf"], "intitles": ["benchmark"],
    "inurls": ["docs"], "langs": ["zh"], "country": "CN",
    "after": "2026-01-01", "before": "2026-12-31",
}


def _compiled(engine: str, ops: dict) -> str:
    from query_operators import compile_provider_params
    out = compile_provider_params(engine, "测试查询", operators=ops)
    return json.dumps(out, ensure_ascii=False).lower()


def test_pushdown_table_matches_compiler_forward():
    """表里声明的每一类下推，编译器必须真的产出对应参数。"""
    from query_operators import BUILDER_SIDE_PUSHDOWN, OPERATOR_PUSHDOWN
    probes = {
        "site": ({"sites": ["example.com"]}, "example.com"),
        "exclude_site": ({"exclude_sites": ["spam.example.com"]}, "spam.example.com"),
        "exclude_term": ({"exclude_terms": ["广告"]}, "广告"),
        "filetype": ({"filetypes": ["pdf"]}, "pdf"),
        "intitle": ({"intitles": ["benchmark"]}, "benchmark"),
        "inurl": ({"inurls": ["docs"]}, "docs"),
        "lang": ({"langs": ["zh"]}, "zh"),
        "date": ({"after": "2026-01-01"}, ""),
        "country": ({"country": "CN"}, "cn"),
    }
    for engine, kinds in OPERATOR_PUSHDOWN.items():
        if engine in BUILDER_SIDE_PUSHDOWN:
            continue
        for kind in kinds:
            ops, marker = probes[kind]
            out = _compiled(engine, ops)
            assert out != "{}", f"{engine} 声明支持 {kind}，但 compile_provider_params 没有产出任何参数"
            if kind == "country":
                assert "cn" in out or "china" in out, f"{engine} country 下推产出里找不到国家码: {out}"
            elif marker:
                assert marker in out, f"{engine} {kind} 下推产出里找不到 {marker!r}: {out}"


def test_pushdown_table_matches_compiler_reverse():
    """编译器能产出的引擎必须全部登记在表里（否则能力表与文档漏报）。"""
    from config import get_engines
    from query_operators import OPERATOR_PUSHDOWN, compile_provider_params
    specs = get_engines(routable_only=True) or {}
    unlisted = []
    for name, spec in specs.items():
        if not isinstance(spec, dict):
            continue
        if name in OPERATOR_PUSHDOWN:
            continue
        out = compile_provider_params(name, "测试查询", operators=PROBE_OPS)
        if out:
            unlisted.append((name, sorted(out)))
    assert not unlisted, f"这些引擎有操作符下推却没登记进 OPERATOR_PUSHDOWN: {unlisted}"


def test_site_operator_tolerates_space_after_colon():
    from query_operators import parse_query_operators
    clean, ops = parse_query_operators("site: gov.cn 数据出境")
    assert ops["sites"] == ["gov.cn"], ops
    assert clean == "数据出境", clean
    clean2, ops2 = parse_query_operators("数据出境 -site: spam.example.com")
    assert ops2["exclude_sites"] == ["spam.example.com"], ops2
    assert ops2["exclude_terms"] == [], "带空格的 -site: 不得退化成排除词 site:"
    assert clean2 == "数据出境", clean2


def test_describe_operators_separates_hard_pushdown_from_post_filter():
    from query_operators import describe_operators, parse_query_operators
    _clean, ops = parse_query_operators("数据出境 site:gov.cn -site:spam.example.com lang:zh after:2026-01-01 after:2026-13-99")
    hard = describe_operators(ops, engines=["keenable_free", "anysearch"])
    assert hard["sites"] == ["gov.cn"] and hard["exclude_sites"] == ["spam.example.com"]
    assert hard["pushed_down"] == ["keenable_free"], hard
    assert hard["post_filtered_only"] is False
    assert "after:2026-13-99" in hard["invalid"], "非法日期必须回显在 invalid 里，不能静默消失"
    assert "after:2026-01-01" not in hard["invalid"], "合法日期不得被误标为 invalid"
    soft = describe_operators(ops, engines=["anysearch"])
    # 该查询还带 lang:zh（无结果侧兜底）：不能一边报 not_enforced 一边声称 post_filtered_only
    assert soft["pushed_down"] == [] and soft["post_filtered_only"] is False
    assert soft["not_enforced"] == ["lang"], soft
    pure_soft = describe_operators({"sites": ["gov.cn"]}, engines=["anysearch"])
    assert pure_soft["pushed_down"] == [] and pure_soft["post_filtered_only"] is True


def test_site_scoped_fallbacks_include_capability_engines():
    """声明了原生站点下推（OPERATOR_PUSHDOWN 含 site）的引擎必须进站点备选链。"""
    from route_domains import site_scoped_fallbacks
    fb = site_scoped_fallbacks("keenable_free", enabled={"keenable_free", "byted", "firecrawl", "tavily", "anysearch"})
    assert "firecrawl" in fb, f"能力表声明 site 下推的引擎（此处 firecrawl，keyless 必可调度）应进站点备选链: {fb}"
    assert "anysearch" not in fb, "没有原生站点下推的引擎不得进站点备选链"


def test_agent_schema_documents_operators():
    from agent_output import build_search_schema
    schema = build_search_schema()
    ops = schema.get("query_operators") or {}
    assert "site:" in ops.get("syntax", "") and "hard_vs_soft" in ops and "inherit" in ops


def test_postprocess_surfaces_operators_block():
    import search_pipeline as sp
    req = sp._SearchRequest(
        query="数据出境", decision={"features": {"primary_lang": "zh"}, "reason": "site: 限定",
                                    "operators": {"sites": ["gov.cn"], "exclude_sites": [], "exclude_terms": [],
                                                  "langs": [], "country": None, "after": None, "before": None, "dropped": []}},
        engines=["keenable_free"], engines_combo=["keenable_free"], domain="general",
        mode="fast", depth="fast", timeout=5, max_results=3,
        retrieval_query="数据出境", parallel=False, eff_timeout=5.0, exclude_terms=[], qu=None,
        since_iso=None, until_iso=None, since_ts=None, until_ts=None, time_aware=False,
        skip_cache=True, timing=None, on_progress=None, sort="relevance", cache=None,
        engine_label="keenable_free", cache_engine_key="auto", emit_usage_log=None, breaker=None,
    )
    class _FakeBatch:
        def add(self, engine, success):
            pass

        def flush(self):
            pass

    run = sp._SearchRun(raw_results={"keenable_free": [
        {"title": "数据出境安全评估办法", "url": "https://www.gov.cn/a", "snippet": "官方", "_engine": "keenable_free"},
    ]}, engine_outcomes=[], merged=[], quota_batch=_FakeBatch())

    class _Hooks:
        engine_search = None

        @staticmethod
        def available_engines():
            return {"keenable_free"}

    out = sp.postprocess(req, run, _Hooks())
    payload = out.result_payload
    ops = payload.get("operators") or {}
    assert ops.get("sites") == ["gov.cn"], payload.get("operators")
    assert ops.get("pushed_down") == ["keenable_free"], ops
    from search_output import _strip_for_agent
    assert _strip_for_agent(payload).get("operators") == ops, "--agent 输出必须保留 operators 回显"


def test_filetype_intitle_inurl_parse_roundtrip_and_postfilter():
    from pipeline_stages import apply_request_filters
    from query_operators import parse_query_operators, serialize_query_operators

    clean, ops = parse_query_operators(
        '固态电池 filetype:pdf ext:.xlsx intitle:"annual report" inurl:docs/2026 filetype:bad$ext'
    )
    assert clean == "固态电池"
    assert ops["filetypes"] == ["pdf", "xlsx"]
    assert ops["intitles"] == ["annual report"]
    assert ops["inurls"] == ["docs/2026"]

    # 往返幂等：serialize → parse 必须还原同一集合
    rt_clean, rt_ops = parse_query_operators(f"{clean} {serialize_query_operators(ops)}")
    assert rt_clean == clean
    assert rt_ops["filetypes"] == ops["filetypes"]
    assert rt_ops["intitles"] == ops["intitles"]
    assert rt_ops["inurls"] == ops["inurls"]

    # 结果侧兜底过滤
    rows = [
        {"title": "2026 Annual Report", "url": "https://a.com/docs/2026/r.pdf", "snippet": "ok"},
        {"title": "2026 Annual Report", "url": "https://arxiv.org/pdf/2601.00001?docs/2026", "snippet": "arxiv pdf"},
        {"title": "2026 Annual Report", "url": "https://a.com/docs/2026/page.html", "snippet": "not pdf"},
        {"title": "Summary Only", "url": "https://a.com/docs/2026/s.pdf", "snippet": "missing title"},
        {"title": "2026 Annual Report", "url": "https://a.com/blog/r.pdf", "snippet": "missing inurl"},
    ]
    kept, counts = apply_request_filters(
        rows,
        operators={"filetypes": ["pdf"], "intitles": ["annual report"], "inurls": ["docs/2026"]},
    )
    assert [r["url"] for r in kept] == [
        "https://a.com/docs/2026/r.pdf",
        "https://arxiv.org/pdf/2601.00001?docs/2026",
    ]
    assert counts["filetype_filtered"] == 1
    assert counts["intitle_filtered"] == 1
    assert counts["inurl_filtered"] == 1


def test_free_and_paid_engines_pushdown_dork_and_ai_filters():
    from query_operators import compile_provider_params

    ops = {
        "sites": ["gov.cn"],
        "exclude_sites": ["spam.com"],
        "exclude_terms": ["广告"],
        "filetypes": ["pdf"],
        "intitles": ["白皮书"],
        "inurls": ["2026"],
    }
    for free_eng in ("local_bing", "so", "shenma", "brave"):
        out = compile_provider_params(free_eng, "数据出境", operators=ops)
        assert "site:gov.cn" in out["q"] and "-site:spam.com" in out["q"]
        assert "filetype:pdf" in out["q"] and "intitle:白皮书" in out["q"] and "inurl:2026" in out["q"]

    fg = compile_provider_params("fourget", "数据出境", operators=ops)
    assert "site:gov.cn" in fg["s"] and "filetype:pdf" in fg["s"]

    bg = compile_provider_params("byted_global", "数据出境", operators=ops, since="2026-01-01")
    assert bg["Filter"] == {"Sites": "gov.cn", "BlockHosts": "spam.com"}
    assert "filetype:pdf" in bg["Query"]
    assert bg["TimeRange"].startswith("2026-01-01..")

    exa = compile_provider_params("exa", "solid state battery", operators={"intitles": ["benchmark"], "exclude_terms": ["rumor"]})
    assert "includeText" not in exa, "Exa includeText 是全文匹配，不能冒充 intitle 硬下推"
    assert exa["excludeText"] == ["rumor"]


def test_wide_research_homogenization_adds_exclude_hosts():
    from wide_research import _overrepresented_hosts, differentiate_tracks

    rows = [
        {"track_id": "t1", "sources": [{"url": "https://dup.com/a"}, {"url": "https://uniq1.com/1"}]},
        {"track_id": "t2", "sources": [{"url": "https://dup.com/b"}, {"url": "https://uniq2.com/2"}]},
    ]
    hosts = _overrepresented_hosts(rows, limit=3)
    assert hosts == ["dup.com"]
    tracks = [{"id": "t1", "title": "市场规模", "question": "q1"}]
    diff = differentiate_tracks(tracks, "固态电池", exclude_hosts=hosts)
    assert len(diff) == 1 and diff[0].get("exclude_domains") == ["dup.com"]


def test_filetype_scoped_routing_prefers_native_pushdown():
    from query_operators import engine_operator_support
    from route import route_query

    d = route_query("Transformer attention", mode="fast", filetypes=["pdf"])
    assert "filetype" in engine_operator_support(d["engine"]), d
    assert d.get("route_trace", {}).get("stage") == "filetype_scope"


def test_exclude_terms_dispatched_and_cached_by_capability_table():
    """纯 -词 查询必须按 OPERATOR_PUSHDOWN 下推给所有支持 exclude_term 的引擎，且单引擎缓存键须分区。"""
    import time
    from engine_dispatch import run_dispatch

    seen_calls: list[tuple[str, dict]] = []
    cache_keys: list[tuple[str, str]] = []

    class _FakeCache:
        def get_engine(self, q, eng, n, **kw):
            cache_keys.append((eng, str(kw.get("op_sig") or "")))
            return None

        def set_engine(self, q, eng, n, res, **kw):
            pass

    def _fake_search(query, engine, **kw):
        seen_calls.append((engine, dict(kw)))
        return [{"title": "ok", "url": "https://docs.python.org/3/", "snippet": "asyncio"}]

    class _FakeBatch:
        def add(self, engine, success):
            pass

        def flush(self):
            pass

    base_kw = dict(
        query="Python asyncio",
        retrieval_query="Python asyncio",
        engines=["keenable_free", "anysearch"],
        parallel=False,
        max_results=3,
        timeout=5,
        mode="fast",
        depth="fast",
        domain="general",
        since_iso=None,
        until_iso=None,
        skip_cache=False,
        cache=_FakeCache(),
        breaker=None,
        t0=time.time(),
        quota_batch=_FakeBatch(),
        net_timeout=5.0,
        per_engine_budget_s=5.0,
        fast_budget_s=5.0,
        auto_budget_s=5.0,
        primary_grace_s=0.0,
        engine_search=_fake_search,
        get_engines_fn=lambda: {"keenable_free": {"timeout": 5}, "anysearch": {"timeout": 5}},
        get_execution_config_fn=lambda: {},
        missing_env_for=lambda _e: [],
        classify_outcome=lambda eng, res, lat, status_hint=None: {"engine": eng, "status": status_hint or "ok", "count": len(res)},
        note_quota_exhausted=lambda *a, **k: None,
    )
    run_dispatch(decision={"operators": {"exclude_terms": ["tutorial"]}}, **base_kw)
    run_dispatch(decision={"operators": {"exclude_terms": ["django"]}}, **base_kw)

    keenable_calls = [kw for eng, kw in seen_calls if eng == "keenable_free"]
    assert len(keenable_calls) == 2
    assert keenable_calls[0].get("operators", {}).get("exclude_terms") == ["tutorial"], "keenable_free 必须收到纯 -词 operators"
    assert keenable_calls[1].get("operators", {}).get("exclude_terms") == ["django"]

    keenable_sigs = [sig for eng, sig in cache_keys if eng == "keenable_free"]
    assert len(keenable_sigs) == 2 and keenable_sigs[0] != keenable_sigs[1], f"keenable_free 单引擎缓存键未区分 exclude_terms: {keenable_sigs}"
    assert "not=tutorial" in keenable_sigs[0] and "not=django" in keenable_sigs[1]


def test_postprocess_operators_echo_uses_executed_engines_not_planned_combo():
    """早停只用了不支持下推的引擎时，operators.pushed_down 不得虚报未执行的引擎。"""
    import search_pipeline as sp

    req = sp._SearchRequest(
        query="Python asyncio",
        decision={"features": {"primary_lang": "en"}, "reason": "general",
                  "operators": {"sites": [], "exclude_sites": [], "exclude_terms": ["tutorial"],
                                "filetypes": [], "intitles": [], "inurls": [],
                                "langs": [], "country": None, "after": None, "before": None, "dropped": ["-tutorial"]}},
        engines=["octen", "keenable_free"], engines_combo=["octen", "keenable_free"], domain="general",
        mode="fast", depth="fast", timeout=5, max_results=3,
        retrieval_query="Python asyncio", parallel=True, eff_timeout=5.0, exclude_terms=["tutorial"], qu=None,
        since_iso=None, until_iso=None, since_ts=None, until_ts=None, time_aware=False,
        skip_cache=True, timing=None, on_progress=None, sort="relevance", cache=None,
        engine_label="octen", cache_engine_key="auto", emit_usage_log=None, breaker=None,
    )

    class _FakeBatch:
        def add(self, engine, success):
            pass

        def flush(self):
            pass

    run = sp._SearchRun(
        raw_results={"octen": [{"title": "Python asyncio", "url": "https://docs.python.org/3/", "snippet": "ref", "_engine": "octen"}]},
        engine_outcomes=[{"engine": "octen", "status": "ok", "count": 1}],
        merged=[],
        quota_batch=_FakeBatch(),
    )

    class _Hooks:
        engine_search = None

        @staticmethod
        def available_engines():
            return {"octen", "keenable_free"}

    out = sp.postprocess(req, run, _Hooks())
    ops = (out.result_payload or {}).get("operators") or {}
    assert ops.get("pushed_down") == [], f"未执行的 keenable_free 不应被虚报为 pushed_down: {ops}"
    assert ops.get("post_filtered_only") is True, ops


def test_combined_and_structural_operator_shift_left_routing():
    """site+filetype 优先双支持源；intitle/inurl 走 shift-left 路由并旁路缓存；site: 带空格也命中。"""
    from query_operators import engine_operator_support
    from route import route_query, route_query_cached
    from route_domains import operator_scoped_engine, site_scoped_engine

    # 组合约束：同时支持 site + filetype 的引擎（firecrawl / local_bing / keenable_free）必须胜过仅支持 site 的 tavily_free
    picked = operator_scoped_engine(("site", "filetype"), enabled={"tavily_free", "keenable_free"})
    assert picked == "keenable_free", f"组合约束应优先双支持源，实际 {picked}"

    # intitle / inurl shift-left 路由
    d_title = route_query("Kubernetes", mode="auto", intitles=["release"])
    assert "intitle" in engine_operator_support(d_title["engine"]), d_title
    assert d_title.get("route_trace", {}).get("stage") == "operator_scope"
    d_url = route_query_cached("Kubernetes", mode="auto", inurls=["docs"])
    assert "inurl" in engine_operator_support(d_url["engine"]), d_url
    assert "route_cached" not in d_url

    # site: 后带空格直接调用 site_scoped_engine 也能识别
    assert site_scoped_engine("site: gov.cn 数据出境") is not None


def test_filetype_or_syntax_and_mixed_invalid_detection():
    """filetype:pdf OR filetype:docx 不留残留 OR；混写非法后缀记入 invalid。"""
    from query_operators import describe_operators, parse_query_operators

    clean, ops = parse_query_operators("Transformer filetype:pdf OR filetype:docx")
    assert clean == "Transformer", clean
    assert ops["filetypes"] == ["pdf", "docx"], ops
    assert not describe_operators(ops, engines=["keenable_free"]).get("invalid")

    _c2, ops2 = parse_query_operators("报告 filetype:pdf,bad$ext")
    assert ops2["filetypes"] == ["pdf"]
    desc = describe_operators(ops2, engines=["keenable_free"])
    assert any("bad$ext" in tok for tok in desc.get("invalid") or []), desc


def test_filetype_glued_cjk_keeps_constraint_and_topic():
    """中文紧贴 filetype（filetype:pdf报告 / ext:xlsx数据）不得把扩展名和检索词一起吞掉；OR/纯数字不误判为后缀。"""
    from query_operators import describe_operators, parse_query_operators
    clean, ops = parse_query_operators("filetype:pdf报告 固态电池")
    assert ops["filetypes"] == ["pdf"] and clean == "报告 固态电池", (clean, ops)
    assert not describe_operators(ops, engines=["keenable_free"]).get("invalid")

    for bad_q in ("filetype:OR 报告", "filetype:2026年度报告", "filetype:and 报告"):
        _bc, bops = parse_query_operators(bad_q)
        assert not bops["filetypes"], (bad_q, bops)
        assert describe_operators(bops, engines=["brave"]).get("invalid"), bad_q

    clean2, ops2 = parse_query_operators("filetype:pdf文件")
    assert ops2["filetypes"] == ["pdf"] and clean2 == "文件", (clean2, ops2)

    clean3, ops3 = parse_query_operators("ext:xlsx数据 统计")
    assert ops3["filetypes"] == ["xlsx"] and clean3 == "数据 统计", (clean3, ops3)


def test_partial_pushdown_is_explicitly_marked_not_silently_assumed_hard():
    """引擎只覆盖部分约束种类时，必须在 partial_pushdown 标出，agent 才能知道仍有维度靠后置过滤。"""
    from query_operators import describe_operators, parse_query_operators

    _, ops = parse_query_operators("固态电池 filetype:pdf lang:zh")
    desc = describe_operators(ops, engines=["local_bing", "brave"])
    assert desc["pushed_down"] == ["local_bing", "brave"], desc
    assert desc["partial_pushdown"] == ["local_bing"], desc
    assert desc["post_filtered_only"] is False

    full = describe_operators(ops, engines=["brave"])
    assert "partial_pushdown" not in full, full


def test_exa_intitle_is_post_filtered_not_mislabeled_as_include_text():
    """Exa includeText 是全文过滤而非标题过滤，intitle 必须由支持它的引擎原生下推或后置过滤。"""
    from query_operators import compile_provider_params, describe_operators, engine_operator_support, parse_query_operators
    assert "intitle" not in engine_operator_support("exa")
    _, ops = parse_query_operators('固态电池 intitle:"综述"')
    assert "includeText" not in compile_provider_params("exa", "固态电池", operators=ops)
    desc = describe_operators(ops, engines=["exa"])
    assert desc["pushed_down"] == [] and desc["post_filtered_only"] is True, desc


def test_attach_scope_to_query_dedupes_partially_overlapping_scope():
    from query_operators import attach_scope_to_query
    out = attach_scope_to_query("固态电池 filetype:pdf", "filetype:pdf lang:zh")
    assert out == "固态电池 filetype:pdf lang:zh", out
    assert attach_scope_to_query(out, "filetype:pdf lang:zh") == out, "二次拼接必须幂等"


def test_attach_scope_overrides_conflicting_dimension_20270102():
    """入口作用域同维冲突时覆盖子查询值：industry 预设的 site 不得与用户 site 做并集稀释。"""
    from query_operators import attach_scope_to_query, parse_query_operators
    from wide_research_presets import build_industry_tracks

    merged = attach_scope_to_query("topic site:gov.cn site:stats.gov.cn lang:zh", "site:example.com")
    _, ops = parse_query_operators(merged)
    assert ops["sites"] == ["example.com"], ops
    assert ops["langs"] == ["zh"], "非冲突维度必须保留"
    assert attach_scope_to_query(merged, "site:example.com") == merged, "覆盖后必须幂等"

    tracks = build_industry_tracks("固态电池行业", 4)
    scoped = [attach_scope_to_query(t["question"], "site:example.com") for t in tracks]
    assert all(parse_query_operators(q)[1]["sites"] == ["example.com"] for q in scoped), scoped


def test_cli_short_flag_function_word_not_treated_as_exclusion_20270102():
    """`docker run -it ubuntu` 的 -it 是 CLI 开关，不得变成排除词 it 击穿全部英文结果。"""
    from query_operators import parse_query_operators

    clean, ops = parse_query_operators("docker run -it ubuntu")
    assert clean == "docker run -it ubuntu" and ops["exclude_terms"] == [], (clean, ops)
    clean2, ops2 = parse_query_operators("GPT-4o -gpt-3 -广告")
    assert ops2["exclude_terms"] == ["gpt-3", "广告"], (clean2, ops2)


def test_filetype_alnum_extensions_with_digits_are_kept_not_silently_dropped():
    """带数字的真实后缀（mp3 / mp4 / 7z / 3gp / h264）不得判非法——旧实现把整条连检索词一起删。

    回退验证：把 `_is_filetype_ext` 换回 `ext.isalpha()` 后本测试必须失败。
    """
    from query_operators import parse_query_operators, serialize_query_operators

    for ext in ("mp3", "mp4", "7z", "3gp", "h264"):
        clean, ops = parse_query_operators(f"固态电池 filetype:{ext}")
        assert ops["filetypes"] == [ext], (ext, clean, ops)
        assert clean == "固态电池", (ext, clean)
        _c, rt = parse_query_operators(f"{clean} {serialize_query_operators(ops)}")
        assert rt["filetypes"] == [ext], (ext, rt)

    # 纯数字年份不是后缀（旧实现会当成合法后缀静默放宽窗口）
    _c2, ops2 = parse_query_operators("固态电池 filetype:2026年度报告")
    assert ops2["filetypes"] == [], ops2
    # 连词不是后缀
    _c3, ops3 = parse_query_operators("报告 filetype:or")
    assert ops3["filetypes"] == [], ops3


def test_lang_region_subtag_normalizes_to_primary_language():
    """lang:zh-CN 必须归一成主语言 zh，而不是把 `-CN` 变成排除词（旧实现误杀全部 .cn 结果）。

    回退验证：把 `_LANG_TAG` 换回 `[a-zA-Z,]+` 后本测试必须失败。
    """
    from query_operators import describe_operators, parse_query_operators

    for raw, primary in (("lang:zh-CN", "zh"), ("lang:en-US", "en"), ("lang:zh_CN", "zh")):
        clean, ops = parse_query_operators(f"歌单 {raw}")
        assert ops["langs"] == [primary], (raw, ops)
        assert ops["exclude_terms"] == [], (raw, "区域子标签退化成了排除词", ops)
        assert clean == "歌单", (raw, clean)
        # 不下推 lang 的引擎：必须在 not_enforced 点明，而不是当成已兜底
        desc = describe_operators(ops, engines=["anysearch"])
        assert desc.get("not_enforced") == ["lang"], desc

    # 尾逗号/重复逗号不得把残片留在检索词里（lang:zh, 报告 → 检索词只有「报告」）
    for raw, expected_langs in (("模型 lang:zh, 报告", ["zh"]), ("模型 lang:zh,,en, 报告", ["zh", "en"])):
        clean, ops = parse_query_operators(raw)
        assert clean == "模型 报告", (raw, clean)
        assert ops["langs"] == expected_langs, (raw, ops)

    # lang_override 必须拿到主语言，否则 primary_lang="zh-cn" 会绕过语言门控
    from route_lang import apply_lang_override
    assert apply_lang_override({"primary_lang": "en"}, ["zh"])["primary_lang"] == "zh"


def test_pushdown_only_kinds_report_not_enforced_instead_of_fake_post_filter():
    """country / lang 没有结果侧兜底过滤：无引擎下推时必须报 not_enforced，不得冒充 post_filtered_only。

    回退验证：把 `post_filtered_only` 换回 `bool(kinds) and not pushed` 后本测试必须失败。
    """
    from query_operators import describe_operators

    # country:US + 不支持国家下推的执行引擎 → 约束实际未生效，post_filtered_only 必须为 false
    desc = describe_operators({"country": "US"}, engines=["hf_papers"])
    assert desc["pushed_down"] == [] and desc["post_filtered_only"] is False, desc
    assert desc["not_enforced"] == ["country"], desc

    # 原生下推了国家的引擎 → 不再列为未生效
    pushed = describe_operators({"country": "US"}, engines=["brave"])
    assert pushed["pushed_down"] == ["brave"] and "not_enforced" not in pushed, pushed

    # 有结果侧兜底的维度仍然成立 post_filtered_only 语义
    soft = describe_operators({"sites": ["gov.cn"]}, engines=["anysearch"])
    assert soft["post_filtered_only"] is True and "not_enforced" not in soft, soft


def test_post_filtered_kinds_match_apply_request_filters():
    """POST_FILTERED_OPERATOR_KINDS 必须与 apply_request_filters 的实际兜底项同拍。

    「声明了却没实现」在这条链上就是回显撒谎：把某一类移进 POST_FILTERED 而过滤链没实现，
    或过滤链实现了却没登记，都会红。回退验证：把 country 塞进 POST_FILTERED 必须失败。
    """
    from pipeline_stages import apply_request_filters
    from query_operators import OPERATOR_KINDS, POST_FILTERED_OPERATOR_KINDS, PUSHDOWN_ONLY_OPERATOR_KINDS
    from time_utils import apply_time_window, parse_time_value

    assert set(POST_FILTERED_OPERATOR_KINDS) | set(PUSHDOWN_ONLY_OPERATOR_KINDS) == set(OPERATOR_KINDS)
    assert not set(POST_FILTERED_OPERATOR_KINDS) & set(PUSHDOWN_ONLY_OPERATOR_KINDS)

    hit = {"title": "2026 固态电池 报告", "url": "https://gov.cn/docs/2026/r.pdf", "snippet": "数据出境", "published_at": "2026-05-01"}
    miss = {"title": "别家页面", "url": "https://example.com/page.html", "snippet": "无关内容", "published_at": "2020-01-01"}
    rows = [hit, miss]
    probes = {
        "site": ({"sites": ["gov.cn"]}, hit["url"]),
        "exclude_site": ({"exclude_sites": ["gov.cn"]}, miss["url"]),
        "exclude_term": ({"exclude_terms": ["无关"]}, hit["url"]),
        "filetype": ({"filetypes": ["pdf"]}, hit["url"]),
        "intitle": ({"intitles": ["固态电池"]}, hit["url"]),
        "inurl": ({"inurls": ["docs/2026"]}, hit["url"]),
    }
    for kind, (ops, expected) in probes.items():
        assert kind in POST_FILTERED_OPERATOR_KINDS, kind
        kept, _counts = apply_request_filters(rows, operators=ops)
        assert [r["url"] for r in kept] == [expected], (kind, kept)

    # date 走时间窗兜底
    _iso, since_ts = parse_time_value("2026-01-01")
    kept, _c = apply_request_filters(rows, operators={}, since_ts=since_ts, apply_time_window_fn=apply_time_window)
    assert [r["url"] for r in kept] == [hit["url"]], kept

    # lang / country 没有兜底：过滤链必须原样放行（若哪天实现了，要把种类移出 PUSHDOWN_ONLY）
    kept2, counts2 = apply_request_filters(rows, operators={"langs": ["zh"], "country": "US"})
    assert [r["url"] for r in kept2] == [hit["url"], miss["url"]], kept2
    assert counts2["site_filtered"] == 0, counts2


def test_country_directives_are_all_consumed_without_leaking_into_clean_query():
    """连续多个 country:/region: 指令全部剥离并取最后一个生效值，残词不进检索词。"""
    from query_operators import parse_query_operators

    clean, ops = parse_query_operators("country:us country:jp 经济")
    assert clean == "经济", clean
    assert ops["country"] == "JP", ops

    clean, ops = parse_query_operators("country:xx country:us 经济")
    assert clean == "经济" and ops["country"] == "US", (clean, ops)

    # 云区域等技术标识（含数字或带连字符非国名）不吞，也不挡住后续合法 country
    clean, ops = parse_query_operators("region:eu-west-1 country:us 云")
    assert "region:eu-west-1" in clean and ops["country"] == "US", (clean, ops)


def test_invalid_echo_does_not_confuse_overwritten_valid_dates_or_mixed_directives():
    """重复日期以最后一个为准时，先前合法的日期不得被误报为 invalid；非法+合法混合 country 中非法项要报。"""
    from query_operators import describe_operators, parse_query_operators

    _c, ops = parse_query_operators("after:2026-01-01 after:2026-05-01 报告")
    desc = describe_operators(ops, engines=["tavily"])
    assert desc["after"] == "2026-05-01"
    assert "invalid" not in desc, desc

    _c, ops = parse_query_operators("country:xx country:us 经济")
    desc = describe_operators(ops, engines=["tavily"])
    assert desc.get("country") == "US"
    assert desc.get("invalid") == ["country:xx"], desc


def test_exa_country_user_location_is_not_reported_as_country_hard_pushdown():
    """Exa userLocation 是用户地理位置（本地化偏置），不是结果国家硬过滤，不得声称 country 已下推。"""
    from query_operators import compile_provider_params, describe_operators, engine_operator_support, parse_query_operators

    assert "country" not in engine_operator_support("exa")
    assert "country" not in compile_provider_params("exa", "tesla", operators={"country": "US"})
    _c, ops = parse_query_operators("tesla stock country:US")
    desc = describe_operators(ops, engines=["exa"])
    assert "exa" not in desc.get("pushed_down", []), desc
    assert desc.get("not_enforced") == ["country"], desc


def test_operator_fallbacks_prefer_full_support_and_non_site_scopes_keep_vertical_domains(monkeypatch):
    """组合约束备选优先全支持源；无 site: 的 inurl:/intitle: 不劫持学术文献池成单源。"""
    from query_operators import engine_operator_support, parse_query_operators
    from route import route_query
    import route_domains as rd

    _names = {"keenable", "exa", "local_bing", "firecrawl"}
    _specs, _es, _br = rd._load_operator_scope_env(_names)
    _specs = {k: v for k, v in _specs.items() if k in _names}
    monkeypatch.setattr(rd, "_load_operator_scope_env", lambda enabled=None: (_specs, enabled, None))
    fb = rd.operator_scoped_fallbacks("keenable", ("site", "filetype"), enabled=_names)
    # exa 只支持 site 不支持 filetype，local_bing/firecrawl 两者都支持：双支持者必须排在前面
    assert len(fb) == 3 and "exa" in fb and fb[-1] == "exa", fb
    assert all("filetype" in engine_operator_support(e) for e in fb[:2]), fb

    clean, ops = parse_query_operators("inurl:arxiv 固态电池 论文")
    d = route_query(clean, filetypes=ops["filetypes"], intitles=ops["intitles"], inurls=ops["inurls"])
    assert d.get("domain") == "academic" and len(d["engines_combo"]) > 1, (d.get("domain"), d["engines_combo"])


def test_country_directive_preserves_following_english_terms():
    """country:/region: 剥离时必须归还紧随其后的英文检索词（防止多词正则吞词回归）。"""
    from query_operators import parse_query_operators

    clean, ops = parse_query_operators("country:us python tutorial")
    assert clean == "python tutorial" and ops["country"] == "US", (clean, ops)

    clean, ops = parse_query_operators("country:united states inflation rate")
    assert clean == "inflation rate" and ops["country"] == "US", (clean, ops)

    clean, ops = parse_query_operators("country:xx python tutorial")
    assert clean == "python tutorial" and ops["country"] is None and ops["invalid"] == ["country:xx"], (clean, ops)

    clean, ops = parse_query_operators("country:US lang:en AI")
    assert clean == "AI" and ops["country"] == "US" and ops["langs"] == ["en"], (clean, ops)


def test_pure_intitle_and_inurl_queries_derive_fallback_search_terms():
    """纯 intitle:/inurl: 操作符查询（clean_query 为空）应提取核心内容词作检索词并保留完整下推。"""
    from query_operators import compile_provider_params, fallback_query_from_operators, parse_query_operators, resolve_query_scope

    clean, ops = parse_query_operators("intitle:Transformer filetype:pdf")
    assert clean == ""
    eff = clean or fallback_query_from_operators(ops)
    assert eff == "Transformer", eff
    kp = compile_provider_params("keenable", eff, operators=ops)
    assert kp.get("query") == "Transformer filetype:pdf intitle:Transformer", kp

    topic, suffix, _ = resolve_query_scope('intitle:"Attention Is All You Need" filetype:pdf')
    assert topic == "Attention Is All You Need"
    assert "intitle:" in suffix and "filetype:pdf" in suffix


def test_non_site_operators_preserve_wechat_specialist_domain():
    """无 site:/filetype: 的 intitle:/inurl: 不劫持 wechat_search 等专有垂直域。"""
    from query_operators import parse_query_operators
    from route import route_query

    clean, ops = parse_query_operators("intitle:固态电池 公众号")
    d = route_query(clean, filetypes=ops["filetypes"], intitles=ops["intitles"], inurls=ops["inurls"])
    assert d.get("domain") == "wechat_search" and d.get("engine") != "keenable", (d.get("domain"), d.get("engine"), d.get("engines_combo"))


def test_recovery_keep_in_scope_enforces_filetype_and_intitle_constraints():
    """恢复链 _keep_in_scope 必须对 filetype/intitle/inurl 执行过滤，禁止离题网页假恢复成功。"""
    from recovery_runner import run_pipeline_recovery

    fake_rows = [
        {"title": "无关新闻页", "url": "https://example.com/news.html", "snippet": "hello"},
        {"title": "Transformer Survey", "url": "https://example.com/transformer.pdf", "snippet": "pdf"},
    ]
    ops = {"sites": [], "exclude_sites": [], "exclude_terms": [], "filetypes": ["pdf"], "intitles": ["Transformer"], "inurls": []}

    def _l0_run_one(_eng):
        return "local_bing", fake_rows, {"engine": "local_bing", "status": "ok", "results_count": 2}, 10

    merged, info = run_pipeline_recovery(
        query="Transformer",
        merged=[],
        raw_results={},
        decision={"domain": "general", "engines_fallback": []},
        engines=["keenable", "local_bing"],
        available_engines_fn=lambda **kw: ["keenable", "local_bing"],
        max_results=5,
        max_rec_level="L1",
        echo_triggered=False,
        primary_grace_s=0.0,
        timeout=5.0,
        depth="fast",
        mode="fast",
        since_iso=None,
        until_iso=None,
        skip_cache=True,
        quota_batch=None,
        engine_search_fn=lambda *a, **kw: [],
        engine_domain_extra={"operators": ops},
        l0_early_stopped=True,
        l0_run_one=_l0_run_one,
        l0_ingest=lambda *a, **kw: None,
        l0_budget_used_ms=0,
    )
    assert info is not None and len(merged) == 1 and merged[0]["url"].endswith(".pdf"), (merged, info)


def test_operators_echo_excludes_failed_engines_and_includes_recovery_engines(monkeypatch):
    """报错引擎不得被回显为 pushed_down；恢复链成功召回的引擎应纳入 pushed_down。"""
    from types import SimpleNamespace
    import engine_states
    import search_pipeline as sp

    ops = {"sites": ["gov.cn"], "filetypes": ["pdf"], "dropped": ["site:gov.cn", "filetype:pdf"]}
    req = SimpleNamespace(
        query="数据出境", retrieval_query="数据出境",
        decision={"domain": "chinese_general", "operators": ops, "reason": "test"},
        engines=["keenable"], engines_combo=["keenable"],
        domain="chinese_general", mode="fast", depth="fast", max_results=5,
        timing=None, on_progress=None, since_iso=None, until_iso=None,
        since_ts=None, until_ts=None, time_aware=False, skip_cache=True,
        timeout=5.0, exclude_terms=[], qu=None,
        emit_usage_log=lambda *a, **kw: None, breaker=None,
    )
    run = sp._SearchRun(
        raw_results={},
        engine_outcomes=[{"engine": "keenable", "status": engine_states.OUTCOME_ERROR, "results_count": 0}],
        merged=[],
        quota_batch=SimpleNamespace(flush=lambda: None),
        engine_latency={"keenable": 100},
    )
    hooks = SimpleNamespace(
        engine_search=lambda *a, **kw: [], available_engines=lambda **kw: ["keenable"],
        primary_grace_s=0.0,
    )

    # 场景 1：唯一引擎报错且无恢复 -> pushed_down 必须为空（不可虚报 keenable）
    monkeypatch.setattr("recovery_runner.run_pipeline_recovery", lambda **kw: ([], None))
    out1 = sp.postprocess(req, run, hooks)
    assert out1.result_payload["operators"]["pushed_down"] == [], out1.result_payload["operators"]

    # 场景 2：主引擎报错，恢复链由 firecrawl 成功召回 -> pushed_down 必须包含 firecrawl 且不含失败的 keenable
    def _fake_recovery(**kw):
        kw["recovery_engines_set"].add("firecrawl")
        return [{"title": "报告", "url": "https://www.gov.cn/a.pdf", "snippet": "数据出境"}], {"triggered": True, "recovered": True}

    monkeypatch.setattr("recovery_runner.run_pipeline_recovery", _fake_recovery)
    out2 = sp.postprocess(req, run, hooks)
    assert out2.result_payload["operators"]["pushed_down"] == ["firecrawl"], out2.result_payload["operators"]


def test_dispatch_appends_intitle_terms_for_non_intitle_engines():
    """不支持 intitle 原生下推的引擎（如 wechat_mp/arxiv）必须收到 intitle 核心词，防止检索词被剥空。"""
    import time
    import engine_dispatch as ed

    seen: dict[str, str] = {}

    def _fake_engine_search(q, eng, **kw):
        seen[eng] = q
        return [{"title": "固态电池最新进展", "url": "https://mp.weixin.qq.com/s/1", "snippet": "test"}]

    class _DummyCache:
        def get_engine(self, *a, **kw): return None
        def set_engine(self, *a, **kw): pass

    ed.run_dispatch(
        engines=["wechat_mp", "keenable"],
        query="公众号",
        retrieval_query="公众号",
        decision={"domain": "wechat_search", "operators": {"intitles": ["固态电池"]}},
        parallel=False,
        domain="wechat_search",
        mode="fast",
        depth="fast",
        max_results=5,
        timeout=5,
        net_timeout=5.0,
        since_iso=None,
        until_iso=None,
        skip_cache=True,
        cache=_DummyCache(),
        breaker=None,
        t0=time.time(),
        quota_batch=type("Q", (), {"add": lambda *a, **kw: None, "record": lambda *a, **kw: None})(),
        note_quota_exhausted=lambda *a, **kw: None,
        engine_search=_fake_engine_search,
        missing_env_for=lambda e: [],
        classify_outcome=ed.classify_engine_outcome,
        get_execution_config_fn=lambda: {"retry_count": 0},
        get_engines_fn=lambda: {},
        per_engine_budget_s=5.0,
        fast_budget_s=5.0,
        auto_budget_s=5.0,
        primary_grace_s=0.0,
    )
    assert "固态电池" in seen["wechat_mp"], seen
    assert seen["keenable"] == "公众号", seen


def test_or_chained_intitle_inurl_lang_leave_no_orphan_or():
    """同族 OR 连写（intitle:a OR intitle:b / inurl / lang）整段剥离，不得把 OR 留成检索词。

    回退验证：去掉解析前的 _OPERATOR_OR_CHAIN_RE 折叠后，前三条 clean 都带 "OR"，
    纯操作符查询的 clean 只剩 "OR"（fallback 不再触发，上游会去搜字面词 OR）。
    """
    from query_operators import fallback_query_from_operators, parse_query_operators, serialize_query_operators

    cases = [
        ("固态电池 intitle:a OR intitle:b", "固态电池", "intitles", ["a", "b"]),
        ("固态电池 inurl:docs OR inurl:api", "固态电池", "inurls", ["docs", "api"]),
        ("solid state lang:zh OR lang:en", "solid state", "langs", ["zh", "en"]),
        ('kubernetes intitle:"release notes" OR intitle:changelog', "kubernetes", "intitles", ["release notes", "changelog"]),
    ]
    for query, want_clean, key, want_vals in cases:
        clean, ops = parse_query_operators(query)
        assert clean == want_clean, (query, clean)
        assert ops[key] == want_vals, (query, ops[key])
        _c, rt = parse_query_operators(f"{clean} {serialize_query_operators(ops)}")
        assert rt[key] == want_vals, (query, rt[key])

    clean, ops = parse_query_operators("intitle:Transformer OR intitle:Attention filetype:pdf")
    assert clean == "", clean
    assert ops["intitles"] == ["Transformer", "Attention"]
    assert fallback_query_from_operators(ops) == "Transformer Attention"


def test_post_filtered_only_false_when_any_dimension_unenforced():
    """有维度未生效（not_enforced）时不得同时声称 post_filtered_only（契约见 agent schema / usage.md）。"""
    from query_operators import describe_operators

    desc = describe_operators({"sites": ["gov.cn"], "langs": ["zh"]}, engines=["anysearch"])
    assert desc["post_filtered_only"] is False and desc["not_enforced"] == ["lang"], desc
    both = describe_operators({"filetypes": ["pdf"], "country": "US"}, engines=["anysearch"])
    assert both["post_filtered_only"] is False and both["not_enforced"] == ["country"], both
    pure = describe_operators({"filetypes": ["pdf"]}, engines=["anysearch"])
    assert pure["post_filtered_only"] is True and "not_enforced" not in pure, pure


def test_or_chain_collapsed_across_families_and_for_left_out_families():
    """「操作符 OR 操作符」无论同族、跨族还是哪一族，OR 都不得漏成检索词。

    缺陷：OR 尾巴曾由 5 个家族正则各带一份 ``\\s+OR(?=同族:)`` 分支吃掉，漏了
    -site / after / country 三族；跨族连接（site:a OR filetype:pdf）更是全部把 OR 漏进
    clean，作为高频英文停词污染召回，而 dropped 回显里 OR 又只粘在其中一族上。
    回退验证：去掉解析前的 _OPERATOR_OR_CHAIN_RE 折叠后，下列每条 clean 都带 "OR"。
    """
    from query_operators import parse_query_operators

    cases = [
        ("site:a.com OR filetype:pdf k8s", "k8s", "sites", ["a.com"]),
        ("filetype:pdf OR site:a.com q", "q", "filetypes", ["pdf"]),
        ("lang:zh OR site:a.com x", "x", "langs", ["zh"]),
        ("intitle:a OR lang:en x", "x", "intitles", ["a"]),
        ("site:a.com OR -site:b.com x", "x", "exclude_sites", ["b.com"]),
        ("-site:a.com OR -site:b.com x", "x", "exclude_sites", ["a.com", "b.com"]),
        ("after:2025-01-01 OR after:2026-01-01 news", "news", "after", "2026-01-01"),
        ("country:us OR country:jp jobs", "jobs", "country", "JP"),
        ("region:us OR region:jp jobs", "jobs", "country", "JP"),
    ]
    for query, want_clean, key, want in cases:
        clean, ops = parse_query_operators(query)
        assert clean == want_clean, (query, clean)
        assert ops[key] == want, (query, key, ops[key])
        assert not any(" OR" in d or d.endswith("OR") for d in ops["dropped"]), (query, ops["dropped"])

    # OR 两侧不都是操作符时是检索词层面的 OR，不折叠
    assert parse_query_operators("apple OR site:x.com")[0] == "apple OR"
    assert parse_query_operators("site:x.com OR apple")[0] == "OR apple"


def test_country_directive_is_case_insensitive():
    """country:/region: 与其余操作符同口径忽略大小写，否则整条指令沦为检索词。

    回退验证：去掉 _COUNTRY_RE 的 re.I 后，三条 clean 都原样带回复令。
    """
    from query_operators import parse_query_operators

    for query, want in (("Country:us jobs", "US"), ("COUNTRY:us jobs", "US"), ("Region:jp anime", "JP")):
        clean, ops = parse_query_operators(query)
        assert clean == ("jobs" if want == "US" else "anime"), (query, clean)
        assert ops["country"] == want, (query, ops)


def test_operator_date_chinese_form_normalized_and_rejected_whole():
    """中文年月日是承诺形态的同义写法：归一后接受；非法时整条拒绝、不截前缀、不留残词。

    缺陷：_DATE_RE 曾不认「年月日」字符，`after:2026年8月1日` 被截成合法的 `after:2026`
    静默放宽到整年，`年8月1日` 作为检索词参与召回与缓存键，invalid 为空、用户毫无提示。
    回退验证：_DATE_RE 去掉 年月日时分秒 字符类后，前四条 after/before 全变成 "2026" 且 clean 带残词。
    """
    from query_operators import parse_query_operators

    accepted = [
        ("after:2026年8月1日 新闻", "新闻", "after", "2026-08-01"),
        ("after:2026年8月 新闻", "新闻", "after", "2026-08"),
        ("python after:2026年", "python", "after", "2026"),
        ("before:2026年12月31日 新闻", "新闻", "before", "2026-12-31"),
    ]
    for query, want_clean, key, want in accepted:
        clean, ops = parse_query_operators(query)
        assert clean == want_clean, (query, clean)
        assert ops[key] == want, (query, ops[key])
        assert not ops["invalid"], (query, ops)
    for bad in ("after:2026年13月", "after:2026年8月1日10时"):
        clean, ops = parse_query_operators(f"{bad} 新闻")
        assert clean == "新闻", (bad, clean)
        assert ops["after"] is None and ops["invalid"] == [bad], (bad, ops)


def test_orphan_punctuation_after_stripped_operator():
    """操作符剥离后紧贴其后的句读一并清掉；以 ASCII 句读开头的检索词（.NET）不误删。

    缺陷：孤立句读清理只认 `[,、]` 且要求后随空白，`site:a.com。` 的句号、
    `site:a.com，关键词`（中文无空格）的全角逗号都留在 clean 里。
    回退验证：把 _ORPHAN_PUNCT_RE 换回旧的 `[,、](?=\\s|$)` 后，前三条 clean 带句读。
    """
    from query_operators import parse_query_operators

    for query, want_clean in (
        ("site:a.com。 x", "x"),
        ("lang:zh。 报告", "报告"),
        ("site:a.com，关键词", "关键词"),
        ("site:a.com, filetype:pdf 报告", "报告"),
        ("site:github.com .NET core 依赖注入", ".NET core 依赖注入"),
    ):
        clean, _ops = parse_query_operators(query)
        assert clean == want_clean, (query, clean)


def test_attach_scope_idempotence_by_parsed_operators_not_substring():
    """作用域附加按解析后的操作符集合判幂等，子查询含同族近似值时入口约束不得丢。

    缺陷：曾用 `suffix in query` 裸子串判「已存在」，`-site:a.com` 与 `site:a.com.cn`
    都含子串 `site:a.com`，于是入口的 `site:a.com` 整条跳过、研究子查询漂出域外。
    回退验证：恢复子串捷径后，前两条原样返回、约束丢失。
    """
    from query_operators import attach_scope_to_query, parse_query_operators

    lost = [("topic -site:a.com", "site:a.com"), ("topic site:a.com.cn", "site:a.com")]
    for query, suffix in lost:
        merged = attach_scope_to_query(query, suffix)
        assert "a.com" in parse_query_operators(merged)[1]["sites"], (query, merged)
    kept = [
        ("topic site:a.com", "site:a.com"),
        ("topic site:gov.cn site:stats.gov.cn", "site:gov.cn"),
        ("topic after:2025", "after:2025 lang:en"),
    ]
    for query, suffix in kept:
        merged = attach_scope_to_query(query, suffix)
        _c, ops = parse_query_operators(merged)
        _sc, want = parse_query_operators(suffix)
        for key in ("sites", "exclude_sites", "filetypes", "intitles", "inurls", "langs"):
            assert set(want[key]) <= set(ops[key]), (query, key, merged)
        assert attach_scope_to_query(merged, suffix) == merged, (query, "不幂等", merged)
