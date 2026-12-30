#!/usr/bin/env python3
"""wechat_mp 公众号文章直连引擎与查询改写护栏测试（离线，mock 网络）。"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import engines_builders_tech as EBT  # noqa: E402
import query_rewriter  # noqa: E402


def test_clean_query_strips_platform_words():
    assert EBT._wechat_clean_query("公众号 大模型") == "大模型"
    assert EBT._wechat_clean_query("搜公众号 数字人 带货") == "数字人 带货"
    assert EBT._wechat_clean_query("微信公众号 固态电池") == "固态电池"
    assert EBT._wechat_clean_query("微信文章 人工智能 教育") == "人工智能 教育"
    assert EBT._wechat_clean_query("公众号") == ""


def test_article_key_accepts_only_wechat_articles():
    assert EBT._wechat_article_key("https://mp.weixin.qq.com/s/Bb5BH4cMV2fDRS2Dm2Y_qg") == "s:Bb5BH4cMV2fDRS2Dm2Y_qg"
    long_url = "https://mp.weixin.qq.com/s?__biz=MzUzNjE3NzQ3Nw%3D%3D&idx=1&mid=2247484500&sn=abc"
    assert EBT._wechat_article_key(long_url) == "b:MzUzNjE3NzQ3Nw==:2247484500:1"
    assert EBT._wechat_article_key("https://mp.weixin.qq.com/mp/appmsgalbum?__biz=x") == ""
    assert EBT._wechat_article_key("https://mp.weixin.qq.com/mp/homepage?__biz=x") == ""
    assert EBT._wechat_article_key("https://kf.qq.com/faq/1.html") == ""
    assert EBT._wechat_article_key("https://example.com/s/abc") == ""


def test_token_hit_requires_whole_query_token():
    assert EBT._wechat_token_hit("固态电池", "固态电池｜产业化加速")
    assert not EBT._wechat_token_hit("固态电池", "一文了解锂电池")  # 只命中子串「电池」不算
    assert EBT._wechat_token_hit("大模型 教育", "教育领域大模型技术与应用")


def _row(title, url, snippet=""):
    return {"title": title, "url": url, "snippet": snippet, "account": "", "_key": EBT._wechat_article_key(url)}


def test_builder_enriches_and_drops_invalid_and_irrelevant(monkeypatch):
    calls = []
    def fake_rows(q, backend, want, to, mode):
        calls.append(backend)
        return [
            _row("固态电池｜产业化加速", "https://mp.weixin.qq.com/s/AAA", "半固态放量"),
            _row("固态电池 参数错误页", "https://mp.weixin.qq.com/s/BBB", "x"),
            _row("无关文章", "https://mp.weixin.qq.com/s/CCC", "无关"),
            _row("非文章页", "https://mp.weixin.qq.com/mp/appmsgalbum?__biz=x", ""),
        ]
    def fake_meta(url, to):
        if url.endswith("/AAA"): return {"title": "固态电池｜产业化加速（富化）", "snippet": "富化摘要", "account": "电池研究"}
        if url.endswith("/BBB"): return {}  # 参数错误/删稿页
        return None
    monkeypatch.setattr(EBT, "_wechat_backend_rows", fake_rows)
    monkeypatch.setattr(EBT, "_wechat_fetch_meta", fake_meta)
    monkeypatch.setattr(EBT, "_wechat_yuanbao_web_rows", lambda *a, **k: [])
    monkeypatch.setattr(EBT, "_wechat_backend_ready", lambda *a, **k: True)
    eng = EBT._build_wechat_mp_engine({"_name": "wechat_mp", "timeout": 5})
    rows = eng("微信公众号 固态电池", 5)
    assert calls == ["exa"]
    assert len(rows) == 1
    r = rows[0]
    assert r["title"] == "固态电池｜产业化加速（富化）"
    assert r["snippet"] == "富化摘要"
    assert r["account"] == "电池研究"
    assert r["source"] == "wechat_mp"
    assert r["url"].endswith("/AAA")


def test_builder_falls_back_to_next_backend(monkeypatch):
    seen = []
    def fake_rows(q, backend, want, to, mode):
        seen.append(backend)
        if backend == "exa": return []
        return [_row("大模型入门", "https://mp.weixin.qq.com/s/DDD", "大模型 科普")]
    monkeypatch.setattr(EBT, "_wechat_backend_rows", fake_rows)
    monkeypatch.setattr(EBT, "_wechat_fetch_meta", lambda u, t: None)
    monkeypatch.setattr(EBT, "_wechat_yuanbao_web_rows", lambda *a, **k: [])
    monkeypatch.setattr(EBT, "_wechat_backend_ready", lambda *a, **k: True)
    eng = EBT._build_wechat_mp_engine({"_name": "wechat_mp", "timeout": 5})
    rows = eng("公众号 大模型", 5)
    assert seen == ["exa", "deepseek_search"]
    assert len(rows) == 1 and rows[0]["url"].endswith("/DDD")


def test_rewriter_skips_wechat_platform_queries():
    for q in ["微信公众号 固态电池", "公众号 大模型", "微信文章 人工智能 教育", "搜公众号 数字人"]:
        r = query_rewriter.rewrite_query(q)
        assert not r.get("rewritten"), f"{q} 不应被品牌消歧扩写：{r}"
    # 对照：普通「微信」查询仍走原扩写路径（不误伤）
    r = query_rewriter.rewrite_query("微信 小程序 开发")
    assert r.get("rewritten") or r.get("reason") == "无需改写"


def test_yuanbao_registered_as_wechat_topic_fallback():
    """元宝索引不含 mp.weixin（Site 过滤实测 0 条），只能做公众号域的主题兜底源。"""
    import yaml
    root = Path(__file__).resolve().parent.parent
    cfg = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))
    dom = next(d for d in cfg["domains"] if d["name"] == "wechat_search")
    combo = dom["engines_combo"]
    assert "wechat_mp" in combo and "yuanbao" in combo
    assert combo.index("yuanbao") == combo.index("wechat_mp") + 1  # 紧随文章直连源之后
    import route_policy
    assert "yuanbao" in route_policy._VERTICAL_NEW_SOURCE["wechat_search"]


_YB_CARD = (
    '<article class="result-card" data-log="{&quot;$click&quot;:false}">'
    '<a href="http://mp.weixin.qq.com/s?src=11&amp;timestamp=1798532741&amp;ver=7177&amp;signature=ABCdef123&amp;new=1" data-log="{&quot;linkid&quot;:&quot;source&quot;}">'
    '<span class="truncate text-yb-summary leading-yb-caption text-yb-primary">题材公社</span>'
    '<span class="flex-shrink-0">1天前</span></a>'
    '<a href="http://mp.weixin.qq.com/s?src=11&amp;timestamp=1798532741&amp;ver=7177&amp;signature=ABCdef123&amp;new=1" data-log="{&quot;linkid&quot;:&quot;title&quot;}">固态电池,15家核心公司</a>'
    '<a href="http://mp.weixin.qq.com/s?src=11&amp;timestamp=1798532741&amp;ver=7177&amp;signature=ABCdef123&amp;new=1" data-log="{&quot;linkid&quot;:&quot;summary&quot;}">'
    '<p class="mt-2">近期,丰田表示其全<em>固态电池</em>研发正按既定时间表推进</p></a>'
    '</article>'
)


def test_yuanbao_wechat_tab_parser():
    rows = EBT._wechat_yb_parse(_YB_CARD, 10)
    assert len(rows) == 1
    r = rows[0]
    assert r["title"] == "固态电池,15家核心公司"
    assert r["account"] == "题材公社"
    assert r["snippet"] == "近期,丰田表示其全固态电池研发正按既定时间表推进"
    assert r["url"].startswith("http://mp.weixin.qq.com/s?src=11")
    assert r["_key"].startswith("sig:")
    assert EBT._wechat_article_key(r["url"]).startswith("sig:")
    assert r.get("published_at")  # 1天前 → ISO 日期


def test_yuanbao_time_normalization():
    import re
    today = EBT._wechat_yb_time("今天")
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", today)
    assert EBT._wechat_yb_time("2026-12-22") == "2026-12-22"
    assert EBT._wechat_yb_time("5天前") < today
    assert EBT._wechat_yb_time("昨天") < today


def test_yuanbao_backend_respects_cooldown(monkeypatch):
    monkeypatch.setitem(EBT._WECHAT_YB_STATE, "cooldown_until", 9e18)
    assert EBT._wechat_yuanbao_web_rows("固态电池", 5, 5) == []


def test_engine_prefers_yuanbao_rows_without_page_enrichment(monkeypatch):
    calls = {"enrich": 0}
    def fake_yb(q, want, to):
        return [{"title": "固态电池,15家核心公司", "url": "http://mp.weixin.qq.com/s?src=11&timestamp=1&signature=S1", "snippet": "固态电池 研发进展", "account": "题材公社", "published_at": "2026-12-28", "_key": "sig:S1"}]
    monkeypatch.setattr(EBT, "_wechat_yuanbao_web_rows", fake_yb)
    monkeypatch.setattr(EBT, "_wechat_backend_rows", lambda *a, **k: [])
    monkeypatch.setattr(EBT, "_wechat_fetch_meta", lambda *a, **k: calls.__setitem__("enrich", calls["enrich"] + 1) or None)
    monkeypatch.setattr(EBT, "_wechat_backend_ready", lambda *a, **k: True)
    eng = EBT._build_wechat_mp_engine({"_name": "wechat_mp", "timeout": 5})
    rows = eng("微信公众号 固态电池", 5)
    assert len(rows) == 1
    assert rows[0]["account"] == "题材公社"
    assert rows[0]["published_at"] == "2026-12-28"
    assert rows[0]["source"] == "wechat_mp"
    assert calls["enrich"] == 0


def test_wechat_intent_detected_in_query_understanding():
    from query_understanding import classify_intents
    for q in ["微信搜一搜 固态电池", "微信 搜一搜 固态电池", "微信推文 固态电池", "固态电池 微信文章",
              "搜一搜 公众号 固态电池", "搜一搜 微信文章 固态电池"]:
        assert "wechat_article" in classify_intents(q), q
    # 不误伤：微信支付 / 普通主题词 / 裸「搜一搜」（通用动词，不是微信信号）
    assert "wechat_article" not in classify_intents("微信支付 怎么退款")
    assert "wechat_article" not in classify_intents("固态电池")
    for q in ["帮我搜一搜 天气", "搜一搜 固态电池", "搜一搜 是什么", "搜一搜 Python 教程"]:
        assert "wechat_article" not in classify_intents(q), q


def test_wechat_intent_routes_to_wechat_search_early():
    from route import route_query
    for q in ["微信搜一搜 固态电池", "微信 搜一搜 固态电池", "微信推文 固态电池"]:
        d = route_query(q, mode="auto", depth="fast")
        assert d.get("domain") == "wechat_search", (q, d.get("domain"))
    # 不误伤：微信支付、纯主题词、裸「搜一搜」仍走通用域
    assert route_query("微信支付 怎么退款", mode="auto", depth="fast").get("domain") != "wechat_search"
    assert route_query("固态电池", mode="auto", depth="fast").get("domain") != "wechat_search"
    for q in ["帮我搜一搜 天气", "搜一搜 固态电池", "搜一搜 是什么"]:
        d = route_query(q, mode="auto", depth="fast")
        assert d.get("domain") != "wechat_search", (q, d.get("domain"))
