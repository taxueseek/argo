#!/usr/bin/env python3
"""test_code_search.py — 代码搜索门面与引擎参数透传的离线回归。

覆盖：
  1. 步骤一：AnySearch sub_domain_params / read_id、grep.app 过滤与正则、
     MCP 通用适配器 optional_arguments 与 language 数组化、--engine-param 透传
     与缓存键隔离；
  2. 步骤二：argo code 三模式映射、规范过滤校验、补位约束守恒、托管二跳、
     错误诚实上报、CLI 校验与 MCP argo_code handler。
全程打桩引擎调用与网络读取，零网络。
"""
from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import code_cli  # noqa: E402
import code_search  # noqa: E402
import engines_builders_batch12 as ebb12  # noqa: E402
import engines_builders_tech as ebt  # noqa: E402
import engines_mcp  # noqa: E402
import mcp_handlers  # noqa: E402
import search as S  # noqa: E402
import search_cli  # noqa: E402


class TestCodeSearchFilters(unittest.TestCase):
    def test_snippet_filters_map_to_native_params(self):
        f = code_search._normalize_filters("snippet", repo="pallets/flask", lang="Python", path="src/", library=None, regex=True)
        self.assertEqual(f, {"repo": "pallets/flask", "lang": "Python", "path": "src/", "regex": True})
        p = code_search._anysearch_params("snippet", f)
        self.assertEqual(p, {"repo": "pallets/flask", "lang": "Python", "path": "src/", "regex": True})
        self.assertEqual(code_search._grep_params(f), {"repo": "pallets/flask", "path": "src/", "language": "Python", "useRegexp": True})

    def test_qa_doc_scope_maps_to_library(self):
        for mode in ("qa", "doc"):
            f = code_search._normalize_filters(mode, repo="pallets/flask", lang=None, path=None, library=None, regex=False)
            self.assertEqual(f, {"library": "pallets/flask"})
            self.assertEqual(code_search._anysearch_params(mode, f), {"library": "pallets/flask"})
            f2 = code_search._normalize_filters(mode, repo=None, lang=None, path=None, library="flask", regex=False)
            self.assertEqual(code_search._anysearch_params(mode, f2), {"library": "flask"})

    def test_invalid_filter_combinations_fail_fast(self):
        bad = (
            ("qa", {"lang": "Python"}),
            ("doc", {"path": "src/"}),
            ("doc", {"regex": True}),
            ("qa", {"repo": "a/b", "library": "a/b"}),
            ("snippet", {"library": "flask"}),
        )
        for mode, kw in bad:
            with self.subTest(mode=mode, kw=kw):
                with self.assertRaises(ValueError):
                    code_search._normalize_filters(mode, repo=kw.get("repo"), lang=kw.get("lang"),
                                                   path=kw.get("path"), library=kw.get("library"),
                                                   regex=bool(kw.get("regex", False)))

    def test_precision_and_read_id_are_exclusive(self):
        self.assertEqual(code_search._anysearch_params("snippet", {"repo": "a/b"}, precision=True), {"repo": "a/b", "precision": True})
        self.assertEqual(code_search._anysearch_params("snippet", {"repo": "a/b"}, read_id="rid-1"), {"read_id": "rid-1"})


class TestCodeSearchFlow(unittest.TestCase):
    def test_mode_source_plan(self):
        with patch.object(code_search, "_github_has_token", lambda: False):
            qa = code_search._source_plan("qa", "err", {}, full=False)
            self.assertEqual([x[0] for x in qa], ["anysearch", "github", "stackoverflow"])
            self.assertEqual(qa[0][2]["sub_domain"], "code.qa")
            self.assertIn("is:issue", qa[1][1])
            self.assertIsNone(qa[0][2]["sub_domain_params"])
            qa_scoped = code_search._source_plan("qa", "err", {"library": "a/b"}, full=False)
            self.assertEqual([x[0] for x in qa_scoped], ["anysearch", "github"])
            self.assertEqual(qa_scoped[0][2]["sub_domain_params"], {"library": "a/b"})
            self.assertIn("repo:a/b", qa_scoped[1][1])
            doc = code_search._source_plan("doc", "docs", {}, full=False)
            self.assertEqual([x[0] for x in doc], ["anysearch", "mdn"])
            self.assertEqual(doc[0][2]["sub_domain"], "code.doc")
            doc_scoped = code_search._source_plan("doc", "docs", {"library": "a/b"}, full=False)
            self.assertEqual([x[0] for x in doc_scoped], ["anysearch"])
            snip = code_search._source_plan("snippet", "print(", {}, full=False)
            self.assertEqual([x[0] for x in snip], ["anysearch", "grep_app"])
            self.assertEqual(snip[0][2]["sub_domain"], "code.snippet")
        with patch.object(code_search, "_github_has_token", lambda: True):
            snip = code_search._source_plan("snippet", "print(", {"repo": "a/b", "lang": "Python"}, full=False)
            self.assertEqual([x[0] for x in snip], ["anysearch", "grep_app", "github"])
            self.assertIn("in:file", snip[2][1])
            self.assertIn("repo:a/b", snip[2][1])
            self.assertIn("language:Python", snip[2][1])

    def test_search_code_merges_conserves_filters_and_two_hop(self):
        calls: list[tuple[str, str, dict]] = []

        def fake(q, eng, n, timeout, **kw):
            calls.append((eng, q, kw))
            if eng == "anysearch" and kw.get("sub_domain_params", {}).get("read_id"):
                return [{"title": "x.py", "url": "https://github.com/a/b/blob/main/x.py", "snippet": "FULL CONTENT\nline2"}]
            if eng == "anysearch":
                return [{"title": "a/b / x.py", "url": "https://github.com/a/b/blob/main/x.py",
                         "snippet": "- // read_id: rid-1 // repo=github.com/a/b | lang=Python", "read_id": "rid-1"}]
            if eng == "grep_app":
                return [
                    {"title": "a/b: y.py", "url": "https://github.com/a/b/blob/main/y.py", "snippet": "print(1)", "repo": "a/b", "path": "y.py"},
                    {"title": "other/c: y.py", "url": "https://github.com/other/c/blob/main/y.py", "snippet": "print(2)", "repo": "other/c", "path": "y.py"},
                ]
            return []

        with patch.object(code_search, "_call_engine", fake), \
                patch.object(code_search, "_fetch_github_raw", lambda url, timeout: None), \
                patch.object(code_search, "_github_has_token", lambda: False):
            payload = code_search.search_code("snippet", "print(", repo="a/b", lang="Python", regex=True, full=True, n=3)
        self.assertEqual(payload["outcome"], "ok")
        self.assertEqual([r["source"] for r in payload["results"]], ["anysearch", "grep_app"])
        first = payload["results"][0]
        self.assertEqual(first["read_id"], "rid-1")
        self.assertEqual(first["full_content"], "FULL CONTENT\nline2")
        self.assertEqual(first["context_source"], "anysearch_read")
        self.assertEqual(payload["results"][1]["repo"], "a/b")
        self.assertEqual(payload["results"][1]["path"], "y.py")
        first_hop = [kw for eng, _q, kw in calls if eng == "anysearch" and "read_id" not in kw.get("sub_domain_params", {})]
        self.assertTrue(any(kw["sub_domain_params"].get("precision") is True for kw in first_hop))
        self.assertTrue(any(kw["sub_domain_params"].get("repo") == "a/b" and kw["sub_domain_params"].get("regex") is True for kw in first_hop))
        self.assertTrue(any(kw.get("engine_params", {}).get("useRegexp") is True for eng, _q, kw in calls if eng == "grep_app"))
        self.assertTrue(any(kw.get("sub_domain_params", {}).get("read_id") == "rid-1" for eng, _q, kw in calls if eng == "anysearch"))

    def test_github_raw_fallback_and_error_outcome(self):
        def fake(q, eng, n, timeout, **kw):
            if eng == "anysearch":
                return [{"title": "a/b / x.py", "url": "https://github.com/a/b/blob/main/x.py", "snippet": "print(1)"}]
            if eng == "grep_app":
                raise TimeoutError("slow")
            return []
        with patch.object(code_search, "_call_engine", fake), \
                patch.object(code_search, "_fetch_github_raw", lambda url, timeout: "RAW FILE"), \
                patch.object(code_search, "_github_has_token", lambda: False):
            payload = code_search.search_code("snippet", "print(", full=True, n=2)
        self.assertEqual(payload["outcome"], "partial")
        self.assertTrue(payload["results"][0]["full_content"] == "RAW FILE")
        self.assertEqual(payload["results"][0]["context_source"], "github_raw")
        self.assertTrue(any(e["engine"] == "grep_app" for e in payload["errors"]))

    def test_empty_outcome_is_honest(self):
        with patch.object(code_search, "_call_engine", lambda *a, **k: []), \
                patch.object(code_search, "_github_has_token", lambda: False):
            payload = code_search.search_code("doc", "nothing")
        self.assertEqual(payload["outcome"], "empty")
        self.assertEqual(payload["count"], 0)
        self.assertFalse(payload["truncated"])


class TestEngineAdapters(unittest.TestCase):
    def test_anysearch_passes_sub_domain_params_and_parses_read_id(self):
        captured: dict = {}
        markdown = (
            "## Search Results (1 results)\n\n"
            "### 1. a/b / x.py\n"
            "- **URL**: https://github.com/a/b/blob/main/x.py\n"
            "- // read_id: rid-1 // repo=github.com/a/b | lang=Python L1: print(1)\n"
        )

        class FakeClient:
            def __init__(self, **kw): pass
            def post(self, url, body=None, extra_headers=None):
                captured["body"] = body
                return {"status": 200, "text": json.dumps({"result": {"content": [{"text": markdown}]}})}

        with patch("http_client.HttpClient", FakeClient):
            eng = ebt._build_anysearch_engine({"timeout": 5})
            rows = eng("print(", n=3, domain="code", sub_domain="code.snippet",
                       engine_params={"repo": "a/b", "regex": "true", "precision": "true"})
        args = captured["body"]["params"]["arguments"]
        self.assertEqual(args["domain"], "code")
        self.assertEqual(args["sub_domain"], "code.snippet")
        self.assertEqual(args["sub_domain_params"], {"repo": "a/b", "regex": True, "precision": True})
        self.assertEqual(rows[0]["read_id"], "rid-1")
        self.assertEqual(rows[0]["source"], "anysearch")

    def test_anysearch_read_id_allows_long_content(self):
        long_body = "x" * 900
        markdown = (
            "## Search Results (1 results)\n\n"
            "### 1. file.py\n"
            "- **URL**: https://github.com/a/b/blob/main/file.py\n"
            f"- {long_body}\n"
        )

        class FakeClient:
            def __init__(self, **kw): pass
            def post(self, url, body=None, extra_headers=None):
                return {"status": 200, "text": json.dumps({"result": {"content": [{"text": markdown}]}})}

        with patch("http_client.HttpClient", FakeClient):
            eng = ebt._build_anysearch_engine({"timeout": 5})
            rows = eng("continue", n=1, domain="code", sub_domain="code.snippet", sub_domain_params={"read_id": "rid-1"})
        self.assertGreater(len(rows[0]["snippet"]), 500)

    def test_grep_app_arguments_mapping(self):
        args = ebb12._grep_app_arguments("print(", 3, {"repo": "a/b", "path": "src/", "language": "Python", "useRegexp": "true"})
        self.assertEqual(args, {"query": "print(", "perPage": 3, "repo": "a/b", "path": "src/", "language": ["Python"], "useRegexp": True})
        bare = ebb12._grep_app_arguments("print(", 2, None)
        self.assertEqual(bare, {"query": "print(", "perPage": 2})

    def test_mcp_optional_arguments_and_list_coercion(self):
        captured: dict = {}

        class FakeChannel:
            def __init__(self, *a, **kw): pass
            def handshake(self): pass
            def call_tool(self, tool, args):
                captured["tool"] = tool; captured["args"] = args
                text = "Repository: a/b\nPath: x.py\nURL: https://github.com/a/b/blob/main/x.py\n--- Snippet 1 (Line 1) ---\nprint(1)\n"
                return {"content": [{"type": "text", "text": text}]}

        spec = {
            "_name": "grepapp_demo", "transport": "http", "url": "https://example.invalid/mcp",
            "tool": "searchGitHub", "timeout": 5,
            "arguments": {"query": "{query}", "perPage": "{n}"},
            "optional_arguments": {"repo": "{repo}", "language": "{language}", "useRegexp": "{useRegexp}"},
            "list_arguments": ["language"],
            "output_map": {"mode": "text", "text_split": "\n(?=Repository: )", "item_title_regex": "Path: (.+)",
                           "item_url_regex": "URL: (\\S+)", "item_summary_regex": "(?s)--- Snippet 1 \\(Line \\d+\\) ---\\n(.*)"},
        }
        with patch.object(engines_mcp, "_HttpChannel", FakeChannel):
            eng = engines_mcp._build_mcp_engine(spec)
            rows = eng("print(", n=3, engine_params={"repo": "a/b", "language": "Python", "useRegexp": True})
        self.assertEqual(captured["tool"], "searchGitHub")
        self.assertEqual(captured["args"], {"query": "print(", "perPage": 3, "repo": "a/b", "language": ["Python"], "useRegexp": True})
        self.assertEqual(rows[0]["url"], "https://github.com/a/b/blob/main/x.py")
        # 不传可选参数时不得下发字面占位符
        with patch.object(engines_mcp, "_HttpChannel", FakeChannel):
            engines_mcp._build_mcp_engine(spec)("print(", n=2)
        self.assertEqual(captured["args"], {"query": "print(", "perPage": 2})


class TestPlumbingAndInterfaces(unittest.TestCase):
    def test_super_search_forwards_engine_params(self):
        calls: list[dict] = []
        orig = S.engine_search

        def fake(query, engine, **kwargs):
            calls.append({"engine": engine, **kwargs})
            return [{"title": "T", "url": "https://example.com/a", "source": engine}]
        try:
            S.engine_search = fake
            S.super_search("param probe", engine="anysearch", n=2, skip_cache=True, include_local=False,
                           engine_params={"repo": "a/b", "regex": "true"})
            self.assertEqual(calls[0].get("engine_params"), {"repo": "a/b", "regex": "true"})
            calls.clear()
            S.super_search("param probe 2", engine="anysearch", n=2, skip_cache=True, include_local=False)
            self.assertNotIn("engine_params", calls[0])
        finally:
            S.engine_search = orig

    def test_cache_key_isolates_engine_params(self):
        import cache_key_vdom
        a = cache_key_vdom.cache_key_vdom({"engine_params": {"repo": "a/b"}})
        b = cache_key_vdom.cache_key_vdom({"engine_params": {"repo": "c/d"}})
        self.assertNotEqual(a, b)
        self.assertEqual(a[0][0], "ep")
        self.assertEqual(cache_key_vdom.cache_key_vdom({"engine_params": None}), [])

    def test_cli_parse_engine_params(self):
        self.assertEqual(search_cli._parse_engine_params(["repo=a/b", "regex=true"]), {"repo": "a/b", "regex": "true"})
        for bad in (["noequals"], ["=v"], ["a=1", "a=2"]):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    search_cli._parse_engine_params(bad)

    def test_code_cli_forwards_and_validates(self):
        captured: dict = {}

        def fake_search(mode, query, **kw):
            captured.update({"mode": mode, "query": query, **kw})
            return {"query": query, "mode": mode, "count": 0, "results": [], "outcome": "empty", "truncated": False, "errors": []}

        buf = io.StringIO()
        with patch("code_search.search_code", fake_search), redirect_stdout(buf):
            rc = code_cli.main(["snippet", "print(", "--repo", "a/b", "--lang", "Python", "--regex", "--full", "--json", "-n", "2"])
        self.assertEqual(rc, 0)
        self.assertEqual(captured["mode"], "snippet")
        self.assertEqual(captured["repo"], "a/b")
        self.assertEqual(captured["lang"], "Python")
        self.assertTrue(captured["regex"])
        self.assertTrue(captured["full"])
        self.assertEqual(captured["n"], 2)
        self.assertEqual(json.loads(buf.getvalue())["outcome"], "empty")

        buf_err = io.StringIO()
        with redirect_stdout(buf_err):
            rc_err = code_cli.main(["qa", "x", "--lang", "Python", "--json"])
        self.assertEqual(rc_err, 2)
        self.assertEqual(json.loads(buf_err.getvalue())["outcome"], "error")

    def test_mcp_argo_code_handler(self):
        class FakeMod:
            def search_code(self, mode, query, **kw):
                return {"query": query, "mode": mode, "count": 1, "results": [{"title": "t", "url": "https://example.com", "snippet": "s", "source": "anysearch"}],
                        "outcome": "ok", "truncated": False, "errors": []}

        with patch.object(mcp_handlers, "_lazy_cached", lambda name: FakeMod()):
            resp = mcp_handlers.execute_tool("argo_code", {"mode": "snippet", "query": "print(", "repo": "a/b", "max_results": 2})
        self.assertFalse(resp.get("isError"))
        payload = json.loads(resp["content"][0]["text"])
        self.assertEqual(payload["mode"], "snippet")
        self.assertEqual(payload["count"], 1)

        class BadMod:
            def search_code(self, *a, **kw):
                raise ValueError("bad mode")

        with patch.object(mcp_handlers, "_lazy_cached", lambda name: BadMod()):
            resp_bad = mcp_handlers.execute_tool("argo_code", {"mode": "bogus", "query": "x"})
        self.assertTrue(resp_bad.get("isError"))
        err = json.loads(resp_bad["content"][0]["text"])["error"]
        self.assertEqual(err["code"], -32602)


class TestCodeRelaxedFallback(unittest.TestCase):
    """W2：限定（repo/library）查不到时放宽为关键词，而不是静默 empty（2026-12-29 实测）。"""

    def test_scoped_empty_relaxes_to_keyword(self):
        def fake(q, eng, n, timeout, **kw):
            params = kw.get("sub_domain_params") or {}
            if params.get("library") or params.get("repo"):
                return []
            return [{"title": "Verovo",
                     "url": "https://github.com/roy-tong/Verovo/blob/main/README.md",
                     "snippet": "docs"}]
        with patch.object(code_search, "_call_engine", fake), \
             patch.object(code_search, "_github_has_token", lambda: False):
            payload = code_search.search_code("doc", "Verovo review rules", library="roy-tong/Verovo")
        self.assertTrue(payload["relaxed"])
        self.assertEqual(payload["outcome"], "ok")
        self.assertEqual(payload["count"], 1)
        self.assertIn("放宽", payload["relaxed_note"])
        self.assertNotIn("library", payload["filters"])

    def test_unscoped_empty_stays_empty(self):
        with patch.object(code_search, "_call_engine", lambda *a, **k: []), \
             patch.object(code_search, "_github_has_token", lambda: False):
            payload = code_search.search_code("doc", "nothing")
        self.assertEqual(payload["outcome"], "empty")
        self.assertFalse(payload["relaxed"])


if __name__ == "__main__":
    unittest.main()
