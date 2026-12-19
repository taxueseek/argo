#!/usr/bin/env python3
"""tests/test_ego_auth_cooldown.py — 登录态误判降级与冷却记账边界（2026-11-21 审计）。

覆盖四案：
  1. quality.assess_auth_with_cookies：Cookie 命中时正文嫌疑不得升级 auth_failed（误封锁站）；
  2. ego_search.emit_json：冷却键 URL 优先，与读取侧 _target_site_key 域名键对称；
  3. ego_search.emit_json：冷却记账锁超时不吞抓取结果（stderr 留痕照常输出）；
  4. pacing：公开状态读写共用文件锁，线程与进程间冷却记录完整保留。
"""
from __future__ import annotations

import concurrent.futures
import json
import multiprocessing
import sys
import threading

import pytest
from pathlib import Path
from types import SimpleNamespace

SCRIPT_DIR = Path(__file__).resolve().parent.parent / "sub-skills" / "argo-search" / "scripts"

import importlib.util as _ilu  # noqa: E402


def _load_search_module():
    """以唯一模块名加载子技能主脚本，避免与主仓 scripts/search.py 同名冲突（2026-12-19 改名 search.py 后必须）。"""
    _spec = _ilu.spec_from_file_location(
        "argo_search_subskill_main", SCRIPT_DIR / "search.py",
        submodule_search_locations=None)
    _mod = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
    return _mod
sys.path.insert(0, str(SCRIPT_DIR))

ego_search = _load_search_module()  # noqa: E402
import pacing  # noqa: E402
import quality  # noqa: E402


def _fake_profile():
    return SimpleNamespace(
        name="xueqiu", login_url="https://xueqiu.com/login", cookie_names=["xq_a_token"],
    )


def test_matched_cookies_keep_ok_despite_body_suspect(monkeypatch):
    """Cookie 全命中 + 正文嫌疑 → 不得 auth_failed（旧第三子句误判回归）。"""
    import site_profiles
    monkeypatch.setattr(site_profiles, "match_site", lambda url: _fake_profile())
    q = quality.assess_auth_with_cookies(
        {"auth_wall_suspected": True, "content_chars": 400},
        url="https://xueqiu.com/today",
        present_cookie_names=["xq_a_token"],
        strict_cookie_check=False,
    )
    assert q["auth_state"] != "auth_failed"
    assert q["handoff_required"] is False


def test_all_missing_with_body_suspect_still_fails(monkeypatch):
    """Cookie 全缺失 + 正文异常 → 保持 auth_failed（既有语义不回退）。"""
    import site_profiles
    monkeypatch.setattr(site_profiles, "match_site", lambda url: _fake_profile())
    q = quality.assess_auth_with_cookies(
        {"auth_wall_suspected": True, "content_chars": 20},
        url="https://xueqiu.com/today",
        present_cookie_names=[],
        strict_cookie_check=False,
    )
    assert q["auth_state"] == "auth_failed"
    assert q["handoff_required"] is True


def test_strict_all_missing_fails_even_with_clean_body(monkeypatch):
    """strict=True（CDP 含 HttpOnly）+ Cookie 全缺失 → 200 壳子也判失效。"""
    import site_profiles
    monkeypatch.setattr(site_profiles, "match_site", lambda url: _fake_profile())
    q = quality.assess_auth_with_cookies(
        {"content_chars": 5000},
        url="https://xueqiu.com/today",
        present_cookie_names=[],
        strict_cookie_check=True,
    )
    assert q["auth_state"] == "auth_failed"


def test_emit_json_cooldown_key_symmetric_with_read_side(monkeypatch, capsys):
    """写入键与 _target_site_key 同源：URL 归一域名优先，画像名只兜底。"""
    calls = {}

    def fake_record(site, reason, **kwargs):
        calls["site"] = pacing.normalize_site(str(site))
        calls["reason"] = reason

    monkeypatch.setattr(pacing, "record_cooldown", fake_record)
    payload = {
        "handoff_required": True,
        "url": "https://www.xueqiu.com/today/123",
        # 画像名：旧顺序会被优先选中；auth_state 为冷却触发的合法前提
        "quality": {"site": "xueqiu", "auth_state": "auth_failed"},
    }
    ego_search.emit_json(payload)
    out = json.loads(capsys.readouterr().out)
    assert out["handoff_required"] is True
    # 读取侧对同一 URL 得到的键，写入侧必须一致
    assert calls["site"] == pacing.normalize_site("https://www.xueqiu.com/today/123") == "xueqiu.com"


def test_emit_json_survives_cooldown_lock_timeout(monkeypatch, capsys):
    """记账锁超时（SlotBusyError）不吞结果：JSON 照常输出，stderr 留痕。"""
    def boom(site, reason, **kwargs):
        raise pacing.SlotBusyError("waited >15.0s for slots pacing:state")

    monkeypatch.setattr(pacing, "record_cooldown", boom)
    ego_search.emit_json({
        "handoff_required": True,
        "url": "https://example.com/a",
        "quality": {"auth_state": "auth_failed"},
    })
    captured = capsys.readouterr()
    out = json.loads(captured.out)
    assert out["handoff_required"] is True
    assert "record_cooldown failed" in captured.err


def test_pacing_concurrent_writers_both_persist(tmp_path):
    """pace_site 与 record_cooldown 并发：统一写锁后两份状态都落盘（旧双锁名会丢更新）。"""
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(pacing.pace_site, "https://xueqiu.com", min_interval=0.05, root=tmp_path)
        f2 = ex.submit(pacing.record_cooldown, "https://xueqiu.com", "auth_failed", root=tmp_path)
        f1.result(timeout=30)
        f2.result(timeout=30)
    data = json.loads((tmp_path / "pacing_state.json").read_text(encoding="utf-8"))
    assert "xueqiu.com" in (data.get("request_starts") or {})
    assert "xueqiu.com" in (data.get("cooldowns") or {})


def test_record_cooldown_thread_safe(tmp_path):
    """并发公开写入遵守状态锁协议，各站点记录完整保留。"""
    def write_loop(tag):
        for i in range(20):
            pacing.record_cooldown(f"{tag}.example", f"reason-{i}", root=tmp_path)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        list(ex.map(write_loop, ["a", "b"]))
    final = pacing.active_cooldowns(root=tmp_path)
    assert set(final) == {"a.example", "b.example"}
    assert all(entry["reason"] == "reason-19" for entry in final.values())


def _record_after_lock_probe(root, send):
    """Report actual lock contention before running the public writer."""
    try:
        try:
            with pacing._try_file_lock("pacing:state", root=root):
                blocked = False
        except pacing.SlotBusyError:
            blocked = True
        send.send(("blocked", blocked))
        if not blocked:
            try:
                pacing.record_cooldown("after.example", "auth_failed", root=root)
            except OSError as exc:
                send.send(("write", type(exc).__name__, getattr(exc, "winerror", None)))
            else:
                send.send(("write", "ok"))
            return
        # This attempt is deliberately made while the reader's handle is open.
        acquire = pacing._acquire_any

        def observed_acquire(names, **kwargs):
            try:
                return acquire(names, wait=0, root=kwargs.get("root"))
            except pacing.SlotBusyError:
                send.send(("waiting",))
            return acquire(names, **kwargs)

        pacing._acquire_any = observed_acquire
        try:
            pacing.record_cooldown("after.example", "auth_failed", root=root)
        finally:
            pacing._acquire_any = acquire
        send.send(("write", "ok"))
    except Exception as exc:
        send.send(("error", repr(exc)))
    finally:
        send.close()


@pytest.mark.parametrize("reader_name", ["check_cooldown", "active_cooldowns"])
@pytest.mark.parametrize("writer_kind", ["thread", "process"])
def test_cooldown_reader_serializes_with_writer(tmp_path, monkeypatch, reader_name, writer_kind):
    """Public reads hold the shared state lock until the real file handle closes."""
    pacing.record_cooldown("before.example", "auth_failed", root=tmp_path)
    entered = threading.Event()
    release = threading.Event()
    original_read = Path.read_text

    def held_read(path, *args, **kwargs):
        if path == tmp_path / "pacing_state.json" and threading.current_thread().name == "cooldown-reader":
            with path.open("r", encoding="utf-8") as handle:
                entered.set()
                assert release.wait(10), "reader release timed out"
                return handle.read()
        return original_read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", held_read)
    result = []
    errors = []

    def read_cooldown():
        try:
            reader = getattr(pacing, reader_name)
            args = ("before.example",) if reader_name == "check_cooldown" else ()
            result.append(reader(*args, root=tmp_path))
        except Exception as exc:
            errors.append(exc)

    reader = threading.Thread(target=read_cooldown, name="cooldown-reader")
    context = multiprocessing.get_context("spawn")
    receive, send = context.Pipe(duplex=False)
    worker_type = threading.Thread if writer_kind == "thread" else context.Process
    writer = worker_type(target=_record_after_lock_probe, args=(tmp_path, send))
    messages = []
    reader.start()
    try:
        assert entered.wait(10), "reader did not open the state file"
        writer.start()
        assert receive.poll(10), "writer did not probe the state lock"
        messages.append(receive.recv())
        assert receive.poll(10), "writer did not attempt to record the cooldown"
        messages.append(receive.recv())
    finally:
        release.set()
        reader.join(10)
        if writer.ident is not None:
            writer.join(10)
        if writer_kind == "process" and writer.is_alive():
            writer.terminate()
            writer.join(5)
        send.close()
        for _ in range(3 - len(messages)):
            try:
                if not receive.poll():
                    break
                messages.append(receive.recv())
            except (EOFError, BrokenPipeError):
                break
        receive.close()
    assert not reader.is_alive() and not writer.is_alive()
    assert errors == []
    assert result and result[0]
    assert messages == [("blocked", True), ("waiting",), ("write", "ok")]
    assert pacing.check_cooldown("after.example", root=tmp_path) is not None


@pytest.mark.parametrize("reader_name", ["check_cooldown", "active_cooldowns"])
def test_cooldown_reader_lock_timeout_is_explicit(tmp_path, monkeypatch, reader_name):
    """Contention has a finite budget and must not look like an empty cooldown."""
    acquire = pacing._acquire_any

    def no_wait(names, **kwargs):
        assert names == ["pacing:state"]
        assert kwargs["root"] == tmp_path
        assert 0 < kwargs["wait"] <= 15.0
        return acquire(names, wait=0, root=tmp_path)

    monkeypatch.setattr(pacing, "_acquire_any", no_wait)
    reader = getattr(pacing, reader_name)
    args = ("before.example",) if reader_name == "check_cooldown" else ()
    with pacing._try_file_lock("pacing:state", root=tmp_path):
        with pytest.raises(pacing.SlotBusyError):
            reader(*args, root=tmp_path)


def test_unknown_site_text_suspicion_not_escalated():
    """无画像站点正文嫌疑不升级 auth_failed（探针 5：误封类第三分支）——
    没有 login_url 的 handoff 与冷却都是死路，正文含 cloudflare 等词不代表真登录墙。"""
    q = quality.assess_auth_with_cookies(
        {"auth_wall_suspected": True, "content_chars": 400},
        url="https://unknown-site-xyz.example.com/page",
        present_cookie_names=["a"],
        strict_cookie_check=False,
    )
    assert q.get("auth_state") != "auth_failed"
    assert q.get("handoff_required") is not True
    assert q["auth_wall_suspected"] is True  # 启发式嫌疑保留，不吞信号


def test_emit_json_no_cooldown_on_text_suspicion_alone(monkeypatch, capsys):
    """冷却只认登录态判定结论：裸 auth_wall_suspected（无 auth_state）不记冷却
    （探针 5 同根因——emit_json 旧条件挂文本启发式）。"""
    calls = []
    monkeypatch.setattr(pacing, "record_cooldown", lambda *a, **k: calls.append(a))
    ego_search.emit_json({
        "url": "https://unknown-site-xyz.example.com/page",
        "quality": {"auth_wall_suspected": True, "empty_or_thin": False},
    })
    assert calls == [], "文本嫌疑不得触发站点冷却"
    out = json.loads(capsys.readouterr().out)
    assert out["quality"]["auth_wall_suspected"] is True  # 结果照常输出


def test_emit_json_no_site_key_no_crash(monkeypatch, capsys):
    """handoff 但无任何站点键：不崩、不记冷却、JSON 照常输出（探针 4）。"""
    calls = []
    monkeypatch.setattr(pacing, "record_cooldown", lambda *a, **k: calls.append(a))
    ego_search.emit_json({"handoff_required": True, "quality": {}})
    assert calls == []
    assert json.loads(capsys.readouterr().out)["handoff_required"] is True


def test_ego_auth_states_match_engine_states_single_source():
    """ego-search 与主仓 engine_states 共享同一登录态词表与 PAGE_AUTH 映射，防双套漂移。"""
    scripts_dir = Path(__file__).resolve().parents[1] / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    import engine_states as es

    assert quality.EGO_AUTH_OK == es.EGO_AUTH_OK
    assert quality.EGO_AUTH_HEALTHY == es.EGO_AUTH_HEALTHY
    assert quality.EGO_AUTH_FAILED == es.EGO_AUTH_FAILED
    assert quality.EGO_AUTH_RESTRICTED == es.EGO_AUTH_RESTRICTED
    assert quality.EGO_AUTH_UNKNOWN == es.EGO_AUTH_UNKNOWN
    assert quality.EGO_AUTH_COOLDOWN_STATES == es.EGO_AUTH_COOLDOWN_STATES
    assert quality.EGO_AUTH_TO_PAGE_AUTH == es.EGO_AUTH_TO_PAGE_AUTH
    assert set(es.EGO_AUTH_TO_PAGE_AUTH.values()) <= es.PAGE_AUTH_STATES


def test_ego_auth_fallback_branch_matches_engine_states(monkeypatch):
    """独立部署走 except ImportError 兜底分支时，词表与映射仍与主仓 engine_states 逐值一致。"""
    import importlib.util

    root = Path(__file__).resolve().parents[1]
    scripts_dir = root / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    import engine_states as es

    # 置 None 触发标准 ModuleNotFoundError(ImportError 子类)，强制走 quality.py 兜底分支
    monkeypatch.setitem(sys.modules, "engine_states", None)
    quality_path = root / "sub-skills" / "argo-search" / "scripts" / "quality.py"
    spec = importlib.util.spec_from_file_location("_quality_fallback_probe", quality_path)
    assert spec and spec.loader
    fallback_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fallback_mod)

    # 确认真正命中了兜底分支（新建的 dict/frozenset 对象，非主仓同一引用）
    assert fallback_mod.EGO_AUTH_TO_PAGE_AUTH is not es.EGO_AUTH_TO_PAGE_AUTH
    assert fallback_mod.EGO_AUTH_OK == es.EGO_AUTH_OK
    assert fallback_mod.EGO_AUTH_HEALTHY == es.EGO_AUTH_HEALTHY
    assert fallback_mod.EGO_AUTH_FAILED == es.EGO_AUTH_FAILED
    assert fallback_mod.EGO_AUTH_RESTRICTED == es.EGO_AUTH_RESTRICTED
    assert fallback_mod.EGO_AUTH_UNKNOWN == es.EGO_AUTH_UNKNOWN
    assert fallback_mod.EGO_AUTH_COOLDOWN_STATES == es.EGO_AUTH_COOLDOWN_STATES
    assert fallback_mod.EGO_AUTH_TO_PAGE_AUTH == es.EGO_AUTH_TO_PAGE_AUTH
