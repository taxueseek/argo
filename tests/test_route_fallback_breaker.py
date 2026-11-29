#!/usr/bin/env python3
"""回归测试 — P0 备用源弹性（2026-08-07）：

P0-1 fallback 语义修复：combo 非空时 fallback 候选并入
P0-2 16 个单引擎域补齐候选（config.yaml 配置校验）
P0-3 组合期熔断剔除：确定不可用源不沉底保留，直接剔除让候选顶位
P0-4 login_hint：登录态意图标注（五路协同种子）
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPT_DIR = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))

# P0-2：16 个原单引擎域 → 补齐后的候选映射
_FALLBACK_MAP = {
    "wechat_search":       ("wechat_sogou", "anysearch"),
    "hackernews_search":   ("hackernews",   "anysearch"),
    "stackoverflow_search":("stackoverflow", "anysearch"),
    "v2ex_search":         ("v2ex",         "anysearch"),
    "ths_hot_search":      ("ths_hot",      "anysearch"),
    "cls_telegraph_search":("cls_telegraph", "jin10"),
    "em_news_search":      ("em_global_news", "cls_telegraph"),
    "chem_search":         ("pubchem",      "openalex"),
    "species_search":      ("gbif",         "wikipedia"),
    "rfc_search":          ("rfc_editor",   "anysearch"),
    "zhihu_hot_list":      ("zhihu_hot",    "zhihu"),
    "crypto_search":       ("coingecko",    "anysearch"),
    "game_search":         ("steam",        "anysearch"),
    "prediction_market":   ("polymarket",   "anysearch"),
    "dictionary_search":   ("free_dictionary", "wikipedia"),
    "image_search":        ("openverse",    "anysearch"),
}


class _FakeQuota:
    """默认配额可用；测试可按引擎覆盖。"""
    def __init__(self, available: set[str] | None = None):
        self._available = available

    def is_available(self, engine: str, mode: str = "auto") -> bool:
        if self._available is None:
            return True
        return engine in self._available


class _FakeBreaker:
    """默认 closed；测试可按引擎覆盖 state/cooldown。"""
    def __init__(self, states: dict | None = None):
        self._states = states or {}

    def status(self, engine: str) -> dict:
        return self._states.get(engine, {"state": "closed", "cooldown_remain": 0})

    def allow(self, engine: str) -> tuple[bool, str]:
        """裁决语义保持一致真实 circuit_breaker.allow()：cooldown_remain 由夹具
        直接给出（真实实现按 opened_at/disabled_at 时间戳推算）。

        disabled / open 且冷却中 → 拒绝；冷却已过（夹具 cooldown_remain=0
        表达）→ half_open 探测资格，放行。路由层据此保留探测候选。
        """
        st = self._states.get(engine, {"state": "closed", "cooldown_remain": 0})
        state, cd = st.get("state"), int(st.get("cooldown_remain") or 0)
        if state == "disabled":
            return (False, "auto_disabled") if cd > 0 else (True, "half_open_reenable")
        if state == "open":
            return (False, f"circuit_open:{cd}s") if cd > 0 else (True, "half_open_probe")
        return True, "closed"


class TestFallbackMerge(unittest.TestCase):
    """P0-1：fallback 在 combo 非空时必须并入（旧逻辑 combo 非空即忽略 fallback）。"""

    def test_combo_nonempty_merges_real_fallback(self):
        from route_combo import _get_engines_combo
        domain = {
            "name": "cls_telegraph_search",
            "primary": "cls_telegraph",
            "fallback": "jin10",
            "engines_combo": ["cls_telegraph"],
            "parallel": False,
        }
        with patch("route_combo.get_quota_manager", return_value=_FakeQuota()):
            combo = _get_engines_combo(domain, {"cls_telegraph", "jin10"}, mode="auto")
        self.assertEqual(combo, ["cls_telegraph", "jin10"])

    def test_fallback_already_in_combo_not_duplicated(self):
        from route_combo import _get_engines_combo
        domain = {
            "name": "fund_query",
            "primary": "eastmoney",
            "fallback": "anysearch",
            "engines_combo": ["eastmoney", "anysearch"],
        }
        with patch("route_combo.get_quota_manager", return_value=_FakeQuota()):
            combo = _get_engines_combo(domain, {"eastmoney", "anysearch"}, mode="auto")
        self.assertEqual(combo, ["eastmoney", "anysearch"])

    def test_fallback_not_enabled_is_skipped(self):
        from route_combo import _get_engines_combo
        domain = {
            "name": "rfc_search",
            "primary": "rfc_editor",
            "fallback": "anysearch",
            "engines_combo": ["rfc_editor"],
        }
        # anysearch 不在 enabled → fallback 不得混入
        with patch("route_combo.get_quota_manager", return_value=_FakeQuota()):
            combo = _get_engines_combo(domain, {"rfc_editor"}, mode="auto")
        self.assertEqual(combo, ["rfc_editor"])

    def test_fallback_equals_primary_not_merged(self):
        from route_combo import _get_engines_combo
        domain = {
            "name": "legacy",
            "primary": "x",
            "fallback": "x",  # 旧配置 fallback==primary，无备用语义
            "engines_combo": ["x"],
        }
        with patch("route_combo.get_quota_manager", return_value=_FakeQuota()):
            combo = _get_engines_combo(domain, {"x", "y"}, mode="auto")
        self.assertEqual(combo, ["x"])


class TestBreakerRemoval(unittest.TestCase):
    """P0-3：确定不可用（disabled+冷却中 / open+cooldown>0）引擎直接剔除，
    不沉底保留；冷却已过（half-open）保留探测资格。路由层走 allow() 裁决
    （内置状态转移），status() 只读快照仅作观测。"""

    def test_open_with_cooldown_removed(self):
        from route_combo import _get_engines_combo
        domain = {
            "name": "test",
            "primary": "wikidata",
            "engines_combo": ["wikidata", "baidu_baike"],
        }
        states = {
            "wikidata": {"state": "open", "cooldown_remain": 30},
            "baidu_baike": {"state": "closed", "cooldown_remain": 0},
        }
        with patch("route_combo.get_quota_manager", return_value=_FakeQuota()), \
             patch("circuit_breaker.get_breaker", return_value=_FakeBreaker(states)):
            combo = _get_engines_combo(domain, {"wikidata", "baidu_baike"}, mode="auto")
        # 故障源剔除，候选顶位
        self.assertEqual(combo, ["baidu_baike"])
        self.assertNotIn("wikidata", combo)

    def test_disabled_removed(self):
        from route_combo import _get_engines_combo
        domain = {
            "name": "test",
            "primary": "a",
            "engines_combo": ["a", "b"],
        }
        # disabled + 冷却中（cooldown_remain>0 表达）→ 确定不可用，剔除
        states = {"a": {"state": "disabled", "cooldown_remain": 1800}}
        with patch("route_combo.get_quota_manager", return_value=_FakeQuota()), \
             patch("circuit_breaker.get_breaker", return_value=_FakeBreaker(states)):
            combo = _get_engines_combo(domain, {"a", "b"}, mode="auto")
        self.assertEqual(combo, ["b"])

    def test_disabled_cooldown_expired_kept_for_probe(self):
        """disabled 但冷却已过 → half_open 探测资格，保留不剔除（B4 恢复通道）。"""
        from route_combo import _get_engines_combo
        domain = {
            "name": "test",
            "primary": "a",
            "engines_combo": ["a", "b"],
        }
        states = {"a": {"state": "disabled", "cooldown_remain": 0}}
        with patch("route_combo.get_quota_manager", return_value=_FakeQuota()), \
             patch("circuit_breaker.get_breaker", return_value=_FakeBreaker(states)):
            combo = _get_engines_combo(domain, {"a", "b"}, mode="auto")
        self.assertIn("a", combo)
        self.assertIn("b", combo)

    def test_half_open_kept_for_probe(self):
        """open 但 cooldown 已过 → half-open 探测资格，保留不剔除。"""
        from route_combo import _get_engines_combo
        domain = {
            "name": "test",
            "primary": "a",
            "engines_combo": ["a", "b"],
        }
        states = {"a": {"state": "open", "cooldown_remain": 0}}
        with patch("route_combo.get_quota_manager", return_value=_FakeQuota()), \
             patch("circuit_breaker.get_breaker", return_value=_FakeBreaker(states)):
            combo = _get_engines_combo(domain, {"a", "b"}, mode="auto")
        self.assertIn("a", combo)
        self.assertIn("b", combo)

    def test_all_unusable_yields_empty(self):
        """域内全部不可用 → 返回空集，交由 route_query 尾部保底。"""
        from route_combo import _get_engines_combo
        domain = {
            "name": "test",
            "primary": "a",
            "engines_combo": ["a"],
        }
        states = {"a": {"state": "open", "cooldown_remain": 60}}
        with patch("route_combo.get_quota_manager", return_value=_FakeQuota()), \
             patch("circuit_breaker.get_breaker", return_value=_FakeBreaker(states)):
            combo = _get_engines_combo(domain, {"a"}, mode="auto")
        self.assertEqual(combo, [])

    def test_all_healthy_order_untouched(self):
        """全可用 → 顺序与集合不变（缓存键稳定，零速度倒退）。"""
        from route_combo import _get_engines_combo
        domain = {
            "name": "test",
            "primary": "anysearch",
            "engines_combo": ["anysearch", "wikipedia", "arxiv"],
        }
        # 隔离自适应学习干扰（分数可能触发过滤）；三引擎分属
        # web_general/knowledge/academic 族，能力族去重不收缩
        with patch("route_combo.get_quota_manager", return_value=_FakeQuota()), \
             patch("route_combo._adaptive_learner", None):
            combo = _get_engines_combo(domain, {"anysearch", "wikipedia", "arxiv"}, mode="auto")
        self.assertEqual(combo, ["anysearch", "wikipedia", "arxiv"])


class TestRouteDoesNotStealHalfOpenProbe(unittest.TestCase):
    """路由层只读裁决，不得抢占半开探测槽（2026-11-29 实测）。

    真实 CircuitBreaker（临时状态目录）：引擎 open 且冷却早已到期。路由层
    _get_engines_combo 过滤候选时若调 allow()，会把 open 翻成 half_open 并写下
    half_open_probe_at；紧随其后的执行层 engine_dispatch._run_one 再调 allow()
    就撞 half_open_probe_busy，探测永远发不出去——本机 12 个引擎卡在
    half_open 5~19 天。回归锁：路由过滤后，执行层 allow() 必须仍能拿到探测槽。
    """

    def _open_breaker(self, tmp: str, engine: str, state: str = "open"):
        import json
        import time
        from circuit_breaker import CircuitBreaker
        path = Path(tmp) / "circuit_breaker.json"
        now = time.time()
        path.write_text(json.dumps({"engines": {engine: {
            "state": state, "failures": 2, "opens": 1,
            "opened_at": now - 3600, "disabled_at": now - 7200,
            "reenable_probed_at": now - 7200, "cooldown_until": 0,
        }}, "updated": now}), encoding="utf-8")
        return CircuitBreaker(state_path=str(path))

    def _combo_keeps_engine(self, breaker, engine: str) -> list[str]:
        from route_combo import _get_engines_combo
        domain = {"name": "test", "primary": engine,
                  "engines_combo": [engine, "baidu_baike"]}
        with patch("route_combo.get_quota_manager", return_value=_FakeQuota()), \
             patch("route_combo._adaptive_learner", None), \
             patch("circuit_breaker.get_breaker", return_value=breaker):
            return _get_engines_combo(domain, {engine, "baidu_baike"}, mode="auto")

    def test_open_expired_probe_slot_left_for_dispatch(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            breaker = self._open_breaker(tmp, "wikidata")
            combo = self._combo_keeps_engine(breaker, "wikidata")
            # 冷却已过的 open 引擎保留在 combo（探测资格不丢）
            self.assertIn("wikidata", combo)
            # 执行层 allow() 必须拿到探测槽，而不是撞路由层自己写下的 busy
            self.assertEqual(breaker.allow("wikidata"), (True, "half_open_probe"))

    def test_disabled_expired_probe_slot_left_for_dispatch(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            breaker = self._open_breaker(tmp, "wikidata", state="disabled")
            combo = self._combo_keeps_engine(breaker, "wikidata")
            self.assertIn("wikidata", combo)
            self.assertEqual(breaker.allow("wikidata"), (True, "half_open_reenable"))

    def test_open_still_cooling_is_removed(self):
        """只读裁决的剔除语义不变：open 且冷却阶梯未到期的引擎仍被剔除。"""
        import json
        import tempfile
        import time
        with tempfile.TemporaryDirectory() as tmp:
            self._open_breaker(tmp, "wikidata")
            p = Path(tmp) / "circuit_breaker.json"
            d = json.loads(p.read_text(encoding="utf-8"))
            d["engines"]["wikidata"]["cooldown_until"] = time.time() + 600
            p.write_text(json.dumps(d), encoding="utf-8")
            from circuit_breaker import CircuitBreaker
            breaker = CircuitBreaker(state_path=str(p))
            combo = self._combo_keeps_engine(breaker, "wikidata")
            self.assertNotIn("wikidata", combo)
            self.assertEqual(combo, ["baidu_baike"])

    def test_local_health_filter_does_not_steal_probe_slot(self):
        """local_* 健康过滤（health_check.is_available）也必须只读裁决。

        route_combo 对 local_* 引擎走 health_check.is_available，其内部曾调
        breaker.allow()——同样抢 half_open 探测槽。53c5349 只收了
        _get_engines_combo 主过滤，这条前置过滤漏网（本机 local_openstreetmap /
        local_bing 卡 half_open 10~19 天的同型残留）。回归锁：路由过滤后，
        执行层 allow() 仍必须拿到探测槽。
        """
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            breaker = self._open_breaker(tmp, "local_testsvc")
            combo = self._combo_keeps_engine(breaker, "local_testsvc")
            # 冷却已过的 open 引擎保留在 combo（探测资格不丢）
            self.assertIn("local_testsvc", combo)
            # 执行层 allow() 必须拿到探测槽，而不是撞健康过滤写下的 busy
            self.assertEqual(breaker.allow("local_testsvc"), (True, "half_open_probe"))


class TestLoginHint(unittest.TestCase):
    """P0-4：登录态意图标注。"""

    def test_strong_signal_any_domain(self):
        from route import _detect_login_intent
        for q in ("我的关注列表", "我的基金持仓", "私密收藏夹", "会员专享内容"):
            r = _detect_login_intent(q, "general_search")
            self.assertTrue(r["needs_login"], q)

    def test_weak_signal_sensitive_domain_only(self):
        from route import _detect_login_intent
        # 登录敏感域 + 弱信号 → 命中
        r = _detect_login_intent("我的账号信息", "zhihu_content")
        self.assertTrue(r["needs_login"])
        # 普通域 + 弱信号 → 不误报（「如何注册账号」是公开查询）
        r = _detect_login_intent("如何注册账号", "general_search")
        self.assertFalse(r["needs_login"])

    def test_plain_query_no_hint(self):
        from route import _detect_login_intent
        r = _detect_login_intent("北京 AI 公司融资", "tech_deep")
        self.assertFalse(r["needs_login"])

    def test_english_strong(self):
        from route import _detect_login_intent
        self.assertTrue(_detect_login_intent("my saved articles", "zhihu_content")["needs_login"])
        self.assertFalse(_detect_login_intent("how to sign in github", "general_search")["needs_login"])


class TestConfigCandidates(unittest.TestCase):
    """P0-2：16 个原单引擎域已补齐 engines_combo 双成员 + fallback。"""

    def test_all_16_domains_have_real_candidates(self):
        import yaml
        cfg = yaml.safe_load((SKILL_DIR / "config.yaml").read_text())
        doms = {d["name"]: d for d in cfg["domains"]}
        for name, (primary, fb) in _FALLBACK_MAP.items():
            d = doms.get(name)
            self.assertIsNotNone(d, f"域缺失: {name}")
            combo = d.get("engines_combo") or []
            # 2026-09-14 计算方式演化：域可合法增员（如 stackexchange 进
            # stackoverflow_search），钉死 combo[:2] 会挡住正确加源；
            # 保留本测试的原意——primary 居首 + fallback 声明在列
            self.assertEqual(combo[0], primary, f"{name}: primary 应居首")
            self.assertIn(fb, combo, f"{name}: fallback {fb} 应在 combo 中")
            self.assertEqual(d.get("fallback"), fb, f"{name}: fallback 应为 {fb}")


class TestEmptyEngineOverride(unittest.TestCase):
    """空 engine_override 应等同 auto，不产生空引擎名（熔断器空键 '' 的根因）。"""

    def test_empty_override_falls_through_to_auto(self):
        from route import route_query
        with patch("route_combo.get_quota_manager", return_value=_FakeQuota()), \
             patch("circuit_breaker.get_breaker", return_value=_FakeBreaker()):
            d = route_query("Python 异步编程", engine_override="", mode="fast", depth="fast")
        self.assertNotEqual(d.get("engine"), "")
        self.assertTrue(d.get("engines_combo"))
        self.assertTrue(all(e for e in d.get("engines_combo", [])))


if __name__ == "__main__":
    unittest.main()