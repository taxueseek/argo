"""fetch_v3 微信公众号前置分支测试：分流正确、失败诚实、旁路让路。

分支契约（2026-11-07）：mp.weixin 文章 URL 委托 wechat_article.fetch_wechat_article
（`argo wx` 同一实现）；三通道全败返回结构化失败而非落回通用链——通用链对
mp.weixin 只会拿 JS 骨架冒充成功，那是本分支要修的病灶本身。
"""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import pytest  # noqa: E402

import fetch_v3  # noqa: E402

WX_URL = "https://mp.weixin.qq.com/s?__biz=test&mid=1&idx=1&sn=abc"


@pytest.fixture()
def wx_stub(monkeypatch):
    """受控 wechat_article：工厂闭包持状态（不走类属性陷阱），隔离网络。"""
    state = {"calls": [], "result": {}}

    def _fetch(url):
        state["calls"].append(url)
        return dict(state["result"])

    mod = types.ModuleType("wechat_article")
    mod.fetch_wechat_article = _fetch
    monkeypatch.setitem(sys.modules, "wechat_article", mod)
    monkeypatch.setitem(sys.modules, "robots_guard",
                        types.SimpleNamespace(robots_blocked=lambda *a, **k: False))
    return state


def _ok_result():
    return {"ok": True, "title": "标题", "author": "作者",
            "publish_time": "2026-11-07", "content": "正文" * 100,
            "char_count": 200, "fetch_method": "http_direct",
            "images": [], "image_count": 0}


@pytest.fixture()
def offline_http(monkeypatch):
    """通用链网络出口按真实契约打桩：HttpClient 返回 599 失败响应而非抛异常，
    open_url 返回空响应上下文——让降级链离线走完，而不是被桩子炸穿。"""

    class _DeadClient:
        def __init__(self, *a, **k):
            pass

        def get(self, *a, **k):
            return {"status": 599, "text": "", "headers": {}}

        get_impersonated = get
        post = get

    fake_http = types.ModuleType("http_client")
    fake_http.HttpClient = _DeadClient

    class _EmptyResp:
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b""

    monkeypatch.setitem(sys.modules, "http_client", fake_http)
    monkeypatch.setattr(fetch_v3, "open_url", lambda *a, **k: _EmptyResp())


# ── 域名判定 ────────────────────────────────────────────────────────────────

def test_wechat_url_predicate():
    assert fetch_v3._is_wechat_article_url(
        "https://mp.weixin.qq.com/s?__biz=x")
    assert fetch_v3._is_wechat_article_url(
        "https://mp.weixin.qq.com/s/abc123")
    assert not fetch_v3._is_wechat_article_url("https://example.com/s/page")
    assert not fetch_v3._is_wechat_article_url("https://weixin.qq.com/cgi-bin/x")


# ── 分流行为 ────────────────────────────────────────────────────────────────

def test_wechat_url_delegates_to_wx_chain(wx_stub):
    wx_stub["result"] = _ok_result()
    out = fetch_v3.fetch_v3(WX_URL, skip_cache=True,
                            use_browser_fallback=False)
    assert wx_stub["calls"] == [WX_URL]
    assert out["success"] is True
    assert out["fetch_method"].startswith("wechat:")
    assert out["title"] == "标题"
    assert out["author"] == "作者"
    assert out["cached"] is False


def test_wechat_failure_is_structured_not_generic_fallback(wx_stub):
    wx_stub["result"] = {"ok": False, "error": "所有通道均失败"}
    out = fetch_v3.fetch_v3(WX_URL, skip_cache=True,
                            use_browser_fallback=False)
    assert wx_stub["calls"] == [WX_URL]  # 只调一次专用链，无第二落点
    assert out["success"] is False
    assert out["fetch_method"] == "wechat_failed"
    assert "所有通道均失败" in out["error"]


def test_wechat_branch_runs_before_robots_gate(wx_stub, monkeypatch):
    """顺序回归（2026-11-15 实跑抓到）：mp.weixin.qq.com/robots.txt 是
    User-agent: * Disallow: /，robots 闸若先于专用分支执行，分支对它唯一
    服务的 URL 永不可达（6ebb625 曾放闸后，实跑复现 robots_blocked）。
    robots 判 blocked 也必须先走微信专用链；其余 URL 的 robots 合规不变。"""
    monkeypatch.setitem(sys.modules, "robots_guard",
                        types.SimpleNamespace(robots_blocked=lambda *a, **k: True))
    wx_stub["result"] = _ok_result()
    out = fetch_v3.fetch_v3(WX_URL, skip_cache=True,
                            use_browser_fallback=False)
    assert wx_stub["calls"] == [WX_URL]
    assert out["success"] is True
    assert out["fetch_method"].startswith("wechat:")
    assert out["title"] == "标题"


def test_explicit_html_intent_bypasses_wx_branch(wx_stub, offline_http):
    """need_html 是调用方的显式抓取意图：结构化提取车道必须让路。
    通用链以离线桩走完（599 全败），断言只关心 wx 链未被触发。"""
    out = fetch_v3.fetch_v3(WX_URL, skip_cache=True, need_html=True,
                            use_browser_fallback=False)
    assert wx_stub["calls"] == []
    assert out["success"] is False  # 离线桩下通用链必然失败，不伪装成功


def test_non_wechat_url_never_hits_wx_chain(wx_stub, offline_http):
    """域名分流只在 mp.weixin 文章 URL 生效，其他 URL 不多付一次函数调用。"""
    fetch_v3.fetch_v3("https://example.com/some/page", skip_cache=True,
                      need_html=True, use_browser_fallback=False)
    assert wx_stub["calls"] == []


@pytest.mark.parametrize("url,expected", [
    ("https://mp.weixin.qq.com/s?__biz=1&mid=2", True),
    ("https://mp.weixin.qq.com/s/AbCdEf", True),
    ("http://MP.WEIXIN.QQ.COM/s/x", True),
    ("https://r.jina.ai/https://mp.weixin.qq.com/s/abc", False),
    ("https://example.com/?ref=mp.weixin.qq.com/s", False),
    ("https://mp.weixin.qq.com/mp/profile_ext?action=home", False),
    ("https://mp.weixin.qq.com/search", False),
])
def test_wechat_url_matches_host_and_path(url, expected):
    """判定看 host+path：代理 URL、query 里夹带的微信链接不分流。"""
    assert fetch_v3._is_wechat_article_url(url) is expected


def test_wechat_full_mode_max_chars_zero_returns_full_content(monkeypatch, tmp_path):
    """回归：max_chars=0（--full / --offset 重抓）绝不可因 [:0] 切片返回空正文。"""
    import wechat_article
    monkeypatch.setenv("ARGO_FULLTEXT_DIR", str(tmp_path))
    body = "甲" * 2000 + "乙" * 2000 + "丙" * 882
    monkeypatch.setattr(wechat_article, "fetch_wechat_article", lambda url: {
        "ok": True, "url": url, "title": "长文测试", "author": "测试号",
        "publish_time": "2026-11-28", "char_count": len(body),
        "images": ["https://mmbiz.qpic.cn/1", "https://mmbiz.qpic.cn/2"],
        "content": body, "fetch_method": "http_direct", "is_fulltext": True,
    })
    out = fetch_v3.fetch_v3(WX_URL, max_chars=0, skip_cache=True)
    assert out["success"] is True
    assert len(out["content"]) == 4882
    assert out["full_length"] == 4882
    assert out["image_count"] == 2
    assert out["full_text_path"]


def test_wechat_archives_over_2000_and_offset_reuses_archive(monkeypatch, tmp_path):
    """首次抓取 4882 字微信文章自动落盘存档；后续 --offset 翻页直接复用存档、零重抓。"""
    import types
    import wechat_article
    monkeypatch.setenv("ARGO_FULLTEXT_DIR", str(tmp_path))
    calls = []
    body = "A" * 2000 + "B" * 2000 + "C" * 882

    def fake_wx(url):
        calls.append(url)
        return {
            "ok": True, "url": url, "title": "长文", "author": "号主",
            "char_count": len(body), "images": [], "content": body,
            "fetch_method": "http_direct", "is_fulltext": True,
        }

    monkeypatch.setattr(wechat_article, "fetch_wechat_article", fake_wx)
    first = fetch_v3.fetch_v3(WX_URL, max_chars=8000, skip_cache=True)
    assert first["success"] is True
    assert first["full_length"] == 4882
    assert first["full_text_path"]
    assert len(calls) == 1

    # 翻页读取第 2000..4000 字：必须命中本地存档，不再触发网络抓取
    args = types.SimpleNamespace(offset=2000, limit=2000, timeout=5.0, browser=False, no_fallback=True)
    page2 = fetch_v3._full_view(WX_URL, args)
    assert page2["full_source"] == "archive"
    assert page2["content"] == "B" * 2000
    assert page2["total_length"] == 4882
    assert len(calls) == 1  # 未再次请求微信


def test_wechat_channel_attempts_and_sogou_non_fulltext(monkeypatch):
    """短壳 HTTP + CDP 失败时记录各通道原因；搜狗兜底显式标 is_fulltext=False。"""
    import wechat_article
    monkeypatch.setattr(wechat_article, "_http_fetch", lambda url, timeout=5: {"ok": True, "content": "", "title": ""})
    monkeypatch.setattr(wechat_article, "_cdp_fetch", lambda url, timeout=15: {"ok": False, "error": "Chrome 未启动"})
    monkeypatch.setattr(wechat_article, "_sogou_fallback", lambda url: {
        "ok": True, "url": url, "title": "摘要标题", "content": "这是一段超过六十字符的搜狗搜索摘要内容用于验证非全文标记是否透传。" * 2,
        "char_count": 72, "images": [], "fetch_method": "sogou_fallback", "is_fulltext": False,
    })
    res = wechat_article.fetch_wechat_article(WX_URL)
    assert res["ok"] is True
    assert res["is_fulltext"] is False
    assert len(res["attempts"]) == 3
    assert "http_short_shell" in res["attempts"][0]["reason"]
    assert "Chrome 未启动" in res["attempts"][1]["reason"]

    # 三通道全败时错误信息透传具体原因
    monkeypatch.setattr(wechat_article, "_sogou_fallback", lambda url: {"ok": False, "error": "搜狗无结果"})
    fail = wechat_article.fetch_wechat_article(WX_URL)
    assert fail["ok"] is False
    assert "http_short_shell" in fail["error"]
    assert "Chrome 未启动" in fail["error"]
    assert "搜狗无结果" in fail["error"]


def test_fetch_cli_output_shows_displayed_archive_and_non_fulltext(capsys):
    """终端截断提示区分展示长度与全文长度，并标注存档路径与非全文兜底。"""
    import json
    from fetch_cli_output import print_result
    r = {
        "success": True, "fetch_method": "wechat:http_direct", "dispatch_handler": "wechat",
        "length": 4882, "full_length": 4882, "full_text_path": "/tmp/fake.txt",
        "url": WX_URL, "title": "测试文章", "content": "字" * 4882, "is_fulltext": False,
    }
    print_result(r, json_only=False, include_links=False, focus="", pre_focus_len=0, full=False, limit=0)
    out = capsys.readouterr().out
    first_line = json.loads(out.splitlines()[0])
    assert first_line["content_length"] == 4882
    assert first_line["displayed_length"] == 2000
    assert first_line["is_fulltext"] is False
    assert "[non-fulltext]" in out
    assert "终端展示截断" in out
    assert "/tmp/fake.txt" in out
