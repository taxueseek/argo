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
