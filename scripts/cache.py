#!/usr/bin/env python3
"""cache.py — Unified Search v2 双层缓存引擎"""
from __future__ import annotations
import contextlib
import gzip
import hashlib
import json
import os
import threading
import time
from collections import OrderedDict
from typing import Optional
_sqlite3 = None

def _get_sqlite3():
    """延迟导入 sqlite3，避免重量级 import 链（sqlite3 → _sqlite3 → zlib → bz2 → lzma）。"""
    global _sqlite3
    if _sqlite3 is None:
        import sqlite3
        _sqlite3 = sqlite3
    return _sqlite3
try:
    from config import get_cache_config
except ImportError:
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent))
    from config import get_cache_config
import argo_paths
import engine_states  # 状态词表唯一真源：缓存层级（2026-11-09 收口）
from cache_guard import (
    DegradedCacheRejected,
    RECOVERED_DEGRADED_TTL,
    assert_not_degraded,
    assert_not_failed_state,  # 写入守卫（2026-09-27 拆出；失败态守卫 2026-09-29 增补）
)
from cache_key_vdom import cache_key_vdom, combo_policy_stamp  # 缓存键维度（垂直域 + 策略指纹）
from cli_io import dumps
from except_sets import IO_BENIGN, SHAPE_BENIGN
DEFAULT_DB_PATH = str(argo_paths.db_path())
DEFAULT_TTL = 3600  # 与 CACHE_TIERS["general"] 同值，此处先定义供 resolve_ttl 兜底；抓取默认 TTL 见文件尾 FETCH_DEFAULT_TTL 派生
MAX_MEMORY_ITEMS = 1000
MAX_DB_SIZE_MB = 200
COMPRESSION_THRESHOLD = 768
COMPRESSION_LEVEL = 1
CACHE_TIERS = {
    "financial": 300,    # 5 分钟
    "news": 600,         # 10 分钟
    "realtime": 900,     # 15 分钟
    "general": 3600,     # 1 小时
    "research": 7200,    # 2 小时
    "evergreen": 86400,  # 24 小时
}
SAME_DAY_ELIGIBLE_TIERS = {"research", "evergreen"}
REALTIME_TTL_CAP = 900
# 近重复查询软命中的最大年龄：相似查询的结果复用比精确命中更冒险（实测
# 语义缓存命中把旧仓库名/旧快照当新结果交出），10 分钟后强制重查。
SEMANTIC_HIT_TTL = 600
# 时效上限单一真源：三档硬顶共用本表，禁止再内联同形字典字面量（resolve_ttl 等）。
TIER_TTL_CAPS = {"financial": CACHE_TIERS["financial"], "news": CACHE_TIERS["news"], "realtime": REALTIME_TTL_CAP}
DOMAIN_TIER_MAP = {
    "stock_query": "financial",
    "fund_query": "financial",
    "financial_news": "news",
    "zhihu_content": "general",
    "tech_deep": "research",
    "english_tech": "research",
    "news_realtime": "realtime",
    "hot_trending": "realtime",
    "zhihu_hot_list": "realtime",
    "general_search": "general",
    "chinese_general": "general",
    "chinese_tech_deep": "research",
    "fact_check": "research",
    "code_search": "research",
    "wechat_search": "news",
    "shopping": "general",
    "reference": "evergreen",
    "social": "realtime",
    "local_chinese": "general",
    "local_news": "news",
    "local_academic": "research",
    "local_code": "research",
    "local_reference": "evergreen",
    "local_general": "general",
    "stock": "financial",
    "fund": "financial",
    "news": "realtime",
    "tech": "research",
    "deep": "research",  # 别名：深度/研究类
    "general": "general",
    "auto": "general",
    "fetch": "general",
    "ths_hot_search": "realtime",
    "cls_telegraph_search": "realtime",
    "em_news_search": "news",
    "jin10_flash": "realtime",
    "modal_card": "realtime",       # 油价/金价/车票实时值卡片
    "us_stock": "financial",
    "macro_data": "financial",
    "crypto_search": "financial",
    "weather_query": "realtime",
    "aviation_weather": "realtime",
    "global_event": "news",
    "hackernews_search": "news",
    "scholar_search": "research",
    "chem_search": "research",
    "protein_search": "research",
    "patent_search": "research",
    "earth_science": "research",
    "academic": "research",
    "cn_encyclopedia": "evergreen",
    "dictionary_search": "evergreen",
    "book_search": "evergreen",
    "film_search": "evergreen",
    "anime_encyclopedia": "evergreen",
    "web_archive": "evergreen",
    "stackoverflow_search": "research",
    "v2ex_search": "research",
    "cn_tech_community": "research",
    "package_search": "research",
    "web_docs": "research",
    "ml_models": "research",
    "ai_model": "research",
    "species_search": "evergreen",
    "rfc_search": "evergreen",
    "us_legal": "evergreen",
    "legal": "evergreen",
    "wenshu_query": "evergreen",
    "medical": "research",
    "game_search": "evergreen",
    "prediction_market": "realtime",
    "sports_search": "news",
    "geo_places": "evergreen",
    "org_entity": "evergreen",
    "media_search": "evergreen",
    "image_search": "evergreen",
    "entity_search": "evergreen",
    "semantic_discovery": "research",
    "meme_slang": "evergreen",
    "company_search": "research",
}
from cache_similarity import (  # noqa: F401
    _hash_token,
    _MINHASH_PERM,
    _ngrams,
    _signature,
    is_freshness_sensitive_query,
    normalize_query,
    query_similarity,
    split_qualifiers,
)

class LRUCache:
    """基于 OrderedDict 的简单 LRU。"""
    def __init__(self, max_size: int = MAX_MEMORY_ITEMS):
        self._max_size = max_size
        self._store: OrderedDict[str, dict] = OrderedDict()
        self._hits = 0; self._misses = 0; self._lock = threading.RLock()
    def get(self, key: str) -> Optional[dict]:
        with self._lock:
            if key in self._store:
                self._hits += 1; self._store.move_to_end(key); return self._store[key]
            self._misses += 1; return None
    def set(self, key: str, value: dict):
        with self._lock:
            if key in self._store:
                self._store.move_to_end(key); self._store[key] = value
            else:
                if len(self._store) >= self._max_size:
                    self._store.popitem(last=False)
                self._store[key] = value
    def remove(self, key: str) -> None:
        """移除指定键（不存在时静默）。"""
        with self._lock:
            self._store.pop(key, None)
    def clear(self):
        with self._lock:
            self._store.clear(); self._hits = 0; self._misses = 0
    @property
    def stats(self) -> dict:
        with self._lock:
            return {
                "hits": self._hits,
                "misses": self._misses,
                "size": len(self._store),
                "hit_rate": round(self._hits / max(self._hits + self._misses, 1), 3),
            }

class SQLiteCache:
    """SQLite 持久化缓存，支持 TTL 过期、大小限制、gzip 压缩。"""
    SCHEMA_VERSION = 3  # 2026-11-17 bump：加列/改表必须与 bump 同提交（加列不 bump+版本早退曾让旧库升级即炸，test_cache_schema_migration 锁）
    def __init__(self, db_path: str = DEFAULT_DB_PATH, ttl: int = DEFAULT_TTL, max_size_mb: float | None = None):
        self._db_path = os.path.expanduser(db_path); self._ttl = ttl
        self._max_size_mb = float(max_size_mb) if isinstance(max_size_mb, (int, float)) and not isinstance(max_size_mb, bool) and max_size_mb > 0 else float(MAX_DB_SIZE_MB)
        self._lock = threading.RLock(); self._hits = 0; self._misses = 0
        self._degraded_reason: str | None = None; self._mem_conn: _get_sqlite3().Connection | None = None
        self._file_conn: _get_sqlite3().Connection | None = None
        if self._db_path not in (":memory:", "") and not self._db_path.startswith("file:"):
            parent = os.path.dirname(self._db_path)
            if parent:
                try: os.makedirs(parent, exist_ok=True)
                except OSError as e: self._degraded_reason = f"cache dir unavailable: {e}"
        if self._db_path == ":memory:":
            self._mem_conn = _get_sqlite3().connect(":memory:", timeout=10, check_same_thread=False)
            self._mem_conn.execute("PRAGMA synchronous=NORMAL")
        if self._degraded_reason is None:
            try: self._init_db()
            except _get_sqlite3().Error as e:
                self._degraded_reason = f"cache db unavailable: {e}"; self._close_mem_conn()
    def _close_mem_conn(self) -> None:
        if self._mem_conn is not None:
            try: self._mem_conn.close()
            except _get_sqlite3().Error: pass
            self._mem_conn = None
    def close(self) -> None:
        """关闭持久文件连接与内存连接（幂等、线程安全）。"""
        with self._lock:
            if self._file_conn is not None:
                try: self._file_conn.close()
                except _get_sqlite3().Error: pass
                self._file_conn = None
            self._close_mem_conn()
    @property
    def degraded(self) -> bool: return self._degraded_reason is not None
    @property
    def degraded_reason(self) -> str | None: return self._degraded_reason
    def _connect(self) -> _get_sqlite3().Connection:
        if self._mem_conn is not None: return self._mem_conn
        if self._file_conn is not None: return self._file_conn
        conn = _get_sqlite3().connect(self._db_path, timeout=10, check_same_thread=False)
        argo_paths.apply_state_pragmas(conn); conn.execute("PRAGMA synchronous=NORMAL")
        self._file_conn = conn
        return conn
    @contextlib.contextmanager
    def _conn(self, *, readonly: bool = False):
        """在 self._lock 保护下借用单一持久连接：写路径提交，纯读免无谓 commit，异常关闭并重置。"""
        with self._lock:
            conn = self._connect()
            try:
                yield conn
                if not readonly: conn.commit()
            except BaseException:
                try: conn.rollback()
                except _get_sqlite3().Error: pass
                if conn is self._file_conn:
                    self._file_conn = None
                    try: conn.close()
                    except _get_sqlite3().Error: pass
                raise
    def _init_db(self):
        if (self._db_path not in (":memory:", "")
                and not self._db_path.startswith("file:")
                and os.path.exists(self._db_path)
                and not os.access(self._db_path, os.W_OK)):
            raise _get_sqlite3().OperationalError("readonly database")
        with self._conn() as conn:
            try:
                if conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone() == (str(self.SCHEMA_VERSION),):
                    return
            except _get_sqlite3().Error:
                pass
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS search_cache (
                    key TEXT PRIMARY KEY,
                    query TEXT NOT NULL,
                    engine TEXT NOT NULL,
                    max_results INTEGER NOT NULL,
                    domain TEXT DEFAULT 'general',
                    value_blob BLOB NOT NULL,
                    compressed INTEGER DEFAULT 0,
                    ttl INTEGER DEFAULT 3600,
                    created_at REAL NOT NULL,
                    accessed_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            """)
            cols = [r[1] for r in conn.execute("PRAGMA table_info(search_cache)")]
            if "domain" not in cols:
                conn.execute("ALTER TABLE search_cache ADD COLUMN domain TEXT DEFAULT 'general'")
            if "ttl" not in cols:
                conn.execute("ALTER TABLE search_cache ADD COLUMN ttl INTEGER DEFAULT 3600")
            if "mode" not in cols:
                conn.execute("ALTER TABLE search_cache ADD COLUMN mode TEXT DEFAULT ''")
            if "depth" not in cols:
                conn.execute("ALTER TABLE search_cache ADD COLUMN depth TEXT DEFAULT ''")
            conn.executescript("""
                CREATE INDEX IF NOT EXISTS idx_search_cache_expires ON search_cache(created_at);
                CREATE INDEX IF NOT EXISTS idx_search_cache_domain ON search_cache(domain);
                -- accessed_at 是两条热查询的排序列（淘汰取最旧、find_similar 取最新）。
                -- 没有它两者都退化成「全表扫描 + 临时 B 树排序」：EXPLAIN 实测
                -- `SCAN search_cache` + `USE TEMP B-TREE FOR ORDER BY`。
                CREATE INDEX IF NOT EXISTS idx_search_cache_accessed ON search_cache(accessed_at);
                -- find_similar 是「WHERE domain = ? AND mode = ? AND depth = ?
                -- ORDER BY accessed_at DESC」：过滤列与排序列合成一个索引，
                -- 否则 SQLite 仍要建临时 B 树排序（EXPLAIN 实测 `USE TEMP B-TREE
                -- FOR ORDER BY`）。旧的两列版 domain_accessed 由这条覆盖（前缀
                -- 相同），留着只是给每次写入多维护一棵 B 树。
                DROP INDEX IF EXISTS idx_search_cache_domain_accessed;
                CREATE INDEX IF NOT EXISTS idx_search_cache_scope_accessed
                    ON search_cache(domain, mode, depth, accessed_at);
            """)
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                         ("schema_version", str(self.SCHEMA_VERSION)))
    def _is_expired(self, created_at: float, ttl: int | None = None) -> bool:
        return (time.time() - created_at) > (ttl if ttl is not None else self._ttl)
    @staticmethod
    def _serialize(value: dict) -> tuple[bytes, int]:
        raw = json.dumps(value, ensure_ascii=False).encode("utf-8")
        if len(raw) > COMPRESSION_THRESHOLD:
            return gzip.compress(raw, COMPRESSION_LEVEL), 1
        return raw, 0
    @staticmethod
    def _deserialize(blob: bytes, compressed: int) -> dict:
        raw = gzip.decompress(blob) if compressed else blob; return json.loads(raw.decode("utf-8"))
    def has_live(self, key: str) -> bool:
        """该键是否已有一条**未过期**条目。"""
        if self._degraded_reason is not None:
            return False
        with self._lock:
            with self._conn(readonly=True) as conn:
                row = conn.execute(
                    "SELECT created_at, ttl FROM search_cache WHERE key = ?", (key,)
                ).fetchone()
        return row is not None and not self._is_expired(row[0], row[1])
    _ACCESS_TOUCH_INTERVAL_S = 60.0  # 60s 内只读命中不回写 accessed_at，避 WAL 写锁争用
    def get(self, key: str) -> Optional[dict]:
        if self._degraded_reason is not None:
            self._misses += 1; return None
        try:
            with self._lock:
                with self._conn(readonly=True) as conn:
                    row = conn.execute(
                        "SELECT value_blob, compressed, created_at, ttl, accessed_at FROM search_cache WHERE key = ?",
                        (key,),
                    ).fetchone()
                    if row is None:
                        self._misses += 1; return None
                    value_blob, compressed, created_at, ttl, accessed_at = row
                    if self._is_expired(created_at, ttl):
                        conn.execute("DELETE FROM search_cache WHERE key = ?", (key,)); conn.commit(); self._misses += 1; return None
                    now = time.time()
                    if (now - float(accessed_at or 0)) >= self._ACCESS_TOUCH_INTERVAL_S:
                        conn.execute("UPDATE search_cache SET accessed_at = ? WHERE key = ?",
                                     (now, key))
                        conn.commit()
                    self._hits += 1; return self._deserialize(value_blob, compressed)
        except _get_sqlite3().Error:
            self._misses += 1; return None
    def get_many(self, keys: list[str]) -> dict[str, dict]:
        if not keys or self._degraded_reason is not None:
            return {}
        out: dict[str, dict] = {}
        try:
            with self._lock, self._conn(readonly=True) as conn:
                ph = ",".join("?" for _ in keys)
                for k, blob, comp, ts, ttl in conn.execute(
                    f"SELECT key, value_blob, compressed, created_at, ttl "
                    f"FROM search_cache WHERE key IN ({ph})", tuple(keys)
                ):
                    if not self._is_expired(ts, ttl):
                        out[k] = self._deserialize(blob, comp)
        except _get_sqlite3().Error:
            return {}
        return out
    def set(self, key: str, query: str, engine: str, max_results: int,
            value: dict, domain: str = "general", ttl: int | None = None,
            mode: str = "", depth: str = ""):
        if self._degraded_reason is not None:
            return
        with self._lock:
            blob, compressed = self._serialize(value); now = time.time(); effective_ttl = ttl if ttl is not None else self._ttl
            try:
                with self._conn() as conn:
                    conn.execute(
                        """INSERT OR REPLACE INTO search_cache
                           (key, query, engine, max_results, domain, mode, depth,
                            value_blob, compressed, ttl, created_at, accessed_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (key, query, engine, max_results, domain, mode, depth,
                         blob, compressed, effective_ttl, now, now),
                    )
                    conn.commit()
                    try:
                        self._evict_if_needed(conn=conn)
                    except _get_sqlite3().Error:
                        pass
            except _get_sqlite3().Error:
                return
    _EXPIRY_SWEEP_INTERVAL_S = 3600.0; _RECLAIM_FREE_RATIO = 0.2
    def _expiry_sweep_due(self, conn) -> bool:
        try:
            row = conn.execute("SELECT value FROM meta WHERE key = ?",
                               ("expiry_swept_at",)).fetchone()
            return (not row
                    or (time.time() - float(row[0])) > self._EXPIRY_SWEEP_INTERVAL_S)
        except (_get_sqlite3().Error, TypeError, ValueError):
            return True  # 读不出来就扫一次，宁可多扫不积压
    @staticmethod
    def _mark_expiry_swept(conn) -> None:
        try:
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                         ("expiry_swept_at", str(time.time())))
            conn.commit()
        except _get_sqlite3().Error:
            pass
    def _evict_if_needed(self, conn=None):
        """空间回收三步：过期行清扫（每小时节流）→ LRU 淘汰（按 payload 口径）→ VACUUM。"""
        explicit_cleanup = conn is None
        ctx_mgr = contextlib.nullcontext(conn) if conn is not None else self._conn()
        with ctx_mgr as conn:
            limit_bytes = self._max_size_mb * 1024 * 1024
            did_reclaim = False
            if self._expiry_sweep_due(conn):
                cur = conn.execute("DELETE FROM search_cache WHERE created_at + ttl < ?", (time.time(),))
                conn.commit(); self._mark_expiry_swept(conn)
                if cur.rowcount and cur.rowcount > 0: did_reclaim = True
            page_bytes = conn.execute(
                "SELECT (SELECT page_count FROM pragma_page_count)"
                "      * (SELECT page_size  FROM pragma_page_size)"
            ).fetchone()[0] or 0
            if page_bytes > limit_bytes:
                target_bytes = int(limit_bytes * 0.8)
                payload = conn.execute("SELECT COALESCE(SUM(LENGTH(value_blob)), 0) FROM search_cache").fetchone()[0] or 0
                while payload > target_bytes:
                    rows = conn.execute("SELECT key, LENGTH(value_blob) FROM search_cache ORDER BY accessed_at ASC LIMIT 50").fetchall()
                    if not rows: break
                    conn.executemany("DELETE FROM search_cache WHERE key = ?", [(k,) for k, _ in rows])
                    payload -= sum((sz or 0) for _, sz in rows); conn.commit(); did_reclaim = True
            if self._free_bytes(conn) > self._RECLAIM_FREE_RATIO * (page_bytes or 1):
                conn.execute("VACUUM"); did_reclaim = True
            if explicit_cleanup or did_reclaim: conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    @staticmethod
    def _free_bytes(conn) -> int:
        """空闲页占用的字节数（O(1)，用于决定是否值得 VACUUM）。"""
        return conn.execute(
            "SELECT (SELECT freelist_count FROM pragma_freelist_count)"
            "      * (SELECT page_size      FROM pragma_page_size)"
        ).fetchone()[0] or 0
    def clear(self, older_than_hours: int = 24):
        if self._degraded_reason is not None:
            return
        with self._lock:
            cutoff = time.time() - older_than_hours * 3600
            with self._conn() as conn:
                conn.execute("DELETE FROM search_cache WHERE created_at < ?", (cutoff,)); conn.commit()
    def find_similar(self, query: str, engine: str = "auto",
                     domain: str = "general", limit: int = 50,
                     threshold: float = 0.7,
                     mode: str = "auto", depth: str = "fast") -> list[dict]:
        """近重复查询软命中：扫描最近缓存，minhash 相似度 ≥ threshold 的条目。"""
        nq = normalize_query(query); nq_quals, nq_payload = split_qualifiers(nq); base_len = len(nq_payload)
        if self._degraded_reason is not None:
            return []
        with self._lock:
            with self._conn(readonly=True) as conn:
                rows = conn.execute(
                    "SELECT key, query, engine, domain, ttl, created_at "
                    "FROM search_cache "
                    "WHERE domain = ? AND mode = ? AND depth = ? AND engine = ? "
                    "ORDER BY accessed_at DESC LIMIT ?",
                    (domain, mode, depth, engine, limit),
                ).fetchall()
        candidates = []
        for key, cached_q, cached_engine, cached_dom, ttl, created_at in rows:
            if not cached_q or cached_q == nq:
                continue
            if self._is_expired(created_at, min(ttl, SEMANTIC_HIT_TTL)):
                continue
            if "+" in (cached_engine or "") or "," in (cached_engine or ""):
                continue
            cnq = normalize_query(cached_q); c_quals, c_payload = split_qualifiers(cnq)
            if c_quals != nq_quals:
                continue
            clen = len(c_payload)
            if base_len > 0 and abs(clen - base_len) / max(base_len, 1) > 0.5:
                continue
            sim = query_similarity(nq_payload, c_payload)
            if sim >= threshold:
                candidates.append({
                    "key": key, "query": cached_q, "similarity": round(sim, 3),
                })
        candidates.sort(key=lambda x: -x["similarity"])
        return candidates
    @property
    def stats(self) -> dict:
        if self._degraded_reason is not None:
            return {
                "hits": self._hits,
                "misses": self._misses,
                "hit_rate": round(self._hits / max(self._hits + self._misses, 1), 3),
                "size_mb": 0.0,
                "entries": 0,
                "degraded": True,
                "degraded_reason": self._degraded_reason,
            }
        with self._lock:
            with self._conn(readonly=True) as conn:
                row = conn.execute("SELECT COUNT(*), SUM(LENGTH(value_blob)) FROM search_cache").fetchone()
            return {
                "hits": self._hits,
                "misses": self._misses,
                "hit_rate": round(self._hits / max(self._hits + self._misses, 1), 3),
                "size_mb": round((row[1] or 0) / 1024 / 1024, 2),
                "entries": row[0] or 0,
            }
    @property
    def size_mb(self) -> float:
        if self._degraded_reason is not None:
            return 0.0
        with self._conn(readonly=True) as conn:
            row = conn.execute(
                "SELECT (SELECT page_count FROM pragma_page_count)"
                "      * (SELECT page_size  FROM pragma_page_size)"
            ).fetchone()
        return (row[0] or 0) / 1024 / 1024
EMPTY_RESULT_TTL = 45
FETCH_EVIDENCE_KEY = "evidence"
# 提取语义变更必须 +1（只改此处），否则旧缓存冒充新结果。v4（2026-12-19）：
# 表格保底 + th 独立行；全文代次派生自本常量，禁止双写同一数值。
FETCH_PIPELINE_VERSION = 4
FETCH_DEFAULT_TTL = CACHE_TIERS["general"]

class LoginCacheRejected(ValueError):
    """登录态 / 不可缓存载荷禁止写入公共 SearchCache。"""

def is_login_partition_payload(payload: object) -> bool:
    """是否为登录态分区载荷（不得进入公共 unified-search 缓存）。"""
    if not isinstance(payload, dict):
        return False
    if payload.get("login_state_used") is True:
        return True
    if payload.get("cache_eligible") is False:
        return True
    auth = payload.get("auth_partition")
    if isinstance(auth, str) and auth.lower().startswith("login"):
        return True
    for key in ("source", "engine", "backend"):
        val = payload.get(key)
        if isinstance(val, str):
            low = val.lower()
            if "ego-browser" in low or "ego_browser" in low:
                return True
    return False

def assert_cacheable(payload: object, *, context: str = "cache") -> None:
    """公共 SearchCache 写入守卫：登录态结果硬拒绝。"""
    if is_login_partition_payload(payload):
        raise LoginCacheRejected(
            f"{context}: login-partition / cache_eligible=false payload "
            "must not enter public SearchCache"
        )

def assert_results_cacheable(results: object, *, context: str) -> None:
    """逐条检查结果列表——**不抽样**。"""
    if not isinstance(results, list):
        return
    for item in results:
        if isinstance(item, dict):
            assert_cacheable(item, context=context)

class SearchCache:
    """双层缓存引擎：L1 LRU + L2 SQLite"""
    def __init__(self, db_path: str = DEFAULT_DB_PATH, ttl: int = DEFAULT_TTL):
        cfg = get_cache_config()
        if db_path != DEFAULT_DB_PATH:
            self._db_path = os.path.expanduser(db_path)
        else:
            self._db_path = str(argo_paths.db_path())
        self._ttl = cfg.get("ttl", ttl); self._enabled = bool(cfg.get("enabled", True)); self._max_size_mb = cfg.get("max_size_mb"); self._l1 = LRUCache(max_size=MAX_MEMORY_ITEMS)
        self._l2 = SQLiteCache(db_path=self._db_path, ttl=self._ttl,
                               max_size_mb=self._max_size_mb)
        self._miss_memo: tuple[float, frozenset[str]] = (0.0, frozenset())
        self._neg_lock = threading.Lock()
        self._neg_l1: dict[tuple[str, int], tuple[float, tuple[int, int, int, int]]] = {}
    def _db_sig(self) -> tuple[int, int, int, int]:
        if self._db_path in (":memory:", "") or self._db_path.startswith("file:"):
            return (0, 0, 0, 0)
        try:
            st = os.stat(self._db_path); dm, ds = st.st_mtime_ns, st.st_size
        except OSError:
            return (-1, -1, -1, -1)
        try:
            wst = os.stat(self._db_path + "-wal"); wm, ws = wst.st_mtime_ns, wst.st_size
        except OSError:
            wm, ws = 0, 0
        return (dm, ds, wm, ws)
    @staticmethod
    def _key(query: str, engine: str, max_results: int = 0, domain: str = "general",
             mode: str = "auto", depth: str = "fast", kind: str = "combo",
             since: str | None = None, until: str | None = None,
             **vdom) -> str:
        """生成缓存键。max_results 不参与 key；kind 区分 combo/engine/fetch。"""
        raw = f"{kind}|{normalize_query(query)}|{engine}|{domain}|{mode}|{depth}"
        if kind == "combo":
            _stamp = combo_policy_stamp()
            if _stamp:
                raw += f"|policy={_stamp}"
        for tag, val in (("since", since), ("until", until), *cache_key_vdom(vdom)):
            if val:
                raw += f"|{tag}={val}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    @staticmethod
    def resolve_ttl(domain: str = "general", query: str | None = None) -> int:
        """根据 domain（及可选 query 时效信号）返回基础 TTL（秒）。"""
        tier = DOMAIN_TIER_MAP.get(domain, "general"); ttl = CACHE_TIERS.get(tier, DEFAULT_TTL)
        if query and is_freshness_sensitive_query(query):
            ttl = min(ttl, REALTIME_TTL_CAP)
        if tier in ("financial", "news", "realtime"):
            ttl = min(ttl, TIER_TTL_CAPS[tier])
        return ttl
    @staticmethod
    def _seconds_until_end_of_day() -> int:
        """距本地当天 23:59:59 的剩余秒数（aware 而非 naive 是为 DST 切换日）。"""
        import datetime
        now = datetime.datetime.now().astimezone(); end_of_day = now.replace(hour=23, minute=59, second=59, microsecond=0); return max(int((end_of_day - now).total_seconds()), 60)
    def _resolve_effective_ttl(self, domain: str, base_ttl: int | None = None,
                               query: str | None = None) -> int:
        """解析有效 TTL：仅 research/evergreen 可日末延长；时效 query 强制 cap。"""
        tier = DOMAIN_TIER_MAP.get(domain, "general")
        if base_ttl is not None:
            ttl = base_ttl
        else:
            ttl = self.resolve_ttl(domain, query=query)
        if query and is_freshness_sensitive_query(query):
            return min(ttl, REALTIME_TTL_CAP)
        if tier in ("financial", "news", "realtime"):
            return min(ttl, TIER_TTL_CAPS[tier])
        if tier in SAME_DAY_ELIGIBLE_TIERS and base_ttl is None:
            return max(ttl, self._seconds_until_end_of_day())
        return ttl
    def _disabled(self) -> bool:
        """`cache.enabled: false` —— 整层缓存停用。"""
        return not self._enabled
    @property
    def enabled(self) -> bool:
        return self._enabled
    def _read(self, key: str) -> Optional[dict]:
        # 使用 _copy_hit 替代全量 deepcopy（防下游原地改写污染 L1 缓存）
        if self._disabled():
            return None
        hit = self._l1.get(key)
        if hit is not None:
            ttl = hit.get("_ttl", 0)
            if ttl > 0 and time.time() - hit.get("_ts", 0) < ttl:
                out = self._copy_hit(hit); out["_cache_level"] = engine_states.CACHE_LEVEL_L1; return out
            self._l1.remove(key)
        if time.monotonic() - self._miss_memo[0] < 0.05 and key in self._miss_memo[1]:
            return None
        hit = self._l2.get(key)
        if hit is not None:
            self._l1.set(key, hit); out = self._copy_hit(hit); out["_cache_level"] = engine_states.CACHE_LEVEL_L2; return out
        return None
    @staticmethod
    def _copy_hit(hit: dict) -> dict:
        out = dict(hit); out["results"] = [dict(r) if isinstance(r, dict) else r for r in (hit.get("results") or [])]; return out
    def _read_many(self, keys: list[str]) -> dict[str, dict]:
        if not keys or self._disabled():
            return {}
        out, miss, now = {}, [], time.time()
        for k in dict.fromkeys(keys):
            hit = self._l1.get(k)
            if hit is not None and hit.get("_ttl", 0) > 0 and now - hit.get("_ts", 0) < hit.get("_ttl", 0):
                out[k] = self._copy_hit(hit)
            else:
                if hit is not None:
                    self._l1.remove(k)
                miss.append(k)
        if miss:
            l2_hits = self._l2.get_many(miss)
            for k, hit in l2_hits.items():
                self._l1.set(k, hit); out[k] = self._copy_hit(hit)
            self._miss_memo = (time.monotonic(), frozenset(k for k in miss if k not in l2_hits))
        return out
    def _write(self, key: str, query: str, engine: str, max_results: int,
               value: dict, domain: str, ttl: int,
               mode: str = "", depth: str = "", policy: str = "") -> None:
        if self._disabled():
            return
        self._miss_memo = (0.0, frozenset())
        with self._neg_lock:
            self._neg_l1.clear()
        payload = {**value, "_domain": domain, "_ttl": ttl, "_ts": time.time(),
                   "_max_results": max_results, "_policy": policy}
        self._l1.set(key, payload)
        self._l2.set(key, query, engine, max_results, payload, domain=domain,
                     ttl=ttl, mode=mode, depth=depth)
    @staticmethod
    def _soft_slice(hit: dict, max_results: int) -> Optional[dict]:
        """柔性命中：缓存条数足够则截断返回；不足则 miss 以便升级拉取。"""
        results = hit.get("results")
        if results is None:
            return hit
        cached_n = int(hit.get("_max_results") or len(results) or 0)
        if cached_n >= max_results or len(results) >= max_results:
            out = dict(hit)
            out["results"] = list(results)[:max_results]
            out["count"] = len(out["results"]); out["_soft_hit"] = True; return out
        return None  # 需要更多条 → 视为 miss
    def get(self, query: str, engine: str, max_results: int,
            domain: str = "general", mode: str = "auto",
            depth: str = "fast") -> Optional[dict]:
        """先查 L1，未命中再查 L2。支持 depth 隔离 + max_results 柔性命中。"""
        if self._disabled():
            return None
        key = self._key(query, engine, max_results, domain, mode, depth, kind="combo")
        neg_key = (key, max_results)
        with self._neg_lock:
            neg = self._neg_l1.get(neg_key)
        if neg is not None and (time.monotonic() - neg[0]) < 1.0 and neg[1] == self._db_sig():
            return None
        hit = self._read(key)
        if hit is None:
            if domain != "general" or mode == "auto":
                try:
                    similar = self._l2.find_similar(query, engine, domain,
                                                    mode=mode, depth=depth)
                    _policy_now = combo_policy_stamp()
                    for cand in similar:
                        s_hit = self._l2.get(cand["key"])
                        if s_hit is None:
                            continue
                        if (s_hit.get("_policy") or "") != _policy_now:
                            continue
                        sres = s_hit.get("results")
                        if isinstance(sres, list) and not sres:
                            continue
                        sliced = self._soft_slice(s_hit, max_results)
                        if sliced is not None:
                            out = dict(sliced); out["_cache_level"] = engine_states.CACHE_LEVEL_L2; out["_semantic_hit"] = True; out["_semantic_similarity"] = cand["similarity"]; out["_semantic_query"] = cand["query"]
                            self._l1.set(key, out); return out
                except IO_BENIGN:
                    pass
            sig = self._db_sig()
            with self._neg_lock:
                if len(self._neg_l1) >= 256: self._neg_l1.clear()
                self._neg_l1[neg_key] = (time.monotonic(), sig)
            return None
        sliced = self._soft_slice(hit, max_results); return sliced
    def set(self, query: str, engine: str, max_results: int, results: dict,
            domain: str = "general", ttl: int | None = None, mode: str = "auto",
            depth: str = "fast", recovered: bool = False):
        """写入双层缓存。空结果强制短 TTL；时效 query 强制 cap。"""
        assert_cacheable(results, context="SearchCache.set")
        assert_cacheable({"engine": engine, "source": engine}, context="SearchCache.set")
        result_list = results.get("results") if isinstance(results, dict) else None; assert_results_cacheable(result_list, context="SearchCache.set"); recovered_degraded = False
        try:
            assert_not_degraded(result_list, context="SearchCache.set")
        except DegradedCacheRejected:
            if not recovered:
                raise
            recovered_degraded = True
        assert_not_failed_state(results, context="SearchCache.set"); is_empty = isinstance(result_list, list) and len(result_list) == 0; key = self._key(query, engine, max_results, domain, mode, depth, kind="combo")
        if is_empty:
            if self._l2.has_live(key):
                return
            effective_ttl = EMPTY_RESULT_TTL if ttl is None else min(ttl, EMPTY_RESULT_TTL)
        else:
            effective_ttl = self._resolve_effective_ttl(domain, ttl, query=query)
            effective_ttl = self._adaptive_ttl(
                query, engine, domain, effective_ttl, result_list,
                mode=mode, depth=depth,
            )
            if recovered_degraded:
                effective_ttl = min(effective_ttl, RECOVERED_DEGRADED_TTL)
        self._write(key, query, engine, max_results, results, domain, effective_ttl,
                    mode=mode, depth=depth, policy=combo_policy_stamp())
    def _adaptive_ttl(self, query: str, engine: str, domain: str,
                      base_ttl: int, result_list: list,
                      mode: str = "auto", depth: str = "fast") -> int:
        """自适应 TTL：对比同查询旧缓存内容哈希，稳定则延长 TTL。"""
        if not query or is_freshness_sensitive_query(query):
            return base_ttl
        if not result_list:
            return base_ttl
        try:
            key = self._key(query, engine, 0, domain, mode, depth, kind="combo"); old = self._l2.get(key)
            if old is None:
                return base_ttl
            old_results = old.get("results") if isinstance(old, dict) else None
            if not isinstance(old_results, list) or not old_results:
                return base_ttl
            def _fp(rs: list) -> tuple:
                return tuple(
                    (r.get("url", ""), (r.get("title", "") or "")[:50])
                    for r in rs[:5]
                )
            if _fp(old_results) == _fp(result_list):
                cap = TIER_TTL_CAPS.get(DOMAIN_TIER_MAP.get(domain, "general"))
                return min(base_ttl * 2, max(base_ttl, cap)) if cap else base_ttl * 2
            return base_ttl
        except SHAPE_BENIGN:
            return base_ttl
    def get_engine(self, query: str, engine: str, max_results: int,
                   domain: str = "general", mode: str = "auto",
                   depth: str = "fast", since: str | None = None,
                   until: str | None = None, **vdom) -> Optional[list]:
        key = self._key(query, engine, max_results, domain, mode, depth, kind="engine",
                        since=since, until=until, **vdom)
        hit = self._read(key)
        if hit is None:
            return None
        sliced = self._soft_slice(hit, max_results)
        if sliced is None:
            return None
        return list(sliced.get("results") or [])
    def set_engine(self, query: str, engine: str, max_results: int,
                   results: list, domain: str = "general", mode: str = "auto",
                   depth: str = "fast", ttl: int | None = None,
                   since: str | None = None, until: str | None = None, **vdom):
        assert_cacheable({"engine": engine, "source": engine}, context="SearchCache.set_engine")
        assert_results_cacheable(results, context="SearchCache.set_engine"); assert_not_degraded(results, context="SearchCache.set_engine"); is_empty = not results
        key = self._key(query, engine, max_results, domain, mode, depth, kind="engine",
                        since=since, until=until, **vdom)
        if is_empty and self._l2.has_live(key):
            return
        if is_empty:
            effective_ttl = EMPTY_RESULT_TTL if ttl is None else min(ttl, EMPTY_RESULT_TTL)
        else:
            effective_ttl = self._resolve_effective_ttl(domain, ttl, query=query)
        self._write(key, query, engine, max_results, {"results": results}, domain,
                    effective_ttl, mode=mode, depth=depth)
    def get_fetch(self, url: str) -> Optional[dict]:
        return self._read(self._fetch_key(url))
    def get_fetch_stale(self, url: str) -> Optional[dict]:
        """读 fetch 条目，**不看过期**：条件再验证 304 时续期复用（见 fetch_revalidate）。"""
        if self._disabled() or self._l2.degraded: return None
        with self._l2._conn(readonly=True) as conn:
            row = conn.execute("SELECT value_blob, compressed FROM search_cache WHERE key = ?", (self._fetch_key(url),)).fetchone()
        return self._l2._deserialize(row[0], row[1]) if row else None
    def set_fetch(self, url: str, payload: dict, ttl: int = FETCH_DEFAULT_TTL):
        """写入 fetch 缓存。登录态正文硬拒绝，防止同 URL 登录页污染公共库。"""
        assert_cacheable(payload, context="SearchCache.set_fetch"); self._write(self._fetch_key(url), url, "fetch", 0, payload, "fetch", ttl)
    _POOR_PAGE_TYPES = ("auth_wall", "paywall", "js_shell"); _POOR_MIN_CHARS = 200
    def local_status(self, urls: list[str]) -> dict[str, dict]:
        """一次遍历给出每个 URL 的本地正文与取数可用性。零联网。"""
        out: dict[str, dict] = {}
        if not urls or self._disabled():
            return out
        try:
            from fulltext_store import path_for as _ft_path
        except ImportError:
            _ft_path = None
        try:
            from robots_guard import known_blocked as _known_blocked
        except ImportError:
            _known_blocked = None
        try:
            hits = self._read_many([self._fetch_key(u) for u in urls if u])
        except IO_BENIGN + SHAPE_BENIGN:
            hits = {}
        for url in urls:
            if not url:
                continue
            hit = hits.get(self._fetch_key(url))
            entry: dict = {}
            if hit and not hit.get("success"):
                err = str(hit.get("error") or ""); _robots = hit.get("fetch_method") == engine_states.FETCH_ROBOTS_BLOCKED
                ret = {"status": "blocked" if _robots else "poor",
                       "reason": "robots" if _robots
                       else (hit.get("fetch_method") or "fetch_failed")}
                if err:
                    ret["detail"] = err[:120]
                entry["retrieval"] = ret
            elif hit and hit.get("success"):
                pt = str(hit.get("page_type") or ""); ln = int(hit.get("length") or 0)
                if pt in self._POOR_PAGE_TYPES:
                    entry["retrieval"] = {"status": "poor", "reason": pt,
                                          "detail": f"length={ln}"}
                elif ln < self._POOR_MIN_CHARS:
                    entry["retrieval"] = {"status": "poor", "reason": "too_short",
                                          "detail": f"length={ln}"}
            cached = bool(hit and hit.get("success"))
            body: dict = {}
            if cached:
                body = {
                    "length": hit.get("length", 0),
                    "truncated": bool(hit.get("truncated")),
                    "full_length": hit.get("full_length", hit.get("length", 0)),
                }
                if hit.get("full_text_path"):
                    body["full_text_path"] = hit["full_text_path"]
            if _ft_path is not None and not body.get("full_text_path"):
                try:
                    fp = _ft_path(url, "text")
                    if fp.is_file():
                        body["full_text_path"] = str(fp)
                        if not cached:
                            body["truncated"] = False; body["full_length"] = fp.stat().st_size
                except OSError:
                    pass
            if body:
                body["source"] = ("cache+archive" if cached
                                  and "full_text_path" in body
                                  else "archive" if not cached else "cache")
                entry["body"] = body
            if "retrieval" not in entry and _known_blocked is not None:
                try:
                    if _known_blocked(url) is True:
                        entry["retrieval"] = {"status": "blocked", "reason": "robots"}
                except Exception:  # 侧信道：robots 只读判定失败按「不知道」处理（规则见 except_sets）
                    pass
            if entry:
                out[url] = entry
        return out
    def _fetch_key(self, url: str) -> str:
        """正文缓存键。读写必须共用此函数——分头拼 key 会静默读写失联。"""
        return self._key(url, "fetch", 0, "fetch", "auto",
                         f"pv{FETCH_PIPELINE_VERSION}", kind="fetch")
    EVIDENCE_KEY = FETCH_EVIDENCE_KEY
    def get_evidence(self, url: str) -> Optional[dict]:
        """读 URL 的正文级证据分（从 fetch 条目投影）。未命中返回 None。"""
        hit = self._read(self._fetch_key(url)); ev = (hit or {}).get(self.EVIDENCE_KEY)
        if not ev:
            return None
        return {**ev, "url": (hit or {}).get("url") or url}
    def set_evidence(self, url: str, evidence: dict, ttl: int | None = None):
        """把证据分并入该 URL 的 fetch 条目。"""
        if not evidence:
            return
        with self._l2._lock:
            hit = self._read(self._fetch_key(url))
            if not hit:
                return
            merged = {k: v for k, v in hit.items() if not str(k).startswith("_")}
            merged[self.EVIDENCE_KEY] = {k: v for k, v in evidence.items()
                                         if k not in ("url",) and not str(k).startswith("_")}
            merged["_max_chars"] = hit.get("_max_chars", 0)
            try:
                self._write(self._fetch_key(url), url, "fetch", 0, merged, "fetch",
                            ttl if ttl is not None else FETCH_DEFAULT_TTL)
            except IO_BENIGN + SHAPE_BENIGN:
                pass
    def clear(self, older_than_hours: int = 24):
        if self._disabled():
            return
        self._neg_l1.clear()
        self._l2.clear(older_than_hours=older_than_hours)
    @property
    def stats(self) -> dict:
        if self._disabled():
            return {
                "enabled": False,
                "hits": 0, "misses": 0, "hit_rate": 0.0,
                "size_mb": 0.0, "entries": 0,
                "l1": self._l1.stats, "l2": self._l2.stats,
            }
        l1 = self._l1.stats; l2 = self._l2.stats; lookups = l1["hits"] + l1["misses"]; misses = l2["misses"]; hits = lookups - misses
        return {
            "enabled": True,
            "hits": hits,
            "misses": misses,
            "hit_rate": round(hits / max(lookups, 1), 3),
            "size_mb": l2["size_mb"],
            "entries": l2["entries"],
            "l1": l1,
            "l2": l2,
        }

_SHARED_CACHE_LOCK = threading.Lock()
_SHARED_CACHE: tuple[tuple, SearchCache] | None = None


def get_shared_cache() -> SearchCache:
    """进程级单例 SearchCache（按 db_path/enabled/ttl/max_size_mb 键控，测试隔离安全）。"""
    global _SHARED_CACHE
    cfg = get_cache_config()
    db_path = str(argo_paths.db_path())
    key = (db_path, bool(cfg.get("enabled", True)), cfg.get("ttl", DEFAULT_TTL), cfg.get("max_size_mb"))
    with _SHARED_CACHE_LOCK:
        if _SHARED_CACHE is not None and _SHARED_CACHE[0] == key:
            return _SHARED_CACHE[1]
        inst = SearchCache()
        _SHARED_CACHE = (key, inst)
        return inst


def _cli():
    import argparse
    parser = argparse.ArgumentParser(description="Unified Search v2 缓存管理"); sub = parser.add_subparsers(dest="cmd"); p_get = sub.add_parser("get"); p_get.add_argument("query"); p_get.add_argument("engine", nargs="?", default="auto")
    p_get.add_argument("max_results", nargs="?", type=int, default=5); p_get.add_argument("--domain", default="general"); p_set = sub.add_parser("set"); p_set.add_argument("query"); p_set.add_argument("engine")
    p_set.add_argument("max_results", type=int); p_set.add_argument("value_json"); p_set.add_argument("--domain", default="general"); p_clear = sub.add_parser("clear"); p_clear.add_argument("--older-than", type=int, default=24)
    sub.add_parser("stats"); args = parser.parse_args(); cache = SearchCache()
    if args.cmd == "get":
        hit = cache.get(args.query, args.engine, args.max_results, domain=args.domain)
        print(dumps({"hit": hit is not None, "data": hit}))
    elif args.cmd == "set":
        cache.set(args.query, args.engine, args.max_results, json.loads(args.value_json), domain=args.domain)
        print('{"ok": true}')
    elif args.cmd == "clear":
        cache.clear(older_than_hours=args.older_than)
        print('{"ok": true}')
    elif args.cmd == "stats":
        print(dumps(cache.stats))
    else:
        parser.print_help()
if __name__ == "__main__":
    _cli()
