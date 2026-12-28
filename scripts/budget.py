#!/usr/bin/env python3
"""budget.py — 按引擎的月度预算（原生币种）。"""
from __future__ import annotations
import json, os
from pathlib import Path
from typing import Any
__all__ = ["DEFAULT_BUDGETS", "budget_file", "budget_signature", "load_budgets", "budget_for", "apply_to_profiles", "set_budget", "unset_budget"]
DEFAULT_BUDGETS: dict[str, dict[str, Any]] = {
    "deepseek_search": {"amount": 5.0, "currency": "CNY", "period": "month"},
    "deepseek_image": {"amount": 5.0, "currency": "CNY", "period": "month"},
    "deepseek_visual": {"amount": 5.0, "currency": "CNY", "period": "month"},
}
_ENV_JSON = "ARGO_BUDGETS_JSON"
_ENV_FILE = "ARGO_BUDGET_FILE"
_ENV_PREFIX = "ARGO_" + "BUDGET_"
_ENV_CURRENCY = {"deepseek_search": "CNY", "deepseek_image": "CNY", "deepseek_visual": "CNY", "exa": "USD", "tavily": "USD"}
# 文档/插件白名单静态对账锚点（运行期 budget_signature 动态覆盖全部 ARGO_BUDGET_* 前缀变量）。
_DOCUMENTED_BUDGET_ENVS = ("ARGO_BUDGET_DEEPSEEK_SEARCH", "ARGO_BUDGET_EXA")
def budget_file() -> Path:
    """预算文件路径（不保证存在）。"""
    override = (os.environ.get(_ENV_FILE) or "").strip()
    if override: return Path(os.path.expanduser(override))
    if os.name == "nt": base = (os.environ.get("APPDATA") or "").strip() or os.path.expanduser("~")
    else:
        base = (os.environ.get("XDG_CONFIG_HOME") or "").strip() or os.path.expanduser("~/.config")
    return Path(base) / "argo" / "budgets.json"
def _valid(entry: Any) -> dict[str, Any] | None:
    if not isinstance(entry, dict): return None
    try:
        amount = float(entry.get("amount"))
    except (TypeError, ValueError):
        return None
    if amount < 0: return None
    currency = str(entry.get("currency") or "CNY").strip().upper() or "CNY"; period = str(entry.get("period") or "month").strip().lower()
    if period not in ("day", "month"): period = "month"
    return {"amount": amount, "currency": currency, "period": period}
def _read_file() -> dict[str, dict[str, Any]]:
    try:
        raw = json.loads(budget_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict): return {}
    out: dict[str, dict[str, Any]] = {}
    for engine, entry in raw.items():
        if str(engine).startswith("_"): continue
        norm = _valid(entry)
        if norm is not None: out[str(engine)] = norm
    return out
def _read_env() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    raw = (os.environ.get(_ENV_JSON) or "").strip()
    if raw:
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            for engine, entry in parsed.items():
                norm = _valid(entry)
                if norm is not None: out[str(engine)] = norm
    for key, value in os.environ.items():
        if not key.startswith(_ENV_PREFIX) or key in (_ENV_JSON, _ENV_FILE): continue
        engine = key[len(_ENV_PREFIX):].strip().lower()
        if not engine: continue
        try:
            amount = float(str(value).strip())
        except (TypeError, ValueError):
            continue
        if amount < 0: continue
        currency = (out.get(engine) or {}).get("currency") \
            or _ENV_CURRENCY.get(engine, "CNY")
        entry = {"amount": amount, "currency": currency, "period": "month"}
        out[engine] = entry
    return out
def budget_signature() -> tuple[Any, ...]:
    """预算配置源的轻量签名（文件 mtime/size + 全部 ARGO_BUDGET_* 环境变量），供热读与路由缓存换键。"""
    p = budget_file()
    try:
        st = p.stat()
        f_sig: tuple[Any, ...] = (st.st_mtime_ns, st.st_size)
    except OSError:
        f_sig = (0, 0)
    env_overrides = tuple(
        sorted(
            (k, v)
            for k, v in os.environ.items()
            if k.startswith(_ENV_PREFIX) and k not in (_ENV_JSON, _ENV_FILE)
        )
    )
    return (f_sig, os.environ.get(_ENV_JSON, ""), env_overrides)
def load_budgets() -> dict[str, dict[str, Any]]:
    """默认 → 文件 → env，逐层覆盖。"""
    merged: dict[str, dict[str, Any]] = {k: dict(v) for k, v in DEFAULT_BUDGETS.items()}
    merged.update(_read_file()); merged.update(_read_env()); return merged
def budget_for(engine: str) -> dict[str, Any] | None: return load_budgets().get(str(engine))
def apply_to_profiles(profiles: dict[str, dict[str, Any]]) -> None:
    """把预算挂到 quota profile（就地）。只覆盖存在的引擎，拼错不生效。"""
    active = load_budgets()
    for engine, spec in profiles.items():
        if not isinstance(spec, dict) or str(engine).startswith("_"): continue
        entry = active.get(engine)
        if entry is not None: spec["budget_amount"] = entry["amount"]; spec["budget_currency"] = entry["currency"]; spec["budget_period"] = entry["period"]
        else:
            spec.pop("budget_amount", None); spec.pop("budget_currency", None); spec.pop("budget_period", None)
def _write(data: dict[str, Any]) -> None:
    from argo_paths import atomic_write_text  # 延迟导入，避免 budget 顶层耦合路径层
    atomic_write_text(budget_file(), json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
def over_budget_error(engine: str) -> str | None:
    """预算耗尽时返回可行动错误文本；未耗尽/未配预算/读失败返回 None。"""
    try:
        from engine_env import env_flag
        if env_flag("ARGO_PAID_BUDGET_BYPASS", default=False): return None
    except Exception:
        if (os.environ.get("ARGO_PAID_BUDGET_BYPASS", "").strip().lower() in ("1", "true", "yes", "on")): return None
    try:
        from quota import get_quota_manager
        qm = get_quota_manager()
        if qm.is_over_budget(engine) is not True: return None
        st = (qm.budget_status(engine) if hasattr(qm, "budget_status") else (qm.get_stats().get(engine) or {}))
        return (f"本月预算已用完（{st.get('cost_used', 0)}/{st.get('budget')} " f"{st.get('budget_currency') or ''}）；" f"可用 ARGO_PAID_BUDGET_BYPASS=1 单次放行")
    except Exception:
        return None
def plan_budget_preflight(engines: list[str], specs: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """计划级预算预检（P2-lite）：把计划里的引擎压成 effect_row，按剩余预算决定谁还能跑。

    与逐次 over_budget_error 的差别：
    - over_budget_error 只看「已花 >= 预算」；剩余 0.001 而单次 0.005 仍会放行 → 超支；
    - 本函数看「剩余 < 单次成本」→ 发起前剔除，并给出计划级 effect_row 与估算总成本。

    返回 {"effect_row": {...}, "paid": [...], "estimated_cost": float, "drop": {engine: reason}}。
    未配预算 / 成本未知（cost_per_call 非数值）/ ARGO_PAID_BUDGET_BYPASS=1 的引擎不剔除。
    """
    from effect_stamp import effect_of, effect_row
    spec_map = specs if isinstance(specs, dict) else {}
    effects = {e: effect_of(spec_map.get(e) or {}) for e in engines}
    out: dict[str, Any] = {"effect_row": effect_row(effects.values()), "paid": [], "estimated_cost": 0.0, "drop": {}, "notes": {}}
    paid = [e for e in engines if effects.get(e) == "paid"]
    out["paid"] = paid
    if not paid:
        return out
    try:
        from engine_env import env_flag
        if env_flag("ARGO_PAID_BUDGET_BYPASS", default=False):
            return out
    except Exception:
        if (os.environ.get("ARGO_PAID_BUDGET_BYPASS", "").strip().lower() in ("1", "true", "yes", "on")):
            return out
    try:
        from quota import get_quota_manager
        qm = get_quota_manager()
    except Exception:
        return out
    estimated = 0.0
    notes: dict[str, str] = out["notes"]
    for eng in paid:
        try:
            cost = float(qm.get_cost_per_call(eng) or 0.0)
        except Exception as exc:  # 失败可见：记 note，按 0 计（不剔除，不静默）
            notes[eng] = f"单次成本读取失败（{type(exc).__name__}）：按 0 计，不剔除"
            cost = 0.0
        estimated += cost
        if cost <= 0:
            continue
        try:
            st = qm.budget_status(eng) or {}
        except Exception as exc:  # 失败可见：记 note，按未超预算处理（不剔除，不静默）
            notes[eng] = f"预算快照读取失败（{type(exc).__name__}）：按未超预算处理，不剔除"
            continue
        budget = st.get("budget")
        if budget is None:
            continue
        remaining = float(budget) - float(st.get("cost_used") or 0.0)
        if remaining < cost:
            out["drop"][eng] = (f"计划级预算预检：剩余 {remaining:.4f} {st.get('budget_currency') or ''} < 单次 {cost:.4f}；"
                                f"已花 {st.get('cost_used')}/{budget} {st.get('budget_currency') or ''}")
    out["estimated_cost"] = round(estimated, 6)
    return out


def set_budget(engine: str, amount: float, *, currency: str = "CNY", period: str = "month") -> dict[str, Any]:
    """写入一条预算（保留文件里其他引擎）。返回归一后的条目。"""
    norm = _valid({"amount": amount, "currency": currency, "period": period})
    if norm is None: raise ValueError("预算金额必须是非负数")
    data = _read_file(); data[str(engine)] = norm; _write(data); return norm
def unset_budget(engine: str) -> bool:
    """删除一条预算；返回是否真的删了。"""
    data = _read_file()
    if engine not in data: return False
    data.pop(engine, None); _write(data); return True
