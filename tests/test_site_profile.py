#!/usr/bin/env python3
"""site_profile.py 单元测试（mock fetch，无网络）。

覆盖方案一核心契约：
- 首次审计全查并存档，判定词诚实（404 → missing，失败 → unknown）
- 复访未过期且探针无变化：只发探针请求，全部条目套用旧结论
- 复访探针变化：只重测变化条目，未变条目时间戳不变
- 档案过期：freshness=stale、零请求，不伪装成现况结论
- 无档案复访：自动全查建档
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import site_profile as sp  # noqa: E402


class FakeFetch:
    """按 URL 后缀返回可控响应，并计数请求。"""

    def __init__(self, table: dict[str, dict]):
        self.table = table
        self.calls: list[str] = []

    def __call__(self, url, max_chars=8000, skip_cache=False, **kw):
        self.calls.append(url)
        for suffix, resp in self.table.items():
            if url.endswith(suffix):
                return dict(resp)
        return {"success": False, "content": "", "error": "unexpected url", "url": url}


def _ok(content: str, url: str) -> dict:
    return {"success": True, "content": content, "url": url,
            "title": "t", "fetch_method": "mock"}


BASE = {
    "/": _ok("homepage body text here", "https://ex.com/"),
    "/robots.txt": _ok("User-agent: *\nAllow: /", "https://ex.com/robots.txt"),
    "/sitemap.xml": _ok("<urlset/>", "https://ex.com/sitemap.xml"),
    "/llms.txt": {"success": False, "content": "", "error": "HTTP 404 Not Found",
                  "url": "https://ex.com/llms.txt"},
}


class TestSiteProfile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._patcher = patch.dict(os.environ, {"ARGO_STATE_DIR": self.tmp.name})
        self._patcher.start()

    def tearDown(self):
        self._patcher.stop()
        self.tmp.cleanup()

    def test_audit_stores_profile_with_honest_verdicts(self):
        fetch = FakeFetch(BASE)
        profile = sp.audit_site("https://ex.com", fetch=fetch)
        verdicts = {c["endpoint"]: c["verdict"] for c in profile["checks"]}
        self.assertEqual(verdicts["/"], sp.VERDICT_OK)
        self.assertEqual(verdicts["/robots.txt"], sp.VERDICT_OK)
        self.assertEqual(verdicts["/llms.txt"], sp.VERDICT_MISSING)
        self.assertEqual(profile["freshness"], sp.FRESH)
        self.assertEqual(len(fetch.calls), len(sp.ALWAYS_CHECKS))
        # 落盘可读回
        shown = sp.cmd_show("https://ex.com")
        self.assertEqual(shown["status"], "completed")
        self.assertEqual(shown["profile"]["site"], "https://ex.com")

    def test_probe_failure_is_unknown_not_missing(self):
        table = dict(BASE)
        table["/llms.txt"] = {"success": False, "content": "",
                              "error": "connection timeout", "url": "https://ex.com/llms.txt"}
        profile = sp.audit_site("https://ex.com", fetch=FakeFetch(table))
        verdicts = {c["endpoint"]: c["verdict"] for c in profile["checks"]}
        self.assertEqual(verdicts["/llms.txt"], sp.VERDICT_UNKNOWN)

    def test_revisit_no_change_reuses_all_with_fewer_requests(self):
        sp.audit_site("https://ex.com", fetch=FakeFetch(BASE))
        fetch2 = FakeFetch(BASE)
        r = sp.revisit_site("https://ex.com", fetch=fetch2)
        self.assertEqual(r["freshness"], sp.FRESH)
        self.assertEqual(r["rechecked"], [])
        self.assertEqual(len(r["reused"]), len(sp.ALWAYS_CHECKS))
        # 复访只发探针数次请求（远少于全量）
        self.assertLess(len(fetch2.calls), len(sp.ALWAYS_CHECKS))
        self.assertEqual(r["requests"], len(sp.PROBE_PATHS))

    def test_revisit_change_rechecks_only_changed(self):
        sp.audit_site("https://ex.com", fetch=FakeFetch(BASE))
        before = {c["endpoint"]: c["at"] for c in sp.cmd_show("https://ex.com")["profile"]["checks"]}
        table = dict(BASE)
        table["/llms.txt"] = _ok("# llms guide", "https://ex.com/llms.txt")
        r = sp.revisit_site("https://ex.com", fetch=FakeFetch(table))
        self.assertIn("/llms.txt", r["rechecked"])
        self.assertNotIn("/llms.txt", r["reused"])
        after = {c["endpoint"]: c["at"] for c in r["profile"]["checks"]}
        # 未变条目时间戳不变；变化条目更新为 ok
        self.assertEqual(after["/robots.txt"], before["/robots.txt"])
        verdicts = {c["endpoint"]: c["verdict"] for c in r["profile"]["checks"]}
        self.assertEqual(verdicts["/llms.txt"], sp.VERDICT_OK)

    def test_expired_profile_is_stale_with_zero_requests(self):
        sp.audit_site("https://ex.com", fetch=FakeFetch(BASE))
        # 把档案改过期
        data = sp._load()
        prof = data["sites"]["https://ex.com"]
        prof["expires_at"] = sp._iso(sp._now() - timedelta(days=1))
        data["sites"]["https://ex.com"] = prof
        sp._save(data)
        fetch2 = FakeFetch(BASE)
        r = sp.revisit_site("https://ex.com", fetch=fetch2)
        self.assertEqual(r["freshness"], sp.STALE)
        self.assertEqual(r["requests"], 0)
        self.assertEqual(fetch2.calls, [])

    def test_revisit_without_profile_audits(self):
        r = sp.revisit_site("https://ex.com", fetch=FakeFetch(BASE))
        self.assertEqual(r["source"], "audited")
        self.assertEqual(r["requests"], len(sp.ALWAYS_CHECKS))

    def test_revisit_probe_failure_preserves_old_checks_and_marks_unknown(self):
        """探针失败不等于变化：不得覆写旧结论、不得续期、必须标 freshness=unknown。"""
        sp.audit_site("https://ex.com", fetch=FakeFetch(BASE))
        before = sp.cmd_show("https://ex.com")["profile"]
        fail_table = {
            "/": {"success": False, "content": "", "error": "connection timeout", "url": "https://ex.com/"},
            "/llms.txt": {"success": False, "content": "", "error": "HTTP 503", "url": "https://ex.com/llms.txt"},
        }
        r = sp.revisit_site("https://ex.com", fetch=FakeFetch(fail_table))
        self.assertEqual(r["freshness"], sp.UNKNOWN)
        self.assertEqual(r["rechecked"], [])
        self.assertEqual(set(r.get("failed_probes") or []), {"/", "/llms.txt"})
        after = sp.cmd_show("https://ex.com")["profile"]
        self.assertEqual(after["expires_at"], before["expires_at"])
        self.assertEqual(
            {c["endpoint"]: c["verdict"] for c in after["checks"]},
            {c["endpoint"]: c["verdict"] for c in before["checks"]},
        )

    def test_wrong_verdict_for_html_robots_and_sitemap(self):
        """robots.txt / sitemap.xml 返回 HTML 200 假页时必须判 wrong（声明在但不可用）。"""
        table = dict(BASE)
        table["/robots.txt"] = _ok("<!doctype html><html><body>404 page</body></html>", "https://ex.com/robots.txt")
        table["/sitemap.xml"] = _ok("<html><body>Not an xml sitemap</body></html>", "https://ex.com/sitemap.xml")
        profile = sp.audit_site("https://ex.com", fetch=FakeFetch(table))
        verdicts = {c["endpoint"]: c["verdict"] for c in profile["checks"]}
        self.assertEqual(verdicts["/robots.txt"], sp.VERDICT_WRONG)
        self.assertEqual(verdicts["/sitemap.xml"], sp.VERDICT_WRONG)

    def test_norm_origin_case_insensitive_and_default_port(self):
        sp.audit_site("HTTPS://Ex.COM:443/path", fetch=FakeFetch(BASE))
        shown = sp.cmd_show("https://ex.com")
        self.assertEqual(shown["status"], "completed")
        self.assertEqual(shown["profile"]["site"], "https://ex.com")

    def test_revisit_refreshes_kind_when_root_recovers(self):
        down = dict(BASE)
        down["/"] = {"success": False, "content": "", "error": "connection timeout", "url": "https://ex.com/"}
        p1 = sp.audit_site("https://ex.com", fetch=FakeFetch(down))
        self.assertEqual(p1["kind"], "unknown")
        r2 = sp.revisit_site("https://ex.com", fetch=FakeFetch(BASE))
        self.assertEqual(r2["profile"]["kind"], "static-content")


class TestSiteTargetPage(unittest.TestCase):
    """W4：审计必须覆盖用户给的那一页，而不是只审域名根（2026-12-29 实测）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._patcher = patch.dict(os.environ, {"ARGO_STATE_DIR": self.tmp.name})
        self._patcher.start()

    def tearDown(self):
        self._patcher.stop()
        self.tmp.cleanup()

    def test_audit_covers_target_page(self):
        table = {
            "/owner/repo": _ok("repo page body", "https://ex.com/owner/repo"),
            "/": _ok("home", "https://ex.com/"),
            "/robots.txt": _ok("User-agent: *\nAllow: /", "https://ex.com/robots.txt"),
            "/sitemap.xml": _ok("<urlset/>", "https://ex.com/sitemap.xml"),
            "/llms.txt": _ok("# llms", "https://ex.com/llms.txt"),
        }
        profile = sp.audit_site("https://ex.com/owner/repo", fetch=FakeFetch(table))
        eps = [c["endpoint"] for c in profile["checks"]]
        self.assertEqual(eps[0], "/owner/repo")
        self.assertIn("/owner/repo", eps)
        self.assertEqual(profile["site"], "https://ex.com")

    def test_root_url_has_no_target_check(self):
        table = {
            "/": _ok("home", "https://ex.com/"),
            "/robots.txt": _ok("User-agent: *", "https://ex.com/robots.txt"),
            "/sitemap.xml": _ok("<urlset/>", "https://ex.com/sitemap.xml"),
            "/llms.txt": _ok("# llms", "https://ex.com/llms.txt"),
        }
        profile = sp.audit_site("https://ex.com", fetch=FakeFetch(table))
        self.assertEqual([c["endpoint"] for c in profile["checks"]],
                         [p for p, _ in sp.ALWAYS_CHECKS])


if __name__ == "__main__":
    unittest.main()
