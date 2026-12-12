#!/usr/bin/env python3
"""test_finance_geo_exemption.py — 财经域不被「公司名里的地名」劫持组合。

## 守的是什么缺陷（2026-11-30 实测）

`query_understanding` 的 geo 特征只看字面：A 股公司名普遍含地名
（宁德时代 / 北京银行 / 上海机场），于是「宁德时代 三季度 毛利率」被判为
地理查询，`must_keep` 把 local_openstreetmap 提到 combo 前部。combo 预算只有
2 位，POI 源一占位就挤掉 eastmoney：

    ｜ 域 | 修前 combo | 交付 | 修后 combo | 交付 |
    ｜ stock_query | sina_quote + local_openstreetmap | 1 条行情快照 |
      sina_quote + eastmoney | 8 条（1 行情 + 研报/快讯） |

同批修的还有 combo 缓存键：域配置或路由实现一改，同查询仍命中旧结果——用户
改完配置看到「没变化」，只有 `--no-cache` 才看到新组合。键加策略指纹后，
配置改动即换键，旧条目按 TTL 自然回收。

本文件锁定：
  · is_finance_domain 的判据（域名单 + 主源族）
  · 域分支 must_keep 不再给财经域塞 POI 源
  · stock_query 实际路由的前 2 位是行情 + 资讯，不是行情 + POI
  · combo 缓存键随策略指纹变化；per-engine 缓存键不受影响
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import cache  # noqa: E402
import cache_key_vdom  # noqa: E402
import route  # noqa: E402
from engine_families import is_finance_domain  # noqa: E402
from route_policy import build_domain_must_keep  # noqa: E402

GEO_FEATURES = {"has_geo": True, "primary_lang": "zh", "intents": []}
ENABLED = {"sina_quote", "eastmoney", "local_openstreetmap", "anysearch"}


class TestIsFinanceDomain:
    def test_stock_query_by_name(self):
        assert is_finance_domain({"name": "stock_query", "primary": "sina_quote"})

    def test_financial_news_by_name_even_if_primary_is_news_flash(self):
        # primary 是 em_miaoxiang（news_flash），族判据兜不住，靠域名单
        assert is_finance_domain({"name": "financial_news", "primary": "em_miaoxiang"})

    def test_unnamed_domain_by_primary_family(self):
        assert is_finance_domain({"name": "some_new_finance_domain", "primary": "eastmoney"})

    def test_geo_places_is_not_finance(self):
        assert not is_finance_domain({"name": "geo_places", "primary": "local_openstreetmap"})

    def test_empty_domain(self):
        assert not is_finance_domain(None)
        assert not is_finance_domain({})


class TestGeoMustKeepSkipsFinance:
    def test_policy_must_keep_omits_poi_for_stock_query(self):
        mk = build_domain_must_keep(
            {"name": "stock_query", "primary": "sina_quote"},
            GEO_FEATURES, ENABLED, False, lambda _e: False,
        )
        assert "local_openstreetmap" not in mk

    def test_policy_must_keep_keeps_poi_for_geo_domain(self):
        mk = build_domain_must_keep(
            {"name": "geo_places", "primary": "local_openstreetmap"},
            GEO_FEATURES, ENABLED, False, lambda _e: False,
        )
        assert "local_openstreetmap" in mk


class TestRouteComboFinance:
    def test_stock_query_combo_is_quote_plus_news(self):
        """实测口径：财务数值问法的前 2 位必须是行情 + 财经资讯。"""
        d = route.route_query("宁德时代 三季度 毛利率", mode="auto", depth="fast")
        assert d.get("domain") == "stock_query"
        combo = d.get("engines_combo") or []
        assert combo[:2] == ["sina_quote", "eastmoney"], combo
        assert "local_openstreetmap" not in combo


class TestComboCachePolicyKey:
    """策略指纹进 combo 缓存键：配置/实现一改，旧结果不再被交付。"""

    def _key(self) -> str:
        return cache.SearchCache._key(
            "宁德时代 三季度 毛利率", "auto", 8, "stock_query", "auto", "fast",
            kind="combo",
        )

    def test_key_changes_when_policy_file_mtime_moves(self, tmp_path, monkeypatch):
        f = tmp_path / "config.yaml"
        f.write_text("domains: []\n", encoding="utf-8")
        monkeypatch.setattr(cache_key_vdom, "POLICY_STAMP_FILES", (str(f),))
        k1 = self._key()
        newer = time.time() + 5
        os.utime(f, (newer, newer))
        k2 = self._key()
        assert k1 != k2

    def test_engine_cache_key_not_polluted(self, tmp_path, monkeypatch):
        # per-engine 缓存的结果只由引擎自身决定，不该被策略指纹打散
        f = tmp_path / "config.yaml"
        f.write_text("x", encoding="utf-8")
        monkeypatch.setattr(cache_key_vdom, "POLICY_STAMP_FILES", (str(f),))
        k1 = cache.SearchCache._key("q", "eastmoney", 5, "stock_query", "auto",
                                    "fast", kind="engine")
        newer = time.time() + 5
        os.utime(f, (newer, newer))
        k2 = cache.SearchCache._key("q", "eastmoney", 5, "stock_query", "auto",
                                    "fast", kind="engine")
        assert k1 == k2

    def test_empty_files_fall_back_to_no_dimension(self, tmp_path):
        assert cache_key_vdom.combo_policy_stamp(str(tmp_path)) == ""

    def test_key_changes_on_same_mtime_content_edit_and_env_toggle(self, tmp_path, monkeypatch):
        """内容变更但 mtime 被还原、或切换 ARGO_RELEVANCE_BM25 时 combo 缓存键必须失效。"""
        f = tmp_path / "config.yaml"
        f.write_text("domains: [a]\n", encoding="utf-8")
        st = f.stat()
        monkeypatch.setattr(cache_key_vdom, "POLICY_STAMP_FILES", (str(f),))
        k1 = self._key()
        f.write_text("domains: [b]\n", encoding="utf-8")
        os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))
        k2 = self._key()
        assert k1 != k2

        monkeypatch.setenv("ARGO_RELEVANCE_BM25", "1")
        k3 = self._key()
        assert k3 != k2

    def test_is_finance_domain_resolves_external_spec_family(self):
        """primary 为外置 spec（如 sec_edgar）且未进硬编码覆盖表时仍判为财经域。"""
        import engine_families
        assert engine_families.is_finance_domain({"name": "sec_filings", "primary": "sec_edgar"})
        assert engine_families.is_finance_domain({"name": "custom_sec_domain", "primary": "sec_edgar"})


class TestTravelListQueriesAreNotPlaceLookups:
    """「巴黎 景点」「北京 地标」问的是旅游清单，不是地点方位（2026-12-12 实测）。

    「景点/名胜/地标」此前是 geo_places 的触发词，中文查询一沾就被锁进
    「OpenStreetMap + 维基」两个源：巴黎搜到「巴黎贝甜」门店，三明搜到日本
    福井的「Sanmei」分行，巴黎地标搜到同名演员条目；同一问题用英文或日文
    提问走通用搜索，结果全部正确。去掉这三个触发词后它们回到通用搜索，
    真正的地点问题（在哪/位置/坐标/海拔）另有触发词，不受影响。
    """

    @pytest.mark.parametrize("query", ["巴黎 景点", "三明 景点", "东京 名胜", "京都 地标"])
    def test_travel_list_words_do_not_trigger_geo(self, query):
        from query_understanding import parse_geo

        assert parse_geo(query) is None, query

    def test_travel_list_query_leaves_the_place_domain(self):
        for query in ("巴黎 景点", "北京 地标", "三明 景点"):
            decision = route.route_query(query)
            assert decision.get("domain") != "geo_places", query
        combo = route.route_query("巴黎 景点").get("engines_combo") or []
        assert "local_openstreetmap" not in combo

    @pytest.mark.parametrize("query", ["埃菲尔铁塔 在哪里", "珠穆朗玛峰 海拔", "长江 入海口"])
    def test_real_place_questions_still_use_the_place_domain(self, query):
        decision = route.route_query(query)
        assert decision.get("domain") == "geo_places", query
        assert "local_openstreetmap" in (decision.get("engines_combo") or []), query

    @pytest.mark.parametrize("query", ["上海 美食", "北京 天气", "厦门 旅游攻略", "宁德 美食"])
    def test_city_name_alone_does_not_inject_the_map_source(self, query):
        """城市名只限定范围，不是地域意图（2026-12-12 实测）。

        此前查询里出现国内城市名就把本地地图源塞进搜索组合，占掉一个网页
        搜索源的位置：「上海 美食」= 元宝 + 地图，「纽约 美食」= 元宝 + 字节。
        """
        from query_understanding import parse_geo

        assert parse_geo(query) is None, query
        combo = route.route_query(query).get("engines_combo") or []
        assert "local_openstreetmap" not in combo, query
        assert len(combo) >= 2, combo

    @pytest.mark.parametrize("query", ["北京 附近的火锅店", "上海 周边亲子游", "三明市 在哪里"])
    def test_nearby_or_place_intent_still_injects_the_map_source(self, query):
        assert "local_openstreetmap" in (route.route_query(query).get("engines_combo") or []), query
