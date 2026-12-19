#!/usr/bin/env python3
"""circuit_breaker.py — 引擎熔断 + 查询级负缓存"""
from __future__ import annotations
import hashlib, json, os, re, threading, time
from pathlib import Path
from typing import Any, Optional
import argo_paths as _paths
import engine_failure, engine_states
def _default_state_path() -> str: return str(_paths.state_path("circuit_breaker.json"))
def __getattr__(name: str):
    if name == "STATE_PATH": return str(_default_state_path())
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
FAILURE_THRESHOLD = 2          # 连续失败次数
OPEN_SECONDS = 60              # 熔断冷却
EMPTY_NEGATIVE_TTL = 45        # 空结果负缓存（秒）
ERROR_NEGATIVE_TTL = 30        # 错误负缓存（秒）
HALF_OPEN_PROBE = True         # 冷却后允许一次探测
HALF_OPEN_PROBE_WINDOW = 10
RATE_LIMIT_COOLDOWNS = (60, 300, 900)
_COOLDOWN_KINDS = frozenset({engine_states.BREAKER_KIND_RATE_LIMITED, engine_states.BREAKER_KIND_BLOCKED})
ENGINE_FAIL_COOLDOWNS = (300, 900, 3600, 21600, 86400)
DISABLE_COOLDOWN_SECONDS = 3600  # auth 禁用后 1h 内不自动恢复（避免频繁探测）
AUTH_DISABLE_AFTER = 2
_AUTH_ESCALATE_CATEGORIES = frozenset({engine_failure.AUTH, engine_failure.QUOTA_EXHAUSTED})
EMPTY_BREACH_STREAK = 3          # 破位需累计的 empty 次数
EMPTY_BREACH_MIN_QUERIES = 2     # 且需跨 ≥2 个不同查询（同查询重复空不算）
EMPTY_RECENT_WINDOW = 7 * 86400  # 只看近 7 天的 empty（更早的不能代表「近期」）
def _engine_key_fp_safe(engine: str) -> str:
    try:
        from quota import get_quota_manager
        return get_quota_manager()._engine_key_fp(engine)
    except (ImportError, OSError, RuntimeError, ValueError):
        return ""
def _engine_env_fp_safe(engine: str) -> str:
    try:
        from engine_fingerprint import compute_engine_fingerprint
        return compute_engine_fingerprint(engine)
    except (ImportError, OSError, RuntimeError, ValueError):
        return ""
class CircuitBreaker:
    """进程内 + 磁盘共享的引擎熔断器。"""
    def __init__(self, state_path: str | None = None):
        self._path = state_path if state_path else (globals().get("STATE_PATH") or _default_state_path()); self._lock = threading.RLock()
        self._engines: dict[str, dict[str, Any]] = {}
        self._neg: dict[str, dict[str, Any]] = {}  # key → {expires, status}
        self._last_save_ts: float = 0.0  # 最近一次成功落盘时刻（观测用）
        self._sig: tuple[int, int] | None = None
        self._load()
    def _file_sig(self) -> tuple[int, int] | None:
        try:
            st = os.stat(self._path); return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None
    def _fresh_locked(self) -> None:
        import sys as _sys
        _rs = _sys.modules.get("router_select")
        _sess = _rs.current_session() if _rs is not None and hasattr(_rs, "current_session") else None
        if _sess is not None and id(self) in _sess.breaker_fresh_ids: return
        sig = self._file_sig()
        if sig != self._sig and (sig is not None or self._sig is not None):
            if sig is None: self._engines = {}; self._sig = None
            else:
                self._load()
        if _sess is not None: _sess.breaker_fresh_ids.add(id(self))
    def _load(self) -> None:
        try:
            with open(self._path, encoding="utf-8") as f: data = json.loads(f.read())
            self._engines = data.get("engines") or {}; self._sig = self._file_sig()
        except FileNotFoundError:
            self._sig = None  # 文件不存在，保留空态
        except Exception as e:
            import sys as _sys
            print(f"[circuit-breaker] 状态文件不可解析（{type(e).__name__}），" f"保留内存态 {len(self._engines)} 条：{self._path}", file=_sys.stderr)
    def status(self, engine: str) -> dict[str, Any]:
        """只读查询引擎熔断状态（不推进 half-open 探测、不写入文件）。"""
        with self._lock:
            self._fresh_locked(); st = self._engines.get(engine) or {}; state = st.get("state", engine_states.BREAKER_CLOSED); opened_at = float(st.get("opened_at") or 0)
            return {
                "state": state,
                "failures": int(st.get("failures") or 0),
                "opened_at": opened_at,
                "opens": int(st.get("opens") or 0),
                "last_fail": float(st["last_fail"]) if st.get("last_fail") else None,
                "last_kind": st.get("last_kind"),
                "last_attribution": st.get("last_attribution"),
                "suspected_stale": self._suspected_stale_locked(st),
                "auth_disabled": bool(st.get("auth_disabled")),
                "auth_streak": int(st.get("auth_streak") or 0),
                "cooldown_streak": int(st.get("cooldown_streak") or 0),
                "cooldown_remain": max(max(0, int(OPEN_SECONDS - (time.time() - opened_at))) if state == engine_states.BREAKER_OPEN else 0, max(0, int(float(st.get("cooldown_until") or 0) - time.time()))),
            }
    @staticmethod
    def _suspected_stale_locked(st: dict[str, Any]) -> bool:
        if not st.get("ever_nonempty"): return False
        now = time.time(); recent = [(fp, ts) for fp, ts in (st.get("empty_recent") or []) if now - float(ts) <= EMPTY_RECENT_WINDOW]
        if len(recent) < EMPTY_BREACH_STREAK: return False
        distinct = {fp for fp, _ in recent if fp}; return len(distinct) >= EMPTY_BREACH_MIN_QUERIES
    @staticmethod
    def _can_self_heal_locked(st: dict[str, Any], engine: str, now: float) -> bool:
        state = st.get("state", engine_states.BREAKER_CLOSED)
        if (state in (engine_states.BREAKER_DISABLED, engine_states.BREAKER_OPEN) or float(st.get("cooldown_until") or 0) > now):
            saved_env_fp = st.get("env_fp")
            if saved_env_fp:
                cur_env_fp = _engine_env_fp_safe(engine)
                if cur_env_fp and cur_env_fp != saved_env_fp: return True
        if state == engine_states.BREAKER_DISABLED and st.get("auth_disabled") and "key_fp" in st:
            cur_key_fp = _engine_key_fp_safe(engine)
            if cur_key_fp and cur_key_fp != st.get("key_fp", ""): return True
        return False
    @staticmethod
    def _sanitize_attribution(attribution: dict[str, Any] | None) -> dict[str, Any] | None:
        if not attribution: return None
        raw = dict(attribution)
        try:
            from secret_guard import redact_data
            cleaned = redact_data(raw); return cleaned if isinstance(cleaned, dict) else raw
        except ImportError:
            return raw
    def is_dispatchable(self, engine: str) -> bool:
        """只读判断引擎当前是否具备调度资格（不推进状态、不抢占 half_open 探测槽）。"""
        with self._lock:
            self._fresh_locked(); st = self._engines.get(engine) or {}; state = st.get("state", engine_states.BREAKER_CLOSED); now = time.time()
            if self._can_self_heal_locked(st, engine, now): return True
            if state != engine_states.BREAKER_CLOSED and \
                    float(st.get("cooldown_until") or 0) > now:
                return False
            if state == engine_states.BREAKER_DISABLED: disabled_at = float(st.get("disabled_at") or 0); last_probe = float(st.get("reenable_probed_at") or 0); return (max(disabled_at, last_probe) == 0 or (now - max(disabled_at, last_probe)) >= DISABLE_COOLDOWN_SECONDS)
            if state == engine_states.BREAKER_OPEN: opened_at = float(st.get("opened_at") or 0); return (now - opened_at) >= OPEN_SECONDS
            if state == engine_states.BREAKER_HALF_OPEN: probe_at = float(st.get("half_open_probe_at") or 0); window = min(OPEN_SECONDS, HALF_OPEN_PROBE_WINDOW); return not (probe_at > 0 and (now - probe_at) < window)
            return float(st.get("cooldown_until") or 0) <= now
    def try_reenable_disabled(self, engine: str) -> bool:
        """路由层专用：尝试将冷却到期或指纹变化的 disabled 引擎翻转为 half_open/closed。"""
        with self._lock:
            self._fresh_locked(); st = self._engines.get(engine) or {}
            if st.get("state") != engine_states.BREAKER_DISABLED: return False
            saved_env_fp = st.get("env_fp")
            if saved_env_fp:
                cur_env_fp = _engine_env_fp_safe(engine)
                if cur_env_fp and cur_env_fp != saved_env_fp:
                    def _env_healed() -> None:
                        fresh = self._engines.get(engine) or {}
                        fresh.update({"state": engine_states.BREAKER_HALF_OPEN, "failures": 0, "opens": 0, "auth_streak": 0, "cooldown_streak": 0, "env_fp": cur_env_fp})
                        fresh.pop("half_open_probe_at", None); fresh.pop("auth_disabled", None); fresh.pop("key_fp", None); fresh.pop("cooldown_until", None); self._engines[engine] = fresh
                    self._mutate_locked(_env_healed); return True
            if st.get("auth_disabled") and "key_fp" in st:
                cur = _engine_key_fp_safe(engine)
                if cur and cur != st.get("key_fp", ""):
                    def _key_healed() -> None:
                        fresh = self._engines.get(engine) or {}
                        fresh.update({"state": engine_states.BREAKER_CLOSED, "failures": 0, "opens": 0, "auth_streak": 0, "cooldown_streak": 0, "last_ok": time.time()})
                        fresh.pop("auth_disabled", None); fresh.pop("key_fp", None); fresh.pop("cooldown_until", None); self._engines[engine] = fresh
                    self._mutate_locked(_key_healed); return True
            disabled_at = float(st.get("disabled_at") or 0); last_probe = float(st.get("reenable_probed_at") or 0)
            if (max(disabled_at, last_probe) == 0 or (time.time() - max(disabled_at, last_probe)) >= DISABLE_COOLDOWN_SECONDS):
                def _flip() -> None:
                    fresh = self._engines.get(engine) or {}
                    if fresh.get("state") != engine_states.BREAKER_DISABLED: return
                    fresh["state"] = engine_states.BREAKER_HALF_OPEN; fresh["reenable_probed_at"] = time.time(); fresh.pop("half_open_probe_at", None); self._engines[engine] = fresh
                self._mutate_locked(_flip); return True
            return False
    def allow(self, engine: str) -> tuple[bool, str]:
        """是否允许调用该引擎。返回 (allowed, reason)。"""
        with self._lock:
            self._fresh_locked(); st = self._engines.get(engine) or {}; state = st.get("state", engine_states.BREAKER_CLOSED); opened_at = float(st.get("opened_at") or 0)
            if (state in (engine_states.BREAKER_DISABLED, engine_states.BREAKER_OPEN) or float(st.get("cooldown_until") or 0) > time.time()):
                saved_env_fp = st.get("env_fp")
                if saved_env_fp:
                    cur_env_fp = _engine_env_fp_safe(engine)
                    if cur_env_fp and cur_env_fp != saved_env_fp:
                        def _env_healed() -> None:
                            fresh = self._engines.get(engine) or {}
                            fresh.update({"state": engine_states.BREAKER_HALF_OPEN, "failures": 0, "opens": 0, "auth_streak": 0, "cooldown_streak": 0, "half_open_probe_at": time.time(), "env_fp": cur_env_fp})
                            fresh.pop("auth_disabled", None); fresh.pop("key_fp", None); fresh.pop("cooldown_until", None); self._engines[engine] = fresh
                        self._mutate_locked(_env_healed); return True, "env_fingerprint_changed"
            if (state == engine_states.BREAKER_DISABLED and st.get("auth_disabled") and "key_fp" in st):
                cur = _engine_key_fp_safe(engine)
                if cur and cur != st.get("key_fp", ""):
                    def _key_healed() -> None:
                        fresh = self._engines.get(engine) or {}
                        fresh.update({"state": engine_states.BREAKER_CLOSED, "failures": 0, "opens": 0, "auth_streak": 0, "cooldown_streak": 0})
                        fresh.pop("auth_disabled", None); fresh.pop("key_fp", None); fresh.pop("cooldown_until", None); fresh["last_ok"] = time.time(); self._engines[engine] = fresh
                    self._mutate_locked(_key_healed); return True, "auth_key_changed"
            if state != engine_states.BREAKER_CLOSED and \
                    float(st.get("cooldown_until") or 0) > time.time():
                return False, "cooldown_ladder"
            if state == engine_states.BREAKER_DISABLED:
                disabled_at = float(st.get("disabled_at") or 0); last_probe = float(st.get("reenable_probed_at") or 0)
                if max(disabled_at, last_probe) == 0 or \
                        (time.time() - max(disabled_at, last_probe)) >= DISABLE_COOLDOWN_SECONDS:
                    def _reenable_probe() -> None:
                        fresh = self._engines.get(engine) or {}; fresh["state"] = engine_states.BREAKER_HALF_OPEN
                        fresh["reenable_probed_at"] = time.time()  # 不覆盖 disabled_at，防探测失败后 1h 内无法再 disabled
                        fresh["half_open_probe_at"] = time.time(); self._engines[engine] = fresh
                    self._mutate_locked(_reenable_probe); return True, "half_open_reenable"
                return False, "auto_disabled"
            if state == engine_states.BREAKER_HALF_OPEN:
                probe_at = float(st.get("half_open_probe_at") or 0); window = min(OPEN_SECONDS, HALF_OPEN_PROBE_WINDOW)
                if probe_at > 0 and (time.time() - probe_at) < window: return False, "half_open_probe_busy"
                claimed = [False]
                def _claim_probe() -> None:
                    now = time.time(); fresh = self._engines.get(engine) or {}
                    if fresh.get("state") != engine_states.BREAKER_HALF_OPEN: return
                    cur_probe = float(fresh.get("half_open_probe_at") or 0)
                    if cur_probe > 0 and (now - cur_probe) < window: return
                    fresh["half_open_probe_at"] = now; self._engines[engine] = fresh; claimed[0] = True
                self._mutate_locked(_claim_probe)
                if not claimed[0]: return False, "half_open_probe_busy"
                return True, engine_states.BREAKER_HALF_OPEN
            if state == engine_states.BREAKER_OPEN:
                if time.time() - opened_at >= OPEN_SECONDS:
                    entered = [False]
                    def _half_open() -> None:
                        now = time.time()
                        fresh = self._engines.get(engine) or {}  # 同上：锁内重读
                        if fresh.get("state") != engine_states.BREAKER_OPEN: return
                        fresh["state"] = engine_states.BREAKER_HALF_OPEN; fresh["half_open_probe_at"] = now; self._engines[engine] = fresh; entered[0] = True
                    self._mutate_locked(_half_open)
                    if not entered[0]: return False, "half_open_probe_busy"
                    return True, "half_open_probe"
                remain = int(OPEN_SECONDS - (time.time() - opened_at))
                return False, f"circuit_open:{remain}s"
            cooldown_until = float(st.get("cooldown_until") or 0); soft_remain = cooldown_until - time.time()
            if soft_remain > 0: return False, f"rate_limit_cooldown:{max(1, int(soft_remain))}s"
            return True, engine_states.BREAKER_CLOSED
    def _mutate_locked(self, mutator) -> None:
        with self._lock:
            applied = False
            try:
                with _paths.file_lock(Path(self._path)):
                    self._reload_engines(); mutator(); applied = True
                    _paths.atomic_write_json(Path(self._path), {"engines": self._engines, "updated": time.time()}, indent=None)
                    self._sig = self._file_sig(); self._last_save_ts = time.time()
            except Exception:
                if not applied:
                    try:
                        mutator()
                    except Exception:
                        pass
    def _reload_engines(self) -> None:
        try:
            with open(self._path, encoding="utf-8") as f: self._engines = (json.loads(f.read()).get("engines") or {})
            self._sig = self._file_sig()
        except FileNotFoundError:
            self._sig = None  # 文件不存在，保留内存态
        except (OSError, ValueError, TypeError, AttributeError) as _e:
            import logging as _lg
            _lg.getLogger("unified_search.breaker").debug(f"熔断状态重载跳过: {type(_e).__name__}")
    def record_success(self, engine: str) -> None:
        """引擎成功返回：本已健康 closed 且无失败计数时内存短路（零文件锁、零写盘）。"""
        with self._lock:
            self._fresh_locked(); st = self._engines.get(engine)
            if (st is not None and st.get("state", engine_states.BREAKER_CLOSED) == engine_states.BREAKER_CLOSED and not st.get("failures") and not st.get("opens") and not st.get("empty_streak") and not st.get("empty_recent") and not st.get("auth_streak") and not st.get("cooldown_streak") and not st.get("cooldown_until") and st.get("ever_nonempty")): return
        def _m() -> None:
            self._engines[engine] = {
                "state": engine_states.BREAKER_CLOSED,
                "failures": 0,
                "opens": 0,          # 重置连续 open 计数
                "ever_nonempty": True,
                "empty_recent": [],   # 空结果破位解除：一次真实成功即清零
                "auth_streak": 0,     # 连续 auth 归因失败计数同步归零
            }
        self._mutate_locked(_m)
    def record_failure(self, engine: str, kind: str = engine_states.BREAKER_KIND_ERROR, attribution: dict[str, Any] | None = None, query: str = "") -> None:
        """kind: error | timeout | empty | blocked | rate-limited"""
        self._mutate_locked(lambda: self._mutate_failure(engine, kind, attribution, query))
    def _mutate_failure(self, engine: str, kind: str, attribution: dict[str, Any] | None, query: str = "") -> None:
        with self._lock:
            st = self._engines.get(engine) or {"failures": 0, "state": engine_states.BREAKER_CLOSED}
            drives_opens = kind not in engine_states.NON_DRIVING_BREAKER_KINDS; category = (attribution or {}).get("category")
            if category in _AUTH_ESCALATE_CATEGORIES: st["auth_streak"] = int(st.get("auth_streak") or 0) + 1
            elif drives_opens: st["auth_streak"] = 0
            if (st.get("auth_streak", 0) >= AUTH_DISABLE_AFTER and st.get("state") != engine_states.BREAKER_DISABLED): st["state"] = engine_states.BREAKER_DISABLED; st["disabled_at"] = time.time(); st["auth_disabled"] = True; st["key_fp"] = _engine_key_fp_safe(engine)
            if kind == engine_states.BREAKER_KIND_EMPTY:
                st["empty_streak"] = int(st.get("empty_streak") or 0) + 1
                if st.get("state") == engine_states.BREAKER_HALF_OPEN: st["state"] = engine_states.BREAKER_CLOSED; st["failures"] = 0; st["opens"] = 0; st.pop("half_open_probe_at", None); st.pop("cooldown_until", None); st["probed_ok_at"] = time.time()
                fp = ""
                if query:
                    import hashlib as _hl
                    fp = _hl.sha1(query.encode("utf-8")).hexdigest()[:12]
                recent = [(f, t) for f, t in (st.get("empty_recent") or []) if time.time() - t <= EMPTY_RECENT_WINDOW]; recent.append((fp, time.time()))
                st["empty_recent"] = recent[-6:]
                if st["empty_streak"] < 2: self._engines[engine] = st; return
                st["empty_streak"] = 0
            st["failures"] = int(st.get("failures") or 0) + 1; st["last_fail"] = time.time(); st["last_kind"] = kind; env_fp = _engine_env_fp_safe(engine)
            if env_fp: st["env_fp"] = env_fp
            safe_attr = self._sanitize_attribution(attribution)
            if safe_attr: st["last_attribution"] = safe_attr
            self._apply_flat_observation(st, safe_attr)
            if kind in _COOLDOWN_KINDS: streak = int(st.get("cooldown_streak") or 0) + 1; st["cooldown_streak"] = streak; dur = RATE_LIMIT_COOLDOWNS[min(streak - 1, len(RATE_LIMIT_COOLDOWNS) - 1)]; st["cooldown_until"] = time.time() + dur
            if (drives_opens and st.get("state") != engine_states.BREAKER_DISABLED and (st["failures"] >= FAILURE_THRESHOLD or st.get("state") == engine_states.BREAKER_HALF_OPEN)):
                st["state"] = engine_states.BREAKER_OPEN; st["opened_at"] = time.time(); st["opens"] = int(st.get("opens") or 0) + 1
                if int(st["opens"]) >= 2:
                    _ladder = ENGINE_FAIL_COOLDOWNS; _dur = _ladder[min(int(st["opens"]) - 2, len(_ladder) - 1)]; st["cooldown_until"] = max(float(st.get("cooldown_until") or 0), time.time() + _dur)
                    st["cooldown_streak"] = int(st.get("cooldown_streak") or 0) + 1
            self._engines[engine] = st
    def reenable(self, engine: str) -> None:
        """外部主动恢复（用户测试通过 / 新环境确认）。"""
        def _m() -> None:
            fresh = {"state": engine_states.BREAKER_CLOSED, "failures": 0, "opens": 0, "last_ok": time.time(), "reenabled_at": time.time()}
            prev = self._engines.get(engine) or {}
            if prev.get("ever_nonempty"): fresh["ever_nonempty"] = True
            self._engines[engine] = fresh
        self._mutate_locked(_m)
    def revive(self, engine: str) -> dict[str, Any]:
        """人工复活（argo engine revive）：清空该引擎的全部熔断/禁用/破位状态。"""
        cleared: dict[str, Any] = {}
        with self._lock:
            self._fresh_locked(); st = self._engines.get(engine) or {}
            cleared = {"had_state": st.get("state", engine_states.BREAKER_CLOSED), "auth_disabled": bool(st.get("auth_disabled")), "suspected_stale": self._suspected_stale_locked(st)}
            base = {"state": engine_states.BREAKER_CLOSED, "failures": 0, "opens": 0, "last_ok": time.time(), "revived_at": time.time()}
            if st.get("ever_nonempty"): base["ever_nonempty"] = True
            def _m() -> None: self._engines[engine] = base
            self._mutate_locked(_m)
        return cleared
    def snapshot(self) -> dict[str, dict[str, Any]]:
        """全部引擎熔断状态的只读快照（画像/诊断用，不推进探测）。"""
        with self._lock:
            self._fresh_locked()
            return {k: dict(v) for k, v in self._engines.items()}
    def record_note(self, engine: str, attribution: dict[str, Any] | None = None) -> None:
        """只记录归因（「为什么不行」），完全不动熔断计数与状态。"""
        safe_attr = self._sanitize_attribution(attribution)
        if not safe_attr: return
        def _m() -> None:
            st = self._engines.get(engine) or {"failures": 0, "state": engine_states.BREAKER_CLOSED}
            st["last_attribution"] = safe_attr; self._apply_flat_observation(st, safe_attr); self._engines[engine] = st
        self._mutate_locked(_m)
    @staticmethod
    def _apply_flat_observation(st: dict[str, Any], attribution: dict[str, Any] | None) -> None:
        if not attribution: return
        blob = " ".join(str(attribution.get(k) or "") for k in ("reason", "evidence")); m = re.search(r"http-(\d{3})", blob)
        if m: st["last_http"] = int(m.group(1))
        err = (str(attribution.get("reason") or "") or str(attribution.get("evidence") or "")).strip()
        if err: st["last_error"] = err[:120]
    def auto_disabled(self) -> list[str]:
        """返回所有处于自动禁用状态的引擎。"""
        with self._lock: self._fresh_locked(); return [e for e, st in self._engines.items() if st.get("state") == engine_states.BREAKER_DISABLED]
    @staticmethod
    def _neg_key(query: str, engine: str) -> str:
        raw = f"neg|{query}|{engine}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    def set_negative(self, query: str, engine: str, status: str = engine_states.OUTCOME_NO_RESULTS, ttl: int | None = None) -> None:
        ttl = ttl if ttl is not None else (EMPTY_NEGATIVE_TTL if status == engine_states.OUTCOME_NO_RESULTS else ERROR_NEGATIVE_TTL); key = self._neg_key(query, engine); now = time.time()
        with self._lock:
            if len(self._neg) >= 1000:
                expired = [k for k, v in self._neg.items() if now >= float(v.get("expires") or 0)]
                for k in expired: self._neg.pop(k, None)
                if len(self._neg) >= 2000:
                    oldest = sorted(self._neg.items(), key=lambda kv: float(kv[1].get("expires") or 0))
                    for k, _ in oldest[:len(oldest) // 2]: self._neg.pop(k, None)
            self._neg[key] = {"expires": now + ttl, "status": status, "engine": engine}
    def get_negative(self, query: str, engine: str) -> Optional[dict[str, Any]]:
        key = self._neg_key(query, engine)
        with self._lock:
            hit = self._neg.get(key)
            if not hit: return None
            if time.time() >= float(hit.get("expires") or 0): self._neg.pop(key, None); return None
            return hit
    def clear_negative(self, query: str, engine: str) -> None:
        key = self._neg_key(query, engine)
        with self._lock: self._neg.pop(key, None)
    def stats(self) -> dict[str, Any]:
        with self._lock:
            open_engines = [e for e, s in self._engines.items() if s.get("state") == engine_states.BREAKER_OPEN]
            return {"open_engines": open_engines, "tracked": len(self._engines), "neg_entries": len(self._neg)}
_breaker: CircuitBreaker | None = None
def get_breaker() -> CircuitBreaker:
    global _breaker
    if _breaker is None: _breaker = CircuitBreaker()
    return _breaker
