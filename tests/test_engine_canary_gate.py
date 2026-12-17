#!/usr/bin/env python3
"""引擎验收探针门禁（C3 棘轮 + C4 canary_expect）与旧方案的对照。

旧方案：仅 C1/C2 声明层 lint，加 run_health 的「schema + 词面相关」在线体检；
没有任何规则要求引擎必须带探针，探针也无客观验收特征。
新方案：C3 债务只减不增、C4 canary_expect（min_results / host_any）在线验收。
对照表里每个缺陷场景同时用新旧口径判定，新方案必须抓得更多且不误伤正常引擎。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tools" / "lint"))

import engine_validate  # noqa: E402
import lint_spec_contracts as L  # noqa: E402

FB = {"arxiv"}


def _lint(specs, debt, *, legacy: bool) -> bool:
    """True = 判为有问题。legacy=只看 C1/C2（旧口径，即 lint_specs）。"""
    if legacy:
        vs = L.lint_specs([("specs/x.yaml", e, s) for e, s in specs])
    else:
        vs = L.canary_violations([("specs/x.yaml", e, s) for e, s in specs], debt, FB)
    return bool(vs)


def _health(spec, results, monkeypatch, *, legacy: bool) -> bool:
    """True = 判为失败。legacy=忽略 canary_expect（旧体检口径）。"""
    import engines

    use = {k: v for k, v in spec.items() if not (legacy and k == "canary_expect")}
    monkeypatch.setattr(engine_validate, "_get_spec", lambda eid: use)
    monkeypatch.setattr(engine_validate, "env_ready", lambda eid, s: True)
    monkeypatch.setattr(engines, "get_registry", lambda: {"fake": object()})
    monkeypatch.setattr(engines, "search", lambda *a, **k: results)
    return engine_validate.run_health("fake")["ok"] is False


def _r(url, title="python docs", snippet="python documentation"):
    return {"title": title, "url": url, "snippet": snippet, "source": "fake"}


LINT_BAD = {
    "新引擎无探针": ([("newe", {"engine_id": "newe", "type": "http"})], set()),
    "补了探针仍留债务表": ([("old", {"engine_id": "old", "canary_query": "q"})], {"old"}),
    "债务表条目无规格": ([], {"ghost"}),
    "expect 无探针": ([("e", {"engine_id": "e", "canary_expect": {"min_results": 1}})], set()),
    "expect 形状非法": ([("e", {"engine_id": "e", "canary_query": "q", "canary_expect": {"bogus": 1}})], set()),
}
LINT_GOOD = {
    "有探针": ([("e", {"engine_id": "e", "canary_query": "q"})], set()),
    "存量债务": ([("old", {"engine_id": "old"})], {"old"}),
    "兜底表覆盖": ([("arxiv", {"engine_id": "arxiv"})], set()),
    "禁用引擎免探针": ([("off", {"engine_id": "off", "enabled": False})], set()),
}
SPEC = {"enabled": True, "canary_query": "python"}
HEALTH_BAD = {
    "结果被广告域劫持": (
        {**SPEC, "canary_expect": {"host_any": ["python.org"]}},
        [_r("https://spam.example.com/python-casino")],
    ),
    "结果条数过少": (
        {**SPEC, "canary_expect": {"min_results": 3}},
        [_r("https://python.org/a")],
    ),
}
HEALTH_GOOD = {
    "域名命中": ({**SPEC, "canary_expect": {"host_any": ["python.org"]}}, [_r("https://docs.python.org/3/")]),
    "条数达标": ({**SPEC, "canary_expect": {"min_results": 2}}, [_r("https://a.org/1"), _r("https://a.org/2")]),
    "未声明 expect 行为不变": (SPEC, [_r("https://anything.org/python")]),
}


@pytest.mark.parametrize("name", LINT_BAD)
def test_lint_bad_new_catches_legacy_misses(name):
    specs, debt = LINT_BAD[name]
    assert _lint(specs, debt, legacy=False)
    assert not _lint(specs, debt, legacy=True), "旧口径本应漏判，对照失效"


@pytest.mark.parametrize("name", LINT_GOOD)
def test_lint_good_no_false_positive(name):
    specs, debt = LINT_GOOD[name]
    assert not _lint(specs, debt, legacy=False)


@pytest.mark.parametrize("name", HEALTH_BAD)
def test_health_bad_new_catches_legacy_misses(name, monkeypatch):
    spec, results = HEALTH_BAD[name]
    assert _health(spec, results, monkeypatch, legacy=False)
    assert not _health(spec, results, monkeypatch, legacy=True), "旧口径本应漏判，对照失效"


@pytest.mark.parametrize("name", HEALTH_GOOD)
def test_health_good_no_false_positive(name, monkeypatch):
    spec, results = HEALTH_GOOD[name]
    assert not _health(spec, results, monkeypatch, legacy=False)


def test_host_match_is_suffix_on_label_boundary(monkeypatch):
    """evilpython.org 不得被 python.org 的后缀匹配放过。"""
    spec = {**SPEC, "canary_expect": {"host_any": ["python.org"]}}
    assert _health(spec, [_r("https://evilpython.org/x")], monkeypatch, legacy=False)


def test_repo_specs_pass_ratchet_and_debt_is_known():
    assert L.lint_repo() == []
    assert len(L.load_debt()) > 0  # 存量债务已显式入册，可见、可递减
