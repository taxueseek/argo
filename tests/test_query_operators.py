#!/usr/bin/env python3
"""test_query_operators.py — 查询操作符契约层的回归锁（离线）。

借鉴 DeepSeek Search 的操作符透传语义（api-docs.deepseek.com/zh-cn/guides/
search），落地为 Argo 的解析层：Google 风格查询里的指令从路由与检索两侧
剥掉，结构化进 operators（v1 消费：langs→路由语言覆盖、after/before→时间
窗兜底、exclude_terms→融合后过滤；sites 记入可观测，按引擎下推是后续增量）。

本文件锁三层：
  1. 解析器：八类操作符、多站点 OR、词内连字符、裸 OR 不误伤、无操作符零改动；
  2. 路由隔离：site: 不再把路由锁死进错误域（实测前 `DeepSeek site:github.com`
     → code_search，应为 ai_model）；
  3. prepare 汇合：-词的排除项并入 query_understanding 的 exclude_terms。

运行：
    python3 -m pytest tests/test_query_operators.py -v
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from query_operators import parse_query_operators, filter_results_by_sites, operator_cache_suffix  # noqa: E402


class TestParser(unittest.TestCase):
    """八类操作符的解析契约。"""

    def test_site_positive(self):
        clean, ops = parse_query_operators("DeepSeek site:github.com")
        self.assertEqual(clean, "DeepSeek")
        self.assertEqual(ops["sites"], ["github.com"])

    def test_site_exclude(self):
        clean, ops = parse_query_operators("DeepSeek -site:example.com")
        self.assertEqual(clean, "DeepSeek")
        self.assertEqual(ops["exclude_sites"], ["example.com"])

    def test_multi_site_or_connector_consumed(self):
        clean, ops = parse_query_operators(
            "DeepSeek site:github.com OR site:huggingface.co lang:zh after:2025")
        self.assertEqual(clean, "DeepSeek")
        self.assertEqual(ops["sites"], ["github.com", "huggingface.co"])
        self.assertEqual(ops["langs"], ["zh"])
        self.assertEqual(ops["after"], "2025")

    def test_site_full_url_path_and_port_normalized(self):
        clean, ops = parse_query_operators(
            "issues site:https://github.com:443/microsoft/vscode?q=is:issue"
        )
        self.assertEqual(clean, "issues")
        self.assertEqual(ops["sites"], ["github.com/microsoft/vscode"])

    def test_exclude_site_full_url_normalized(self):
        clean, ops = parse_query_operators(
            "python -site:https://www.reddit.com/r/Python/"
        )
        self.assertEqual(clean, "python")
        self.assertEqual(ops["exclude_sites"], ["www.reddit.com/r/Python"])

    def test_exclude_term_with_inner_hyphen(self):
        clean, ops = parse_query_operators("GPT-4o -gpt-3")
        self.assertEqual(clean, "GPT-4o")
        self.assertEqual(ops["exclude_terms"], ["gpt-3"])

    def test_exclude_phrase(self):
        clean, ops = parse_query_operators('DeepSeek -"release notes"')
        self.assertEqual(clean, "DeepSeek")
        self.assertEqual(ops["exclude_terms"], ["release notes"])

    def test_exact_phrase_stays_in_clean(self):
        """「"短语"」是意图本体不是指令——留在 clean_query 供 phrase_filter。"""
        clean, ops = parse_query_operators('DeepSeek "精确短语"')
        self.assertEqual(clean, 'DeepSeek "精确短语"')
        self.assertEqual(ops["exclude_terms"], [])

    def test_lang_multi(self):
        clean, ops = parse_query_operators("模型 lang:zh,en")
        self.assertEqual(clean, "模型")
        self.assertEqual(ops["langs"], ["zh", "en"])

    def test_date_window(self):
        clean, ops = parse_query_operators("茅台 after:2026-01-01 before:2026-06-01")
        self.assertEqual(clean, "茅台")
        self.assertEqual(ops["after"], "2026-01-01")
        self.assertEqual(ops["before"], "2026-06-01")

    def test_date_year_only(self):
        _, ops = parse_query_operators("模型 after:2025")
        self.assertEqual(ops["after"], "2025")

    def test_no_operator_untouched(self):
        q = "普通查询无操作符"
        clean, ops = parse_query_operators(q)
        self.assertEqual(clean, q)
        self.assertFalse(any([ops["sites"], ops["exclude_sites"],
                              ops["exclude_terms"], ops["langs"],
                              ops["after"], ops["before"], ops["dropped"]]))

    def test_bare_or_preserved(self):
        """查询自身的布尔 OR（非站点连接词）必须原样保留。"""
        clean, _ = parse_query_operators("Rust OR Go 后端选型")
        self.assertEqual(clean, "Rust OR Go 后端选型")

    def test_spaced_dash_not_exclusion(self):
        """空格-空格是分隔符不是排除号（Google 语义只认紧贴的 -）。"""
        clean, ops = parse_query_operators("python - django tutorial")
        self.assertEqual(clean, "python - django tutorial")
        self.assertEqual(ops["exclude_terms"], [])

    def test_empty_and_garbage(self):
        self.assertEqual(parse_query_operators(""), ("", parse_query_operators("")[1]))
        clean, ops = parse_query_operators("!!!")
        self.assertEqual(clean, "!!!")
        self.assertEqual(ops["dropped"], [])


class TestRoutingIsolation(unittest.TestCase):
    """site: 不再把路由锁死进错误域（解析层存在的理由）。"""

    def test_site_does_not_hijack_domain(self):
        from route import route_query
        hijacked = route_query("DeepSeek site:github.com", mode="auto").get("domain")
        clean_side = route_query("DeepSeek", mode="auto").get("domain")
        self.assertEqual(hijacked, "code_search",
                         "对照组：site: 形态今天以前确实锁进 code_search")
        self.assertEqual(clean_side, "ai_model",
                         "剥掉 site: 后应回自然域（ai_model）")
        self.assertNotEqual(hijacked, clean_side)

    def test_lang_override_changes_combo(self):
        from route import route_query
        d = route_query("茅台 股价 行情", mode="auto", lang_override=["ja"])
        feats = d.get("features") or {}
        self.assertEqual(feats.get("primary_lang"), "ja")
        # ja 覆盖应换到 ja 友好组合（hatena 等在列）
        self.assertIn("hatena_bookmark", d.get("engines_combo") or [])

    def test_lang_override_bypasses_route_cache(self):
        """lang_override 改变决策本身，不能与无覆盖查询共享缓存键。"""
        from route import route_query_cached
        d = route_query_cached("茅台 股价 行情", mode="auto", lang_override=["en"])
        self.assertNotEqual(d.get("route_cached"), True,
                            "带 lang_override 的决策不得来自磁盘缓存")


class TestPrepareMergesExcludeTerms(unittest.TestCase):
    """prepare 把 -词的排除项并入 query_understanding 的通道。"""

    def test_operator_exclude_merged(self):
        from search_entry import prepare
        from cache import SearchCache
        cache = SearchCache(db_path=":memory:")
        decision = {
            "domain": "general", "engine": "auto",
            "engines_combo": ["anysearch"], "parallel": False,
            "operators": {"exclude_terms": ["广告", "推广"]},
        }
        prepared = prepare("贵州茅台 股价 -广告", decision, 5, 8, "balanced",
                           cache, skip_cache=True,
                           hooks=__import__("search_entry")._SearchHooks(
                               engine_search=lambda *a, **k: [],
                               available_engines=lambda: ["anysearch"],
                               get_cost_factor=lambda e: 1.0,
                               get_engines=lambda **k: {"anysearch": {}},
                               get_execution_config=lambda: {},
                               missing_env_for=lambda e: [],
                               classify_outcome=lambda *a, **k: {},
                               note_quota_exhausted=lambda *a, **k: None,
                               per_engine_budget_s=8.0, fast_budget_s=6.0,
                               auto_budget_s=10.0, deep_budget_s=15.0,
                               primary_grace_s=1.0, straggler_grace_s=0.5,
                               serial_stagger_s=0.25))
        from search_entry import _SearchRequest  # noqa: F401
        # prepare 的 exclude_terms 落在请求对象上（noise 过滤的输入）
        req = prepared.req if hasattr(prepared, "req") else prepared
        excl = list(getattr(req, "exclude_terms", None) or [])
        for t in ("广告", "推广"):
            self.assertIn(t, excl, f"操作符排除词 {t} 应并入 exclude_terms")


class TestSiteFilter(unittest.TestCase):
    """site:/-site: 后置过滤（2026-10-17 落地执行，不再只记录）。"""

    _RESULTS = [
        {"title": "gh", "url": "https://github.com/a"},
        {"title": "gist", "url": "https://gist.github.com/b"},
        {"title": "other", "url": "https://models.dev/c"},
        {"title": "card", "url": ""},
    ]

    def test_include_matches_domain_and_subdomain(self):
        kept, dropped = filter_results_by_sites(
            self._RESULTS, ["github.com"], [])
        self.assertEqual([r["title"] for r in kept], ["gh", "gist", "card"])
        self.assertEqual(dropped, 1)

    def test_include_path_only_keeps_path_prefix(self):
        results = [
            {"title": "issues", "url": "https://github.com/microsoft/vscode/issues/1"},
            {"title": "other_repo", "url": "https://github.com/other/repo"},
            {"title": "prefix_lookalike", "url": "https://github.com/microsoft/vscode-extra"},
        ]
        kept, dropped = filter_results_by_sites(
            results, ["github.com/microsoft/vscode"], []
        )
        self.assertEqual([r["title"] for r in kept], ["issues"])
        self.assertEqual(dropped, 2)

    def test_exclude_path_only_keeps_same_host_other_paths(self):
        results = [
            {"title": "issues", "url": "https://github.com/microsoft/vscode/issues"},
            {"title": "docs", "url": "https://github.com/microsoft/vscode-docs"},
        ]
        kept, dropped = filter_results_by_sites(
            results, [], ["github.com/microsoft/vscode"]
        )
        self.assertEqual([r["title"] for r in kept], ["docs"])
        self.assertEqual(dropped, 1)

    def test_exclude_removes_matching_host(self):
        kept, dropped = filter_results_by_sites(
            self._RESULTS, [], ["github.com"])
        self.assertEqual([r["title"] for r in kept], ["other", "card"])
        self.assertEqual(dropped, 2)

    def test_include_and_exclude_combined(self):
        kept, dropped = filter_results_by_sites(
            self._RESULTS, ["github.com"], ["gist.github.com"])
        self.assertEqual([r["title"] for r in kept], ["gh", "card"])
        self.assertEqual(dropped, 2)

    def test_no_operators_is_noop(self):
        kept, dropped = filter_results_by_sites(self._RESULTS, None, None)
        self.assertIs(kept, self._RESULTS)
        self.assertEqual(dropped, 0)


class TestOperatorCacheSuffix(unittest.TestCase):
    """操作符必须进缓存键，否则受限查询与无约束查询互串。"""

    def test_no_operators_is_empty(self):
        self.assertEqual(operator_cache_suffix(None), "")
        self.assertEqual(operator_cache_suffix({}), "")

    def test_site_and_exclusion_are_partitioned(self):
        _, ops = parse_query_operators("python -site:realpython.com")
        suffix = operator_cache_suffix(ops)
        self.assertIn("xsite=realpython.com", suffix)
        self.assertNotEqual(suffix, operator_cache_suffix({}))

    def test_site_path_is_part_of_cache_key(self):
        _, first = parse_query_operators("issues site:github.com/microsoft/vscode")
        _, second = parse_query_operators("issues site:github.com/other/repo")
        self.assertNotEqual(
            operator_cache_suffix(first), operator_cache_suffix(second)
        )
        self.assertIn("github.com/microsoft/vscode", operator_cache_suffix(first))

    def test_exclude_terms_and_langs(self):
        _, ops = parse_query_operators("AI -广告 lang:zh,en")
        suffix = operator_cache_suffix(ops)
        self.assertIn("not=广告", suffix)
        self.assertIn("lang=zh,en", suffix)

    def test_after_before_not_duplicated(self):
        _, ops = parse_query_operators("AI after:2026")
        self.assertEqual(operator_cache_suffix(ops), "",
                         "时间窗由 since/until 维度负责，不重复进后缀")

    def test_country_is_partitioned(self):
        _, ops = parse_query_operators("solar policy country:de")
        self.assertIn("cc=DE", operator_cache_suffix(ops))


class TestCountryAndProviderPushdown(unittest.TestCase):
    """country:/region: 指令与四大高质引擎原生参数下推契约。"""

    def test_country_directive_parsing_and_invalid_stripped(self):
        clean, ops = parse_query_operators("solar subsidies country:de")
        self.assertEqual(clean, "solar subsidies")
        self.assertEqual(ops["country"], "DE")

        clean2, ops2 = parse_query_operators("fed rate region:united states")
        self.assertEqual(clean2, "fed rate")
        self.assertEqual(ops2["country"], "US")

        clean3, ops3 = parse_query_operators("test country:marsland")
        self.assertEqual(clean3, "test")
        self.assertIsNone(ops3["country"])
        self.assertTrue(any("country:marsland" in d for d in ops3["dropped"]))

    def test_compile_provider_params_all_four(self):
        from query_operators import (
            compile_provider_params,
            format_exa_notices,
            is_evergreen_tech_query,
        )
        ops = {
            "sites": ["arxiv.org"],
            "exclude_sites": ["medium.com"],
            "langs": ["en"],
            "country": "US",
        }
        exa = compile_provider_params(
            "exa", "transformer benchmark paper",
            operators=ops, since="2026-01-01", until="2026-06-01",
        )
        self.assertEqual(exa["category"], "publication")
        self.assertEqual(exa["includeDomains"], ["arxiv.org"])
        self.assertEqual(exa["excludeDomains"], ["medium.com"])
        self.assertEqual(exa["startPublishedDate"], "2026-01-01T00:00:00.000Z")
        self.assertEqual(exa["endPublishedDate"], "2026-06-01T23:59:59.999Z")
        # userLocation 是用户地理位置（本地化偏置），不是国家硬过滤，不应冒充 country 下推
        self.assertNotIn("userLocation", exa)

        tavily = compile_provider_params(
            "tavily", "NVDA earnings revenue",
            operators={"sites": ["sec.gov"], "country": "US"},
            since="2026-01-01",
        )
        self.assertEqual(tavily["topic"], "finance")
        self.assertEqual(tavily["include_domains"], ["sec.gov"])
        self.assertEqual(tavily["start_date"], "2026-01-01")
        self.assertEqual(tavily["country"], "united states")

        parallel = compile_provider_params(
            "parallel", "Rust async runtime",
            operators={"sites": ["github.com"], "exclude_sites": ["spam.io"]},
            since="2026-02-01", until="2026-05-01",
        )
        self.assertEqual(parallel["source_policy"], {
            "include_domains": ["github.com"],
            "exclude_domains": ["spam.io"],
            "after_date": "2026-02-01",
            "before_date": "2026-05-01",
        })

        you = compile_provider_params(
            "you", "React docs",
            operators={"sites": ["react.dev"], "country": "GB", "langs": ["en"]},
        )
        self.assertEqual(you["boost_domains"], ["react.dev"])
        self.assertEqual(you["country"], "GB")
        self.assertEqual(you["language"], "en")

        self.assertTrue(is_evergreen_tech_query("latest React docs typescript"))
        self.assertFalse(is_evergreen_tech_query("今日 突发 新闻"))
        self.assertEqual(
            format_exa_notices([{"message": "Relaxed site filter"}, "Relaxed site filter"]),
            "Exa: Relaxed site filter",
        )

    def test_lang_pushdown_tavily_native_and_exa_no_contract_invention(self):
        """lang 剥离后必须真的下发：tavily 有原生 language（官方文档定案），
        exa 无语言参数——不下发也不编造契约（2026-11-21 审计）。"""
        from query_operators import compile_provider_params

        tavily = compile_provider_params(
            "tavily", "NVDA earnings revenue",
            operators={"langs": ["zh-cn"]},
        )
        self.assertEqual(tavily["language"], "zh-cn")

        exa = compile_provider_params(
            "exa", "transformer benchmark paper",
            operators={"langs": ["en"]},
        )
        self.assertNotIn("language", exa)
        self.assertNotIn("userLanguage", exa)

    def test_keenable_site_pushdown_is_single_valued(self):
        """Keenable 的 site 是单值原生参数；多站点必须留 query 内 OR，不能塞列表。

        此前 site: 被剥离后没有下推目标，平台限定查询 5/5 全空（2026-12-24）。
        """
        from query_operators import compile_provider_params

        ops = {
            "sites": ["x.com"],
            "exclude_sites": ["pinterest.com"],
            "exclude_terms": [],
            "langs": [],
            "country": None,
            "after": "2026-12-01",
            "before": "2026-12-31",
            "dropped": [],
        }
        for engine in ("keenable", "keenable_free"):
            out = compile_provider_params(engine, "OpenAI agents", operators=ops)
            self.assertEqual(out["site"], "x.com", engine)
            self.assertEqual(out["exclude_domains"], ["pinterest.com"], engine)
            self.assertEqual(out["published_after"], "2026-12-01", engine)
            self.assertEqual(out["published_before"], "2026-12-31", engine)

        multi = compile_provider_params(
            "keenable", "Kubernetes",
            operators={"sites": ["kubernetes.io", "github.com"]},
        )
        # 多站点：不能只取第一个（其余站点会静默丢失），必须写进 query 的 OR 运算符
        self.assertNotIn("site", multi)
        self.assertIn("site:kubernetes.io OR site:github.com", multi["query"])
        self.assertTrue(multi["query"].startswith("Kubernetes "))

        self.assertEqual(
            compile_provider_params("keenable", "no operators", operators={}), {}
        )

    def test_site_paths_are_native_for_keenable_but_domains_for_others(self):
        from query_operators import compile_provider_params

        keenable = compile_provider_params(
            "keenable_free",
            "issues",
            operators={"sites": ["https://github.com/microsoft/vscode"]},
        )
        self.assertEqual(keenable["site"], "github.com/microsoft/vscode")

        tavily = compile_provider_params(
            "tavily",
            "issues",
            operators={"sites": ["github.com/microsoft/vscode"]},
        )
        self.assertEqual(tavily["include_domains"], ["github.com"])

        path_excluded = compile_provider_params(
            "keenable",
            "python",
            operators={
                "sites": ["github.com/microsoft/vscode"],
                "exclude_sites": ["reddit.com/r/learnpython"],
            },
        )
        self.assertNotIn("site", path_excluded)
        self.assertIn("site:github.com/microsoft/vscode", path_excluded["query"])
        self.assertIn("-site:reddit.com/r/learnpython", path_excluded["query"])
        self.assertNotIn("exclude_domains", path_excluded)

        host_excluded = compile_provider_params(
            "keenable",
            "python",
            operators={"exclude_sites": ["spam.example.com"]},
        )
        self.assertEqual(host_excluded["exclude_domains"], ["spam.example.com"])

    def test_keenable_empty_query_does_not_emit_operator_only_query(self):
        """无检索词时不拼纯 -site:/多站点 query，避免上游 400 或退化成搜站点名。"""
        from query_operators import compile_provider_params

        only_path_excl = compile_provider_params(
            "keenable_free", "  ",
            operators={"exclude_sites": ["un.org/press"]},
        )
        self.assertNotIn("query", only_path_excl)

        only_multi_site = compile_provider_params(
            "keenable", "",
            operators={"sites": ["a.example", "b.example"]},
        )
        self.assertNotIn("query", only_multi_site)

    def test_comma_and_uppercase_site_expand_to_multiple_sites(self):
        from query_operators import compile_provider_params, parse_query_operators

        clean, ops = parse_query_operators("release site:kubernetes.io,github.com")
        self.assertEqual(clean, "release")
        self.assertEqual(ops["sites"], ["kubernetes.io", "github.com"])
        params = compile_provider_params("keenable_free", clean, operators=ops)
        # 逗号多站点不能塞进单值 site 参数，必须走多站点 OR 查询
        self.assertNotIn("site", params)
        self.assertIn("site:kubernetes.io OR site:github.com", params["query"])

        clean_up, ops_up = parse_query_operators("paper SITE:arxiv.org -SITE:spam.com")
        self.assertEqual(clean_up, "paper")
        self.assertEqual(ops_up["sites"], ["arxiv.org"])
        self.assertEqual(ops_up["exclude_sites"], ["spam.com"])

    def test_duplicate_sites_dedupe_to_single_site_param(self):
        """重复站点（含大小写与逗号）必须去重，避免把单站膨胀成 (site:a OR site:a)。"""
        from query_operators import (
            PUSHED_OPERATOR_KEYS,
            compile_provider_params,
            operator_cache_suffix,
            parse_query_operators,
        )

        clean, ops = parse_query_operators("mcp site:github.com OR site:GITHUB.COM")
        self.assertEqual(clean, "mcp")
        self.assertEqual(ops["sites"], ["github.com"])
        self.assertEqual(
            compile_provider_params("keenable_free", clean, operators=ops),
            {"site": "github.com"},
        )
        _, ops_comma = parse_query_operators("mcp site:github.com,GitHub.com -site:a.com,A.com")
        self.assertEqual(ops_comma["sites"], ["github.com"])
        self.assertEqual(ops_comma["exclude_sites"], ["a.com"])
        self.assertEqual(
            operator_cache_suffix(ops),
            operator_cache_suffix({"sites": ["github.com"]}),
        )
        # 直接传入含重复项的 operators 也应幂等收口
        direct = compile_provider_params(
            "keenable", "mcp",
            operators={"sites": ["github.com", "GITHUB.COM"]},
        )
        self.assertEqual(direct, {"site": "github.com"})
        # 恢复链与主调度共用 PUSHED_OPERATOR_KEYS，必须包含 after/before
        self.assertIn("after", PUSHED_OPERATOR_KEYS)
        self.assertIn("before", PUSHED_OPERATOR_KEYS)

    def test_keenable_unknown_engines_get_no_params(self):
        """未声明映射的引擎必须返回空 dict：统一调用点不能误注入他源参数。"""
        from query_operators import compile_provider_params

        self.assertEqual(
            compile_provider_params(
                "anysearch", "OpenAI",
                operators={"sites": ["x.com"], "after": "2026-12-01"},
            ),
            {},
        )


if __name__ == "__main__":
    unittest.main()
