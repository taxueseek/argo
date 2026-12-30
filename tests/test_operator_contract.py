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
    assert soft["pushed_down"] == [] and soft["post_filtered_only"] is True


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
    assert exa["includeText"] == ["benchmark"]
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
