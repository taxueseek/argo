

from _measure import sleep  # 计时断言唯一来源：虚拟时钟见 tests/_measure.py
#!/usr/bin/env python3
"""test_fetch_deadline.py — fetch_v3 全局 deadline 回归（2026-08-31 审查修复）。

覆盖：
  - ARGO_FETCH_DEADLINE_S 预算耗尽 → 停链 + deadline_exhausted 标记
  - ARGO_FETCH_DEADLINE_S=0 → 关闭约束（旧行为）
  - tinyfish 短内容成功响应不再短路 Chrome（内容质量降级链完整链路）
"""

import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
os.environ.setdefault("ARGO_STATE_DIR", tempfile.mkdtemp(prefix="argo_test_dl_"))

import fetch_v3  # noqa: E402

_URL = "https://example.com/page"


@pytest.fixture
def chain_env(monkeypatch):
    """通用隔离：robots 放行 + 禁用 md 变体 + 无缓存。"""
    import robots_guard
    monkeypatch.setattr(robots_guard, "robots_blocked",
                        lambda u, timeout=5.0: False)
    monkeypatch.setenv("ARGO_FETCH_MD_VARIANT", "0")
    # 第一级C 是真实网络级（keyless 免费层），测 deadline 机器必须与其他
    # 可选级同款关闭，否则计时检查被真实 RTT 污染
    monkeypatch.setenv("ARGO_FETCH_JINA", "0")
    # Context.dev 免 Key 云端抓取同为真实网络级，计时检查同款关闭
    monkeypatch.setenv("ARGO_FETCH_CONTEXTDEV", "0")
    # Keenable 云端抓取同为真实网络级，计时检查同款关闭
    monkeypatch.setenv("ARGO_FETCH_KEENABLE", "0")
    # 第一级D 同款：Parallel 免费 MCP web_fetch 也是真实网络级
    monkeypatch.setenv("ARGO_FETCH_PARALLEL", "0")


def _fail(method, secs=0.0):
    def fn(url, max_chars=8000, timeout=8.0, **kwargs):
        if secs:
            sleep(secs)
        return {"url": url, "content": "", "html": "", "title": "", "length": 0,
                "success": False, "error": method, "fetch_method": method}
    return fn


def _shell(url, max_chars=8000, timeout=8.0, **kwargs):
    return {"url": url, "content": "", "html": "<html><body>x</body></html>",
            "title": "", "length": 0, "success": False, "error": None,
            "fetch_method": "http"}


def _result(method, content):
    return {"url": _URL, "content": content, "html": "", "title": "t",
            "length": len(content), "success": True, "error": None,
            "fetch_method": method}


def test_deadline_halts_chain_and_marks(chain_env, monkeypatch):
    """1s 预算 + 每级 0.3s 耗时：链在预算内截断并打标记。"""
    monkeypatch.setenv("ARGO_FETCH_DEADLINE_S", "1.0")
    monkeypatch.setenv("ARGO_FETCH_IMPERSONATE", "1")
    monkeypatch.setenv("ARGO_FETCH_MOBILE", "1")
    monkeypatch.setenv("TINYFISH_API_KEY", "sk-test")
    monkeypatch.setattr(fetch_v3, "_http_fetch", _fail("http", 0.3))
    monkeypatch.setattr(fetch_v3, "_mobile_http_fetch", _fail("mobile", 0.3))
    monkeypatch.setattr(fetch_v3, "_tls_spoof_fetch", _fail("tls", 0.3))
    monkeypatch.setattr(fetch_v3, "_wayback_fetch", _fail("wayback", 0.3))
    monkeypatch.setattr(fetch_v3, "_tinyfish_fetch", _fail("tinyfish", 0.3))
    monkeypatch.setattr(fetch_v3, "_browser_fetch", _fail("browser", 0.3))

    t0 = time.time()
    out = fetch_v3.fetch_v3(_URL, skip_cache=True, use_browser_fallback=True)
    elapsed = time.time() - t0
    assert out.get("deadline_exhausted") is True
    assert elapsed < 2.0, f"deadline 未生效：耗时 {elapsed:.2f}s"


def test_deadline_zero_disables(chain_env, monkeypatch):
    """ARGO_FETCH_DEADLINE_S=0：约束关闭，全链跑完（旧行为保留）。"""
    monkeypatch.setenv("ARGO_FETCH_DEADLINE_S", "0")
    monkeypatch.setenv("ARGO_FETCH_IMPERSONATE", "1")
    monkeypatch.setenv("ARGO_FETCH_MOBILE", "1")
    monkeypatch.delenv("TINYFISH_API_KEY", raising=False)
    monkeypatch.setattr(fetch_v3, "_http_fetch", _fail("http", 0.05))
    monkeypatch.setattr(fetch_v3, "_mobile_http_fetch", _fail("mobile", 0.05))
    monkeypatch.setattr(fetch_v3, "_tls_spoof_fetch", _fail("tls", 0.05))
    monkeypatch.setattr(fetch_v3, "_wayback_fetch", _fail("wayback", 0.05))
    monkeypatch.setattr(fetch_v3, "_browser_fetch",
                        lambda url, mc=8000, timeout=15.0, actions=None:
                        _result("chrome_cdp", "full content" * 50))

    out = fetch_v3.fetch_v3(_URL, skip_cache=True, use_browser_fallback=True)
    assert out.get("deadline_exhausted") is None
    assert out["fetch_method"] == "chrome_cdp"


def test_tinyfish_short_content_falls_through_to_browser(chain_env, monkeypatch):
    """tinyfish 返回 success 但内容 <100 字：不得短路 Chrome（降级链质量完整链路）。"""
    monkeypatch.setenv("ARGO_FETCH_TINYFISH", "1")
    monkeypatch.setenv("ARGO_FETCH_IMPERSONATE", "0")
    monkeypatch.setenv("ARGO_FETCH_MOBILE", "0")
    monkeypatch.setenv("ARGO_FETCH_DEADLINE_S", "0")
    monkeypatch.setattr(fetch_v3, "_http_fetch", _shell)
    monkeypatch.setattr(fetch_v3, "_wayback_fetch", _fail("wayback"))
    monkeypatch.setattr(fetch_v3, "_tinyfish_fetch",
                        lambda url, mc=8000, timeout=8.0:
                        _result("tinyfish", "ok"))
    browser_calls = []

    def _browser(url, mc=8000, timeout=15.0, actions=None):
        browser_calls.append(1)
        return _result("chrome_cdp", "full content" * 50)

    monkeypatch.setattr(fetch_v3, "_browser_fetch", _browser)
    out = fetch_v3.fetch_v3(_URL, skip_cache=True, use_browser_fallback=True)
    assert browser_calls, "短内容 tinyfish 成功也应继续降级 Chrome"
    assert out["fetch_method"] == "chrome_cdp"


def test_tinyfish_good_content_still_short_circuits(chain_env, monkeypatch):
    """tinyfish 内容充分（≥100 字）：保持短路 Chrome 的优化路径。"""
    monkeypatch.setenv("ARGO_FETCH_TINYFISH", "1")
    monkeypatch.setenv("ARGO_FETCH_IMPERSONATE", "0")
    monkeypatch.setenv("ARGO_FETCH_MOBILE", "0")
    monkeypatch.setenv("ARGO_FETCH_DEADLINE_S", "0")
    monkeypatch.setattr(fetch_v3, "_http_fetch", _shell)
    monkeypatch.setattr(fetch_v3, "_wayback_fetch", _fail("wayback"))
    monkeypatch.setattr(fetch_v3, "_tinyfish_fetch",
                        lambda url, mc=8000, timeout=8.0:
                        _result("tinyfish", "真实正文内容。" * 40))

    def _no_browser(*a, **k):
        raise AssertionError("内容充分的 tinyfish 成功不应再起本地浏览器")

    monkeypatch.setattr(fetch_v3, "_browser_fetch", _no_browser)
    out = fetch_v3.fetch_v3(_URL, skip_cache=True, use_browser_fallback=True)
    assert out["fetch_method"] == "tinyfish"


def _recorder(asked, method, delay=0.0):
    """记录本级实际拿到的 timeout（位置或关键字都收），并返回失败结果。

    延迟参数原来叫 ``sleep``，既遮蔽了导入的 ``sleep()``（改名办法一改就变成
    "float 不可调用"），也让调用点读起来像在调 sleep 本身。改成 ``delay``。
    """
    def fn(url, max_chars=8000, timeout=None, **kwargs):
        asked.append((method, timeout))
        if delay:
            sleep(delay)
        return {"url": url, "content": "", "html": "", "title": "", "length": 0,
                "success": False, "error": method, "fetch_method": method}
    return fn


@pytest.mark.parametrize("mobile", [False, True])
def test_first_request_respects_deadline(chain_env, monkeypatch, mobile):
    monkeypatch.setenv("ARGO_FETCH_MOBILE", "1" if mobile else "0")
    monkeypatch.setattr(fetch_v3, "_mobile_first_host", lambda url: mobile)
    asked = []

    def first(url, max_chars, timeout, **kwargs):
        asked.append(timeout)
        return _result("http", "body" * 100)

    monkeypatch.setattr(fetch_v3, "_mobile_http_fetch" if mobile else "_http_fetch", first)
    fetch_v3.fetch_v3(_URL, timeout=15, deadline_s=2, skip_cache=True)
    assert len(asked) == 1 and 0 < asked[0] <= 2


@pytest.mark.parametrize("url, delay, deadline, expected", [
    (_URL, 2, 2, []),
    ("https://example.com/", 1.9, 2, [("https://example.com/llms.txt", 1.0)]),
    (_URL, 0, 0, [(_URL + ".md", 5.0)]),
])
def test_md_probe_uses_remaining_budget(chain_env, monkeypatch, url, delay, deadline, expected):
    import http_client
    monkeypatch.setenv("ARGO_FETCH_MD_VARIANT", "1")
    monkeypatch.setenv("ARGO_FETCH_MOBILE", "0")
    probes = []

    def first(*args, **kwargs):
        sleep(delay)
        return _result("http", "body" * 100)

    class Probe:
        def __init__(self, timeout, **kwargs):
            self.timeout = timeout

        def get(self, target, **kwargs):
            probes.append((target, self.timeout))
            return {"status": 404}

    monkeypatch.setattr(fetch_v3, "_http_fetch", first)
    monkeypatch.setattr(http_client, "HttpClient", Probe)
    out = fetch_v3.fetch_v3(url, timeout=15, deadline_s=deadline, skip_cache=True)
    assert probes == expected
    assert out["success"] and out["content"] == "body" * 100
    assert bool(out.get("deadline_exhausted")) == (0 < deadline <= delay)


def test_md_variant_second_candidate_uses_remaining_budget(chain_env, monkeypatch):
    """根路径同时有 .md 与 llms.txt 两个候选时，第二个候选不能再拿满 5 秒。"""
    import http_client
    monkeypatch.setenv("ARGO_FETCH_MD_VARIANT", "1")
    monkeypatch.setenv("ARGO_FETCH_MOBILE", "0")
    probes = []

    def first(*args, **kwargs):
        sleep(1.0)
        return _result("http", "body" * 100)

    class Probe:
        def __init__(self, timeout, **kwargs):
            self.timeout = timeout

        def get(self, target, **kwargs):
            probes.append((target, self.timeout))
            sleep(1.5)
            return {"status": 404}

    monkeypatch.setattr(fetch_v3, "_http_fetch", first)
    monkeypatch.setattr(http_client, "HttpClient", Probe)
    monkeypatch.setattr(fetch_v3, "_ai_variant_candidates",
                        lambda url: [("https://example.com/page.md", "md"),
                                     ("https://example.com/llms.txt", "llms")])
    fetch_v3.fetch_v3(_URL, timeout=15, deadline_s=4, skip_cache=True)
    assert probes == [("https://example.com/page.md", 3.0),
                      ("https://example.com/llms.txt", 1.5)]


def test_early_dispatch_and_robots_respect_deadline(chain_env, monkeypatch):
    """前置分发（specialized / video）与 robots 探测也受总预算约束。"""
    monkeypatch.setenv("ARGO_FETCH_DEADLINE_S", "2.0")
    asked = {}

    def _robots(url, timeout=5.0):
        asked["robots"] = timeout
        sleep(1.9)
        return False

    import robots_guard
    monkeypatch.setattr(robots_guard, "robots_blocked", _robots)
    import fetch_dispatch

    def _spec(url, max_chars=8000, timeout=15.0):
        asked["spec"] = timeout
        sleep(1.9)
        return None

    monkeypatch.setattr(fetch_dispatch, "dispatch_specialized_fetch", _spec)
    import video_fetch

    def _video(url, max_chars=8000, timeout=8.0):
        asked["video"] = timeout
        return None

    monkeypatch.setattr(video_fetch, "fetch_video", _video)

    def first(*args, **kwargs):
        asked["http"] = kwargs.get("timeout", args[2] if len(args) > 2 else None)
        return _result("http", "body" * 100)

    monkeypatch.setattr(fetch_v3, "_http_fetch", first)
    fetch_v3.fetch_v3(_URL, timeout=15, skip_cache=True)
    assert asked["video"] == 2.0
    assert asked["spec"] == 2.0
    assert asked["robots"] == 1.0  # clamp(2.0-1.9→1.0 下限) 后 min(…,5.0)
    assert asked["http"] is not None and asked["http"] <= 1.0


def test_every_downgrade_level_is_clamped_by_budget(chain_env, monkeypatch):
    """每一级的 timeout 都必须受剩余预算夹紧（2026-09-19 修复）。

    历史 bug：只有后加的 jina / Parallel 两级写了
    `min(..., max(_budget_left(), 1.0))`，而 mobile UA / TLS 指纹 / wayback /
    tinyfish / browser 五级都拿原始 timeout（8s / 8s / 12s / 8s / 15s）。
    预算只剩 0.1s 时这五级仍各跑满自己的超时——实测**可击穿总预算 34.9s**，
    而 ARGO_FETCH_DEADLINE_S 存在的全部理由就是兜住 MCP 客户端的工具超时。

    这里断言的是**请求出去的超时**（不是实际耗时）：实测耗时受 mock 控制，
    而击穿风险恰恰来自「请求的 timeout 有多大」。
    """
    monkeypatch.setenv("ARGO_FETCH_DEADLINE_S", "2.0")
    monkeypatch.setenv("ARGO_FETCH_IMPERSONATE", "1")
    monkeypatch.setenv("ARGO_FETCH_MOBILE", "1")
    monkeypatch.setenv("TINYFISH_API_KEY", "sk-test")
    asked = []
    # 第一级吃掉几乎全部预算（1.9s / 2.0s），其余级只记录不睡
    monkeypatch.setattr(fetch_v3, "_http_fetch",
                        _recorder(asked, "http", delay=1.9))
    for name, attr in (("mobile", "_mobile_http_fetch"),
                       ("tls", "_tls_spoof_fetch"),
                       ("wayback", "_wayback_fetch"),
                       ("tinyfish", "_tinyfish_fetch"),
                       ("browser", "_browser_fetch")):
        monkeypatch.setattr(fetch_v3, attr, _recorder(asked, name))

    fetch_v3.fetch_v3(_URL, timeout=8.0, skip_cache=True,
                      use_browser_fallback=True)

    tail = [(n, t) for n, t in asked if n != "http"]
    assert tail, "降级链没有走到末级，用例前提不成立"
    budget_left = 0.1  # 2.0 - 1.9
    for name, t in tail:
        assert t is not None, f"{name} 未收到 timeout"
        assert t <= budget_left + 1.0, (
            f"{name} 请求的 timeout={t}s 未受剩余预算夹紧"
            f"（剩余 {budget_left}s，下限 1s → 上界 1.0s）")


def test_disabled_deadline_does_not_shrink_timeouts(chain_env, monkeypatch):
    """ARGO_FETCH_DEADLINE_S=0 时不得把各级压成 1s。

    `_budget_left()` 在关闭状态下返回的是「放行」哨兵 1.0，不是真实剩余量；
    夹紧函数若照抄 `min(requested, max(_budget_left(), 1.0))` 而不过这个特判，
    关闭 deadline 的每一级都会被压到 1s——那会静默毁掉整条降级链的耐心。
    """
    monkeypatch.setenv("ARGO_FETCH_DEADLINE_S", "0")
    monkeypatch.setenv("ARGO_FETCH_IMPERSONATE", "1")
    monkeypatch.setenv("ARGO_FETCH_MOBILE", "1")
    monkeypatch.setenv("TINYFISH_API_KEY", "sk-test")
    asked = []
    monkeypatch.setattr(fetch_v3, "_http_fetch", _recorder(asked, "http"))
    for name, attr in (("mobile", "_mobile_http_fetch"),
                       ("tls", "_tls_spoof_fetch"),
                       ("wayback", "_wayback_fetch"),
                       ("tinyfish", "_tinyfish_fetch"),
                       ("browser", "_browser_fetch")):
        monkeypatch.setattr(fetch_v3, attr, _recorder(asked, name))

    fetch_v3.fetch_v3(_URL, timeout=8.0, skip_cache=True,
                      use_browser_fallback=True)

    got = {n: t for n, t in asked}
    assert got.get("wayback", 0) > 1.0, f"wayback 被压成 {got.get('wayback')}s"
    assert got.get("browser", 0) > 1.0, f"browser 被压成 {got.get('browser')}s"


def test_cloud_lanes_respect_tight_budget_20261224(monkeypatch):
    """云车道内部口径：紧预算（<15s）不再被 20s/30s 下限抬高（2026-12-24 收口）。

    ego 车道此前已同型修复，但 crawl4ai/contextdev 只在 fetch_v3 边界层夹紧、
    车道内部又用 min(max(timeout, 下限)) 把紧预算抬回 30s/20s，总墙钟击穿。
    此处断言的是车道实际发出的请求 timeout（以 open_url 捕获为准）。
    """
    import fetch_crawl4ai
    import fetch_contextdev

    captured = {}

    def fake_open(req, timeout=None, **kw):
        captured["crawl4ai"] = timeout
        raise SystemExit(timeout)

    monkeypatch.setattr(fetch_crawl4ai, "open_url", fake_open)
    monkeypatch.setenv("CRAWL4AI_API_KEY", "sk-test")
    try:
        fetch_crawl4ai.fetch("https://example.com/x", timeout=1.0)
    except SystemExit:
        pass
    assert captured.get("crawl4ai") is not None and captured["crawl4ai"] <= 2.0, (
        f"crawl4ai 紧预算被下限穿透: {captured.get('crawl4ai')}")

    def fake_scrape(url, timeout=None, opener=None):
        captured["contextdev"] = timeout
        raise fetch_contextdev.contextdev.ContextDevError("stop")

    monkeypatch.setattr(fetch_contextdev.contextdev, "scrape", fake_scrape)
    r = fetch_contextdev.fetch("https://example.com/x", timeout=1.0)
    assert r["success"] is False
    assert captured.get("contextdev") is not None and captured["contextdev"] <= 2.0, (
        f"contextdev 紧预算被下限穿透: {captured.get('contextdev')}")

    # 直调默认（timeout=None）仍走常规下限 30s 防误杀；显式常规预算（>=15s）保留下限口径
    try:
        fetch_crawl4ai.fetch("https://example.com/x")
    except SystemExit:
        pass
    assert captured.get("crawl4ai") == 30.0
    try:
        fetch_crawl4ai.fetch("https://example.com/x", timeout=20.0)
    except SystemExit:
        pass
    assert captured.get("crawl4ai") == 30.0


def test_cdp_browser_lane_forwards_timeout_20261224(monkeypatch):
    """CDP 浏览器档转发 timeout（2026-12-24 收口）：此前 navigate 不传 timeout 走默认 10s。"""
    import fetch_browser

    seen = {}

    class FakeCDP:
        def __init__(self, *a, **kw):
            pass

        def navigate(self, url, wait_until=None, timeout=None):
            seen["timeout"] = timeout

        def get_html(self):
            return "<html><body>hi</body></html>"

        def get_text(self):
            return "hello world"

        def get_title(self):
            return "t"

        def get_url(self):
            return "https://example.com/x"

        def stop(self):
            pass

    monkeypatch.setattr("chrome_cdp.ChromeCDP", FakeCDP)
    monkeypatch.setenv("ARGO_FETCH_BROWSER", "")
    out = fetch_browser.browser_fetch("https://example.com/x", timeout=1.0)
    assert seen.get("timeout") is not None and seen["timeout"] <= 2.0, (
        f"CDP navigate 未收到紧预算: {seen.get('timeout')}")
    assert out["success"] is True


# ── 2026-12-24：ego 浏览器车道「剩余总预算硬收口」接缝 ──────────────────────
# ba48b17（抓取总预算贯穿前置分发）与 0eaf4564（ego 紧预算/任务空间收尾）两笔
# 交替修复的语义接缝：fetch_v3 在剩余总预算 15~50s 时把 browser 请求级 timeout
# 夹成恒定 15.0，ego 慢路径却放大到 goto30/proc50，阻塞的 subprocess 让协作式
# deadline 中断不了。修法是把未夹取的剩余总预算经 hard_deadline_s 显式透传给
# ego 做子进程硬 kill；非 ego（CDP）或 deadline 关闭时不传，窄签名桩零影响。

def test_ego_force_browser_gets_unclamped_hard_deadline(chain_env, monkeypatch):
    """ego + 总预算 20s + force_browser：请求级夹到 15s，但剩余总预算 ~20s 透传给 ego。"""
    monkeypatch.setattr("fetch_ego.ego_enabled", lambda: True)
    seen = {}

    def rec(url, max_chars=8000, timeout=15.0, actions=None, auth_profile=None,
            hard_deadline_s=None):
        seen["timeout"] = timeout
        seen["hard"] = hard_deadline_s
        return _result("ego", "正文内容" * 40)

    monkeypatch.setattr(fetch_v3, "_browser_fetch", rec)
    out = fetch_v3.fetch_v3(_URL, force_browser=True, skip_cache=True, deadline_s=20.0)
    assert out["success"] is True and out["fetch_method"] == "ego"
    assert seen.get("hard") is not None, "ego 车道应收到未夹取的剩余总预算 hard_deadline_s"
    assert 15.0 < seen["hard"] <= 20.0, seen
    assert abs(seen["timeout"] - 15.0) < 0.6, seen  # 请求级仍被 _early_timeout 夹到 15


def test_non_ego_browser_lane_omits_hard_deadline_for_narrow_stub(chain_env, monkeypatch):
    """非 ego（CDP/默认）即使有总预算也不传 hard_deadline_s：无 **kwargs 窄桩不 TypeError。

    向后兼容守卫：fetch_v3 大量降级测试用窄签名 lambda 模拟 _browser_fetch，生产 CDP
    后端也不放大超时、不需要该参数。ego_enabled 守卫确保只在 ego 真正启用且有正剩余
    预算时才透传；若无条件传 hard_deadline_s，本测试的窄桩会立即 TypeError。
    """
    monkeypatch.setattr("fetch_ego.ego_enabled", lambda: False)

    def narrow(url, max_chars=8000, timeout=15.0, actions=None, auth_profile=None):
        # 故意没有 **kwargs / hard_deadline_s：误传新 kwarg 会 TypeError
        return _result("chrome_cdp", "正文内容" * 40)

    monkeypatch.setattr(fetch_v3, "_browser_fetch", narrow)
    out = fetch_v3.fetch_v3(_URL, force_browser=True, skip_cache=True, deadline_s=20.0)
    assert out["success"] is True and out["fetch_method"] == "chrome_cdp"


def test_ego_deadline_zero_omits_hard_deadline(chain_env, monkeypatch):
    """deadline_s=0（总预算关闭）时即使 ego 启用也不传 hard_deadline_s，窄桩零影响。"""
    monkeypatch.setattr("fetch_ego.ego_enabled", lambda: True)

    def narrow(url, max_chars=8000, timeout=15.0, actions=None, auth_profile=None):
        return _result("ego", "正文内容" * 40)

    monkeypatch.setattr(fetch_v3, "_browser_fetch", narrow)
    out = fetch_v3.fetch_v3(_URL, force_browser=True, skip_cache=True, deadline_s=0)
    assert out["success"] is True and out["fetch_method"] == "ego"


def test_early_returns_obey_empty_content_guard(chain_env, allow_fake_hosts, monkeypatch):
    """前置早退（知乎/视频/专用分发）也必须过空正文守卫（2026-12-24 收口）。

    guard_empty_unknown_result 此前只挂在降级链尾部，三条早退路径直接 return，
    专用通道给出 success=True 但正文为空时，下游赢家判据只看 success 即误判成
    有效结果——与 4451666a 修「空正文假成功」是同一个根因的遗漏分支。
    """
    import types
    import fetch_dispatch
    import video_fetch
    import zhihu_answer_fetch

    empty = {"url": _URL, "title": "t", "content": "", "html": "", "length": 0,
             "success": True, "fetch_method": "stub"}

    # 1) 知乎回答早退
    monkeypatch.setattr(zhihu_answer_fetch, "match_answer", lambda u: True)
    monkeypatch.setattr(zhihu_answer_fetch, "fetch_answer",
                        lambda *a, **k: dict(empty, fetch_method="zhihu"))
    out = fetch_v3.fetch_v3("https://www.zhihu.com/question/1/answer/2",
                            max_chars=800, timeout=3.0, deadline_s=5.0)
    assert out["success"] is False and "正文为空" in out["error"]

    # 2) 视频早退
    monkeypatch.setattr(zhihu_answer_fetch, "match_answer", lambda u: False)
    monkeypatch.setattr(video_fetch, "fetch_video",
                        lambda *a, **k: dict(empty, fetch_method="video",
                                             page_type="video", content_ok=True))
    out = fetch_v3.fetch_v3("https://www.bilibili.com/video/BV1xx411c7mD",
                            max_chars=800, timeout=3.0, deadline_s=5.0)
    assert out["success"] is False and "正文为空" in out["error"]

    # 3) 专用分发早退（paper/pdf/tweet/x_article）
    monkeypatch.setattr(fetch_dispatch, "classify_specialized_url", lambda u: "paper")
    monkeypatch.setattr(fetch_dispatch, "dispatch_specialized_fetch",
                        lambda url, **k: dict(empty, dispatch_handler="paper"))
    out = fetch_v3.fetch_v3("https://arxiv.org/abs/2101.00001",
                            max_chars=800, timeout=3.0, deadline_s=5.0)
    assert out["success"] is False and "正文为空" in out["error"]


def test_wechat_dispatch_receives_deadline(chain_env, monkeypatch):
    """公众号通道是第五个未贯穿预算的专用通道（2026-12-24 补）。

    其余四个通道已按 timeout 递减，唯独 _dispatch_wechat 不接预算，紧预算下
    HTTP→CDP→搜狗三级仍各跑满自己的超时。
    """
    import fetch_dispatch
    import wechat_article
    seen = {}

    def _fake(url, *, timeout=None, deadline_s=None):
        seen["deadline_s"] = deadline_s
        return {"ok": False, "error": "stub"}

    monkeypatch.setattr(wechat_article, "fetch_wechat_article", _fake)
    fetch_dispatch.dispatch_specialized_fetch(
        "https://mp.weixin.qq.com/s?__biz=t&mid=1", max_chars=50,
        timeout=2.0, deadline_s=3.0)
    assert seen["deadline_s"] == 3.0


def test_wechat_chain_honours_deadline(chain_env, monkeypatch):
    """公众号降级链自身按剩余预算递减，耗尽后不再起新通道。"""
    import wechat_article
    asked = []

    monkeypatch.setattr(wechat_article, "_http_fetch",
                        lambda url, timeout=5: (asked.append(("http", timeout)) or
                                                {"ok": False, "error": "x"}))
    monkeypatch.setattr(wechat_article, "_cdp_fetch",
                        lambda url, timeout=15: (asked.append(("cdp", timeout)) or
                                                 {"ok": False, "error": "x"}))
    monkeypatch.setattr(wechat_article, "_sogou_fallback",
                        lambda url: (asked.append(("sogou", None)) or
                                     {"ok": False, "error": "x"}))
    out = wechat_article.fetch_wechat_article(
        "https://mp.weixin.qq.com/s?__biz=t&mid=1", deadline_s=2.0)
    assert out["ok"] is False
    # HTTP 与 CDP 都被夹到 ≤2s，而不是 5s / 15s
    assert asked[0] == ("http", 2.0)
    assert asked[1][0] == "cdp" and asked[1][1] <= 2.0


def test_fetch_early_timeout_uses_elapsed_not_raw_clock(monkeypatch):
    """回归钉：fetch_early._early_timeout 曾漏写 (clock() - _t0) 而直接写 deadline_s - _t0。

    真实机器上 monotonic() 远大于 deadline_s，导致所有视频页/专用分发通道被静默
    截断成 1.0s 超时；虚拟时钟从 0 起步的用例无法发现该缺陷。
    """
    import fetch_dispatch
    import fetch_early
    import video_fetch
    import zhihu_answer_fetch

    monkeypatch.setattr(fetch_early, "clock", lambda: 5000.0)
    monkeypatch.setattr(zhihu_answer_fetch, "match_answer", lambda u: False)
    monkeypatch.setattr(video_fetch, "fetch_video", lambda *a, **k: None)
    seen = {}

    def _fake_dispatch(url, max_chars=8000, timeout=15.0, **kw):
        seen["timeout"] = timeout
        return {"url": url, "content": "ok body", "length": 7, "success": True}

    monkeypatch.setattr(fetch_dispatch, "dispatch_specialized_fetch", _fake_dispatch)
    fetch_early.try_early_fetch(
        "https://arxiv.org/abs/2301.00001", max_chars=800, timeout=15.0,
        deadline_s=12.0, need_html=False, actions=None,
        force_browser=False, use_browser_fallback=False,
    )
    assert seen["timeout"] == 12.0


def test_wechat_sogou_skipped_when_budget_exhausted_and_gets_timeout(monkeypatch):
    """公众号降级链在 CDP 耗尽总预算后不得再起搜狗兜底；未耗尽时搜狗须受剩余预算约束。"""
    import wechat_article
    now = [100.0]
    monkeypatch.setattr(wechat_article, "clock", lambda: now[0])
    asked = []

    def _http(url, timeout=5):
        asked.append(("http", timeout))
        now[0] += 1.0
        return {"ok": False, "error": "short"}

    def _cdp(url, timeout=15):
        asked.append(("cdp", timeout))
        now[0] += 2.0  # 累计 3.0s >= deadline_s=2.5s
        return {"ok": False, "error": "fail"}

    def _sogou(url, timeout=30.0):
        asked.append(("sogou", timeout))
        return {"ok": False, "error": "should-not-run"}

    monkeypatch.setattr(wechat_article, "_http_fetch", _http)
    monkeypatch.setattr(wechat_article, "_cdp_fetch", _cdp)
    monkeypatch.setattr(wechat_article, "_sogou_fallback", _sogou)
    out = wechat_article.fetch_wechat_article(
        "https://mp.weixin.qq.com/s?__biz=t&mid=1", deadline_s=2.5)
    assert out["ok"] is False
    assert [c[0] for c in asked] == ["http", "cdp"], asked
    assert "预算耗尽" in out["error"]

    # 未耗尽时搜狗必须收到被预算钳制的 timeout
    asked.clear()
    now[0] = 200.0
    out2 = wechat_article.fetch_wechat_article(
        "https://mp.weixin.qq.com/s?__biz=t&mid=1", deadline_s=5.0)
    assert out2["ok"] is False
    assert [c[0] for c in asked] == ["http", "cdp", "sogou"], asked
    assert asked[2][1] == 2.0  # 5.0 - (1.0 + 2.0) = 2.0


def test_fetch_early_wechat_does_not_invert_exhausted_budget(monkeypatch):
    """video_fetch 已耗尽总预算时，fetch_early 不得把 <=0 的剩余预算传给公众号（会被当成关闭预算）。"""
    import fetch_dispatch
    import fetch_early
    import video_fetch
    import zhihu_answer_fetch

    now = [100.0]
    monkeypatch.setattr(fetch_early, "clock", lambda: now[0])
    monkeypatch.setattr(zhihu_answer_fetch, "match_answer", lambda u: False)

    def _slow_video(*a, **k):
        now[0] += 6.0  # 耗尽 deadline_s=5.0
        return None

    called = {"dispatch": False}
    monkeypatch.setattr(video_fetch, "fetch_video", _slow_video)
    monkeypatch.setattr(fetch_dispatch, "dispatch_specialized_fetch",
                        lambda *a, **k: (called.__setitem__("dispatch", True) or None))
    out = fetch_early.try_early_fetch(
        "https://mp.weixin.qq.com/s?__biz=t&mid=1", max_chars=800, timeout=5.0,
        deadline_s=5.0, need_html=False, actions=None,
        force_browser=False, use_browser_fallback=False,
    )
    assert out is not None and out["success"] is False
    assert "预算耗尽" in out["error"]
    assert called["dispatch"] is False


def test_fetch_v3_keeps_optimized_url_for_main_chain(chain_env, monkeypatch):
    """拆出 fetch_early 后，_optimize_url 的结果仍必须传递给主链缓存与抓取逻辑。"""
    import fetch_v3
    import zhihu_answer_fetch
    import video_fetch
    import fetch_dispatch

    monkeypatch.setattr(zhihu_answer_fetch, "match_answer", lambda u: False)
    monkeypatch.setattr(video_fetch, "fetch_video", lambda *a, **k: None)
    monkeypatch.setattr(fetch_dispatch, "dispatch_specialized_fetch", lambda *a, **k: None)
    monkeypatch.setattr(fetch_v3, "_optimize_url", lambda u: u.replace("http://", "https://") + "?opt=1")
    seen = {}

    def _fake_http(url, *a, **k):
        seen["url"] = url
        return {"url": url, "content": "ok body " * 20, "length": 160, "success": True}

    monkeypatch.setattr(fetch_v3, "_http_fetch", _fake_http)
    fetch_v3.fetch_v3("http://example.com/a", max_chars=800, timeout=3.0, deadline_s=5.0, skip_cache=True)
    assert seen["url"] == "https://example.com/a?opt=1"
