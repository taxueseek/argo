#!/usr/bin/env python3
"""adaptive.py — Unified Search v2 自适应学习引擎"""
from __future__ import annotations
import contextlib
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional
from cli_io import dumps

def _state_dir() -> Path:
    """状态目录（惰性派生，支持 ARGO_STATE_DIR 覆盖）。"""
    import argo_paths
    return argo_paths.ensure_state_dir()
DB_DIR = _state_dir()  # 兼容旧引用
DB_PATH = DB_DIR / "adaptive.db"
WINDOW_DAYS = 7
STALE_AFTER_SECONDS = 24 * 3600
COST_FACTORS = {"free": 1.0, "low": 0.85, "paid": 0.6}
QUALITY_FACTOR_MIN = 0.75
QUALITY_FACTOR_MAX = 1.25

def quality_factor(avg_quality: float | None, sum_quality: float | int | None) -> float:
    """质量因子：把窗口内平均相关度映射到 ±25% 的乘数。"""
    if not sum_quality: return 1.0
    avg = float(avg_quality or 0.0)
    return max(QUALITY_FACTOR_MIN,
               min(QUALITY_FACTOR_MAX, 0.75 + 0.5 * avg))

def marginal_contribution(merged: list[dict] | None, k: int,
                          participants: list[str]) -> dict[str, float]:
    """终榜边际贡献：每个参与引擎在融合后 top-k 里实际占了多少份额。"""
    top = [r for r in (merged or [])[:max(int(k or 0), 1)] if isinstance(r, dict)]
    names = [e for e in dict.fromkeys(participants or []) if e]
    if not top or not names: return {}
    share = dict.fromkeys(names, 0.0)
    for r in top:
        cons = [e for e in dict.fromkeys(r.get("consensus_engines") or []) if e]
        if not cons:
            src = r.get("_engine") or r.get("source") or ""; cons = [src] if src else []
        for e in cons:
            if e in share: share[e] += 1.0 / len(cons)
    scale = 0.5 * len(names) / len(top)
    return {e: round(max(0.01, min(1.0, v * scale)), 4) for e, v in share.items()}

def scenario_of(decision: dict | None) -> dict[str, str]:
    """从路由决策里抽 (domain, lang) 场景标签，供 record 分桶使用。"""
    d = decision or {}; feats = d.get("features") or {}; lang = str(feats.get("lang_override") or feats.get("effective_lang") or feats.get("primary_lang") or "")
    return {"domain": str(d.get("domain") or ""), "lang": lang}

class AdaptiveLearner:
    """自适应学习引擎：追踪引擎表现并输出推荐分数。"""
    SCORE_CACHE_TTL = 30.0
    def __init__(self):
        self._lock = threading.Lock(); self._local = threading.local()
        self._score_cache: dict[tuple[str, str, str, str], tuple[float, int, float]] = {}
        self._session_engines: set[str] = set()
        self._batch_depth = 0; self._batch_dirty = False; DB_DIR.mkdir(parents=True, exist_ok=True); self._init_db()
    def _prune_foreign(self, conn: sqlite3.Connection) -> None:
        """清理非配置残留引擎（与 quota._prune_foreign_engines 同构，保护本实例已写入名）。"""
        try:
            from quota import _config_engine_names
            known = _config_engine_names()
        except Exception:
            known = None
        if not known: return
        keep = known | getattr(self, "_session_engines", set()); foreign = [r[0] for r in conn.execute("SELECT DISTINCT engine FROM engine_perf")
                   if r[0] not in keep]
        if foreign:
            ph = ",".join("?" for _ in foreign); conn.execute(f"DELETE FROM engine_perf WHERE engine IN ({ph})", tuple(foreign))
    @contextlib.contextmanager
    def batch(self):
        """合并多次 record 为单次 SQLite commit，保持 record 调用面不变。"""
        self._local.batch_depth = getattr(self._local, "batch_depth", 0) + 1
        try:
            yield
        finally:
            self._local.batch_depth = max(0, getattr(self._local, "batch_depth", 1) - 1)
            if self._local.batch_depth == 0 and getattr(self._local, "batch_dirty", False):
                with self._lock:
                    conn = self._connect(); self._prune_foreign(conn); conn.commit(); self._local.batch_dirty = False
    def _connect(self) -> sqlite3.Connection:
        """线程本地复用连接，避免 route 每次 open/close SQLite。"""
        conn = getattr(self._local, "conn", None)
        if conn is not None: return conn
        conn = sqlite3.connect(str(DB_PATH), timeout=10, check_same_thread=False)
        import argo_paths
        argo_paths.apply_state_pragmas(conn); self._local.conn = conn; return conn
    def _init_db(self):
        conn = self._connect()
        conn.execute("""
            CREATE TABLE IF NOT EXISTS engine_perf (
                engine TEXT NOT NULL,
                success INTEGER NOT NULL,
                latency_ms REAL NOT NULL,
                cost REAL NOT NULL DEFAULT 0.0,
                created_at REAL NOT NULL,
                empty INTEGER NOT NULL DEFAULT 0
            )
        """)
        cols = [r[1] for r in conn.execute("PRAGMA table_info(engine_perf)")]
        if "created_at" not in cols:
            conn.execute("ALTER TABLE engine_perf ADD COLUMN created_at REAL DEFAULT 0")
        if "cost" not in cols:
            conn.execute("ALTER TABLE engine_perf ADD COLUMN cost REAL DEFAULT 0.0")
        if "empty" not in cols:
            conn.execute("ALTER TABLE engine_perf ADD COLUMN empty INTEGER DEFAULT 0")
        if "quality" not in cols:
            conn.execute("ALTER TABLE engine_perf ADD COLUMN quality REAL DEFAULT 0.0")
        if "domain" not in cols:
            conn.execute("ALTER TABLE engine_perf ADD COLUMN domain TEXT NOT NULL DEFAULT ''")
        if "lang" not in cols:
            conn.execute("ALTER TABLE engine_perf ADD COLUMN lang TEXT NOT NULL DEFAULT ''")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_perf_engine_time ON engine_perf(engine, created_at)"); conn.execute("CREATE INDEX IF NOT EXISTS idx_perf_engine_scenario " "ON engine_perf(engine, domain, lang, created_at)")
        cutoff = time.time() - WINDOW_DAYS * 86400; conn.execute("DELETE FROM engine_perf WHERE created_at < ?", (cutoff,)); self._prune_foreign(conn); conn.commit()
    def record(self, engine: str, success: bool, latency_ms: float, cost: float = 0.0,
               empty: bool = False, quality: float | None = None,
               domain: str = "", lang: str = ""):
        """记录一次引擎调用结果。"""
        q = 0.0 if quality is None else max(0.0, min(1.0, float(quality)))
        dom = str(domain or "")[:64]
        lg = str(lang or "")[:16]
        with self._lock:
            if not hasattr(self, "_session_engines"): self._session_engines = set()
            self._session_engines.add(engine); conn = self._connect()
            conn.execute(
                "INSERT INTO engine_perf "
                "(engine, success, latency_ms, cost, created_at, empty, quality, domain, lang) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (engine, 1 if success else 0, latency_ms, cost, time.time(),
                 1 if empty else 0, q, dom, lg),
            )
            if getattr(self._local, "batch_depth", 0) > 0: self._local.batch_dirty = True
            else:
                conn.commit()
            for _k in [k for k in self._score_cache if k[0] == engine]:
                self._score_cache.pop(_k, None)
    def _score_from_row(self, row, purpose: str = "daily") -> float:
        """把一条聚合行转成 0~1 推荐分（口径见 get_score）。"""
        total, judged, judged_ok, avg_latency, avg_cost, avg_q, sum_q, last_ts = row; total = int(total or 0); judged = int(judged or 0)
        if not total: return 0.5
        last_ts = float(last_ts or 0)
        if last_ts and (time.time() - last_ts) > STALE_AFTER_SECONDS: return 0.5
        if judged == 0: return 0.5
        success_rate = (judged_ok or 0) / judged; latency_cap = 8000.0 if purpose == "research" else 2000.0; latency_factor = min(1.0, latency_cap / max(avg_latency or latency_cap, 1)); cost_factor = max(0.3, 1.0 - (avg_cost or 0.0) * 10)
        return round(success_rate * latency_factor * cost_factor
                     * quality_factor(avg_q, sum_q), 4)
    def _global_row(self, engine: str):
        cutoff = time.time() - WINDOW_DAYS * 86400
        return self._connect().execute(
            "SELECT COUNT(*), "
            "       SUM(CASE WHEN empty = 0 THEN 1 ELSE 0 END), "
            "       SUM(CASE WHEN empty = 0 THEN success ELSE 0 END), "
            "       AVG(latency_ms), AVG(cost), "
            "       AVG(CASE WHEN empty = 0 THEN quality END), SUM(quality), MAX(created_at) "
            "FROM engine_perf WHERE engine = ? AND created_at > ?",
            (engine, cutoff),
        ).fetchone()
    def _bucket_row(self, engine: str, domain: str, lang: str):
        cutoff = time.time() - WINDOW_DAYS * 86400
        return self._connect().execute(
            "SELECT COUNT(*), "
            "       SUM(CASE WHEN empty = 0 THEN 1 ELSE 0 END), "
            "       SUM(CASE WHEN empty = 0 THEN success ELSE 0 END), "
            "       AVG(latency_ms), AVG(cost), "
            "       AVG(CASE WHEN empty = 0 THEN quality END), SUM(quality), MAX(created_at), "
            "       SUM(CASE WHEN empty = 1 THEN 1 ELSE 0 END) "
            "FROM engine_perf WHERE engine = ? AND created_at > ? "
            "AND domain = ? AND lang = ?",
            (engine, cutoff, domain, lang),
        ).fetchone()
    @staticmethod
    def heb_ucb_score(score: float, samples: int,
                      floor: float = 0.15, c_ucb: float = 0.35) -> float:
        """HEB-DCB 经验贝叶斯置信上界（防小样本垂直源饿死）。"""
        if score < floor: return score
        import math
        n = max(0, int(samples or 0)); var = max(score * (1.0 - score), 0.04); return round(min(1.0, score + c_ucb * math.sqrt(var / (n + 3.0))), 4)
    def get_score(self, engine: str, domain: str | None = None,
                  lang: str | None = None, purpose: str = "daily") -> float:
        """获取引擎的综合推荐分数（0.0 ~ 1.0）。"""
        return self.get_score_with_samples(engine, domain, lang, purpose)[0]
    def get_score_with_samples(self, engine: str, domain: str | None = None,
                               lang: str | None = None,
                               purpose: str = "daily") -> tuple[float, int]:
        """同 get_score，额外返回有效样本数。"""
        key = (engine, domain or "", lang or "", purpose); now = time.time(); cached = self._score_cache.get(key)
        if cached and cached[2] > now: return cached[0], cached[1]
        with self._lock:
            cached = self._score_cache.get(key)
            if cached and cached[2] > now: return cached[0], cached[1]
            grow = self._global_row(engine); score = self._score_from_row(grow, purpose); samples = int((grow[1] if grow else 0) or 0)
            if domain or lang:
                score, samples = self._blend_bucket(score, samples, self._bucket_row(engine, domain or "", lang or ""), purpose)
            self._score_cache[key] = (score, samples, now + self.SCORE_CACHE_TTL)
        return score, samples
    BUCKET_PRIOR_N = 2.0; RECALL_PRIOR_OK = 2.0
    def _blend_bucket(self, g_score: float, g_samples: int, brow,
                      purpose: str) -> tuple[float, int]:
        """场景桶分 = 健康度 H × 场景召回率 R，两个因子各自做经验贝叶斯收缩。"""
        if not brow: return g_score, g_samples
        b_judged = int(brow[1] or 0); b_ok = int(brow[2] or 0); b_empty = int(brow[8] or 0) if len(brow) > 8 else 0
        if b_judged + b_empty == 0: return g_score, g_samples
        health = g_score
        if b_judged > 0:
            b_health = self._score_from_row(brow[:8], purpose)
            w = b_judged / (b_judged + self.BUCKET_PRIOR_N); health = (1 - w) * g_score + w * b_health
        a = self.RECALL_PRIOR_OK; recall = (a + b_ok) / (a + b_ok + b_empty); return round(health * recall, 4), b_judged + b_empty
    def get_ranking(self) -> list[tuple[str, float]]:
        """获取所有引擎的推荐排名（降序）。空结果的排除口径同 `get_score`。"""
        with self._lock:
            cutoff = time.time() - WINDOW_DAYS * 86400; conn = self._connect()
            rows = conn.execute(
                "SELECT engine, "
                "       SUM(CASE WHEN empty = 0 THEN 1 ELSE 0 END), "
                "       SUM(CASE WHEN empty = 0 THEN success ELSE 0 END), "
                "       AVG(latency_ms), AVG(cost), AVG(quality), SUM(quality) "
                "FROM engine_perf WHERE created_at > ? GROUP BY engine",
                (cutoff,),
            ).fetchall()
        results = []
        for engine, judged, judged_ok, avg_latency, avg_cost, avg_q, sum_q in rows:
            if not judged: continue
            success_rate = (judged_ok or 0) / judged; latency_factor = min(1.0, 2000.0 / max(avg_latency or 2000, 1)); cost_factor = max(0.3, 1.0 - (avg_cost or 0.0) * 10); score = round(success_rate * latency_factor * cost_factor
                          * quality_factor(avg_q, sum_q), 4)
            results.append((engine, score))
        results.sort(key=lambda x: -x[1])
        return results
    def get_stats(self) -> dict:
        """获取所有引擎的统计信息。"""
        cutoff = time.time() - WINDOW_DAYS * 86400; conn = self._connect()
        rows = conn.execute(
            "SELECT engine, COUNT(*), AVG(success), AVG(latency_ms), AVG(cost), "
            "       AVG(quality), SUM(quality) "
            "FROM engine_perf WHERE created_at > ? GROUP BY engine",
            (cutoff,),
        ).fetchall()
        stats = {}
        for engine, total, avg_success, avg_latency, avg_cost, avg_q, sum_q in rows:
            stats[engine] = {
                "calls": total,
                "success_rate": round(avg_success or 0, 3),
                "avg_latency_ms": round(avg_latency or 0, 1),
                "avg_cost": round(avg_cost or 0, 6),
                "avg_quality": round(avg_q or 0, 3),
                "quality_tracked": bool(sum_q),
                "quality_factor": round(quality_factor(avg_q, sum_q), 3),
                "score": self.get_score(engine),
            }
        return stats
    def should_use(self, engine: str, threshold: float = 0.3) -> bool:
        """判断引擎是否值得使用（分数高于阈值）。"""
        return self.get_score(engine) >= threshold
    def latency_percentile(self, engine: str, p: float = 0.75,
                           min_samples: int = 5) -> Optional[float]:
        """窗口内「正常交付」延迟的分位数（毫秒）；样本不足/过时/无数据 → None。"""
        if not engine: return None
        try:
            q = float(p)
        except (TypeError, ValueError):
            return None
        if not 0.0 < q < 1.0: return None
        now = time.time(); cutoff = now - WINDOW_DAYS * 86400
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                "SELECT latency_ms, created_at FROM engine_perf "
                "WHERE engine = ? AND created_at > ? "
                "  AND success = 1 AND empty = 0",
                (engine, cutoff),
            ).fetchall()
        if not rows or len(rows) < max(1, int(min_samples)): return None
        if (now - max(float(ts) for _, ts in rows)) > STALE_AFTER_SECONDS: return None
        lats = sorted(float(lat) for lat, _ in rows); idx = min(len(lats) - 1, max(0, int(round(q * (len(lats) - 1))))); return lats[idx]
_learner: Optional[AdaptiveLearner] = None

def get_learner() -> AdaptiveLearner:
    global _learner
    if _learner is None: _learner = AdaptiveLearner()
    return _learner
if __name__ == "__main__":
    import sys
    learner = get_learner()
    if len(sys.argv) > 1 and sys.argv[1] == "stats":
        print(dumps(learner.get_stats()))
    elif len(sys.argv) > 1 and sys.argv[1] == "rank":
        ranking = learner.get_ranking()
        for engine, score in ranking:
            print(f"{engine:<15} {score:.4f}")
    else:
        print("用法: python3 adaptive.py stats|rank")
