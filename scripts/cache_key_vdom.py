"""cache_key_vdom — 缓存键里的「引擎级垂直域」维度。"""
from __future__ import annotations
import json
import os
import time
from typing import Any
_VDOM_TAGS: tuple[tuple[str, str], ...] = (("engine_domain", "ed"), ("engine_sub_domain", "esd"), ("engine_params", "ep"), ("as_of", "as_of"), ("op_sig", "op"))
def cache_key_vdom(vdom: dict[str, Any] | None) -> list[tuple[str, str]]:
    """把垂直域 kwargs 摊成 `[(短名, 值)]`，供缓存键拼装使用。"""
    if not vdom: return []
    out: list[tuple[str, str]] = []
    for name, tag in _VDOM_TAGS:
        val = vdom.get(name)
        if isinstance(val, str) and val: out.append((tag, val))
        elif isinstance(val, (dict, list)) and val:
            try: out.append((tag, json.dumps(val, sort_keys=True, ensure_ascii=False, separators=(",", ":"))))
            except (TypeError, ValueError): out.append((tag, str(val)))
    return out
POLICY_STAMP_FILES: tuple[str, ...] = ("config.yaml", "scripts/route.py", "scripts/route_combo.py", "scripts/route_policy.py", "scripts/engine_families.py")
_DEFAULT_POLICY_STAMP_FILES = POLICY_STAMP_FILES
# 路由/排序/停止判定的决策模块。新增这类模块必须同时进这里；门禁
# tests/test_plan_a_selector_algebra.py 会检查 route*.py 自动覆盖，并钉住本表。
_POLICY_STAMP_DECISION_MODULES: tuple[str, ...] = (
    "scripts/budget.py",
    "scripts/effect_policy.py",
    "scripts/effect_stamp.py",
    "scripts/engine_dispatch.py",
    "scripts/engine_policy.py",
    "scripts/engine_state_view.py",
    "scripts/general_pool.py",
    "scripts/intent_router.py",
    "scripts/loop_rerank.py",
    "scripts/paid_policy.py",
    "scripts/pipeline_stages.py",
    "scripts/plan.py",
    "scripts/query_signals.py",
    "scripts/rank_signals.py",
    "scripts/router_select.py",
    "scripts/search_entry.py",
    "scripts/search_output.py",
    "scripts/search_pipeline.py",
    "scripts/search_rank.py",
    "scripts/source_selection.py",
    "scripts/stop_control.py",
    "scripts/text_fingerprint.py",
)
_POLICY_STAMP_ENVS: tuple[str, ...] = ("ARGO_RELEVANCE_BM25", "ARGO_PAID_SEARCH", "ARGO_PAID_HEDGE_DEFER", "ARGO_GENERAL_FALLBACK_LEAD", "ARGO_ROUTER_V2", "ARGO_SELECT_UCB", "ARGO_PATTERN_SEEDS", "ARGO_ENABLE_ENGINES", "ARGO_DISABLE_ENGINES", "ARGO_EFFECT_PRESET", "ARGO_EFFECT_ALLOW", "ARGO_EFFECT_DENY")
_DEFAULT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_STAMP_TTL_S = 1.0
_stamp_memo: dict[tuple[str, tuple[str, ...]], tuple[float, str]] = {}

def policy_stamp_files(root: str | None = None) -> tuple[str, ...]:
    """策略指纹覆盖的决策文件。

    默认由生成式清单给出：``config.yaml`` + 全部 ``scripts/route*.py``
    + 登记的决策模块。这样新增路由模块不必再手改常量；测试可把
    ``POLICY_STAMP_FILES`` 换成绝对路径白名单，走原有覆盖语义。
    """
    if POLICY_STAMP_FILES is not _DEFAULT_POLICY_STAMP_FILES:
        return POLICY_STAMP_FILES
    base = root or _DEFAULT_ROOT
    files: list[str] = ["config.yaml"]
    try:
        for name in sorted(os.listdir(os.path.join(base, "scripts"))):
            if name.startswith("route") and name.endswith(".py"):
                files.append(f"scripts/{name}")
    except OSError:
        pass
    for rel in _POLICY_STAMP_DECISION_MODULES:
        if rel not in files:
            files.append(rel)
    return tuple(files)

def combo_policy_stamp(root: str | None = None) -> str:
    """策略内容指纹（12 位 sha256）；取不到任何文件时返回空串=不加该维度。"""
    base = root or _DEFAULT_ROOT
    env_sig = tuple(os.environ.get(k, "") for k in _POLICY_STAMP_ENVS)
    use_ttl = root is None and POLICY_STAMP_FILES is _DEFAULT_POLICY_STAMP_FILES
    if use_ttl:
        now = time.monotonic()
        cached = _stamp_memo.get((base, env_sig))
        if cached is not None and (now - cached[0]) < _STAMP_TTL_S:
            return cached[1]
    import hashlib
    h = hashlib.sha256(); hit = False
    for rel in policy_stamp_files(root):
        p = os.path.join(base, rel)
        try:
            st = os.stat(p)
            with open(p, "rb") as f:
                h.update(f"{rel}:{st.st_mtime_ns}\0".encode("utf-8"))
                h.update(f.read()); h.update(b"\0")
            hit = True
        except OSError:
            continue
    specs_dir = os.path.join(base, "engines", "specs")
    try:
        for name in sorted(os.listdir(specs_dir)):
            if not name.endswith(".yaml"): continue
            p = os.path.join(specs_dir, name)
            try:
                st = os.stat(p)
                h.update(f"spec:{name}:{st.st_size}:{st.st_mtime_ns}\0".encode("utf-8"))
                hit = True
            except OSError:
                continue
    except OSError:
        pass
    digest = ""
    if hit:
        for k, v in zip(_POLICY_STAMP_ENVS, env_sig):
            if v: h.update(f"{k}={v}\0".encode("utf-8"))
        digest = h.hexdigest()[:12]
    if use_ttl:
        if len(_stamp_memo) > 64:
            _stamp_memo.clear()
        _stamp_memo[(base, env_sig)] = (time.monotonic(), digest)
    return digest
