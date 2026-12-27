#!/usr/bin/env python3
"""quota.py — Unified Search v2 配额管理器"""
from __future__ import annotations
import json, os, time, threading
from pathlib import Path
from typing import Any, Optional
import argo_paths
from cli_io import dumps
import engine_states  # 状态词表唯一真源（2026-11-09 收口）
SKILL_DIR = Path(__file__).parent.parent
BACKENDS_DIR = SKILL_DIR / "backends"
QUOTA_PROFILES_PATH = BACKENDS_DIR / "quota_profiles.json"
_QUOTA_LIMIT_ENV: tuple[tuple[str, str], ...] = (
    ("ARGO_QUOTA_ANYSEARCH_LIMIT", "anysearch"),   # 日
    ("ARGO_QUOTA_ZHIHU_LIMIT", "zhihu"),           # 日
    ("ARGO_QUOTA_YUANBAO_LIMIT", "yuanbao"),       # 月
    ("ARGO_QUOTA_TAVILY_LIMIT", "tavily"),         # 月
    ("ARGO_QUOTA_GROK_WEB_LIMIT", "grok_web"),
    ("ARGO_QUOTA_GROK_X_LIMIT", "grok_x"),
)
_STATE_DIR_CACHE: tuple[str, Path] | None = None
def _state_dir() -> Path:
    global _STATE_DIR_CACHE
    root = argo_paths.state_root(); key = str(root)
    if _STATE_DIR_CACHE is None or _STATE_DIR_CACHE[0] != key: _STATE_DIR_CACHE = (key, argo_paths.ensure_state_dir())
    return _STATE_DIR_CACHE[1]
def _state_path() -> Path:
    override = globals().get("QUOTA_STATE_PATH")
    if override is not None: return override
    return _state_dir() / "quota.json"
def __getattr__(name: str) -> Any:
    if name == "QUOTA_STATE_DIR": return _state_dir()
    if name == "QUOTA_STATE_PATH": return _state_path()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
def _config_engine_names() -> set[str] | None:
    try:
        from config import _load_validated_cached
        engines = (_load_validated_cached()[0] or {}).get("engines")
    except Exception as e:
        import sys
        sys.stderr.write(f"[quota] 配置加载失败（{type(e).__name__}），本次跳过清理\n"); return None
    return set(engines) if isinstance(engines, dict) else None
def _prune_foreign_engines(state: dict, protect: set[str]) -> dict:
    known = _config_engine_names()
    if not known: return state
    return {name: st for name, st in state.items() if name in known or name in protect}
def _at_or_over_budget(cost_used: float, budget: float) -> bool: return round(float(cost_used), 6) >= round(float(budget), 6)
_BALANCE_QUOTA_COOLDOWN_S = 3600
_DEFAULT_QUOTA_COOLDOWN_S = 86400
_BALANCE_MAX_COOLDOWN_S = 7 * 86400
_BALANCE_STREAK_CAP = 9
def _balance_cooldown_for(streak: int) -> int: return min(_BALANCE_QUOTA_COOLDOWN_S * (2 ** (max(int(streak), 1) - 1)), _BALANCE_MAX_COOLDOWN_S)
def _quota_cooldown_seconds(category: str | None, reason: str, period: str | None) -> int:
    if category == engine_states.FAILURE_QUOTA_EXHAUSTED \
            and _looks_like_balance_error(reason):
        return _BALANCE_QUOTA_COOLDOWN_S
    seconds = {"hour": 3600, "day": 86400, "month": 30 * 86400}.get(str(period or "day"), _DEFAULT_QUOTA_COOLDOWN_S)
    return seconds if seconds >= 3600 else _DEFAULT_QUOTA_COOLDOWN_S
def _looks_like_balance_error(reason: str) -> bool: m = str(reason or "").lower(); return any(k in m for k in ("insufficient balance", "insufficient funds", "enough money", "余额不足", "402"))
def _required_candidates(engine: str, spec: dict[str, Any]) -> list[str]:
    from engine_env import PLACEHOLDER_ALIASES
    explicit = spec.get("required_env")
    if not explicit: return []
    out: list[str] = []
    for item in explicit:
        if isinstance(item, list): out.extend(str(x) for x in item if x)
        elif isinstance(item, str) and item:
            if item in PLACEHOLDER_ALIASES: out.extend(PLACEHOLDER_ALIASES[item])
            elif item.startswith("ARGO_"): out.extend([item, item[len("ARGO_"):]])
            else:
                out.extend([f"ARGO_{item}", item])
    return out
class QuotaManager:
    """配额追踪与消耗速率计算（v2）。"""
    _PERIOD_SECONDS = {"hour": 3600, "day": 86400, "month": 30 * 86400}
    def __init__(self):
        self._lock = threading.RLock()
        self._profiles: dict = {}
        self._state: dict = {}
        self._limited_snap: tuple[int, int] | None = None
        self._limited_keys: tuple[str, ...] = ()
        self._load_profiles(); self._load_state()
        try:
            from hot_state import HotFile
            self._profiles_hot = HotFile(QUOTA_PROFILES_PATH); self._state_hot = HotFile(_state_path()); self._profiles_hot.reset(); self._state_hot.reset(); self._profiles_hot.changed(); self._state_hot.changed()
        except Exception:
            self._profiles_hot = None; self._state_hot = None
    def _fresh_locked(self, engine: str | None = None) -> None:
        import sys as _sys
        _rs = _sys.modules.get("router_select")
        _sess = _rs.current_session() if _rs is not None and hasattr(_rs, "current_session") else None
        if _sess is not None and id(self) in _sess.quota_fresh_ids:
            return
        now = time.monotonic(); seen = getattr(self, "_fresh_seen", None)
        if (engine is not None and seen is not None and engine not in seen and (now - getattr(self, "_fresh_ts", 0.0)) < 0.002): seen.add(engine); return
        self._fresh_ts = now; self._fresh_seen = {engine} if engine is not None else set()
        try:
            import budget as _budget
            b_sig = _budget.budget_signature()
        except Exception:
            b_sig = None
        try:
            if (self._profiles_hot is not None and self._profiles_hot.changed()) \
                    or (b_sig is not None and b_sig != getattr(self, "_budget_sig", None)):
                self._load_profiles()
            if self._state_hot is not None and self._state_hot.changed(): self._load_state()
        except Exception as e:
            import sys
            sys.stderr.write(f"[quota] 热文件检测失败（{type(e).__name__}）\n")
        if _sess is not None:
            _sess.quota_fresh_ids.add(id(self))
    def _load_profiles(self) -> None:
        if QUOTA_PROFILES_PATH.exists():
            try:
                self._profiles = json.loads(QUOTA_PROFILES_PATH.read_bytes())
            except (json.JSONDecodeError, OSError):
                self._profiles = {}
        try:
            import budget as _budget
            _budget.apply_to_profiles(self._profiles); self._budget_sig = _budget.budget_signature()
        except Exception:
            self._budget_sig = None
        self._apply_quota_env_overrides()
        self._rebuild_limited_keys()
    def _rebuild_limited_keys(self) -> None:
        self._limited_keys = tuple(
            engine for engine, profile in self._profiles.items()
            if isinstance(engine, str) and isinstance(profile, dict)
            and (profile.get("limit") is not None or profile.get("budget_amount") is not None)
        )
        self._limited_snap = (id(self._profiles), len(self._profiles))
    def _apply_quota_env_overrides(self) -> None:
        for env_name, engine in _QUOTA_LIMIT_ENV:
            raw = (os.environ.get(env_name) or "").strip()
            if not raw: continue
            try:
                value = int(raw)
            except ValueError:
                continue
            if value < 0: continue
            profile = self._profiles.get(engine)
            if not isinstance(profile, dict): continue
            profile["limit"] = value if value > 0 else None
    def _load_state(self) -> None:
        if _state_path().exists():
            try:
                self._state = json.loads(_state_path().read_bytes())
            except (json.JSONDecodeError, OSError):
                import sys
                print(f"[quota] 状态文件损坏，保留旧状态: {_state_path()}", file=sys.stderr)
    def _mutate_locked(self, mutator) -> None:
        with self._lock:
            with argo_paths.file_lock(_state_path()): self._load_state(); mutator(); argo_paths.atomic_write_json(_state_path(), self._state)
            if self._state_hot is not None:
                try:
                    self._state_hot.reset(); self._state_hot.changed()
                except Exception:
                    pass
    def reserve_attempt(self, engine: str) -> bool:
        """按请求尝试计数的可变费用源：发送前在同一文件锁内核对并占用名额。"""
        if not self.is_available(engine): return False
        accepted = False
        def reserve() -> None:
            nonlocal accepted
            now = time.time()
            state = self._state.setdefault(engine, {"last_reset": now})
            profile = self._profiles.get(engine, {})
            limit = profile.get("limit")
            if limit is not None and state.get("used", 0) >= limit: return
            self._prune_locked(state, now)
            if profile.get("qps") and sum(now - t < 60 for t in state["calls"]) >= profile["qps"] * 60: return
            state["used"] = state.get("used", 0) + 1
            state["calls"].append(now)
            accepted = True
        self._mutate_locked(reserve)
        return accepted
    def record(self, engine: str, success: bool = True, credits: int = 1) -> None:
        """记录一次 API 调用（单条，跨进程安全）。"""
        self.record_many([(engine, success)], credits=credits)
    @staticmethod
    def _prune_locked(st: dict, now: float) -> None: cutoff = now - 3600; kept = [t for t in st.get("calls", []) if t > cutoff]; st["calls"] = kept; st["errors"] = min(st.get("errors", 0), len(kept))
    def record_many(self, entries, *, credits: int = 1) -> None:
        """批量记录（entries: (engine, success) 可迭代），只写入文件一次。"""
        entries = list(entries)
        if not entries: return
        now = time.time()
        def _apply() -> None:
            self._state = _prune_foreign_engines(self._state, {name for name, _ok in entries})
            for engine, success in entries:
                st = self._state.setdefault(engine, {"used": 0, "limit": 0, "calls": [], "errors": 0, "last_reset": now, "total_cost": 0.0, "cost_used": 0.0})
                st["used"] = st.get("used", 0) + credits; st.setdefault("calls", []).append(now)
                if not success: st["errors"] = st.get("errors", 0) + 1
                else:
                    _cost = self.get_cost_per_call(engine); st["cost_used"] = st.get("cost_used", 0.0) + _cost; st["total_cost"] = st.get("total_cost", 0.0) + _cost
                self._prune_locked(st, now)
        self._mutate_locked(_apply)
    def _period_elapsed(self, engine: str, now: float) -> bool:
        profile = self._profiles.get(engine, {}); state = self._state.get(engine)
        if not isinstance(state, dict): return False
        span = 30 * 86400 if profile.get("period", "day") == "month" else 86400; return now - float(state.get("last_reset") or 0) > span
    def _reset_period_locked(self, engine: str, now: float) -> None:
        with argo_paths.file_lock(_state_path()):
            self._load_state()
            if not self._period_elapsed(engine, now): return
            state = self._state.get(engine)
            if not isinstance(state, dict): return
            state["used"] = 0; state["cost_used"] = 0.0; state["last_reset"] = now; argo_paths.atomic_write_json(_state_path(), self._state)
    def get_remaining_ratio(self, engine: str) -> float:
        """获取配额剩余比例。无限配额返回 1.0。"""
        with self._lock:
            self._fresh_locked(engine)
            if self._period_elapsed(engine, time.time()): self._reset_period_locked(engine, time.time())
            profile = self._profiles.get(engine, {}); state = self._state.get(engine, {}); limit = profile.get("limit")
            ratios: list[float] = []
            if limit is not None: ratios.append(max(0.0, (limit - state.get("used", 0)) / limit))
            budget = profile.get("budget_amount")
            if budget:
                cost_used = float(state.get("cost_used", 0.0))
                if _at_or_over_budget(cost_used, budget): ratios.append(0.0)
                else:
                    ratios.append(max(0.0, (float(budget) - cost_used) / float(budget)))
            return min(ratios) if ratios else 1.0
    @staticmethod
    def _engine_key_fp(engine: str) -> str:
        try:
            import hashlib
            from engine_env import get_env, missing_env_for, resolve_env_name
            spec = None
            target = engine.split(":", 1)[-1] if ":" in engine else engine
            try:
                from config import get_engines
                engines_map = get_engines(); spec = engines_map.get(engine) or engines_map.get(target)
            except Exception:
                spec = None
            val = ""
            if spec is not None:
                missing = missing_env_for(target, spec)
                if not missing:
                    from engine_env import required_env_for
                    for name in required_env_for(target, spec):
                        cand = [name] if name.startswith("ARGO_") else [f"ARGO_{name}", name]; got = get_env(cand)
                        if got: val = got; break
                else:
                    val = get_env(_required_candidates(target, spec))
            if not val: val = get_env(resolve_env_name(target))
            return (hashlib.sha256(val.encode("utf-8")).hexdigest()[:8] if val else "")
        except Exception:
            return ""
    @classmethod
    def _mark_expired(cls, engine: str, mark: Any, now: float) -> bool:
        if not isinstance(mark, dict) or now >= float(mark.get("until") or 0): return True
        marked_at = float(mark.get("marked_at") or 0); until = float(mark.get("until") or 0)
        if marked_at > 0 and _looks_like_balance_error(str(mark.get("reason") or "")):
            if (until - marked_at) > _DEFAULT_QUOTA_COOLDOWN_S and \
                    now >= marked_at + _BALANCE_QUOTA_COOLDOWN_S:
                return True
        saved_fp = mark.get("key_fp")
        if saved_fp:
            if cls._engine_key_fp(engine) != saved_fp: return True
        elif "key_fp" in mark and cls._engine_key_fp(engine): return True
        return False
    @classmethod
    def _engines_sharing_key(cls, engine: str, key_fp: str) -> list[str]:
        """与 engine 共用同一把已配置密钥的其它引擎（余额耗尽按密钥共享，不按引擎名各记各的）。"""
        if not key_fp: return []
        try:
            from config import get_engines
            names = list((get_engines() or {}).keys())
        except Exception:
            return []
        base = engine.split(":", 1)[-1] if ":" in engine else engine
        out: list[str] = []
        for name in names:
            if name in (engine, base): continue
            if cls._engine_key_fp(name) == key_fp: out.append(name)
        return out
    def mark_remote_exhausted(self, engine: str, reason: str = "", period: str | None = None, category: str | None = None) -> None:
        """远端明示「配额耗尽」（如火山 10406 Free quota exhausted）时调用。

        配额/余额是密钥级事实：同账号余额不足时，共用同一把密钥的兄弟引擎
        （如 bocha 与 bocha_ai 都用 BOCHA_API_KEY）一并退避，避免一个已 403
        另一个还去撞同一堵墙。仅余额类错误跨引擎传播；按产品计的周期配额仍只标自己。
        """
        key_fp = self._engine_key_fp(engine)
        is_balance = category == engine_states.FAILURE_QUOTA_EXHAUSTED and _looks_like_balance_error(reason)
        siblings = self._engines_sharing_key(engine, key_fp) if is_balance else []
        with self._lock:
            def _apply() -> None:
                st = self._state.setdefault(engine, {"used": 0, "limit": 0, "calls": [], "errors": 0, "last_reset": time.time(), "total_cost": 0.0})
                profile = self._profiles.get(engine, {}); p = period or profile.get("period") or "day"; seconds = _quota_cooldown_seconds(category, reason, p); now = time.time()
                streak = None
                if is_balance:
                    prev_streak = max(0, int(st.get("_balance_streak") or 0)); prev_marked = float(st.get("_balance_marked_at") or 0); prev_fp = str(st.get("_balance_key_fp") or ""); same_key = (not prev_fp) or (prev_fp == key_fp)
                    if same_key and prev_marked and \
                            now - prev_marked <= 2 * _balance_cooldown_for(prev_streak):
                        streak = min(prev_streak + 1, _BALANCE_STREAK_CAP)
                    else:
                        streak = 1
                    seconds = _balance_cooldown_for(streak); st["_balance_streak"] = streak; st["_balance_marked_at"] = now; st["_balance_key_fp"] = key_fp
                safe_reason = reason or ""
                if safe_reason:
                    try:
                        from secret_guard import redact_text
                        safe_reason = redact_text(safe_reason)
                    except ImportError:
                        pass
                mark = {"until": now + seconds, "reason": safe_reason[:200], "marked_at": now, "key_fp": key_fp}
                st["remote_exhausted"] = dict(mark)
                for sib in siblings:
                    st_sib = self._state.setdefault(sib, {"used": 0, "limit": 0, "calls": [], "errors": 0, "last_reset": now, "total_cost": 0.0})
                    if is_balance:
                        st_sib["_balance_streak"] = streak; st_sib["_balance_marked_at"] = now; st_sib["_balance_key_fp"] = key_fp
                    st_sib["remote_exhausted"] = dict(mark)
            self._mutate_locked(_apply)
    def clear_remote_exhausted(self, engine: str, include_shared: bool = True) -> bool:
        """手动清除远端耗尽标记（充值后提前恢复）。同时清零余额类退避计数；
        include_shared=True（手动重置）时共用密钥的兄弟引擎一并清除；
        按产品同步额度的调用方（如知乎 quota）传 False，只清自己。"""
        key_fp = self._engine_key_fp(engine)
        targets = [engine] + (self._engines_sharing_key(engine, key_fp) if (include_shared and key_fp) else [])
        cleared = False
        with self._lock:
            def _apply() -> None:
                nonlocal cleared
                for eng in targets:
                    st = self._state.get(eng)
                    if st and any(k in st for k in ("remote_exhausted", "_balance_streak", "_balance_marked_at", "_balance_key_fp")): st.pop("remote_exhausted", None); st.pop("_balance_streak", None); st.pop("_balance_marked_at", None); st.pop("_balance_key_fp", None); cleared = True
            with argo_paths.file_lock(_state_path()):
                self._load_state(); _apply()
                if cleared: argo_paths.atomic_write_json(_state_path(), self._state)
        return cleared
    def _refresh_remote_state_locked(self, engine: str, now: float) -> None:
        st = self._state.get(engine) or {}; mark = st.get("remote_exhausted")
        if mark is not None and self._mark_expired(engine, mark, now):
            def _drop() -> None: (self._state.get(engine) or {}).pop("remote_exhausted", None)
            self._mutate_locked(_drop)
    def is_remote_exhausted(self, engine: str) -> bool:
        with self._lock: self._fresh_locked(engine); self._refresh_remote_state_locked(engine, time.time()); return "remote_exhausted" in (self._state.get(engine) or {})
    def remote_exhausted_marks(self) -> dict[str, dict[str, Any]]:
        """处于「远端配额耗尽」状态的引擎 → {reason, until}。"""
        with self._lock:
            self._fresh_locked(); now = time.time()
            out: dict[str, dict[str, Any]] = {}
            stale: list[str] = []
            for engine, st in list(self._state.items()):
                if not isinstance(st, dict) or "remote_exhausted" not in st: continue
                mark = st.get("remote_exhausted")
                if self._mark_expired(engine, mark, now): stale.append(engine); continue
                out[engine] = {"reason": str(mark.get("reason") or ""), "until": float(mark.get("until") or 0)}
            if stale:
                def _drop() -> None:
                    for eng in stale: (self._state.get(eng) or {}).pop("remote_exhausted", None)
                self._mutate_locked(_drop)
            return out
    def hard_down_engines(self) -> set[str]:
        """一次读取并返回所有硬耗尽引擎，供路由批量排除，避免逐引擎重复刷新状态。"""
        with self._lock:
            self._fresh_locked(); now = time.time(); down: set[str] = set()
            state_map = self._state
            # 先查状态表里的远端耗尽标记（通常仅 0~5 条）
            for engine, st in state_map.items():
                if isinstance(st, dict) and "remote_exhausted" in st:
                    mark = st.get("remote_exhausted")
                    if mark is not None and not self._mark_expired(engine, mark, now):
                        down.add(engine)
            # 只扫有次数/预算上限的引擎（约 15 个而非全表 322 个）；若 _profiles 被外部替换/增删则自动重建索引
            snap = (id(self._profiles), len(self._profiles))
            if getattr(self, "_limited_snap", None) != snap:
                self._rebuild_limited_keys()
            for engine in self._limited_keys:
                if engine in down:
                    continue
                profile = self._profiles.get(engine)
                if not isinstance(profile, dict):
                    continue
                limit = profile.get("limit"); budget = profile.get("budget_amount")
                if limit is None and budget is None:
                    continue
                st = state_map.get(engine)
                if not isinstance(st, dict):
                    if limit is not None and limit <= 0: down.add(engine)
                    elif budget is not None and _at_or_over_budget(0.0, budget): down.add(engine)
                    continue
                expired = self._period_elapsed(engine, now)
                used = 0 if expired else st.get("used", 0)
                if limit is not None and (limit - used) <= 0:
                    down.add(engine); continue
                if budget is not None:
                    cost_used = 0.0 if expired else st.get("cost_used", 0.0)
                    if _at_or_over_budget(cost_used, budget): down.add(engine)
            return down
    def is_hard_down(self, engine: str) -> bool:
        """配额意义上不可用：远端耗尽或本地剩余为 0。"""
        with self._lock:
            self._fresh_locked(engine); now = time.time(); self._refresh_remote_state_locked(engine, now); st = self._state.get(engine) or {}
            if "remote_exhausted" in st: return True
            if self._period_elapsed(engine, now): self._reset_period_locked(engine, now); st = self._state.get(engine) or {}
            limit = (self._profiles.get(engine) or {}).get("limit")
            if limit is not None and (limit - st.get("used", 0)) <= 0: return True
            budget = (self._profiles.get(engine) or {}).get("budget_amount"); return budget is not None and _at_or_over_budget(st.get("cost_used", 0.0), budget)
    def is_over_budget(self, engine: str) -> bool:
        """只判「月度预算是否用完」，不看次数/限频/远端配额。"""
        with self._lock:
            self._fresh_locked(engine); now = time.time()
            if self._period_elapsed(engine, now): self._reset_period_locked(engine, now)
            profile = self._profiles.get(engine) or {}; budget = profile.get("budget_amount")
            if budget is None: return False
            st = self._state.get(engine) or {}; return _at_or_over_budget(st.get("cost_used", 0.0), budget)
    def budget_status(self, engine: str) -> dict[str, Any]:
        """单引擎预算快照（O(1)，避免 over_budget_error 为拼错误文案扫全表 280 引擎）。"""
        with self._lock:
            self._fresh_locked(engine); profile = self._profiles.get(engine) or {}; st = self._state.get(engine) or {}
            return {"budget": profile.get("budget_amount"), "budget_currency": profile.get("budget_currency"), "cost_used": round(float(st.get("cost_used", 0.0)), 6)}
    def get_current_rpm(self, engine: str) -> float:
        """获取最近 1 分钟的调用速率。"""
        with self._lock: state = self._state.get(engine, {}); now = time.time(); return len([t for t in state.get("calls", []) if now - t < 60])
    def get_error_rate(self, engine: str) -> float:
        """最近 1 小时的错误率。"""
        with self._lock:
            state = self._state.get(engine, {}); cutoff = time.time() - 3600; window_calls = [t for t in state.get("calls", []) if t > cutoff]
            if not window_calls: return 0.0
            return min(1.0, state.get("errors", 0) / len(window_calls))
    def is_available(self, engine: str, mode: str = "auto") -> bool:
        """检查引擎是否可用（配额未耗尽且未触发限频 + 预算模式）。"""
        with self._lock: return self._is_available_locked(engine, mode)
    def _is_available_locked(self, engine: str, mode: str = "auto") -> bool:
        self._fresh_locked(engine); self._refresh_remote_state_locked(engine, time.time())
        if "remote_exhausted" in (self._state.get(engine) or {}): return False
        profile = self._profiles.get(engine, {}); state = self._state.get(engine, {}); now = time.time()
        if self._period_elapsed(engine, now): self._reset_period_locked(engine, now); state = self._state.get(engine, {})
        used = state.get("used", 0); limit = profile.get("limit")
        if limit is not None:
            qr = max(0.0, (limit - used) / limit)
            if qr <= 0: return False
        budget = profile.get("budget_amount")
        if budget is not None and _at_or_over_budget(state.get("cost_used", 0.0), budget): return False
        qps = profile.get("qps")
        if qps is not None:
            rpm = len([t for t in state.get("calls", []) if now - t < 60])
            if rpm >= qps * 60: return False
        if mode in ("fast", "budget") and profile.get("cost_tier") in ("api", "paid"): return False
        return True
    def get_cost_per_call(self, engine: str) -> float:
        """获取单次调用的成本（单位：美元）。"""
        profile = self._profiles.get(engine, {}); credits = profile.get("credits_per_search", 1); cost = profile.get("cost_per_call", 0.0); return credits * cost
    def get_total_cost(self, engine: str) -> float:
        """获取引擎累计成本。"""
        with self._lock: return self._state.get(engine, {}).get("total_cost", 0.0)
    def get_stats(self) -> dict:
        """获取所有引擎的配额统计。"""
        with self._lock:
            self._fresh_locked(); stats = {}
            for engine, profile in list(self._profiles.items()):
                if engine.startswith("_") or not isinstance(profile, dict): continue
                raw_mark = (self._state.get(engine) or {}).get("remote_exhausted"); mark = raw_mark if isinstance(raw_mark, dict) else None
                stats[engine] = {
                    "remaining_ratio": round(self.get_remaining_ratio(engine), 2),
                    "rpm": self.get_current_rpm(engine),
                    "error_rate": round(self.get_error_rate(engine), 3),
                    "available": self.is_available(engine),
                    "cost_per_call": self.get_cost_per_call(engine),
                    "total_cost": round(self.get_total_cost(engine), 6),
                    "used": self._state.get(engine, {}).get("used", 0),
                    "limit": profile.get("limit", "∞"),
                    "period": profile.get("period"),
                    "budget": profile.get("budget_amount"),
                    "budget_currency": profile.get("budget_currency"),
                    "cost_used": round((self._state.get(engine) or {}).get("cost_used", 0.0), 6),
                    "cost_tier": profile.get("cost_tier", "free"),
                    "remote_exhausted_until": (round(float(mark["until"])) if mark else None),
                }
            return stats
_manager: Optional[QuotaManager] = None
def get_quota_manager() -> QuotaManager:
    global _manager
    if _manager is None: _manager = QuotaManager()
    return _manager
if __name__ == "__main__":
    import argparse
    from cli_io import ensure_utf8_stdio
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="查看引擎配额或清除远端耗尽标记")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("stats", help="输出配额统计 JSON")
    reset = commands.add_parser("reset", help="充值后清除远端耗尽标记")
    reset.add_argument("engine", help="引擎名，如 deepseek_search")
    args = parser.parse_args()
    mgr = get_quota_manager()
    if args.command == "stats":
        print(dumps(mgr.get_stats()))
    else:
        ok = mgr.clear_remote_exhausted(args.engine)
        print(f"{'✅ 已清除' if ok else 'ℹ️ 无标记'}: {args.engine}")
class _QuotaBatch:
    """一次搜索的配额记账收集器（累积 → 一次性写入文件）。"""
    def __init__(self) -> None: self._entries: list[tuple[str, bool]] = []
    def add(self, engine: str, success: bool) -> None: self._entries.append((engine, success))
    def flush(self) -> None:
        if not self._entries: return
        entries = list(self._entries)
        try:
            from quota import get_quota_manager
            get_quota_manager().record_many(entries)
        except Exception:
            return
        del self._entries[:len(entries)]
