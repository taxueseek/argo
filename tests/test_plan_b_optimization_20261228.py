"""方案 B（2026-12-28）回归与边界测试：每处改动独立可测，旧实现下必挂。"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


# 1. SQLiteCache: 常规写入不触发 PRAGMA wal_checkpoint(TRUNCATE)
def test_cache_set_skips_wal_checkpoint_when_no_reclaim(tmp_path):
    import cache

    c = cache.SQLiteCache(str(tmp_path / "c.db"))
    # 先跑一次 set 让首次 expiry sweep 落标
    c.set("k0", "q0", "deepseek_search", 5, {"results": []}, ttl=300)

    executed: list[str] = []
    orig_conn = c._conn

    class _SpyConn:
        def __init__(self, inner):
            self._inner = inner

        def execute(self, sql, *args, **kwargs):
            executed.append(str(sql))
            return self._inner.execute(sql, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._inner, name)

    import contextlib

    @contextlib.contextmanager
    def _spy_ctx(*a, **kw):
        with orig_conn(*a, **kw) as real_conn:
            yield _SpyConn(real_conn)

    with mock.patch.object(c, "_conn", side_effect=_spy_ctx):
        c.set("k1", "q1", "deepseek_search", 5, {"results": [{"title": "x"}]}, ttl=300)

    assert not any("wal_checkpoint" in s for s in executed), (
        "常规写入未回收任何行时不应执行独占 wal_checkpoint(TRUNCATE)"
    )


# 2. conn_pool: 满池淘汰最老冷连接保住热连接，且不泄漏空队列
def test_conn_pool_evicts_coldest_and_cleans_empty_queue():
    import conn_pool

    conn_pool.clear()
    closed: list[object] = []

    class _FakeConn:
        def __init__(self, tag: str):
            self.tag = tag
            self.sock = object()

        def close(self):
            closed.append(self.tag)

    with (
        mock.patch.object(conn_pool, "_pool_enabled", return_value=True),
        mock.patch.object(conn_pool, "_sock_alive", return_value=True),
        mock.patch.object(conn_pool, "_MAX_IDLE_TOTAL", 2),
    ):
        k_cold = ("https", "cold.example", 443, "")
        k_mid = ("https", "mid.example", 443, "")
        k_hot = ("https", "hot.example", 443, "")
        c_cold, c_mid, c_hot = _FakeConn("cold"), _FakeConn("mid"), _FakeConn("hot")
        conn_pool._live[k_cold] = 1
        conn_pool._live[k_mid] = 1
        conn_pool._live[k_hot] = 1

        conn_pool.give_back(k_cold, c_cold)
        time.sleep(0.005)
        conn_pool.give_back(k_mid, c_mid)
        time.sleep(0.005)
        conn_pool.give_back(k_hot, c_hot)

        assert "cold" in closed, "满池时应淘汰最老的冷连接，而非关掉刚还回的热连接"
        assert "hot" not in closed, "刚还回的热连接应留在池中"
        assert k_cold not in conn_pool._pools, "冷连接被清空且 live=0 后不应残留空队列"
        assert k_hot in conn_pool._pools
    conn_pool.clear()


# 3. time_utils: 小时相对窗保留秒级精度，--until 2h 不跳到当天 23:59:59
def test_time_utils_hour_window_preserves_precision():
    import time_utils

    iso, ts = time_utils.parse_time_value("2h")
    assert iso is not None and "T" in iso, f"小时级窗口应保留时间部分，收到 {iso!r}"
    now_ts = datetime.now().timestamp()
    expected = now_ts - 7200
    assert abs(ts - expected) < 5.0

    _, u_iso, _, u_ts = time_utils.normalize_time_window(None, "2h")
    assert u_iso is not None and "T" in u_iso
    assert u_ts is not None and abs(u_ts - expected) < 5.0, (
        "--until 2h 不应被锚定到当日 23:59:59（未来时刻）"
    )


# 4. query_operators: 引号内带连字符词不被误抽成排除词
def test_query_operators_preserves_hyphen_inside_quotes():
    import query_operators

    clean, ops = query_operators.parse_query_operators('"gpt-4o -mini" benchmark -spam')
    assert '"gpt-4o -mini"' in clean
    assert "mini" not in ops["exclude_terms"]
    assert "spam" in ops["exclude_terms"]


# 5. weather: 无地名纯泛问短路，且同地名 geocode 命中进程内缓存
def test_weather_empty_place_short_circuit_and_geocode_cache():
    import engines_builders_weather as w

    w._GEOCODE_CACHE.clear()
    eng = w.build_open_meteo_engine({"_name": "open_meteo", "timeout": 5})

    with mock.patch.object(w, "_http_json") as m_http:
        assert eng("今日天气如何") == []
        assert eng("天气预报") == []
        assert m_http.call_count == 0, "无地名泛问不应发 geocode 网络请求"

    fake_geo = {"results": [{"name": "北京", "country": "中国", "latitude": 39.9, "longitude": 116.4}]}
    fake_wx = {
        "current_weather": {"temperature": 5.0, "windspeed": 10.0, "weathercode": 0, "time": "2026-12-28T15:00"},
        "daily": {"time": ["2026-12-28"], "temperature_2m_max": [7.0], "temperature_2m_min": [-2.0], "precipitation_probability_max": [0]},
    }
    calls: list[str] = []

    def _fake_http(url, *a, **kw):
        calls.append(url)
        return fake_geo if "geocoding-api" in url else fake_wx

    with mock.patch.object(w, "_http_json", side_effect=_fake_http):
        r1 = eng("北京 今天 天气")
        r2 = eng("北京 明天 天气")
        assert r1 and r2
        geo_calls = [u for u in calls if "geocoding-api" in u]
        assert len(geo_calls) == 1, f"同城市二次查询应命中 geocode 缓存，实际发了 {len(geo_calls)} 次"


# 6. Semantic Scholar: 非 OA 论文不丢 URL，保留日期与高引用，不硬截 [:10]
def test_semantic_scholar_parser_non_oa_url_date_and_no_hard_cap():
    import engines_base

    papers = [
        {
            "paperId": f"pid{i}",
            "title": f"Paper {i}",
            "abstract": "Abstract text",
            "citationCount": 42,
            "publicationDate": "2026-05-01",
            "externalIds": {"DOI": f"10.1000/p{i}"},
            "url": f"https://www.semanticscholar.org/paper/pid{i}",
            "openAccessPdf": None,
            "authors": [{"name": "Alice"}],
        }
        for i in range(12)
    ]
    rows = engines_base._parse_semantic_scholar({"data": papers})
    assert len(rows) == 12, "不应硬编码截断到 10 条"
    assert rows[0]["url"] == "https://www.semanticscholar.org/paper/pid0"
    assert rows[0]["published_at"] == "2026-05-01"
    assert rows[0]["doi"] == "10.1000/p0"
    assert rows[0]["citations"] == 42


# 7. 核心引擎失败走 make_error_outcome 而非静默 return []
def test_core_engines_return_error_outcome_on_failure():
    import engines_builders_batch12 as b12
    import engines_builders_search as bs
    import engines_builders_tech as bt

    with mock.patch.object(bs, "_parallel_key", return_value="k"), \
         mock.patch.object(bs, "http_open", side_effect=OSError("net down")):
        res = bs._build_parallel_engine({"_name": "parallel"})("test")
        assert isinstance(res, dict) and res.get("errors")

    with mock.patch.object(bs, "_seltz_key", return_value="k"), \
         mock.patch.object(bs, "http_open", side_effect=OSError("net down")):
        res = bs._build_seltz_engine({"_name": "seltz"})("test")
        assert isinstance(res, dict) and res.get("errors")

    with mock.patch.object(bs, "_you_key", return_value="k"), \
         mock.patch.object(bs, "http_open", side_effect=OSError("net down")):
        res = bs._build_you_engine({"_name": "you"})("test")
        assert isinstance(res, dict) and res.get("errors")

    with mock.patch.object(bt, "http_open", side_effect=OSError("net down")):
        res = bt._build_github_engine({"_name": "github"})("test")
        assert isinstance(res, dict) and res.get("errors")

    with mock.patch.object(b12, "http_open", side_effect=OSError("net down")):
        res = b12._build_grep_app_engine({"_name": "grep_app"})("test")
        assert isinstance(res, dict) and res.get("errors")


# 8. seltz 正文自动回灌本地 fetch 缓存
def test_seltz_backfills_fetch_cache(tmp_path):
    import cache
    import engines_builders_search as bs

    body = "# Title\n\n" + ("Detailed markdown content. " * 20)
    payload = {"documents": [{"title": "Doc", "url": "https://seltz.example/doc", "content": body}]}

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            import json
            return json.dumps(payload).encode("utf-8")

    sc = cache.SearchCache(db_path=str(tmp_path / "sc.db"))
    with mock.patch.object(bs, "_seltz_key", return_value="k"), \
         mock.patch.object(bs, "http_open", return_value=_Resp()), \
         mock.patch.object(cache, "get_shared_cache", return_value=sc):
        rows = bs._build_seltz_engine({"_name": "seltz"})("test")
        assert len(rows) == 1
        cached = sc.get_fetch("https://seltz.example/doc")
        assert cached is not None
        assert cached["fetch_method"] == "seltz_raw_content"
        assert len(cached["content"]) >= 200


# 9. route_combo: select_tfidf_best 尊重熔断，不把已熔断源选为领队
def test_select_tfidf_best_respects_breaker():
    import route_combo

    def _fake_semantic(_q, top_k=5):
        return [("broken_eng", 0.9, "match"), ("healthy_eng", 0.5, "match")]

    with mock.patch.object(
        route_combo,
        "is_engine_routable",
        side_effect=lambda eng, **kw: eng != "broken_eng" if kw.get("check_breaker", True) else True,
    ):
        best, score, _ = route_combo.select_tfidf_best("q", {}, {}, _fake_semantic)
        assert best == "healthy_eng" and score == 0.5


# 10. badcase_ledger: 惰性加载引擎白名单（import 不触碰 available_engines）
def test_badcase_ledger_lazy_canon_and_indexes(tmp_path):
    import sqlite3
    import badcase_ledger

    with mock.patch.object(badcase_ledger, "db_path", return_value=tmp_path / "bc.db"):
        con = badcase_ledger._connect()
        try:
            idxs = {r[1] for r in con.execute("PRAGMA index_list(badcases)")}
        finally:
            con.close()
    assert "idx_badcases_kind_ts" in idxs
    assert "idx_badcases_root_cause" in idxs


# 11. js-run: shim.js 3 处修复（用 node vm 实测，不依赖 py_mini_racer 是否安装）
def test_jsrun_shim_fixes_via_node_vm():
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")

    shim_path = ROOT / "sub-skills" / "js-run" / "scripts" / "shim.js"
    probe = f"""
const fs = require('fs');
const vm = require('vm');
const code = fs.readFileSync({str(shim_path)!r}, 'utf8');
const sandbox = {{ __jsrun_env__: {{}}, __jsrun_entropy__: 'deadbeef' }};
sandbox.globalThis = sandbox;
const ctx = vm.createContext(sandbox);
vm.runInContext(code, ctx);
const res = vm.runInContext(`
  (function() {{
    const enumHasJsrun = Object.keys(globalThis).includes('__jsrun__');
    document.cookie = 'a=1; path=/';
    document.cookie = 'b=2; Secure';
    const cookie = document.cookie;
    const perfType = typeof performance.now();
    globalThis.leakedTemp = 123;
    const cleaned = __jsrun__.cleanup();
    const afterClean = typeof globalThis.leakedTemp;
    return JSON.stringify({{ enumHasJsrun, cookie, perfType, cleaned, afterClean }});
  }})()
`, ctx);
process.stdout.write(res);
"""
    out = subprocess.run([node, "-e", probe], capture_output=True, text=True, check=True)
    import json
    data = json.loads(out.stdout)
    assert data["enumHasJsrun"] is False, "__jsrun__ 必须不可枚举"
    assert "a=1" in data["cookie"] and "b=2" in data["cookie"] and "path=/" not in data["cookie"]
    assert data["perfType"] == "number"
    assert data["cleaned"] is True and data["afterClean"] == "undefined"
