#!/usr/bin/env python3
"""test_dsh_plugin_env_gate.py — DSH 插件 argoEnv 白名单与 argo 源码的对拍门禁。

packages/dsh-plugin/dsh/specs.js 的 ARGO_ENV_SPECS 是「面板可露出的 argo
环境变量开关」白名单：apply 期对白名单外的名字 loud fail。本测试保证白名单
里每个名字都在 argo 源码（scripts/ 与 bin/）有真实读取点——拼错或抄了个
不存在的名字，此处必须红，而不是等用户在面板上配了不生效。

反向（argo 新增了环境变量但面板没露出）不设失败： curated 是渐进过程，
新增开关要不要进面板是产品决策；这里只把增量打印出来，提醒同步。
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN_SPECS = ROOT / "packages" / "dsh-plugin" / "dsh" / "specs.js"


def _plugin_allowlist() -> set[str]:
    src = PLUGIN_SPECS.read_text(encoding="utf-8")
    m = re.search(r"export const ARGO_ENV_SPECS = Object\.freeze\(\[(.*?)\n\]\)", src, re.S)
    assert m, "specs.js 缺少 ARGO_ENV_SPECS 导出"
    return set(re.findall(r"name: '(ARGO_[A-Z0-9_]+)'", m.group(1)))


def _argo_source_env_names() -> set[str]:
    names: set[str] = set()
    for base in (ROOT / "scripts", ROOT / "bin"):
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            if path.suffix not in (".py", ".js") or "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            names.update(re.findall(r"ARGO_[A-Z][A-Z0-9_]*", text))
    return names


def test_allowlist_names_exist_in_argo_source():
    allowlist = _plugin_allowlist()
    assert allowlist, "白名单解析为空：正则或导出形状变了？"
    source_names = _argo_source_env_names()
    phantom = sorted(allowlist - source_names)
    assert not phantom, (
        f"白名单里的名字在 argo 源码没有读取点（拼错或已删除）: {phantom}"
    )


def test_allowlist_delta_is_reported(capsys):
    """argo 源码里有、白名单没有的增量只打印不失败（curated 是渐进过程）。

    这条只报增量、不设断言，是给人看的观察值。此前用 ``capsys.disabled()``
    绕过捕获，每次全量 pytest 都往 stdout 插 2547 字符 / 110 个名字，把进度条
    劈成两截（实测 argo-fulltest-2313.log）；其中 11 个还是源码正则扫出的前缀
    碎片（ARGO_FETCH_ / ARGO_QUOTA_ 之类），诊断本身也不准。交给 pytest 正常
    捕获：需要观察时 ``-s`` 即可看到，日常不再污染进度输出。
    """
    allowlist = _plugin_allowlist()
    delta = sorted(_argo_source_env_names() - allowlist)
    print(f"[argoEnv] allowlist={len(allowlist)} names, "
          f"argo-source-only={len(delta)}: {delta}")


def test_readme_stated_allowlist_count_matches_code():
    """README 里写死的「白名单 N 个」必须等于 ARGO_ENV_SPECS 的实际条数。

    why（2026-10-21）：`paid` 分组的两个开关（ARGO_PAID_SEARCH、
    ARGO_BUDGET_DEEPSEEK_SEARCH）随付费预算功能加进白名单后，README 两处
    「28 个」没跟着改，而文档数字此前**没有任何门禁**——上面两条测试只核对
    「名单里的名字在 argo 源码有读取点」，核对不到「文档说的条数对不对」。
    于是 28 一路飘着，直到有人按文档找「预算」找不到入口。

    只做数字对拍，不做文案审校：数字是可判定的，措辞不是。分组名、说明
    文案仍然靠 review。
    """
    count = len(_plugin_allowlist())
    readme = (ROOT / "packages" / "dsh-plugin" / "README.md").read_text(encoding="utf-8")
    stated = set(re.findall(r"白名单\s*(\d+)\s*个", readme))
    assert stated, "README 里没有「白名单 N 个」的表述：门禁失去锚点，请恢复该措辞"
    wrong = sorted(n for n in stated if int(n) != count)
    assert not wrong, (
        f"README 写「白名单 {','.join(wrong)} 个」，实际 ARGO_ENV_SPECS 有 {count} 个。"
        f" 增删开关时请同步 README（两处：设置界面的「引擎」分区、argoEnv 说明）"
    )


def test_five_language_readmes_switch_count_matches_code():
    """5 语根 README 里写的 DSH 行为开关白名单计数必须等于 ARGO_ENV_SPECS 实际条数。"""
    count = len(_plugin_allowlist())
    patterns = {
        "README.md": [
            r"curated allowlist of (\d+)",
            r"(\d+)\s+behaviour switches",
        ],
        "README.zh.md": [
            r"curated 白名单\s*(\d+)\s*个",
            r"(\d+)\s*个行为开关",
        ],
        "README.es.md": [
            r"lista curada de (\d+)",
            r"(\d+)\s+interruptores de comportamiento",
        ],
        "README.ja.md": [
            r"ホワイトリスト\s*(\d+)\s*個",
            r"(\d+)\s*個の挙動スイッチ",
        ],
        "README.ko.md": [
            r"허용 목록\s*(\d+)개",
            r"(\d+)개\s*동작 스위치",
        ],
    }
    drift: list[str] = []
    for rel, pats in patterns.items():
        text = (ROOT / rel).read_text(encoding="utf-8")
        matched = 0
        for pat in pats:
            for val in re.findall(pat, text):
                matched += 1
                if int(val) != count:
                    drift.append(f"{rel}: 写 {val}，实际 ARGO_ENV_SPECS={count}（/{pat}/）")
        assert matched > 0, f"{rel} 缺少行为开关计数锚点，请核对"
    assert not drift, "5 语 README 行为开关计数与 ARGO_ENV_SPECS 不一致：\n  " + "\n  ".join(drift)


def test_dsh_compat_metadata_covers_listed_releases():
    """DSH 运行时契约：engines.dsh 与 compatibility 同源，覆盖所有登记 release。"""
    import json
    pkg = json.loads((ROOT / "packages" / "dsh-plugin" / "package.json").read_text(encoding="utf-8"))
    compat = pkg["dsh"]["compatibility"]
    range_str = compat["dsh"]
    releases = compat["dshReleases"]
    assert pkg["engines"].get("dsh") == range_str, "engines.dsh 必须与 dsh.compatibility.dsh 一致（DSH 0.3 运行时只认 engines.dsh/peer）"
    assert releases.get("0.3.0-rc.2") == "compatible", "已验证版本 0.3.0-rc.2 未登记"
    assert releases.get("0.3.0-rc.3") == "compatible", "已验证版本 0.3.0-rc.3 未登记"
    assert releases.get("0.3.0-rc.4") == "compatible", "最新验证版本 0.3.0-rc.4 未登记"
    tokens = [tok.strip() for tok in range_str.split("||") if tok.strip()]
    for rel in releases:
        base = rel.split("-")[0]
        short = ".".join(base.split(".")[:2])
        assert any(tok.startswith("^" + base) or tok.startswith("^" + short) for tok in tokens), (
            f"dshReleases 登记了 {rel}，但 compatibility 范围没有覆盖它: {range_str}"
        )
    readme = (ROOT / "packages" / "dsh-plugin" / "README.md").read_text(encoding="utf-8")
    assert "0.3.0-rc.2" in readme, "插件 README 兼容对照表未登记 0.3.0-rc.2"
    assert "0.3.0-rc.3" in readme, "插件 README 兼容对照表未登记 0.3.0-rc.3"
    assert "0.3.0-rc.4" in readme, "插件 README 兼容对照表未登记 0.3.0-rc.4"


def test_allowlist_exposes_mcp_tools_and_host_contract():
    """ARGO_MCP_TOOLS 进白名单；工具声明 host=independent + isConcurrencySafe。"""
    assert "ARGO_MCP_TOOLS" in _plugin_allowlist(), "ARGO_MCP_TOOLS 未进面板白名单（profile 配置会被忽略并告警）"
    runner = (ROOT / "packages" / "dsh-plugin" / "dsh" / "runner.js").read_text(encoding="utf-8")
    wide = (ROOT / "packages" / "dsh-plugin" / "dsh" / "wide-research.js").read_text(encoding="utf-8")
    for name, src in (("runner.js", runner), ("wide-research.js", wide)):
        assert "host: 'independent'" in src, f"{name} 缺 host: 'independent'（PTC/远程执行主机会报 HOST_UNSUPPORTED）"
        assert "isConcurrencySafe" in src, f"{name} 缺 isConcurrencySafe（并行工具调用会被串行化）"
