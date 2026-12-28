#!/usr/bin/env python3
"""effect_policy.py — 代数沙箱策略：执行前把规则挂在效果上（default-deny / fail-closed / 错误不可吞）。

对应《Introduction to Algebraic Agent》Algebraic Sandbox 的 4 个正交原语：
  :preset          read-only | staged | workspace
  :allowed-roots   域名/路径白名单 —— 由 url_safety / robots_guard 承担
  :deny-paths      黑名单 —— 由 url_safety / secret_guard 承担
  :allow-effects   允许的效果集 —— 本模块（唯一真源）

三条硬规则：
  1. default-deny：未在 allow-effects 里的效果一律拒绝；
  2. fail-closed：未知预设 / 未知效果 → 拒绝（不是放行）；
  3. 错误不可吞：EffectDenied 继承 BaseException —— 任何 except Exception 都吞不掉它
     （与 asyncio.CancelledError 同款设计；对应文章「cannot swallow sandbox error」）。

预设（默认 staged，与 Argo 现状逐位一致）：
  read-only   只允许 :pure :read-net
  staged      + :paid :write-local（写本地状态，不落外部世界）—— 默认
  workspace   + :world（仍需 recompute 自己的 --allow-exec 二次授权）

环境变量：
  ARGO_EFFECT_PRESET=read-only|staged|workspace
  ARGO_EFFECT_ALLOW=paid,world   追加允许
  ARGO_EFFECT_DENY=paid          显式拒绝（优先级高于 ALLOW）
"""
from __future__ import annotations

import os

from effect_stamp import EFFECTS, normalize_effect

PRESETS: dict[str, frozenset[str]] = {
    "read-only": frozenset({"pure", "read-net"}),
    "staged": frozenset({"pure", "read-net", "paid", "write-local"}),
    "workspace": frozenset({"pure", "read-net", "paid", "write-local", "world"}),
}
DEFAULT_PRESET = "staged"
PRESET_ENV = "ARGO_EFFECT_PRESET"
ALLOW_ENV = "ARGO_EFFECT_ALLOW"
DENY_ENV = "ARGO_EFFECT_DENY"


class EffectDenied(BaseException):
    """策略拒绝（不可吞）：继承 BaseException，except Exception 抓不到它。"""

    def __init__(self, effect: str, op: str, reason: str, preset: str = "") -> None:
        self.effect = effect
        self.op = op
        self.reason = reason
        self.preset = preset
        super().__init__(f"effect-denied: {effect} @ {op} — {reason}")


class EffectPolicy:
    """一张策略表：预设名 + 允许的效果集（不可变；不用 dataclasses——search 入口的热路径禁拖重 stdlib）。"""

    __slots__ = ("preset", "allowed")

    def __init__(self, preset: str, allowed: frozenset[str]) -> None:
        object.__setattr__(self, "preset", preset)
        object.__setattr__(self, "allowed", frozenset(allowed))

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("EffectPolicy 不可变")

    def __eq__(self, other: object) -> bool:
        return isinstance(other, EffectPolicy) and (self.preset, self.allowed) == (other.preset, other.allowed)

    def __hash__(self) -> int:
        return hash((self.preset, self.allowed))

    def __repr__(self) -> str:
        return f"EffectPolicy(preset={self.preset!r}, allowed={sorted(self.allowed)!r})"

    def allows(self, effect: str) -> bool:
        return normalize_effect(effect) in self.allowed

    def with_allowed(self, *effects: str) -> "EffectPolicy":
        """显式授权：把效果加进本次策略（返回新策略，不改全局）。"""
        return EffectPolicy(self.preset, self.allowed | frozenset(normalize_effect(e) for e in effects))

    def describe(self) -> dict:
        return {
            "preset": self.preset,
            "allowed": sorted(self.allowed),
            "denied": sorted(set(EFFECTS) - self.allowed),
        }


def _env_list(name: str) -> list[str]:
    raw = os.environ.get(name, "")
    return [p.strip() for p in raw.replace(";", ",").split(",") if p.strip()]


def current_policy() -> EffectPolicy:
    """从环境变量读当前策略；未知预设/未知效果 → EffectDenied（fail-closed）。"""
    preset = (os.environ.get(PRESET_ENV) or DEFAULT_PRESET).strip().lower()
    if preset not in PRESETS:
        raise EffectDenied("<preset>", "policy",
                           f"未知预设 {preset!r}（可选：{', '.join(sorted(PRESETS))}）—— fail-closed", preset)
    allowed = set(PRESETS[preset])
    for raw in _env_list(ALLOW_ENV):
        try:
            allowed.add(normalize_effect(raw))
        except ValueError:
            raise EffectDenied(raw, "policy", "未知效果（fail-closed）", preset) from None
    for raw in _env_list(DENY_ENV):
        try:
            allowed.discard(normalize_effect(raw))
        except ValueError:
            raise EffectDenied(raw, "policy", "未知效果（fail-closed）", preset) from None
    return EffectPolicy(preset, frozenset(allowed))


def check_effect(effect: str, *, op: str, policy: EffectPolicy | None = None) -> None:
    """执行前检查效果是否被允许；不允许就抛 EffectDenied（不可吞）。"""
    pol = policy if policy is not None else current_policy()
    try:
        e = normalize_effect(effect)
    except ValueError:
        raise EffectDenied(str(effect), op, "未知效果（fail-closed）", pol.preset) from None
    if e not in pol.allowed:
        raise EffectDenied(e, op, f"预设 {pol.preset} 未允许该效果（default-deny）", pol.preset)


def effect_allowed(effect: str, *, policy: EffectPolicy | None = None) -> bool:
    """布尔版检查（只用于展示/诊断；执行路径请用 check_effect 让拒绝可见）。"""
    try:
        check_effect(effect, op="probe", policy=policy)
        return True
    except EffectDenied:
        return False

