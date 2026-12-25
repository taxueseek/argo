#!/usr/bin/env python3
"""test_feed_engine.py — 多份 RSS 种子注册表的离线契约。

锁六件事，全部打桩 http_open，不碰网络：
  1. 多份种子按查询合并，标题只给声明了 label 的那份加「出处 · 」
  2. 一份下载失败，其余照常返回
  3. 纯中文查询不下载英文种子，也不返回英文条目
  4. 纯拉丁查询不下载只声明 zh 的种子
  5. 单份热榜引擎忽略查询、不加出处前缀、超时不切片
  6. 带 BOM 的 XML 能解析；缓存里的标题不被出处前缀改写
"""

import os
import sys
import time
import urllib.error

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.join(os.path.dirname(SCRIPT_DIR), "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import engines_builders_feeds as ebf  # noqa: E402


def _rss(title: str, link: str, description: str = "") -> bytes:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<rss version=\"2.0\"><channel><item>"
        f"<title>{title}</title><link>{link}</link>"
        f"<description>{description}</description>"
        "</item></channel></rss>"
    )
    return xml.encode("utf-8")


_FED = "https://example.test/fed"
_SOL = "https://example.test/solidot"
_DOWN = "https://example.test/down"
_HOT = "https://example.test/guardian"
_BARE = "https://example.test/bare"

_BODIES = {
    _FED: _rss("Federal Reserve holds rates", f"{_FED}/1", "FOMC statement"),
    _SOL: _rss("量子计算新进展", f"{_SOL}/1", "奇客"),
    _HOT: _rss("World desk overnight", f"{_HOT}/1", "a dispatch"),
    _BARE: _rss("Federal Reserve calendar", f"{_BARE}/1", "press"),
}


class _Body:
    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _install(monkeypatch, bodies=None, fail=()):
    """替换 http_open。返回 (请求过的 url, 每次的 timeout)。"""
    ebf._feed_cache.clear()
    seen_urls: list[str] = []
    seen_timeouts: list[float] = []
    table = dict(_BODIES)
    if bodies:
        table.update(bodies)
    failed = set(fail)

    def fake(req, timeout=10.0, engine=""):
        url = req.full_url
        seen_urls.append(url)
        seen_timeouts.append(timeout)
        if url in failed:
            raise urllib.error.URLError("down")
        if url not in table:
            raise urllib.error.URLError(f"unmapped {url}")
        return _Body(table[url])

    monkeypatch.setattr(ebf, "http_open", fake)
    return seen_urls, seen_timeouts


def _multi_spec():
    return {
        "_name": "feed",
        "engine_id": "feed",
        "feed_mode": "filter",
        "timeout": 12,
        "langs": ["en", "zh"],
        "feeds": [
            {"url": _FED, "label": "美联储", "langs": ["en"]},
            {"url": _SOL, "label": "Solidot", "langs": ["zh"]},
            {"url": _DOWN, "label": "挂了", "langs": ["en"]},
            {"url": _BARE, "label": "", "langs": ["en"]},
        ],
    }


def test_filter_merges_labeled_and_unlabeled(monkeypatch):
    seen, timeouts = _install(monkeypatch, fail=(_DOWN,))
    engine = ebf._build_rss_feed_engine(_multi_spec())
    rows = engine("Federal Reserve", n=10)
    titles = [r["title"] for r in rows]
    assert titles == [
        "美联储 · Federal Reserve holds rates",
        "Federal Reserve calendar",
    ]
    assert all(r["source"] == "feed" for r in rows)
    assert _SOL not in seen
    assert _DOWN in seen
    assert all(t <= 8.0 for t in timeouts)


def test_one_feed_down_keeps_the_rest(monkeypatch):
    _install(monkeypatch, fail=(_DOWN,))
    engine = ebf._build_rss_feed_engine(_multi_spec())
    rows = engine("Federal", n=10)
    assert len(rows) == 2
    assert rows[0]["url"] == f"{_FED}/1"


def test_pure_cjk_skips_english_feeds(monkeypatch):
    seen, _ = _install(monkeypatch, fail=(_DOWN,))
    engine = ebf._build_rss_feed_engine(_multi_spec())
    rows = engine("量子计算", n=10)
    assert [r["title"] for r in rows] == ["Solidot · 量子计算新进展"]
    assert seen == [_SOL]


def test_pure_latin_skips_zh_only_feed(monkeypatch):
    seen, _ = _install(monkeypatch, fail=(_DOWN,))
    engine = ebf._build_rss_feed_engine(_multi_spec())
    engine("Federal Reserve", n=10)
    assert _SOL not in seen
    assert _FED in seen


def test_hot_single_feed_ignores_query_and_keeps_timeout(monkeypatch):
    seen, timeouts = _install(monkeypatch)
    engine = ebf._build_rss_feed_engine({
        "_name": "guardian_rss",
        "feed_mode": "hot",
        "timeout": 12,
        "feed_url": _HOT,
        "langs": ["en"],
    })
    rows = engine("量子计算完全无关", n=5)
    assert len(rows) == 1
    assert rows[0]["title"] == "World desk overnight"
    assert rows[0]["source"] == "guardian_rss"
    assert seen == [_HOT]
    assert timeouts == [12.0]


def test_single_feed_filter_has_no_label_and_skips_cjk_fetch(monkeypatch):
    seen, _ = _install(monkeypatch)
    engine = ebf._build_rss_feed_engine({
        "_name": "factcheck_org",
        "feed_mode": "filter",
        "feed_url": _FED,
        "langs": ["en"],
    })
    hit = engine("Federal", n=5)
    assert hit[0]["title"] == "Federal Reserve holds rates"
    miss = engine("量子计算", n=5)
    assert miss == []
    assert seen == [_FED]


def test_bom_parses_and_cache_is_not_rewritten(monkeypatch):
    bom = b"\xef\xbb\xbf" + _rss(
        "Federal Reserve calendar", f"{_FED}/bom", "press")
    seen, _ = _install(monkeypatch, bodies={_FED: bom})
    spec = {
        "_name": "feed",
        "feed_mode": "filter",
        "langs": ["en", "zh"],
        "feeds": [{"url": _FED, "label": "美联储", "langs": ["en"]}],
    }
    engine = ebf._build_rss_feed_engine(spec)
    first = engine("Federal", n=5)
    second = engine("Federal", n=5)
    assert first[0]["title"] == "美联储 · Federal Reserve calendar"
    assert second[0]["title"] == "美联储 · Federal Reserve calendar"
    assert seen == [_FED]
    cached = ebf._feed_cache[_FED][1][0]["title"]
    assert cached == "Federal Reserve calendar"


def test_multi_feed_shares_call_budget(monkeypatch):
    """调用方传入的超时是整次预算，并发扇出的每份种子超时均不得超过该预算。"""
    _, timeouts = _install(monkeypatch, fail=(_DOWN,))
    engine = ebf._build_rss_feed_engine(_multi_spec())
    engine("Federal Reserve", n=5, _timeout=6)
    assert timeouts
    assert all(0 < t <= 6.01 for t in timeouts), timeouts


def test_stopwords_only_returns_empty(monkeypatch):
    _install(monkeypatch)
    engine = ebf._build_rss_feed_engine({
        "_name": "factcheck_org",
        "feed_mode": "filter",
        "feed_url": _FED,
        "langs": ["en"],
    })
    assert engine("the latest news", n=5) == []


# ── 单份种子的调用预算（2026-11-30）──────────────────────────────────────────
# 实测：cisa_alerts 传 timeout=2（半开探测收紧值）跑了 10s——单份种子此前完全
# 不看调用方超时，两个尝试各用满声明值 12s，一次调用最坏 24-30s。

def _single_spec(timeout: float = 12) -> dict:
    return {"_name": "cisa_alerts", "feed_mode": "filter", "timeout": timeout,
            "feed_url": _HOT, "langs": ["en"]}


def _recording_http(monkeypatch, first_call=None):
    """替换 http_open：记录每次尝试拿到的 timeout；first_call 给了就替第一次调用。"""
    ebf._feed_cache.clear()
    timeouts: list[float] = []
    body = _Body(_BODIES[_HOT])

    def fake(req, timeout=10.0, engine=""):
        timeouts.append(float(timeout))
        if first_call and len(timeouts) == 1:
            return first_call(timeout)
        return body

    monkeypatch.setattr(ebf, "http_open", fake)
    return timeouts


def test_single_feed_probe_tight_timeout_is_honored(monkeypatch):
    def fail(timeout):
        raise urllib.error.URLError("tls eof")

    timeouts = _recording_http(monkeypatch, first_call=fail)
    engine = ebf._build_rss_feed_engine(_single_spec())
    assert engine("Vulnerabilities", n=5, _timeout=2.0) == []
    # 旧实现：[12.0, 12.0]——半开探测收紧到 2s 对单份种子完全不生效（实测跑 10s）
    assert timeouts, "预算 2s 足够发起尝试"
    assert all(t <= 2.0 + 1e-6 for t in timeouts), timeouts


def test_single_feed_retry_only_gets_remaining_budget(monkeypatch):
    def flaky_first(timeout):
        time.sleep(0.45)                      # 首试用掉 0.45s 后失败
        raise urllib.error.URLError("tls eof")

    timeouts = _recording_http(monkeypatch, first_call=flaky_first)
    engine = ebf._build_rss_feed_engine(_single_spec())
    rows = engine("World desk", n=5, _timeout=1.0)
    assert len(rows) == 1, "预算还剩，重试应成功取回种子"
    assert len(timeouts) == 2, timeouts
    assert timeouts[0] <= 1.0 + 1e-6, timeouts
    # 重试只吃剩余量（约 0.55s），不再拿满 1s，更不是声明值 12s
    assert 0.4 <= timeouts[1] <= 0.6, timeouts


def test_single_feed_no_retry_once_budget_is_spent(monkeypatch):
    def flaky_first(timeout):
        time.sleep(0.9)                       # 首试基本用完 1s 预算
        raise urllib.error.URLError("tls eof")

    timeouts = _recording_http(monkeypatch, first_call=flaky_first)
    engine = ebf._build_rss_feed_engine(_single_spec())
    assert engine("World desk", n=5, _timeout=1.0) == []
    assert len(timeouts) == 1, f"预算已尽仍重试：{timeouts}"


def test_single_feed_keeps_declared_ceiling_when_budget_is_loose(monkeypatch):
    timeouts = _recording_http(monkeypatch)
    engine = ebf._build_rss_feed_engine(_single_spec())
    engine("World desk", n=5, _timeout=30)
    assert timeouts == [12.0], "声明超时仍是每次尝试的上限"


def test_en_only_filter_short_circuits_when_latin_terms_cannot_meet_min_ratio(monkeypatch):
    """纯英文 filter 源面对中文词占比过高、非 CJK 词占比低于 min_ratio 的查询直接短路。"""
    seen, _ = _install(monkeypatch)
    engine = ebf._build_rss_feed_engine({
        "_name": "eng_blogs",
        "feed_mode": "filter",
        "timeout": 12,
        "langs": ["en"],
        "feeds": [{"url": _FED, "label": "Fed", "langs": ["en"]}],
    })
    # 6 词中仅 1 个英文词（1/6 = 0.167 < 0.34），数学上绝不可能达标，不得发网络请求
    assert engine("国内 搜索引擎 延迟 对比 评测 API", n=5) == []
    assert seen == [], f"不可能达标的中文主导混合查询不应下载英文 RSS：{seen}"

    # 英文词占比达标（2/3 >= 0.34）的混合查询照常放行
    rows = engine("Federal Reserve 利率", n=5)
    assert [r["title"] for r in rows] == ["Fed · Federal Reserve holds rates"]
    assert seen == [_FED]


def test_feed_cache_respects_skip_cache_and_argo_no_cache(monkeypatch, tmp_path):
    """skip_cache=True 与 ARGO_NO_CACHE=1 均必须绕过内存和磁盘 feed_cache.json。"""
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("ARGO_NO_CACHE", raising=False)
    live_url = "https://feeds.demo.invalid/rss"
    seen, _ = _install(monkeypatch, bodies={
        live_url: _rss("Federal Reserve holds rates", f"{live_url}/1", "FOMC statement"),
    })
    spec = {
        "_name": "eng_blogs",
        "feed_mode": "filter",
        "timeout": 12,
        "langs": ["en"],
        "feeds": [{"url": live_url, "label": "Demo", "langs": ["en"]}],
    }
    engine = ebf._build_rss_feed_engine(spec)

    # 首次正常拉取并写入磁盘缓存
    assert len(engine("Federal Reserve", n=5)) == 1
    assert len(seen) == 1
    assert (tmp_path / "feed_cache.json").is_file()

    # 正常二次调用命中缓存，不发网络请求
    assert len(engine("Federal Reserve", n=5)) == 1
    assert len(seen) == 1

    # skip_cache=True 必须绕过内存和磁盘缓存重新请求
    assert len(engine("Federal Reserve", n=5, skip_cache=True)) == 1
    assert len(seen) == 2

    # ARGO_NO_CACHE=1 即使内存已清空，也不得读磁盘 feed_cache.json
    ebf._feed_cache.clear()
    monkeypatch.setenv("ARGO_NO_CACHE", "1")
    assert len(engine("Federal Reserve", n=5)) == 1
    assert len(seen) == 3


def test_multi_feed_fetches_in_parallel_and_preserves_order_20261225(monkeypatch):
    """多源 RSS 聚合必须有界并发扇出且按声明顺序合并，不再串行叠加延迟。"""
    ebf._feed_cache.clear()
    monkeypatch.setenv("ARGO_NO_CACHE", "1")
    urls = [f"https://example.test/par-{i}" for i in range(4)]
    bodies = {u: _rss(f"Federal Reserve item {i}", f"{u}/1", "FOMC") for i, u in enumerate(urls)}

    def slow_http(req, timeout=10.0, engine=""):
        time.sleep(0.25)
        return _Body(bodies[req.full_url])

    monkeypatch.setattr(ebf, "http_open", slow_http)
    spec = {
        "_name": "eng_blogs",
        "feed_mode": "filter",
        "timeout": 12,
        "langs": ["en"],
        "feeds": [{"url": u, "label": f"S{i}", "langs": ["en"]} for i, u in enumerate(urls)],
    }
    engine = ebf._build_rss_feed_engine(spec)
    t0 = time.perf_counter()
    rows = engine("Federal Reserve", n=10, _timeout=5.0)
    wall = time.perf_counter() - t0
    # 4 份各睡 0.25s：串行 >= 1.0s，并发应远低于 0.7s
    assert wall < 0.7, f"多源 RSS 仍在串行拉取，耗时 {wall:.2f}s"
    assert [r["title"] for r in rows] == [f"S{i} · Federal Reserve item {i}" for i in range(4)]


def test_multi_feed_stalled_leader_does_not_discard_finished_sources_20261226(monkeypatch):
    """队头种子拖到截止时间时，已成功返回的其他种子必须保留。

    此前按声明顺序逐个等待，轮到后续种子时「剩余预算 <= 0」即一律取消：卡住的第一份
    会把早已完成的其余种子一起丢掉，整个引擎返回空。
    """
    ebf._feed_cache.clear()
    monkeypatch.setenv("ARGO_NO_CACHE", "1")
    urls = [f"https://example.test/hol-{i}" for i in range(3)]
    bodies = {u: _rss(f"Federal Reserve item {i}", f"{u}/1", "FOMC") for i, u in enumerate(urls)}

    def http(req, timeout=10.0, engine=""):
        # 第一份（队头）卡住到截止之后，其余两份很快返回
        time.sleep(1.0 if req.full_url == urls[0] else 0.05)
        return _Body(bodies[req.full_url])

    monkeypatch.setattr(ebf, "http_open", http)
    spec = {
        "_name": "eng_blogs",
        "feed_mode": "filter",
        "timeout": 12,
        "langs": ["en"],
        "feeds": [{"url": u, "label": f"S{i}", "langs": ["en"]} for i, u in enumerate(urls)],
    }
    engine = ebf._build_rss_feed_engine(spec)
    t0 = time.perf_counter()
    # 预算须 >= _MIN_ATTEMPT_S(0.4s)，否则任何种子都不会发起请求
    rows = engine("Federal Reserve", n=10, _timeout=0.5)
    wall = time.perf_counter() - t0
    assert wall < 0.8, f"队头卡住时仍等到它结束，耗时 {wall:.2f}s"
    assert [r["title"] for r in rows] == [f"S{i} · Federal Reserve item {i}" for i in (1, 2)], (
        f"已完成的种子被卡住的队头连带丢弃: {[r['title'] for r in rows]}")


