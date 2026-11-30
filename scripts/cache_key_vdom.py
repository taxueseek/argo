"""cache_key_vdom — 缓存键里的「引擎级垂直域」维度。

**为什么单独成文件**：`cache.py` 已到模块体积门禁上限（`tests/test_module_size_gate.py`
登记 1375 行），而这层语义又必须与缓存键的其余维度待在一起。

**为什么它必须在键里**：`--domain` / `--sub_domain` 改变的是**发给引擎的请求**，
同 query 在不同垂直域下结果集不同。此前两个开关被 argparse 接下、写进 SKILL.md
参数表，却没有任何一层读取——请求照发、结果照回，`domain` 从未到达引擎。
接上之后若不进键，「不限域」的结果会被当成「限定金融域」的答案发回去：
一个静默失效的开关会变成一个静默给错答案的开关。

**两种 domain 同名不同义，刻意不合并**：

- `domain`：**路由域**（general / stock / weather…），决定选哪些源；
- `engine_domain` / `engine_sub_domain`：**引擎入参**，改变单个引擎的请求体。

前者早就在键里；这里补的是后者。`short` 短键只用于拼 `raw`，不进 DB 列。
"""
from __future__ import annotations

import os
from typing import Any, Iterable

# kwargs 名 → 键内短名。顺序固定，保证键的构造是确定性的。
_VDOM_TAGS: tuple[tuple[str, str], ...] = (
    ("engine_domain", "ed"),
    ("engine_sub_domain", "esd"),
)


def cache_key_vdom(vdom: dict[str, Any] | None) -> list[tuple[str, str]]:
    """把垂直域 kwargs 摊成 `[(短名, 值)]`，供缓存键拼装使用。

    未知键一律忽略（而不是透传）：`_key` 的 `**vdom` 是开放签名，
    拼键只认登记过的维度，避免调用方拼错名字时静默丢维度——那正是本模块
    要消灭的那类 bug。空值 / 非字符串 / None 都被滤掉，保证「没给」
    与「给了空串」在键上等价，不会凭空分裂出两份缓存。
    """
    if not vdom:
        return []
    out: list[tuple[str, str]] = []
    for name, tag in _VDOM_TAGS:
        val = vdom.get(name)
        if isinstance(val, str) and val:
            out.append((tag, val))
    return out


# combo 缓存键的策略指纹：域配置、外置引擎 spec、路由实现与关键路由/排序开关
# 任一变化即换键。用内容哈希替代 mtime 最大值，消除同秒保存与 cp -p/touch -r 盲区。
POLICY_STAMP_FILES: tuple[str, ...] = (
    "config.yaml",
    "scripts/route.py",
    "scripts/route_combo.py",
    "scripts/route_policy.py",
    "scripts/engine_families.py",
)

_POLICY_STAMP_ENVS: tuple[str, ...] = (
    "ARGO_RELEVANCE_BM25",
    "ARGO_RELEVANCE_V2",
    "ARGO_PAID_SEARCH",
    "ARGO_PAID_HEDGE_DEFER",
    "ARGO_GENERAL_FALLBACK_LEAD",
    "ARGO_GENERAL_FALLBACK_LEGACY",
    "ARGO_GENERAL_FALLBACK_STATIC",
)


def combo_policy_stamp(root: str | None = None) -> str:
    """策略内容指纹（12 位 sha256）；取不到任何文件时返回空串=不加该维度。"""
    import hashlib
    base = root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    h = hashlib.sha256()
    hit = False
    for rel in POLICY_STAMP_FILES:
        p = os.path.join(base, rel)
        try:
            st = os.stat(p)
            with open(p, "rb") as f:
                h.update(f"{rel}:{st.st_mtime_ns}\0".encode("utf-8"))
                h.update(f.read())
                h.update(b"\0")
            hit = True
        except OSError:
            continue
    specs_dir = os.path.join(base, "engines", "specs")
    try:
        for name in sorted(os.listdir(specs_dir)):
            if not name.endswith(".yaml"):
                continue
            p = os.path.join(specs_dir, name)
            try:
                st = os.stat(p)
                h.update(f"spec:{name}:{st.st_size}:{st.st_mtime_ns}\0".encode("utf-8"))
                hit = True
            except OSError:
                continue
    except OSError:
        pass
    if not hit:
        return ""
    for k in _POLICY_STAMP_ENVS:
        v = os.environ.get(k, "")
        if v:
            h.update(f"{k}={v}\0".encode("utf-8"))
    return h.hexdigest()[:12]


def has_vdom(vdom: dict[str, Any] | None) -> bool:
    """是否指定了任意垂直域维度（供需要早退的调用方省一次拼键）。"""
    return bool(cache_key_vdom(vdom))


def vdom_of(iterable: Iterable[tuple[str, str]]) -> dict[str, str]:
    """`cache_key_vdom` 的逆（按登记顺序还原成长名 → 值）。"""
    rev = {tag: name for name, tag in _VDOM_TAGS}
    return {rev[tag]: val for tag, val in iterable if tag in rev}
