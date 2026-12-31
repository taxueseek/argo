#!/usr/bin/env python3
"""test_alternating_repair_20270101.py — 多模型交替修复遗留的跨层矛盾的回归锁。

每条用例都对应一处「补丁叠加后两层说法不一致」的实测缺口：
1. 缓存命中回显：search_entry 手写白名单与 search_pipeline 回显字段脱节，
   同一请求首次与命中后 truncated / exclude_terms 等字段自相矛盾；
2. 广泛研究离题剔除：summary 在剔除前生成，仍引用被剔除的离题来源；
3. 开关文档：ARGO_WIDE_CITE_BIND 默认值已改为全预设自动开启，switches.md 仍写旧口径。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def test_cache_hit_echo_matches_first_response(monkeypatch):
    """带站点/排除词/时间窗的请求命中缓存后，回显字段必须与首次响应一致。

    缺陷：search_entry._hit 手写 10 字段白名单，search_pipeline 新存的
    early_stopped / exclude_terms / excluded_count / noise_dropped / lang_pref 等
    全部丢失；实测 truncated 由 true 翻 false，同一请求两次响应自相矛盾。
    """
    import search
    from cache import SearchCache

    def fake(q, e, **kw):
        return [
            {"title": "数据出境 安全评估", "url": "https://www.gov.cn/a",
             "snippet": "x", "source": "fake", "published_at": "2020-06-01"},
            {"title": "另一条 数据出境", "url": "https://www.gov.cn/b",
             "snippet": "y", "source": "fake"},
        ]

    monkeypatch.setattr(search, "engine_search", fake)
    cache = SearchCache(db_path=":memory:")
    kwargs = dict(engine="keenable_free", n=5, cache=cache, rewrite=False,
                  include_local=False, quiet=True, since="2020-01-01")
    first = search.super_search("数据出境 site:gov.cn -广告", **kwargs)
    second = search.super_search("数据出境 site:gov.cn -广告", **kwargs)
    assert first.get("cached") is not True
    assert second.get("cached") is True
    assert second["truncated"] == first["truncated"], (first["truncated"], second["truncated"])
    for key in ("exclude_terms", "excluded_count", "noise_dropped", "time_filtered",
                "time_filter_warning", "early_stopped", "rank_method", "minhash_removed",
                "image_dup_removed", "local_rerank_on", "funnel", "operators",
                "site_filter", "site_filtered", "lang_pref"):
        assert key in second, f"缓存命中丢了回显字段 {key}"
        assert second.get(key) == first.get(key), (key, first.get(key), second.get(key))


def test_off_topic_drop_rebuilds_track_summary(monkeypatch):
    """离题剔除后 summary 的条数与首要发现必须改用剔除后的列表。

    缺陷：summary 在过滤前拼接，剔除 1 条离题来源后仍写「命中 3 条信源」并把
    被剔除来源（Snake River）当作首要发现，与 row['sources'] / row['findings'] 矛盾。
    """
    import search
    import wide_research as wr

    hits = [
        {"title": "Snake River 农业报告", "url": "https://example.com/a",
         "snippet": "蛇河农业灌溉成本 0.9 美元", "score": 0.9, "source": "x"},
        {"title": "GPT Researcher 成本分析", "url": "https://gptr.dev/b",
         "snippet": "GPT Researcher 一次报告成本约 0.1 美元", "score": 0.8, "source": "x"},
        {"title": "GPT Researcher 定价", "url": "https://gptr.dev/c",
         "snippet": "GPT Researcher 定价 与 成本 说明", "score": 0.7, "source": "x"},
    ]
    monkeypatch.setattr(search, "super_search", lambda **kw: {
        "results": hits, "domain": "general", "engines_used": ["x"], "errors": {}, "route_reason": ""})
    question = "GPT Researcher 一次研究报告的成本是多少"
    track = {"id": "t1", "title": "成本", "question": question}
    row = wr._execute_track_search(track, max_results=5, timeout=5, depth="fast",
                                   mode="auto", shared_cache=None, relevance_question=question)
    assert [s["title"] for s in row["sources"]] == ["GPT Researcher 成本分析", "GPT Researcher 定价"]
    assert "Snake River" not in row["summary"], row["summary"]
    assert "2 条信源" in row["summary"], row["summary"]
    assert row["findings"] and row["findings"][0].startswith("GPT Researcher 成本分析")


def test_switches_doc_tracks_cite_bind_default():
    """switches.md 的 ARGO_WIDE_CITE_BIND 行必须与代码默认（全预设自动开启）一致。"""
    import wide_research as wr

    assert wr._cite_bind_enabled(False, "general") is True
    assert wr._cite_bind_enabled(False, "tech") is True
    row = next(line for line in (ROOT / "references" / "switches.md").read_text(encoding="utf-8").splitlines()
               if line.startswith("| `ARGO_WIDE_CITE_BIND`"))
    assert "全预设默认开启" in row and "industry/academic 预设自动开启" not in row, row

