#!/usr/bin/env python3
"""tests/test_ego_search_runtime.py — 双运行时探测 + 融合字段 + webbridge 适配单元"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

SCRIPT_DIR = Path(__file__).resolve().parent.parent / "sub-skills" / "argo-search" / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))


import importlib.util as _ilu  # noqa: E402


def _load_search_module():
    """以唯一模块名加载子技能主脚本，避免与主仓 scripts/search.py 同名冲突。"""
    _spec = _ilu.spec_from_file_location(
        "argo_search_subskill_main", SCRIPT_DIR / "search.py",
        submodule_search_locations=None)
    _mod = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
    return _mod

ego_search = _load_search_module()
import kaze_adapter as ka  # noqa: E402
import runtime as rt  # noqa: E402
import webbridge_adapter as wb  # noqa: E402


def test_stamp_has_fusion_fields():
    out = ego_search.stamp_login_provenance({"query": "q"}, runtime="ego")
    assert out["login_state_used"] is True
    assert out["cache_eligible"] is False
    assert out["search_partition"] == "login"
    assert out["merge_with_public_ok"] is True
    assert out["runtime"] == "ego"


def test_stamp_webbridge_source():
    out = ego_search.stamp_login_provenance({}, runtime="webbridge")
    assert out["source"] == "webbridge"
    assert out["runtime"] == "webbridge"


def test_stamp_kaze_source():
    out = ego_search.stamp_login_provenance({}, runtime="kaze")
    assert out["source"] == "kaze"
    assert out["runtime"] == "kaze"


def test_resolve_kaze_only_when_requested(monkeypatch):
    monkeypatch.setattr(rt, "kaze_available", lambda: {"available": True})
    monkeypatch.setattr(rt, "ego_available", lambda: {"available": True})
    monkeypatch.setattr(rt, "browse_available", lambda: {"available": True})
    monkeypatch.setattr(rt, "webbridge_available", lambda try_start=False: {"available": True})
    assert rt.resolve_runtime("kaze") == "kaze"
    assert rt.resolve_runtime("auto") == "browse"  # auto 仍优先 browse，Kaze 作降级链一环


def test_kaze_js_value_unwraps_stringified_serp():
    """Kaze v2 结果形态回归：### Result 段里若为双层 JSON 字符串或对象，须都能正确解包。"""
    inner = json.dumps([{"title": "t", "url": "https://a.com/x", "snippet": "s", "published_at": ""}])
    text = "### Result\n" + json.dumps(inner) + "\n\n### Page\n- URL: https://a.com/x\n"
    v = ka._extract_result_json(text)
    assert isinstance(v, list)
    assert v[0]["url"] == "https://a.com/x"
    assert ka._extract_result_json('### Result\n{"title":"T"}\n') == {"title": "T"}


def test_search_empty_browse_falls_back_to_kaze(monkeypatch, capsys):
    """空结果降级回归：browse 返回 ok 但 results 为空（掉登录静默 0 条）时继续降级 Kaze。"""
    import contextlib
    import pacing

    monkeypatch.setattr(rt, "resolve_runtime", lambda explicit=None: "browse")
    monkeypatch.setattr(rt, "browse_available", lambda: {"available": True})
    monkeypatch.setattr(rt, "ego_available", lambda: {"available": True})
    monkeypatch.setattr(rt, "kaze_available", lambda: {"available": True})
    monkeypatch.setattr(rt, "webbridge_available", lambda try_start=False: {"available": False})
    monkeypatch.setattr(ego_search, "_search_browse", lambda *a, **k: {"ok": True, "payload": {"results": [], "count": 0}})
    monkeypatch.setattr(ego_search, "_search_ego", lambda *a, **k: {"ok": True, "payload": {"results": [], "count": 0}})
    monkeypatch.setattr(ego_search, "_search_kaze", lambda *a, **k: {"ok": True, "payload": {
        "query": "q", "engine": "kaze_zhihu", "source": "kaze", "runtime": "kaze",
        "results": [{"title": "t", "url": "https://www.zhihu.com/question/1"}], "count": 1}})
    monkeypatch.setattr(pacing, "browser_slot", lambda k: contextlib.nullcontext({"wait_ms": 0}))
    monkeypatch.setattr(pacing, "pace_site", lambda k: None)
    monkeypatch.setattr(pacing, "check_cooldown", lambda k: None)
    args = SimpleNamespace(query="q", engine="zhihu", n=3, task_space="t", timeout=30, runtime="auto", keep_space=False)
    ego_search.cmd_search(args)
    out = json.loads(capsys.readouterr().out)
    assert out["runtime"] == "kaze"
    assert out["count"] == 1


def test_detect_runtimes_structure(monkeypatch):
    monkeypatch.setattr(rt, "ego_available", lambda: {"available": True, "bin": "ego-browser"})
    monkeypatch.setattr(rt, "kaze_available", lambda: {"available": False})
    monkeypatch.setattr(rt, "browse_available", lambda: {"available": False, "bin": "browse", "error": "not_found"})
    monkeypatch.setattr(
        rt, "webbridge_available",
        lambda try_start=False: {"available": False, "url": "x", "error": "down"},
    )
    info = rt.detect_runtimes()
    assert info["preferred"] == "ego"
    assert info["browse"]["available"] is False
    assert info["login_search_ready"] is True


def test_resolve_prefers_webbridge_when_no_ego(monkeypatch):
    monkeypatch.setattr(rt, "ego_available", lambda: {"available": False})
    monkeypatch.setattr(rt, "browse_available", lambda: {"available": False})
    monkeypatch.setattr(rt, "kaze_available", lambda: {"available": False})
    monkeypatch.setattr(
        rt, "webbridge_available",
        lambda try_start=False: {"available": True},
    )
    assert rt.resolve_runtime("auto") == "webbridge"
    assert rt.resolve_runtime("ego") == "none"


def test_resolve_prefers_browse(monkeypatch):
    monkeypatch.setattr(rt, "browse_available", lambda: {"available": True})
    monkeypatch.setattr(rt, "kaze_available", lambda: {"available": True})
    monkeypatch.setattr(rt, "ego_available", lambda: {"available": True})
    monkeypatch.setattr(rt, "webbridge_available", lambda try_start=False: {"available": True})
    assert rt.resolve_runtime("auto") == "browse"
    assert rt.resolve_runtime("browse") == "browse"
    assert rt.resolve_runtime("ego") == "ego"


def test_search_routes_to_webbridge(monkeypatch, capsys):
    monkeypatch.setattr(rt, "resolve_runtime", lambda explicit=None: "webbridge")
    monkeypatch.setattr(
        wb, "search",
        lambda *a, **k: {
            "ok": True,
            "payload": {
                "query": "q",
                "engine": "webbridge_bing",
                "source": "webbridge",
                "results": [{"title": "t", "url": "https://a.com", "snippet": "s"}],
                "count": 1,
                "fetch_method": "browser",
            },
        },
    )
    args = SimpleNamespace(
        query="q", engine="bing", n=8, task_space="t",
        timeout=30, runtime="webbridge",
    )
    ego_search.cmd_search(args)
    out = json.loads(capsys.readouterr().out)
    assert out["source"] == "webbridge"
    assert out["runtime"] == "webbridge"
    assert out["cache_eligible"] is False
    assert out["merge_with_public_ok"] is True


def test_search_ego_fallback_to_webbridge(monkeypatch, capsys):
    monkeypatch.setattr(rt, "resolve_runtime", lambda explicit=None: "ego")
    monkeypatch.setattr(rt, "browse_available", lambda: {"available": False})
    monkeypatch.setattr(rt, "kaze_available", lambda: {"available": False})
    monkeypatch.setattr(
        ego_search, "run_ego",
        lambda *a, **k: {"ok": False, "error": "ego_down"},
    )
    monkeypatch.setattr(
        rt, "webbridge_available",
        lambda try_start=False: {"available": True},
    )
    monkeypatch.setattr(
        wb, "search",
        lambda *a, **k: {
            "ok": True,
            "payload": {
                "query": "q",
                "engine": "webbridge_bing",
                "source": "webbridge",
                "results": [{"title": "t", "url": "https://a.com", "snippet": "s"}],
                "count": 1,
                "fetch_method": "browser",
            },
        },
    )
    args = SimpleNamespace(
        query="q", engine="bing", n=8, task_space="t",
        timeout=30, runtime="auto",
    )
    ego_search.cmd_search(args)
    out = json.loads(capsys.readouterr().out)
    assert out["runtime"] == "webbridge"


def test_status_includes_architecture(monkeypatch, capsys, tmp_path):
    ego_search.STATE_PATH = str(tmp_path / "pro-mode.json")
    monkeypatch.setattr(
        rt, "detect_runtimes",
        lambda try_start_webbridge=False: {
            "ego": {"available": True},
            "webbridge": {"available": True},
            "preferred": "ego",
            "login_search_ready": True,
            "install_hints": [],
        },
    )
    ego_search.cmd_status(SimpleNamespace(fix=False))
    out = json.loads(capsys.readouterr().out)
    assert out["architecture"] == "quad_runtime_complete"
    assert out["isolation"]["merge_at_analysis"] is True
    assert out["runtimes"]["preferred"] == "ego"


def test_search_browse_multi_preserves_order(monkeypatch):
    """方案甲回归：browse 多引擎并发后 platforms 仍按 engines 顺序回收（不得乱序）。"""
    import browse_adapter as ba

    def fake_search(q, *, engine, **k):
        return {"ok": True, "payload": {"mode": "serp", "url": f"https://{engine}.example/", "page_title": engine,
                                        "results": [{"title": f"{engine}-r", "url": f"https://{engine}.example/1"}],
                                        "count": 1}}

    monkeypatch.setattr(ba, "search", fake_search)
    monkeypatch.setattr(ego_search, "direct_api_search", lambda *a, **k: None)
    args = SimpleNamespace(query="q", engine="bing,zhihu,github", n=2, task_space="t", timeout=30,
                           runtime="browse", no_direct=False, site=None, keep_space=False)
    r = ego_search._search_browse(args, read_n=0)
    assert r.get("ok") is True
    names = [p["name"] for p in (r["payload"].get("platforms") or [])]
    assert names == ["bing", "zhihu", "github"], names


def test_search_browse_act_detail_only(monkeypatch):
    """方案甲回归：read_n==1 时只输出 detail、不重复输出 details（省约一份正文）。"""
    import browse_adapter as ba

    monkeypatch.setattr(ba, "search", lambda q, *, engine, **k: {
        "ok": True, "payload": {"mode": "serp", "url": "https://x/", "page_title": "X",
                                "results": [{"title": "t", "url": "https://x/1"}], "count": 1,
                                "details": [{"url": "https://x/1", "title": "T", "content": "BODY"}]}})
    monkeypatch.setattr(ego_search, "direct_api_search", lambda *a, **k: None)
    args = SimpleNamespace(query="q", engine="bing", n=2, task_space="t", timeout=30,
                           runtime="browse", no_direct=False, site=None, keep_space=False)
    r = ego_search._search_browse(args, read_n=1)
    assert r.get("ok") is True
    p = r["payload"]
    assert p.get("detail", {}).get("content") == "BODY"
    assert "details" not in p


def test_run_chain_wall_triggers_handoff(monkeypatch):
    """CUA 深度链回归：snapshot 命中验证墙标记时自动 handoff 一次并继续链（京东式撞墙不再静默空正文）。"""
    import browse_adapter as ba

    monkeypatch.setattr(ba, "_open_tab", lambda url, **k: {"ok": True, "tab": 42})
    monkeypatch.setattr(ba, "_close_tab", lambda tab: None)
    monkeypatch.setattr(ba, "_page_info", lambda tab: {"url": "https://jd.example/", "title": "京东-欢迎登录"})
    monkeypatch.setattr(ba, "snapshot", lambda tab, **k: {"ok": True, "snapshot": "- heading 京东欢迎登录 [ref=e1]"})
    monkeypatch.setattr(ba, "_wall_hit", lambda tab, snapshot_text="": "欢迎登录")
    calls = []
    monkeypatch.setattr(ba, "handoff", lambda tab, msg, **k: (calls.append(msg), {"ok": True, "result": {"outcome": "timeout"}})[1])
    monkeypatch.setattr(ba, "_eval", lambda tab, code, timeout=90: {"ok": True, "value": {"title": "T", "content": "正文"}})
    monkeypatch.setattr(ba.wb, "_deliver_body", lambda u, b: (b, {}))
    r = ba.run_chain("https://jd.example/", [{"op": "snapshot"}, {"op": "extract"}], timeout=30, handoff_timeout=5)
    assert r.get("ok") is True
    assert len(calls) == 1  # 只交还一次，不重复打扰用户
    assert r["payload"]["trace"][0].get("handoff") == "timeout"
    assert r["payload"]["trace"][0].get("wall") == "欢迎登录"


def test_run_chain_unknown_op_aborts_with_trace(monkeypatch):
    """CUA 深度链回归：未知 op 提前返回 ok=False 并保留已执行步的 trace（不静默吞错）。"""
    import browse_adapter as ba

    monkeypatch.setattr(ba, "_open_tab", lambda url, **k: {"ok": True, "tab": 7})
    monkeypatch.setattr(ba, "_close_tab", lambda tab: None)
    monkeypatch.setattr(ba, "_page_info", lambda tab: {"url": "https://x.example/", "title": "X"})
    monkeypatch.setattr(ba, "snapshot", lambda tab, **k: {"ok": True, "snapshot": "- heading X"})
    monkeypatch.setattr(ba, "_wall_hit", lambda tab, snapshot_text="": "")
    r = ba.run_chain("https://x.example/", [{"op": "snapshot"}, {"op": "bogus"}], timeout=30)
    assert r.get("ok") is False
    assert "未知 op" in (r.get("error") or "")
    assert len(r.get("trace") or []) == 2
    assert r["trace"][0].get("ok_step") is True


def test_wall_signal_propagates_to_search_payload(monkeypatch):
    """难查场景回归：ba.search 的 wall（撞登录/验证墙标记）须透传到 _search_browse 输出，
    不得在组装 run 时丢失（实测雪球曾因透传缺口在端到端层 wall=None）。"""
    import browse_adapter as ba

    monkeypatch.setattr(ba, "search", lambda q, *, engine, **k: {
        "ok": True, "payload": {"mode": "serp", "url": "https://xueqiu.example/k", "page_title": "X",
                                "results": [], "count": 0, "wall": "登录后即可使用搜索"}})
    monkeypatch.setattr(ego_search, "direct_api_search", lambda *a, **k: None)
    args = SimpleNamespace(query="茅台", engine="xueqiu", n=3, task_space="t", timeout=30,
                           runtime="browse", no_direct=False, site=None, keep_space=False)
    r = ego_search._search_browse(args, read_n=0)
    assert r.get("ok") is True
    assert r["payload"].get("wall") == "登录后即可使用搜索"
    assert r["payload"].get("walls", {}).get("xueqiu") == "登录后即可使用搜索"


def test_ready_selectors_and_extract_configs_cover_all_platforms():
    """难查场景回归：每个 SERP 平台都须有就绪选择器（消灭无等待空轮询回路），
    且提取模板对每平台都有专属配置（回退猜选择器只作兜底，不得再靠它打天下）。"""
    from serp_spec import READY_SELECTORS, SEARCH_URLS, build_serp_js

    missing_ready = [k for k in SEARCH_URLS if not READY_SELECTORS.get(k)]
    assert not missing_ready, f"缺少 READY_SELECTORS 配置: {missing_ready}"
    missing_cfg = [k for k in SEARCH_URLS if f"{k}: {{" not in build_serp_js(k, 1)]
    assert not missing_cfg, f"提取模板缺少专属配置: {missing_cfg}"


def test_channel_registry_complete_and_routed():
    """方案甲回归：渠道注册表须覆盖细动作渠道且按 URL 正确路由；
    每渠道动作的后端链非空（分发器无路可走即注册表失效）。"""
    import channels as ch

    names = {c.name for c in ch.CHANNELS}
    assert {"bilibili", "youtube", "v2ex", "github", "xueqiu", "xiaohongshu", "zhihu", "web"} <= names
    assert ch.match_channel("https://www.bilibili.com/video/BV1xx411c7mD").name == "bilibili"
    assert ch.match_channel("https://www.v2ex.com/t/123").name == "v2ex"
    assert ch.match_channel("https://example.com/page") is None  # 路由不到落 web 保底，不误归属
    for c in ch.CHANNELS:
        assert c.actions, f"渠道 {c.name} 无动作声明"
        for a in c.actions:
            assert a.backends, f"{c.name}.{a.name} 无后端链"
    # 分级自明：需登录渠道须标 level=login_only（能力表据此提示）
    assert ch.get_channel("xiaohongshu").level == "login_only"
    assert ch.get_channel("xueqiu").level == "login_only"


def test_dispatch_envelope_and_fallback(monkeypatch):
    """方案甲回归：分发器按后端链有序回退并产出统一信封；
    首后端失败换次后端成功时 tried_backends 如实留痕，错误码稳定可判读。"""
    import channels as ch
    import dispatch as dp

    bili = ch.get_channel("bilibili")
    calls = []
    def fail_preset(channel, action, params, ctx):
        calls.append("preset_api")
        raise dp.ReachError(dp.NEED_LOGIN, "未登录")
    def ok_browser(channel, action, params, ctx):
        calls.append("browser")
        return [{"title": "t", "url": "https://www.bilibili.com/video/BV1xx411c7mD"}], None

    monkeypatch.setitem(dp.BACKENDS, "preset_api", fail_preset)
    monkeypatch.setitem(dp.BACKENDS, "browser", ok_browser)
    env = dp.run_action(bili, "search", {"query": "x"}, timeout=5)
    assert calls == ["preset_api", "browser"]
    assert env["ok"] is True and env["backend"] == "browser" and env["count"] == 1
    assert env["tried_backends"] == ["preset_api", "browser"]
    assert env["schema_version"] == 1

    def always_fail(channel, action, params, ctx):
        raise dp.ReachError(dp.UPSTREAM_BROKEN, "坏了")
    monkeypatch.setitem(dp.BACKENDS, "browser", always_fail)
    env2 = dp.run_action(bili, "search", {"query": "x"}, timeout=5)
    assert env2["ok"] is False
    assert env2["error"]["code"] == dp.UPSTREAM_BROKEN
    assert env2["error"]["hint"]  # 错误信封必带可执行的下一步提示，不只是散文


def test_env_double_read_new_name_wins(monkeypatch):
    """阶段一更名回归：ARGO_SEARCH_* 新名优先于 EGO_SEARCH_* 旧名，
    旧名单独设置时仍生效（兼容一个大版本），都空时回默认值。"""
    import runtime as rt

    monkeypatch.setenv("ARGO_SEARCH_BROWSE_BIN", "newbrowse")
    monkeypatch.setenv("EGO_SEARCH_BROWSE_BIN", "oldbrowse")
    assert rt.env_opt("BROWSE_BIN", "browse") == "newbrowse"
    monkeypatch.delenv("ARGO_SEARCH_BROWSE_BIN")
    assert rt.env_opt("BROWSE_BIN", "browse") == "oldbrowse"
    monkeypatch.delenv("EGO_SEARCH_BROWSE_BIN")
    assert rt.env_opt("BROWSE_BIN", "browse") == "browse"
    # 空字符串视为未设置，不覆盖旧名与默认值
    monkeypatch.setenv("ARGO_SEARCH_BROWSE_BIN", "  ")
    monkeypatch.setenv("EGO_SEARCH_BROWSE_BIN", "oldbrowse")
    assert rt.env_opt("BROWSE_BIN", "browse") == "oldbrowse"


def test_state_root_follows_existing_dir(tmp_path, monkeypatch):
    """阶段一更名回归：状态目录双跟随——只有旧目录 ego-search 有数据时跟随旧目录（不丢用户开关），
    新目录 argo-search 一旦存在即以新目录为准，都不存在时新建新目录。"""
    import pacing

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.delenv("ARGO_SEARCH_STATE_DIR", raising=False)
    monkeypatch.delenv("EGO_SEARCH_STATE_DIR", raising=False)
    assert pacing.state_root() == tmp_path / "argo-search"  # 都无 -> 新目录
    (tmp_path / "ego-search").mkdir()
    assert pacing.state_root() == tmp_path / "ego-search"  # 只有旧目录 -> 跟随旧目录
    (tmp_path / "argo-search").mkdir()
    assert pacing.state_root() == tmp_path / "argo-search"  # 新目录出现 -> 以新目录为准


def test_workbench_state_path_matches_python(tmp_path):
    """跨语言对拍：DSH 工作台（workbench.js）与子技能（ego_search.STATE_PATH）对专业模式
    状态文件的解析必须落到同一个文件。

    2026-12-18 实测：工作台只读旧环境名，默认路径还是 <状态根>/ego-search.json，而
    Python 写的是 argo-search/pro-mode.json——本机专业模式开着，工作台却读到未开启。
    改名提交自报「全部环境变量新名优先、旧名回退」，漏了这一处读取点。
    """
    import json
    import os
    import shutil
    import subprocess
    from pathlib import Path

    node = shutil.which("node")
    if not node:
        pytest.skip("需要 node（DSH 插件运行时）才能对拍")
    root = Path(__file__).resolve().parent.parent
    _scripts = str(root / "sub-skills" / "argo-search" / "scripts")
    py_code = (
        "import sys, importlib.util; sys.path.insert(0, %r); _s = importlib.util.spec_from_file_location('argo_search_subskill_main', %r + '/search.py'); _m = importlib.util.module_from_spec(_s); _s.loader.exec_module(_m); print(_m.STATE_PATH)"
        % (_scripts, _scripts)
    )
    js_code = (
        "import { resolveProModeStatePath } from %r; "
        "console.log(resolveProModeStatePath(JSON.parse(process.argv[1]), process.argv[2]))"
        % (root / "packages" / "dsh-plugin" / "dsh" / "workbench.js").as_uri()
    )
    home = tmp_path / "home"
    xdg = tmp_path / "xdg"

    def state(enabled: bool) -> str:
        return json.dumps({"enabled": enabled, "enabled_at": "2026-08-11T23:07:59"})

    new_file = xdg / "argo-search" / "pro-mode.json"
    old_file = xdg / "ego-search" / "pro-mode.json"
    override_new = tmp_path / "override-new.json"
    override_old = tmp_path / "override-old.json"
    dir_new, dir_old = tmp_path / "dir-new", tmp_path / "dir-old"
    cases = [
        ("默认：都无目录 -> 新目录", {}),
        ("只有旧目录 -> 跟随旧目录", {"__only_old": True}),
        ("新旧都在 -> 以新目录为准", {}),
        ("XDG_STATE_HOME 指定状态根", {"XDG_STATE_HOME": str(xdg)}),
        ("新名直接指定文件", {"ARGO_SEARCH_STATE": str(override_new)}),
        ("旧名回退", {"EGO_SEARCH_STATE": str(override_old)}),
        ("新旧名都设 -> 新名优先", {"ARGO_SEARCH_STATE": str(override_new), "EGO_SEARCH_STATE": str(override_old)}),
        ("ARGO_SEARCH_STATE_DIR", {"ARGO_SEARCH_STATE_DIR": str(dir_new)}),
        ("EGO_SEARCH_STATE_DIR", {"EGO_SEARCH_STATE_DIR": str(dir_old)}),
        ("目录新旧都设 -> 新目录优先", {"ARGO_SEARCH_STATE_DIR": str(dir_new), "EGO_SEARCH_STATE_DIR": str(dir_old)}),
    ]
    for f in (new_file, old_file, override_new, override_old, dir_new / "pro-mode.json", dir_old / "pro-mode.json"):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(state(True), encoding="utf-8")
    for label, raw in cases:
        env_over = {k: v for k, v in raw.items() if not k.startswith("__")}
        if raw.get("__only_old"):
            shutil.rmtree(new_file.parent)
        else:
            new_file.parent.mkdir(parents=True, exist_ok=True)
            new_file.write_text(state(True), encoding="utf-8")
        base_env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home)}
        py = subprocess.run([sys.executable, "-c", py_code], env={**base_env, **env_over},
                            capture_output=True, text=True, check=True).stdout.strip()
        js = subprocess.run([node, "--input-type=module", "-e", js_code, json.dumps(env_over), str(home)],
                            env=base_env, capture_output=True, text=True)
        assert js.returncode == 0, f"{label}: node 执行失败\n{js.stderr}"
        assert os.path.realpath(js.stdout.strip()) == os.path.realpath(py), (
            f"{label}: 工作台与 Python 解析到了不同文件\n  js = {js.stdout.strip()}\n  py = {py}"
        )


def test_webbridge_parse_time_aligns_with_main_cli():
    """argo-search 时间窗入参与主仓 time_utils 同源：YYYY/YYYY-MM/YYYYMMDD/epoch 生效，非法日历值拒绝。"""
    from datetime import datetime
    assert wb._parse_time("2026") == "2026-01-01"
    assert wb._parse_time("2026-02") == "2026-02-01"
    assert wb._parse_time("20261226") == "2026-12-26"
    assert wb._parse_time("1789000000") == datetime.fromtimestamp(1789000000).date().isoformat()
    assert wb._parse_time("2026-02-30") is None
    assert wb._parse_time("2026-13-01") is None
    assert wb._parse_time("2026", is_upper=True) == "2026-12-31"
    assert wb._parse_time("2026-02", is_upper=True) == "2026-02-28"


def test_webbridge_filter_window_tolerates_iso_datetime():
    """published_at 带时刻（ISO datetime）此前 ValueError 炸掉整次搜索；现只取日期段比较。"""
    rows = [
        {"title": "a", "published_at": "2026-12-26T10:00:00Z"},
        {"title": "b", "published_at": "2026-12-20"},
        {"title": "c", "published_at": ""},
        {"title": "d", "published_at": "2026-11-30"},
    ]
    assert [r["title"] for r in wb.filter_window(rows, "2026-12-01", "2026-12-31")] == ["a", "b"]
