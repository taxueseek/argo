#!/usr/bin/env python3
"""anysearch 进程内 builder：解析与配额判定边界测试（mock HttpClient，无网络）。

覆盖 2026-08 修复：
  - 结果块顶格开头（无前导 \\n）时首块不丢失（re.split 行首锚定）
  - 配额信号判定只在「无任何结果块」时触发（正文含 quota 词不误判）
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

from engines_builders_tech import _build_anysearch_engine  # noqa: E402

# 响应体按 anysearch JSON-RPC content 文本块组织
_SAMPLE_HAS_LEADING_NL = (
    "\n### 1. OpenAI 发布 GPT-5\n"
    "简介文本\n"
    "- **URL**: https://openai.com/gpt-5\n"
    "\n"
    "### 2. GPT-5 评测汇总\n"
    "第二篇\n"
    "- **URL**: https://example.com/review\n"
)

# 顶格开头：首个结果块前无换行（旧 re.split(r"\n### ...") 会整块丢失）
_SAMPLE_TOPPED = (
    "### 1. OpenAI 发布 GPT-5\n"
    "简介文本\n"
    "- **URL**: https://openai.com/gpt-5\n"
    "\n"
    "### 2. GPT-5 评测汇总\n"
    "第二篇\n"
    "- **URL**: https://example.com/review\n"
)


def _engine_with(resp_text: str, status: int = 200):
    """构造 builder 并 mock HttpClient.post 返回固定响应（JSON-RPC 结构）。"""
    import json

    eng = _build_anysearch_engine({"timeout": 5})
    payload = {
        "status": status,
        "headers": {"content-type": "application/json"},
        "text": json.dumps({"result": {"content": [{"text": resp_text}]}}),
        "url": "https://api.anysearch.com/mcp",
        "elapsed_ms": 10,
    }
    with patch("http_client.HttpClient") as MockClient:
        MockClient.return_value.post.return_value = payload
        return eng("测试查询", n=5)


class TestAnysearchBuilder(unittest.TestCase):
    def test_parses_block_with_leading_newline(self):
        results = _engine_with(_SAMPLE_HAS_LEADING_NL)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["title"], "OpenAI 发布 GPT-5")
        self.assertEqual(results[0]["url"], "https://openai.com/gpt-5")

    def test_parses_topped_first_block(self):
        """顶格首块（无前导 \\n）不丢失。"""
        results = _engine_with(_SAMPLE_TOPPED)
        self.assertEqual(len(results), 2, results)
        self.assertEqual(results[0]["title"], "OpenAI 发布 GPT-5")
        self.assertEqual(results[0]["url"], "https://openai.com/gpt-5")
        self.assertEqual(results[1]["title"], "GPT-5 评测汇总")

    def test_quota_words_in_real_content_not_hit(self):
        """结果块存在时正文出现 'quota/rate limit' 不算配额耗尽。"""
        resp = (
            "\n### 1. API rate limit 处理指南\n"
            "关于 429 quota 的说明文字\n"
            "- **URL**: https://example.com/429\n"
        )
        results = _engine_with(resp)
        self.assertEqual(len(results), 1)

    def test_quota_only_response_returns_empty(self):
        resp = "quota exhausted, daily_free_quota reached, please recharge"
        results = _engine_with(resp)
        self.assertEqual(results, [])

    def test_http_error_returns_empty(self):
        results = _engine_with("anything", status=429)
        self.assertEqual(results, [])

    def test_parse_drift_on_changed_markdown_format_reports_error_and_lifecycle(self):
        """上游 Markdown 模板改版（非空且含 URL 但无法按 ### N. 解析）必须显式报 parse_drift 并计入 source_lifecycle。"""
        import tempfile
        import source_lifecycle

        drifted = (
            "## Search Results\n"
            "1. [OpenAI 发布 GPT-5](https://openai.com/gpt-5)\n"
            "2. [GPT-5 评测汇总](https://example.com/review)\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "source_lifecycle.json"
            with patch.object(source_lifecycle, "_state_path", return_value=state_file):
                source_lifecycle.reset_state()
                res1 = _engine_with(drifted)
                self.assertEqual(res1["items"], [])
                self.assertEqual(len(res1["errors"]), 1)
                self.assertIn("parse_drift", res1["errors"][0].get("error", ""))
                self.assertEqual(res1["errors"][0].get("source"), "anysearch")
                st1 = source_lifecycle.lifecycle_status("anysearch")
                self.assertEqual(st1["failures"], 1)
                self.assertEqual(st1["state"], "active")

                # 连续 2 次漂移自动触发隔离
                res2 = _engine_with(drifted)
                self.assertIn("parse_drift", res2["errors"][0].get("error", ""))
                st2 = source_lifecycle.lifecycle_status("anysearch")
                self.assertEqual(st2["failures"], 2)
                self.assertEqual(st2["state"], "quarantined")

    def test_parse_drift_long_unrecognized_text_without_url(self):
        """无 URL 但超过 80 字符的未识别结构化正文也应报 parse_drift，避免静默返回空列表。"""
        import tempfile
        import source_lifecycle

        long_body = "## 结果列表\n" + ("这是一段改版后的搜索结果正文内容，没有按旧的标题格式输出。" * 4)
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "source_lifecycle.json"
            with patch.object(source_lifecycle, "_state_path", return_value=state_file):
                source_lifecycle.reset_state()
                res = _engine_with(long_body)
                self.assertEqual(res["items"], [])
                self.assertEqual(len(res["errors"]), 1)
                self.assertIn("parse_drift", res["errors"][0].get("error", ""))
                self.assertEqual(source_lifecycle.lifecycle_status("anysearch")["failures"], 1)

    def test_legitimate_empty_result_does_not_trigger_parse_drift(self):
        """正常空结果（空字符串、短提示、明确无结果文案）返回 [] 且不计入契约失败。"""
        import tempfile
        import source_lifecycle

        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "source_lifecycle.json"
            with patch.object(source_lifecycle, "_state_path", return_value=state_file):
                source_lifecycle.reset_state()
                for empty_msg in ("", "   ", "No results found.", "未找到相关结果"):
                    res = _engine_with(empty_msg)
                    self.assertEqual(res, [], f"空结果 {empty_msg!r} 不应误报漂移")
                self.assertEqual(source_lifecycle.lifecycle_status("anysearch")["failures"], 0)


if __name__ == "__main__":
    unittest.main()
