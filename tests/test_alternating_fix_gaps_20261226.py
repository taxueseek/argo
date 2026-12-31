#!/usr/bin/env python3
"""test_alternating_fix_gaps_20261226.py — 交替修复轮次遗留缺口的回归锁。

每条用例针对 2026-12-26 对 d7f95484 / 132f974c / f58cd10e 的 MECE 查漏结论：
把旧实现放回去，对应断言必红。
"""
from __future__ import annotations

import gzip
import json
import os
import sys
import urllib.request
import zlib
from email.message import Message
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


# ── 1. 解压上限与完整性（decompress_guard / conn_pool / engines_http / http_client）──

def test_decompress_guard_exact_cap_and_limits():
    from decompress_guard import DecompressError, DecompressLimitError, decompress_limited

    cap = 1000
    plain = b"a" * cap
    assert decompress_limited(gzip.compress(plain), "gzip", cap) == plain  # 恰好等于上限不得抛 ValueError
    with pytest.raises(DecompressLimitError):
        decompress_limited(gzip.compress(b"a" * (cap + 1)), "gzip", cap)
    full = gzip.compress(b"hello world " * 500)
    with pytest.raises(DecompressError):
        decompress_limited(full[: len(full) // 2], "gzip", cap * 100)  # 截断流不得静默返回半截
    assert decompress_limited(zlib.compress(plain), "deflate", cap) == plain
    assert decompress_limited(plain, "identity", cap) is None


def _fake_pooled(monkeypatch, body: bytes, encoding: str = "gzip"):
    import conn_pool

    class _Resp:
        status = 200
        reason = "OK"

        def __init__(self):
            self._buf = body
            self.headers = Message()
            self.headers["Content-Encoding"] = encoding

        def read(self, amt=-1):
            if amt is None or amt < 0:
                out, self._buf = self._buf, b""
                return out
            out, self._buf = self._buf[:amt], self._buf[amt:]
            return out

    class _Conn:
        sock = None

        def request(self, *_a, **_kw):
            pass

        def getresponse(self):
            return _Resp()

        def close(self):
            pass

    monkeypatch.setattr(conn_pool, "borrow_via_net_proxy", lambda p, t, px: (_Conn(), ("https", "api.example.com", 443, None), False))
    monkeypatch.setattr(conn_pool, "give_back", lambda key, conn: None)
    return conn_pool


def test_conn_pool_rejects_gzip_bomb_and_truncated_stream(monkeypatch):
    import conn_pool
    from decompress_guard import DecompressError, DecompressLimitError

    cap = conn_pool._MAX_POOLED_BODY_BYTES
    bomb = gzip.compress(b"\0" * (cap * 2))
    _fake_pooled(monkeypatch, bomb)
    req = urllib.request.Request("https://api.example.com/x", headers={"Accept-Encoding": "gzip"})
    with pytest.raises(DecompressLimitError):
        conn_pool.pooled_open(req, timeout=5)

    full = gzip.compress(b"hello world " * 1000)
    _fake_pooled(monkeypatch, full[: len(full) // 2])
    with pytest.raises(DecompressError):
        conn_pool.pooled_open(req, timeout=5)


def test_engines_http_gzip_bomb_raises_instead_of_32mb(monkeypatch):
    import engines_http
    from decompress_guard import DecompressLimitError

    cap = engines_http._MAX_DECOMPRESSED_BYTES
    bomb = gzip.compress(b"\0" * (cap * 2))

    class _Resp:
        headers = {"Content-Encoding": "gzip"}

        def __init__(self):
            self._buf = bomb

        def read(self):
            return self._buf

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            pass

    # 走非连接池路径（open_url 回退）：解压发生在 engines_http 自身，旧实现 gzip.decompress 无上限。
    with pytest.raises(DecompressLimitError):
        engines_http._fetch_bytes("https://api.example.com/x", timeout=5, opener=lambda req, timeout=10, engine="": _Resp())


def test_http_client_gzip_bomb_is_capped(monkeypatch):
    import http_client
    from decompress_guard import DecompressLimitError

    cap = http_client._MAX_DECOMPRESSED_BYTES
    bomb = gzip.compress(b"\0" * (cap * 2))

    class _Resp:
        status = 200

        def __init__(self):
            self._buf = bomb

        def getheader(self, name, default=""):
            return "gzip" if name.lower() == "content-encoding" else ("text/plain" if name.lower() == "content-type" else default)

        def getheaders(self):
            return [("Content-Encoding", "gzip"), ("Content-Type", "text/plain")]

        def read(self, *_a):
            out, self._buf = self._buf, b""
            return out

    class _Conn:
        def request(self, *_a, **_kw):
            pass

        def getresponse(self):
            return _Resp()

        def close(self):
            pass

    monkeypatch.setattr("conn_pool.borrow_via_net_proxy", lambda p, t, px: (_Conn(), ("https", "x", 443, None), False))
    monkeypatch.setattr("conn_pool.give_back", lambda k, c: None)
    monkeypatch.setattr("conn_pool.discard", lambda k, c: None)
    client = http_client.HttpClient(timeout=5, max_retries=0, jitter=False)
    with pytest.raises(DecompressLimitError):
        client._do_request("GET", "https://api.example.com/x", None, False)


# ── 2. tail_completion 迟到源不得以原始 0~1 分顶掉 RRF 榜首 ─────────────────

def test_tail_completion_late_source_never_overtakes_rrf_top():
    import tail_completion as tc

    saved = {}

    class _Cache:
        def get(self, *a, **kw):
            return {"results": [{"title": "existing top", "url": "https://a.example/1", "snippet": "x", "score": 0.032}], "count": 1, "engines_used": ["uapi"]}

        def set(self, *a, **kw):
            saved["payload"] = a[3]

    job = {"query": "python asyncio", "cache_engine_key": "auto", "max_results": 5, "domain": "general", "mode": "fast", "depth": "fast", "decision": {}, "exclude_terms": [], "since_ts": None, "until_ts": None, "cache": _Cache()}
    tc._merge_into_cache("late_eng", [{"title": "late", "url": "https://b.example/2", "snippet": "python asyncio", "score": 0.7, "source": "late_eng"}], job)
    results = saved["payload"]["results"]
    assert results[0]["url"] == "https://a.example/1", f"迟到源顶掉了既有榜首: {[(r['title'], r['score']) for r in results]}"
    assert results[1]["score"] < results[0]["score"]


# ── 3. time_utils：0000 不得落成 1970-01-01；非法紧凑日期不得落成 epoch ──────

def test_time_utils_year_zero_rejected_and_bad_compact_date_is_undated():
    import time_utils as tu

    assert tu.is_valid_time_window("0000") is False
    assert tu.parse_time_value("0000") == (None, None)
    _, _, _, u_ts = tu.normalize_time_window(None, "0000")
    assert u_ts is None
    rows = [{"title": "a", "published_at": "2026-12-01"}, {"title": "b", "published_at": "2024-01-01"}]
    kept, dropped = tu.apply_time_window(rows, None, u_ts)
    assert dropped == 0 and len(kept) == 2, "非法 until=0000 不得把全部结果当超窗剔除"
    assert tu.published_ts({"published_at": "20261332"}) is None
    assert tu.published_ts({"published_at": "99999999"}) is None
    assert tu.published_ts({"published_at": "20261226"}) is not None


def test_parse_time_value_compact_date_matches_published_ts_semantics():
    """输入侧 8 位紧凑日期与数据侧 published_ts 同口径（2026-12-26 补）。

    缺陷：parse_time_value 的 isdigit 分支只判断 >=13 位毫秒，8 位紧凑日期
    落到 epoch 秒——20261332 被算成 1970-08-23 假日期、20261226（合法）也被
    算成 1970-08-23；is_valid_time_window 因此把非法值放行，CLI/MCP 入口不拒绝。
    """
    from datetime import datetime

    import time_utils as tu

    # 合法紧凑日期按当天本地零点解析（与 published_ts 数据侧一致）
    assert tu.parse_time_value("20261226") == ("2026-12-26", datetime(2026, 12, 26).timestamp())
    assert tu.is_valid_time_window("20261226") is True
    assert tu.parse_time_value("00000000") == (None, None)

    # 非法紧凑日期拒识，不得落成 epoch 秒假日期
    for bad in ("20261332", "20261301", "20260230"):
        assert tu.parse_time_value(bad) == (None, None), bad
        assert tu.is_valid_time_window(bad) is False, bad

    # 既有口径不被破坏：10 位 epoch 秒照收、13 位毫秒在输入侧仍不支持
    assert tu.parse_time_value("1789000000")[1] == 1789000000.0
    assert tu.parse_time_value("1700000000000") == (None, None)


def test_cli_rejects_bad_compact_date_window():
    """CLI 层：8 位非法紧凑日期与 garbage 同口径 rc=2，合法 8 位日期放行。"""
    import subprocess

    r = subprocess.run(
        [sys.executable, str(SCRIPTS / "search.py"), "test", "--since", "20261332", "--json"],
        capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
    )
    assert r.returncode == 2, r.stdout[-300:]
    assert "无法解析的时间窗" in r.stderr and "20261332" in r.stderr

    r2 = subprocess.run(
        [sys.executable, str(SCRIPTS / "search.py"), "test", "--since", "20261226", "--json"],
        capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
    )
    assert r2.returncode == 0, r2.stderr[-300:]


def test_query_operator_after_before_compact_date_not_truncated_to_year():
    """查询内 after:/before: 接受 8 位紧凑日期，非法值记 dropped 而非截成 4 位年。

    缺陷：_DATE_RE 只认 4 位年，after:20261332/after:20261226 都被截成
    after='2026'——非法值静默放宽窗口，合法值丢掉月日精度且残词污染召回。
    """
    from query_operators import compile_provider_params, parse_query_operators

    clean, ops = parse_query_operators("x after:20261226")
    assert clean == "x" and ops["after"] == "20261226"
    assert compile_provider_params("exa", "q", operators=ops)["startPublishedDate"] == "2026-12-26T00:00:00.000Z"

    clean, ops = parse_query_operators("x before:20261226")
    assert clean == "x" and ops["before"] == "20261226"

    # 非法紧凑日期：整条指令记 dropped，after/before 留空，不得截成 '2026' 放宽窗口
    for q in ("x after:20261332", "x before:20261332"):
        clean, ops = parse_query_operators(q)
        assert clean == "x", (q, clean)
        assert ops["after"] is None and ops["before"] is None, (q, ops)
        assert q.split(" ", 1)[1] in ops["dropped"], (q, ops["dropped"])

    # 既有形态不受影响（回归钉）
    _, ops = parse_query_operators("模型 after:2025")
    assert ops["after"] == "2025"
    _, ops = parse_query_operators("茅台 after:2026-01-01 before:2026-06-01")
    assert ops["after"] == "2026-01-01" and ops["before"] == "2026-06-01"


def test_super_search_invalid_operator_window_not_silently_ignored():
    """查询操作符给出非法日历值时，响应侧不得回显成「已带窗」却不过滤。

    缺陷：parse_query_operators 只按正则收 after/before（不校验日历），
    search.py 汇合点把原始值直接并进 since/until——「2026-02-30」经
    normalize_time_window 判成 ts=None 于是静默不后过滤，且 since 原样回显，
    调用方以为自己拿到了筛过的结果。修复：汇合点与入口同源校验，非法侧归零。
    """
    from cache import SearchCache
    from search import super_search

    for q in ("python after:2026-02-30", "python before:2026-13-01"):
        out = super_search(q, n=2, cache=SearchCache(db_path=":memory:"), skip_cache=True)
        assert out.get("since") is None and out.get("until") is None, (q, out.get("since"), out.get("until"))
    # 合法窗不受影响（回归钉）：8 位紧凑日期与 4 位年都照常回显
    ok = super_search("python after:20261226", n=2, cache=SearchCache(db_path=":memory:"), skip_cache=True)
    assert ok.get("since") == "20261226", ok.get("since")
    ok2 = super_search("python after:2025", n=2, cache=SearchCache(db_path=":memory:"), skip_cache=True)
    assert ok2.get("since") == "2025", ok2.get("since")


# ── 3b. argo seek CLI 合并 FTS5 文档索引（2026-12-26 补）─────────────────────

def test_seek_cli_merges_fts5_doc_index_like_search_pipeline():
    """``argo seek`` 与搜索管道/MCP 同口径：文档命中在前、代码命中在后按路径去重。

    缺陷：98e7109b/c1ca0764 只把 FTS5 合并做进 scripts/local_seek.py（搜索管道与
    MCP），bin/argo 的 seek 分发直接跑 sub-skills/local-seek/scripts/seek.py，
    同一查询 ``argo seek`` 拿不到 Markdown 文档命中（实测 mode=fast engine=rg），
    与 ``--include-local``/``argo_local_search`` 的 fts5+seek 结果分裂。
    """
    import json
    import subprocess

    corpus_root = Path(__file__).resolve().parents[1]
    doc_file = corpus_root / "docs/RELEASE_NOTES_v2.30.0.md"
    assert doc_file.exists(), "用例依赖仓内真实文档真源，缺失说明工作树不完整"

    # 文档词：fts5 命中应出现在结果里，且 engine/mode 标记合并事实
    r = subprocess.run(
        [sys.executable, str(corpus_root / "sub-skills" / "local-seek" / "scripts" / "seek.py"),
         "站点档案", "--path", str(corpus_root), "--json"],
        capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
    )
    assert r.returncode == 0, r.stderr[-300:]
    payload = json.loads(r.stdout)
    # 代码侧引擎随环境而定（有 rg 用 rg，无 rg 退回 grep）；合并事实看 fts5+ 前缀
    assert payload["mode"] == "fts5" and payload["engine"] in ("fts5+rg", "fts5+grep"), payload
    assert payload["count"] >= 1
    assert any(str(p.get("path", "")).endswith("RELEASE_NOTES_v2.30.0.md") for p in payload["results"]), payload

    # 关闭开关后同一查询退回纯 rg（行为与旧版一致）
    env = dict(os.environ, ARGO_LOCAL_DOC_INDEX="0")
    r2 = subprocess.run(
        [sys.executable, str(corpus_root / "sub-skills" / "local-seek" / "scripts" / "seek.py"),
         "站点档案", "--path", str(corpus_root), "--json"],
        capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL, env=env,
    )
    assert r2.returncode == 0, r2.stderr[-300:]
    payload2 = json.loads(r2.stdout)
    assert payload2["engine"] in ("rg", "grep") and payload2["mode"] == "fast", payload2


def test_seek_cli_count_mode_not_polluted_by_fts5():
    """--count 是「每文件命中数」语义，不得把 FTS5 文档块计数并入。"""
    import json
    import subprocess

    corpus_root = Path(__file__).resolve().parents[1]
    r = subprocess.run(
        [sys.executable, str(corpus_root / "sub-skills" / "local-seek" / "scripts" / "seek.py"),
         "站点档案", "--path", str(corpus_root), "--count", "--json"],
        capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
    )
    assert r.returncode == 0, r.stderr[-300:]
    payload = json.loads(r.stdout)
    # 只断言「未被 fts5 污染」；mode 的 deep/fast 取决于代码侧引擎（rg 路径 count 记 deep，grep 回退记 fast）
    assert "fts5" not in payload["engine"] and "fts5" not in payload["mode"], payload


# ── 4. deepseek_search：country 操作符不得冒充 localization（官方口径是 IP）──

def test_deepseek_country_operator_not_injected_as_localization(monkeypatch):
    import engines_builders_deepseek as ds

    captured = {}

    def fake_post(engine, body, timeout):
        captured["body"] = body
        return {"type": "text", "results": []}, ""

    monkeypatch.setattr(ds, "_post_deepseek", fake_post)
    handler = ds._build_deepseek_search_engine({"_name": "deepseek_search", "timeout": 12})
    handler("DeepSeek V4", n=5, operators={"country": "DE"})
    assert "localization" not in captured["body"], "country:de 不得被当成 IP 塞进 localization"
    handler("DeepSeek V4", n=5, engine_params={"localization": "223.5.5.5"})
    assert captured["body"]["localization"] == "223.5.5.5"


# ── 5. MCP argo_search 时间窗入参与 CLI 同源校验 ─────────────────────────────

@pytest.mark.parametrize("bad", ["garbage", "0000", "2024-99", "2026-13-45"])
def test_mcp_search_rejects_unparseable_time_window(bad):
    import mcp_handlers

    for key in ("since", "until"):
        resp = mcp_handlers.execute_tool("argo_search", {"query": "python", key: bad, "max_results": 1})
        assert resp.get("isError") is True, f"{key}={bad} 应被拒"
        body = json.loads(resp["content"][0]["text"])
        assert body["error"]["code"] == -32602 and key in body["error"]["message"]


# ── 6. DSH 插件：门禁引用号归一化只认 1–2 位；local 范围 wide 不再恒红 ─────────

def test_dsh_paid_engines_derived_from_config_and_covers_parallel_you():
    import subprocess

    mjs = (ROOT / "packages" / "dsh-plugin" / "dsh" / "native-tools.mjs").read_text(encoding="utf-8")
    import re
    m = re.search(r"export const PAID_ENGINES = (\[.*?\]);", mjs, re.S)
    assert m, "native-tools.mjs 缺 PAID_ENGINES 导出"
    paid = set(json.loads(m.group(1)))
    for eng in ("parallel", "you", "octen", "seltz", "yuanbao", "zhihu_global", "deepseek_search", "grok_x"):
        assert eng in paid, f"PAID_ENGINES 漏了 {eng}"
    r = subprocess.run([sys.executable, str(SCRIPTS / "gen_native_tools.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# ── 7. 2026-12-26 第二轮 MECE 查漏：日期操作符 YYYY-MM、迟到源过滤顺序、残余解压点 ──

def test_query_operator_yyyy_mm_not_truncated_and_bad_calendar_dropped():
    """after:/before: 接受 YYYY-MM，非法日历值在解析期整条记 dropped。

    缺陷：_DATE_RE 只认 YYYY-MM-DD 与 4 位年，`after:2026-02` 被截成 `after:2026`
    且 `-02` 落进 exclude_terms（既放宽窗口又误杀含 02 的结果）；`after:2026-02-30`
    原样进 ops 直到 search.py 汇合点才归零，explain 仍回显非法窗。
    """
    from query_operators import compile_provider_params, parse_query_operators

    clean, ops = parse_query_operators("x after:2026-02")
    assert clean == "x" and ops["after"] == "2026-02" and ops["exclude_terms"] == [], ops
    assert compile_provider_params("exa", "q", operators=ops)["startPublishedDate"] == "2026-02-01T00:00:00.000Z"

    clean, ops = parse_query_operators("x before:2026-12")
    assert clean == "x" and ops["before"] == "2026-12" and ops["exclude_terms"] == [], ops

    for q in ("x after:2026-13", "x after:2026-02-30", "x before:2026-13-01", "x before:2026-00"):
        clean, ops = parse_query_operators(q)
        assert clean == "x", (q, clean)
        assert ops["after"] is None and ops["before"] is None, (q, ops)
        assert ops["exclude_terms"] == [], (q, ops["exclude_terms"])
        assert q.split(" ", 1)[1] in ops["dropped"], (q, ops["dropped"])


def test_tail_completion_filters_before_recording_learner():
    """迟到结果先过请求边界再记学习器：越界结果不得记 success=True。

    缺陷：_worker 先 _record_adaptive 再在 _merge_into_cache 里过滤，且 skip_cache
    时完全不过滤——越界/站外迟到结果被记成引擎成功，quality 也基于越界结果。
    """
    import time

    import tail_completion

    class _Learner:
        def __init__(self):
            self.calls = []

        def record(self, eng, **kw):
            self.calls.append((eng, kw))

    class _Cache:
        def __init__(self):
            self.set_calls = []

        def get(self, *a, **k):
            return {"results": [], "engines_used": []}

        def set(self, *a, **k):
            self.set_calls.append(a)

    tail_completion._JOBS.clear()
    tail_completion._WORKER = None
    tail_completion._ATEXIT_REGISTERED = False
    for k in list(tail_completion._STATS):
        tail_completion._STATS[k] = 0
    learner = _Learner()
    cache = _Cache()
    old = {"title": "旧闻", "url": "https://old.example/1", "snippet": "s", "published_at": "2020-01-01"}
    # 在窗日期相对「现在」取两天前：写死日期会在跨年后落到 7 天窗外（2026-12-25 在 2027-01-01 起出窗）
    in_window_day = time.strftime("%Y-%m-%d", time.localtime(time.time() - 2 * 86400))
    off_site = {"title": "站外", "url": "https://other.example/1", "snippet": "s", "published_at": in_window_day}
    in_scope = {"title": "在窗", "url": "https://ok.example/1", "snippet": "s", "published_at": in_window_day}
    holder = {"t0": time.time(), "r": ("eng", [old, off_site, in_scope], {}, 0)}
    base = dict(query="在窗", cache_engine_key="auto", max_results=8, domain="general_search",
                mode="auto", depth="fast",
                decision={"domain": "general_search", "features": {"primary_lang": "zh"},
                          "operators": {"sites": ["ok.example"]}},
                cache_instance=cache, since_ts=time.time() - 7 * 86400, until_ts=None, exclude_terms=[])
    import adaptive
    orig_get = adaptive.get_learner
    adaptive.get_learner = lambda: learner
    try:
        tail_completion.hand_off([("slow", holder, time.time)], **base)
        tail_completion.wait_for_completion(timeout_s=3)
        assert len(learner.calls) == 1
        _eng, kw = learner.calls[0]
        assert kw["success"] is True, "在窗且站内的结果应记成功"
        assert len(cache.set_calls) == 1
        # 只剩越界结果：skip_cache=True（cache_instance=None）也必须过滤后再记学习器
        learner2 = _Learner()
        adaptive.get_learner = lambda: learner2
        holder2 = {"t0": time.time(), "r": ("eng", [old, off_site], {}, 0)}
        base2 = dict(base, cache_instance=None)
        tail_completion.hand_off([("slow", holder2, time.time)], **base2)
        tail_completion.wait_for_completion(timeout_s=3)
        assert len(learner2.calls) == 1
        assert learner2.calls[0][1]["success"] is False and learner2.calls[0][1]["empty"] is True
    finally:
        adaptive.get_learner = orig_get
        tail_completion._JOBS.clear()
        tail_completion._WORKER = None
        tail_completion._ATEXIT_REGISTERED = False


def test_arxiv_single_gzip_respects_uncompressed_cap():
    """单文件 gzip 分支与 tar 分支共用 max_total：gzip 炸弹不得无上限解压。"""
    from arxiv_source import EprintError, parse_eprint

    ok = parse_eprint(gzip.compress(b"\\documentclass{article}\nhello"))
    assert ok["format"] == "gz" and "hello" in ok["texts"]["main.tex"]

    bomb = gzip.compress(b"\\documentclass{article}\n" + b"a" * (2 * 1024 * 1024))
    with pytest.raises(EprintError):
        parse_eprint(bomb, max_total=1024 * 1024)


def test_stackoverflow_gzip_response_respects_decompress_cap(monkeypatch):
    """StackOverflow 引擎的 gzip 响应走 decompress_guard 20MB 上限。"""
    import engines_builders_tech as ebt

    payload = json.dumps({"items": [{"title": "t", "link": "https://stackoverflow.com/q/1",
                                     "tags": ["python"], "score": 1, "answer_count": 0}]})
    payload = payload + " " * (21 * 1024 * 1024)
    body = gzip.compress(payload.encode("utf-8"))

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return body

    monkeypatch.setattr(ebt, "http_open", lambda *a, **k: _Resp())
    eng = ebt._build_stackoverflow_engine({"timeout": 2})
    assert eng("python", n=3) == [], "超 20MB 的 gzip 响应应被拒，不得解压后返回结果"


def test_local_search_fetch_gzip_respects_decompress_cap(monkeypatch):
    """local-search 抓取 gzip 响应走 decompress_guard 10MB 上限。"""
    local_dir = ROOT / "sub-skills" / "local-search"
    if str(local_dir) not in sys.path:
        sys.path.insert(0, str(local_dir))
    import net_proxy
    import search_v3

    body = gzip.compress(b"x" * (10 * 1024 * 1024 + 1))

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return body

    monkeypatch.setattr(net_proxy, "open_url", lambda *a, **k: _Resp())
    assert search_v3._fetch("https://example.com/") == ""


def test_local_search_no_cache_fallback_matches_engine_env(monkeypatch):
    """缺 cache_guard 时 ARGO_NO_CACHE 兜底与 engine_env.flag_value 同源。"""
    local_dir = ROOT / "sub-skills" / "local-search"
    if str(local_dir) not in sys.path:
        sys.path.insert(0, str(local_dir))
    import search_v3

    monkeypatch.setitem(sys.modules, "cache_guard", None)
    monkeypatch.setenv("ARGO_NO_CACHE", "maybe")
    assert search_v3._no_cache_enabled(False) is True
    monkeypatch.setenv("ARGO_NO_CACHE", "0")
    assert search_v3._no_cache_enabled(False) is False
    monkeypatch.delenv("ARGO_NO_CACHE", raising=False)
    assert search_v3._no_cache_enabled(False) is False
    assert search_v3._no_cache_enabled(True) is True


def test_decompress_guard_enforces_brotli_limit_and_truncation(monkeypatch):
    """decompress_guard 须统一收口 brotli（br）解压上限与截断校验，不再在 http_client 裸调 brotli.decompress。"""
    import types
    import decompress_guard as dg

    class _FakeDecompressor:
        def __init__(self, *, expand: int = 1, finished: bool = True):
            self._expand = expand
            self._finished = finished

        def process(self, chunk: bytes, output_buffer_limit: int = 0) -> bytes:
            out = chunk * self._expand
            if output_buffer_limit and len(out) > output_buffer_limit:
                return out[:output_buffer_limit]
            return out

        def is_finished(self) -> bool:
            return self._finished

    fake_br = types.ModuleType("brotli")
    fake_br.error = ValueError
    fake_br.Decompressor = lambda: _FakeDecompressor(expand=10, finished=True)
    monkeypatch.setitem(sys.modules, "brotli", fake_br)

    # 正常 br 响应在上限内可完整解压
    assert dg.decompress_limited(b"ab", "br", 64) == b"ab" * 10

    # 超上限触发 DecompressLimitError
    with pytest.raises(dg.DecompressLimitError):
        dg.decompress_limited(b"a" * 20, "br", 100)

    # 截断流（is_finished=False）触发 DecompressError
    fake_br.Decompressor = lambda: _FakeDecompressor(expand=1, finished=False)
    with pytest.raises(dg.DecompressError):
        dg.decompress_limited(b"partial", "br", 64)

    # http_client 不再直接裸调 brotli.decompress
    src = (SCRIPTS / "http_client.py").read_text(encoding="utf-8")
    assert "brotli.decompress(" not in src, "http_client 仍存在无上限裸 brotli.decompress"


# ── 8. 2026-12-27 第三轮 MECE 查漏：日期操作符截前缀、非承诺位数假日期、seek 双实现漂移 ──

def test_query_operator_date_not_truncated_to_legal_prefix():
    """日期操作符不得截前缀：非承诺形态整条记 dropped、不留残词。

    缺陷：_DATE_RE 只捕获 `\\d{8}|\\d{4}(?:-\\d{2}(?:-\\d{2})?)?`，正则先于校验截断：
    `after:202612266` 被截成合法日期 `20261226` 静默放宽窗口、残词 `6` 落进检索词；
    `after:1789000000`（10 位 epoch）被截成 `17890000` 记 dropped、残词 `00` 落进检索词。
    这与第三批「非法值整条记 dropped、不截断」的修复意图直接冲突。
    """
    from query_operators import parse_query_operators

    # 承诺形态照常生效（回归保护：既有契约不被破坏）
    for q, expected in (
        ("x after:2026", "2026"),
        ("x after:2026-12", "2026-12"),
        ("x after:2026-12-26", "2026-12-26"),
        ("x after:20261226", "20261226"),
        ("x before:2026-06-01", None),
    ):
        clean, ops = parse_query_operators(q)
        assert clean == "x", (q, clean)
        if expected is not None:
            assert ops["after"] == expected, (q, ops)

    # 非承诺形态：整条记 dropped、不写 ops、clean 不含残词
    for q in ("x after:202612266", "x after:1789000000", "x after:12345",
              "x after:2026-1", "x before:202612", "x after:2026122666"):
        clean, ops = parse_query_operators(q)
        assert clean == "x", f"{q} 残留了查询词: {clean!r}"
        assert ops["after"] is None and ops["before"] is None, (q, ops)
        assert q.split(" ", 1)[1] in ops["dropped"], (q, ops["dropped"])
        assert ops["exclude_terms"] == [], (q, ops["exclude_terms"])


def test_parse_time_value_rejects_non_committed_digit_lengths():
    """非承诺位数的纯数字不得落成 epoch 假日期。

    缺陷：parse_time_value 的 isdigit 分支只特判 8 位，6/7/9 位形似紧凑日期
    （202612 / 2026122 / 202612266）被算成 1970/1976 年假日期，11/12 位算出未来时刻；
    这些值通过 is_valid_time_window 门禁后在 CLI/MCP 静默生效——until 侧会把全部
    结果剔光，since 侧窗口形同虚设，还会被 _norm_ymd 下推成假日历窗给上游引擎。
    """
    import time_utils as tu

    for bad in ("202612", "2026122", "202612266", "2026122666", "20261226666",
                "12345", "0999", "1234", "1899", "2101", "9999"):
        assert tu.parse_time_value(bad) == (None, None), bad
        assert tu.is_valid_time_window(bad) is False, bad

    # 既有口径不被破坏：10 位 epoch 秒照收、13 位毫秒在输入侧仍不支持
    assert tu.parse_time_value("1789000000")[1] == 1789000000.0
    assert tu.parse_time_value("1700000000")[1] == 1700000000.0
    assert tu.parse_time_value("1700000000000") == (None, None)

    # 承诺形态全部照常
    assert tu.parse_time_value("20261226") == ("2026-12-26", tu.parse_time_value("2026-12-26")[1])
    for good in ("2026", "2026-12", "2026-09-01", "1900", "2100", "7d"):
        assert tu.is_valid_time_window(good), good


def test_cli_rejects_non_committed_digit_window():
    """CLI 层：非承诺位数的时间窗与 garbage 同口径 rc=2，合法值放行。"""
    import subprocess

    for bad in ("2026122", "202612266", "1234"):
        r = subprocess.run(
            [sys.executable, str(SCRIPTS / "search.py"), "test", "--since", bad, "--json"],
            capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
        )
        assert r.returncode == 2, (bad, r.stdout[-300:])

    for good in ("20261226", "1789000000"):
        r2 = subprocess.run(
            [sys.executable, str(SCRIPTS / "search.py"), "test", "--since", good, "--json"],
            capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
        )
        assert r2.returncode == 0, (good, r2.stderr[-300:])


def test_seek_time_shares_main_search_time_window_semantics():
    """argo seek 的时间窗与主搜索同口径（同一真源），非法值在入口拒绝。

    缺陷：seek_time 是独立的第二套解析，不认 epoch 秒与 YYYY-MM（静默变成「不设窗」），
    与主搜索 parse_time_value 口径漂移；seek 的 --since 入口也没有门禁，
    `--since 2026-02-30` 照常返回结果，调用方以为已经筛过。
    """
    import subprocess
    sys.path.insert(0, str(ROOT / "sub-skills" / "local-seek" / "scripts"))
    try:
        from seek_time import is_valid_time, parse_time
        import time_utils as tu

        # 与主搜索同口径：能解析的集合一致（m/y 相对量是 seek 独有，主仓不认）
        for value in ("1789000000", "2026-12", "20261226", "2026-09-01", "7d", "12h", "2w"):
            assert parse_time(value) == tu.parse_time_value(value)[1], value
        for bad in ("2026-02-30", "2026-13", "202612266", "garbage"):
            assert parse_time(bad) is None, bad
            assert is_valid_time(bad) is False, bad
        # seek 独有能力保留
        assert parse_time("1m") is not None and parse_time("1y") is not None
        assert is_valid_time(None) is True and is_valid_time("") is True
    finally:
        sys.path.remove(str(ROOT / "sub-skills" / "local-seek" / "scripts"))

    # CLI 门禁：非法值 rc=2
    for bad in ("2026-02-30", "garbage", "202612266"):
        r = subprocess.run(
            [sys.executable, str(ROOT / "sub-skills" / "local-seek" / "scripts" / "seek.py"),
             "probe", "--path", str(ROOT), "--since", bad],
            capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
        )
        assert r.returncode == 2, (bad, r.stdout[-300:], r.stderr[-300:])


# ── 第六批（2026-12-27）：上游粗粒度 until 下推、seek until 闭区间、
#    normalize_time_window 年份门禁一致、FTS5 时间窗下推与首章定位边界 ─────


def test_compile_provider_params_coarse_until_anchors_to_period_end():
    """before:YYYY / --until YYYY-MM 下推上游引擎时应锚定到年末/月末而非 01-01/01 日。

    缺陷：_norm_ymd 直接调 parse_time_value，before:2025 被下推成 2025-01-01、
    before:2026-02 被下推成 2026-02-01，上游引擎直接丢弃整年 364 天 / 整月 27 天结果，
    本地后过滤无法补救。
    """
    import query_operators as qo

    assert qo.compile_provider_params("exa", "python", until="2025")["endPublishedDate"] == "2025-12-31T23:59:59.999Z"
    assert qo.compile_provider_params("tavily", "python", until="2026-02")["end_date"] == "2026-02-28"
    assert qo.compile_provider_params("tavily", "python", until="2024-02")["end_date"] == "2024-02-29"
    assert qo.compile_provider_params("keenable", "python", operators={"before": "2026-02"})["published_before"] == "2026-02-28"
    assert qo.compile_provider_params("crossref", "python", until="2025")["filter"] == "until-pub-date:2025-12-31"
    # after/since 下界仍锚定到年初/月初
    assert qo.compile_provider_params("tavily", "python", since="2025")["start_date"] == "2025-01-01"
    assert qo.compile_provider_params("tavily", "python", operators={"after": "2026-02"})["start_date"] == "2026-02-01"


def test_normalize_time_window_does_not_revive_out_of_range_years():
    """normalize_time_window 的粗粒度 until 锚定必须复用 parse_time_value 门禁，
    不得把 0999 / 1234-05 / 9999 复活成有效时间戳。
    """
    import time_utils as tu

    for bad in ("0999", "1234-05", "9999", "0000"):
        _s_iso, _u_iso, _s_ts, u_ts = tu.normalize_time_window(None, bad)
        assert u_ts is None, (bad, _u_iso, u_ts)
    # 合法粗粒度 until 仍锚定年末/月末
    _, u_iso, _, u_ts = tu.normalize_time_window(None, "2026-02")
    assert u_iso == "2026-02-28" and u_ts is not None


def test_seek_until_includes_whole_day_month_year(tmp_path):
    """argo seek --until 日期/月/年必须按闭区间上界（23:59:59.999999）生效。

    缺陷：seek_time 对 until 直接调用 parse_time（返回 00:00:00），导致当天中午修改的
    文件被 --until YYYY-MM-DD / YYYYMMDD / YYYY-MM / YYYY 全部踢掉，单日窗命中恒为 0。
    """
    from datetime import datetime
    f_today = tmp_path / "today.md"
    f_today.write_text("# 闭区间测试\n唯一探针词 argo_seek_until_inclusive_probe\n", encoding="utf-8")
    t_mid = datetime(2026, 12, 26, 14, 30, 0).timestamp()
    os.utime(f_today, (t_mid, t_mid))

    sys.path.insert(0, str(ROOT / "sub-skills" / "local-seek" / "scripts"))
    try:
        import seek
        import seek_time

        for s_arg, u_arg in [
            (None, "2026-12-26"),
            (None, "20261226"),
            (None, "2026-12"),
            (None, "2026"),
            ("2026-12-26", "2026-12-26"),
        ]:
            kept = seek_time.filter_by_mtime([(str(f_today), 1, "hit")], s_arg, u_arg)
            assert len(kept) == 1, (s_arg, u_arg)
            argv = ["argo_seek_until_inclusive_probe", "--path", str(tmp_path), "--json"]
            if s_arg:
                argv += ["--since", s_arg]
            if u_arg:
                argv += ["--until", u_arg]
            out, rc = seek.run_query(argv)
            assert rc == 0, (s_arg, u_arg, out)
        # 明确早于文件修改日的 until 仍应排除
        assert seek_time.filter_by_mtime([(str(f_today), 1, "hit")], None, "2026-12-25") == []
    finally:
        sys.path.remove(str(ROOT / "sub-skills" / "local-seek" / "scripts"))


def test_fts5_doc_index_pushes_down_mtime_window_without_truncation(tmp_path):
    """search_docs 与 argo seek --since 叠加时，时间窗应下推到 SQLite docs.mtime_ns，
    避免前 max_results 条全被旧文档占满、窗口内新文档在后过滤后被截断成 0 命中。
    """
    from datetime import datetime
    import local_doc_index as ldi

    old_ts = datetime(2025, 1, 1, 12, 0, 0).timestamp()
    new_ts = datetime(2026, 12, 26, 12, 0, 0).timestamp()
    for i in range(6):
        p = tmp_path / f"old_{i}.md"
        p.write_text(f"# 量子缓存协议 量子缓存协议\n量子缓存协议旧版设计 {i}\n", encoding="utf-8")
        os.utime(p, (old_ts, old_ts))
    p_new = tmp_path / "new_doc.md"
    p_new.write_text("# 架构说明\n这里补充了关于量子与缓存协议的新一轮优化记录。\n", encoding="utf-8")
    os.utime(p_new, (new_ts, new_ts))

    db_path = tmp_path / "idx.db"
    since_ts = datetime(2026, 12, 1, 0, 0, 0).timestamp()
    res = ldi.search_docs("量子缓存协议", tmp_path, max_results=3, db_path=db_path, since_ts=since_ts)
    paths = [Path(r["path"]).name for r in res["results"]]
    assert paths == ["new_doc.md"], paths

    # 通过 seek._fts5_doc_hits 端到端验证
    sys.path.insert(0, str(ROOT / "sub-skills" / "local-seek" / "scripts"))
    try:
        import seek
        hits = seek._fts5_doc_hits("量子缓存协议", tmp_path, 3, since_ts=since_ts, until_ts=None)
        assert any(Path(h[0]).name == "new_doc.md" for h in hits), hits
    finally:
        sys.path.remove(str(ROOT / "sub-skills" / "local-seek" / "scripts"))


def test_local_doc_index_locate_hit_first_heading_does_not_cross_sections(tmp_path):
    """Markdown 首行即为 ATX 标题（line_start=1）时，_locate_hit 不得越过下一章节标题错位定位。"""
    import local_doc_index as ldi

    p = tmp_path / "doc.md"
    p.write_text("# 缓存设计\n第一章正文无此词\n\n## 数据库设计\n第二章才有目标词 alpha_token\n", encoding="utf-8")
    ln, snip = ldi._locate_hit(str(p), 1, ["alpha_token"], "fallback")
    assert ln in (1, 2), (ln, snip)
    assert "第二章" not in snip, snip


# ── 9. 2026-12-28 第八轮 MECE 查漏：操作符日期截断、X 路由时间窗、归档检索、watch add、坏例账本、子技能入口 ──

def test_query_operator_date_token_with_separator_not_truncated():
    """日期操作符不得在斜杠/点/T 处截前缀：整条记 dropped、不留残词。

    缺陷：_DATE_RE 只捕获 `\\d+(?:-\\d+)*`，`after:2026/08/01` 被截成 `after:2026`
    静默放宽到整年且 `/08/01` 落进检索词；`after:2026-08-01T00:00` 被截成
    `after:2026-08-01` 且 `T00:00` 落进检索词。
    """
    from query_operators import parse_query_operators

    for q in ("x after:2026/08/01", "x after:2026.08.01",
              "x after:2026-08-01T00:00", "x after:2026-08-01T00:00:00Z"):
        clean, ops = parse_query_operators(q)
        assert clean == "x", (q, clean)
        assert ops["after"] is None and ops["before"] is None, (q, ops)
        assert q.split(" ", 1)[1] in ops["dropped"], (q, ops["dropped"])
        assert ops["exclude_terms"] == [], (q, ops["exclude_terms"])

    # 中文紧邻不吞字：日期后紧跟中文仍按承诺形态生效，中文留在检索词
    clean, ops = parse_query_operators("x after:2026-08-01的新闻")
    assert clean == "x 的新闻" and ops["after"] == "2026-08-01", (clean, ops)

    # 既有承诺形态回归钉
    for q, expected in (("x after:2026", "2026"), ("x after:2026-08", "2026-08"),
                        ("x after:2026-08-01", "2026-08-01"), ("x after:20261226", "20261226")):
        clean, ops = parse_query_operators(q)
        assert clean == "x" and ops["after"] == expected, (q, clean, ops)


def test_x_route_time_window_forms_normalized():
    """X 路由时间窗与主 CLI 同口径：粗粒度 since、无时区时刻不再报 invalid query window；
    日期/粗粒度 until 按主搜索「含当天」语义转成排他上界。
    """
    import re
    from unittest.mock import patch
    from x_keyword_route import search_x_keywords

    row = {"url": "https://x.com/a/status/1", "source": "a",
           "published_at": "2026-08-15T12:00:00Z", "title": "t"}
    for since, until, exp_since, exp_until in (
        ("2026-08", None, "2026-08-01", None),
        ("2026-08-01 12:00", None, None, None),
        (None, "2026-08", None, "2026-08-31"),
    ):
        with patch("x_keyword_route._call", return_value=[row]) as call:
            r = search_x_keywords("hello", 2, engine="twitter_cli", since=since, until=until, timeout=5)
        assert not r["errors"], (since, until, r["errors"])
        assert r["count"] == 1, (since, until, r)
        passed_since, passed_until = call.call_args.args[4], call.call_args.args[5]
        if exp_since is not None:
            assert passed_since == exp_since, (since, passed_since)
        if exp_until is not None:
            assert passed_until == exp_until, (until, passed_until)
        if since == "2026-08-01 12:00":
            assert re.search(r"(?:Z|[+-]\d{2}:\d{2})$", passed_since), passed_since

    # X until 为排他上界：until=2026-08 锚定 2026-08-31（含 8 月 30 日、不含 8 月 31 日）；
    # until=2026-08-01 含 7 月 31 日、不含 8 月 1 日（既有契约回归钉）。
    aug30 = {"url": "https://x.com/a/status/2", "source": "a",
             "published_at": "2026-08-30T00:00:00Z", "title": "t"}
    aug31 = {"url": "https://x.com/a/status/3", "source": "a",
             "published_at": "2026-08-31T00:00:00Z", "title": "t"}
    with patch("x_keyword_route._call", return_value=[aug30, aug31]):
        out = search_x_keywords("hello", 2, engine="twitter_cli", until="2026-08", timeout=5)
    assert [r["url"] for r in out["results"]] == [aug30["url"]], out
    jul31 = {"url": "https://x.com/a/status/4", "source": "a",
             "published_at": "2026-07-31T00:00:00Z", "title": "t"}
    aug1 = {"url": "https://x.com/a/status/5", "source": "a",
            "published_at": "2026-08-01T00:00:00Z", "title": "t"}
    with patch("x_keyword_route._call", return_value=[jul31, aug1]):
        out = search_x_keywords("hello", 2, engine="twitter_cli", until="2026-08-01", timeout=5)
    assert [r["url"] for r in out["results"]] == [jul31["url"]], out


def test_archive_search_time_window_forms_and_notes_filter(tmp_path):
    """归档检索时间窗与主搜索同源：7d / YYYY-MM / YYYYMMDD 生效，非法值拒绝，笔记同窗过滤。"""
    import archive_run as ar
    from datetime import datetime, timedelta

    now = datetime.now()
    recent = (now - timedelta(days=1)).strftime("%Y-%m-%dT10:00:00")
    old = (now - timedelta(days=40)).strftime("%Y-%m-%dT10:00:00")
    rows = [
        {"run_id": "r-old", "packed_at": old, "query": "固态电池", "tag": "", "note": "", "source": "search", "status": "ok", "counts": {}, "run_dir": "/tmp"},
        {"run_id": "r-jul", "packed_at": "2025-07-15T10:00:00", "query": "固态电池", "tag": "", "note": "", "source": "search", "status": "ok", "counts": {}, "run_dir": "/tmp"},
        {"run_id": "r-aug", "packed_at": "2025-08-15T10:00:00", "query": "固态电池", "tag": "", "note": "", "source": "search", "status": "ok", "counts": {}, "run_dir": "/tmp"},
        {"run_id": "r-recent", "packed_at": recent, "query": "固态电池", "tag": "", "note": "", "source": "search", "status": "ok", "counts": {}, "run_dir": "/tmp"},
    ]
    (tmp_path / "index.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")

    assert [h["run_id"] for h in ar.search_archive("固态电池", root=tmp_path, since="7d")] == ["r-recent"]
    assert [h["run_id"] for h in ar.search_archive("固态电池", root=tmp_path, until="2025-08")] == ["r-jul", "r-aug"]
    assert [h["run_id"] for h in ar.search_archive("固态电池", root=tmp_path, since=(now - timedelta(days=2)).strftime("%Y%m%d"))] == ["r-recent"]
    with pytest.raises(ValueError):
        ar.search_archive("固态电池", root=tmp_path, since="2026-02-30")

    # 笔记索引同窗过滤：旧笔记不得因 include_notes 绕过 --archive-since
    notes = [
        {"kind": "study", "slug": "old-note", "title": "固态电池旧笔记", "created_at": "2025-07-01T10:00:00", "note_file": "/tmp/old.md"},
        {"kind": "study", "slug": "new-note", "title": "固态电池新笔记", "created_at": recent, "note_file": "/tmp/new.md"},
    ]
    (tmp_path / "research-index.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in notes), encoding="utf-8")
    hits = ar.search_archive("固态电池", root=tmp_path, since="7d", include_notes=True)
    note_ids = [h["run_id"] for h in hits if h.get("source") == "research_note"]
    assert note_ids == ["note:study:new-note"], note_ids


def test_watch_add_snapshot_exception_isolated():
    """argo watch add 单 URL 快照抛错只记该 URL 的 error，不拖垮整次 add。"""
    from unittest import mock
    import watch

    data = {"urls": {}}
    with mock.patch.object(watch, "_load", return_value=data), \
            mock.patch.object(watch, "_save", lambda d: None), \
            mock.patch.object(watch, "_snapshot", side_effect=RuntimeError("boom")):
        out = watch.cmd_add("https://bad.example/", "")
    assert out["snapshot"]["success"] is False
    assert "snapshot error" in out["snapshot"]["error"]
    assert "https://bad.example/" in data["urls"]


def test_badcase_parse_since_accepts_main_forms():
    """badcase check --since 与主搜索时间窗同源：YYYY-MM / YYYYMMDD 可用，非法值明确报错。"""
    import badcase_ledger as bl

    assert bl._parse_since("2026-08").date().isoformat() == "2026-08-01"
    assert bl._parse_since("20261226").date().isoformat() == "2026-12-26"
    assert bl._parse_since("7d") < bl._parse_since("1d")
    with pytest.raises(ValueError):
        bl._parse_since("garbage")


def test_research_cli_archive_window_arg():
    """research --archive-since/--archive-until 非法值在 argparse 层 rc=2 拒绝。"""
    import argparse
    import research_cli

    assert research_cli._archive_window_arg("2026-08") == "2026-08"
    with pytest.raises(argparse.ArgumentTypeError):
        research_cli._archive_window_arg("2026-02-30")


def test_subskill_cli_rejects_invalid_time_window():
    """子技能 CLI 的 --since/--until 非法值 rc=2 拒绝，不再静默变成「不设窗」。"""
    import argparse
    import importlib.util
    import subprocess

    local_script = ROOT / "sub-skills" / "local-search" / "search_v3.py"
    argo_script = ROOT / "sub-skills" / "argo-search" / "scripts" / "search.py"
    for script, argv in ((local_script, ["q", "--since", "garbage"]),
                         (argo_script, ["search", "q", "--since", "garbage"])):
        r = subprocess.run([sys.executable, str(script), *argv], capture_output=True, text=True, timeout=60)
        assert r.returncode == 2, (script, r.returncode, r.stderr[-200:])

    sys.path.insert(0, str(local_script.parent))
    try:
        import search_v3
        assert search_v3._window_arg("2026-08") == "2026-08"
        with pytest.raises(argparse.ArgumentTypeError):
            search_v3._window_arg("2026-02-30")
    finally:
        sys.path.remove(str(local_script.parent))

    spec = importlib.util.spec_from_file_location("argo_search_subskill_gap", argo_script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod._window_arg("2026-08") == "2026-08"
    with pytest.raises(argparse.ArgumentTypeError):
        mod._window_arg("2026-02-30")



# ── 4. 缓存命中回显契约（2026-12-31 修）─────────────────────────────────────

def test_cache_hit_preserves_operator_and_site_filter_echo(monkeypatch):
    """带操作符的请求命中缓存后，operators / site_filter 回显必须与首次一致。

    缺陷：search_entry._hit 手写白名单未含这两个字段，首次有、命中后静默消失，
    同一请求两次结果自相矛盾（agent 回显契约被破坏）。
    """
    import search
    from cache import SearchCache

    def fake(q, e, **kw):
        return [{"title": "数据出境 安全评估", "url": "https://www.gov.cn/a",
                 "snippet": "x", "source": "fake"}]

    monkeypatch.setattr(search, "engine_search", fake)
    cache = SearchCache(db_path=":memory:")
    kwargs = dict(engine="keenable_free", n=5, cache=cache, rewrite=False,
                  include_local=False, quiet=True)
    first = search.super_search("数据出境 site:gov.cn", **kwargs)
    second = search.super_search("数据出境 site:gov.cn", **kwargs)
    assert first.get("cached") is not True
    assert second.get("cached") is True
    assert first.get("operators") is not None
    assert second.get("operators") == first.get("operators")
    assert second.get("site_filter") == first.get("site_filter")
