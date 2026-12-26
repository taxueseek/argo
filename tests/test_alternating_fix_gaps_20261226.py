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
    assert payload["mode"] == "fts5" and payload["engine"] == "fts5+rg", payload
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
    assert payload2["engine"] == "rg" and payload2["mode"] == "fast", payload2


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
    assert payload["mode"] == "deep" and "fts5" not in payload["engine"], payload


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
