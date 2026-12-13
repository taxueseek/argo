#!/usr/bin/env python3
"""settings_page — 本地只读设置页（单文件 HTML，零依赖）+ 配置写回命令。

用法: argo settings [--out PATH] [--no-open]    # 生成只读透视页
      argo settings list                        # 纯文本透视（终端/agent）
      argo settings set <VAR>                   # 写入/覆盖（值从 stdin 读）
      argo settings unset <VAR> [<VAR>...]      # 清除（含历史裸名行）

定位（2026-11-07，issue #44 的最小兑现）：多 agent 客户端并存时各自重复填
API Key 是真实痛点，用户要的是「一份配置透视、处处可看」。本命令把配置
单一真源（config.yaml + envfile）渲染成单文件 HTML：密钥状态掩码展示、
接入片段一键复制、常用开关现值。只读——编辑走 `settings set/unset`
（env_store 唯一写路径：原子写、0600、.bak 备份、候选链合并），这里不做
写回表单、不起常驻服务、不需要鉴权（页面本身不含任何密钥明文，落在本机
state 目录，比常驻端口小一个暴露面）。

数据来源（全部现成，不新增真源）：
  - argo_paths.resolved_paths()      路径诊断（state_root / env_files）
  - engine_env.required_env_for()    各引擎密钥要求（issue #41 的痛点位）
  - engine_env.missing_env_for()     缺失判定（候选链，与 runtime 同一口径）
  - engine_env.get_env()             现值读取（掩码后只露尾 4 位）
  - engines.available_engines()      收录数 / 可路由数
输出末行恒为本地 file:// 地址——agent 对话里直接转述即可，这正是 #44
设想的「回复内容里显示设置页面地址」。
"""
from __future__ import annotations

import argparse
import html
import json
import os
import sys
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import argo_paths  # noqa: E402
import env_store  # noqa: E402
from settings_i18n import (  # noqa: E402
    _CLI_EXAMPLES, _CLI_LABELS, _GLOBAL_SERVICES_KEYS, _KNOWN_SWITCHES,
    _LANG_HTML, _OPTIONAL_BOOST_KEYS, _SUPPORTED_LANGS, _SWITCH_DESCS, _UI_STRINGS,
)

# ── 设置页语言（五语，与五语 README 同口径）──────────────────────────────
# 解析优先级：ARGO_UI_LANG 环境变量 > 状态目录 ui-lang.txt > 系统语言
# （LANG/LANGUAGE/平台 locale）> zh。历史行为是恒中文；无任何指定且系统
# 不是 C/POSIX 时按系统语言走，C/POSIX 回落 zh，故默认输出不变。
# 注意只在函数内读 env（导入期绑定 env 会被 env_binding 门禁拦截）。

def _switch_desc(s: dict[str, Any], strings: dict[str, str], lang_code: str) -> str:
    table = _SWITCH_DESCS.get(lang_code) or {}
    return table.get(s["name"], s["desc"])


def _normalize_lang(raw: str) -> str | None:
    """把 zh_CN.UTF-8 / en-US / ja_JP / ko_KR / es_ES 等归一到支持键。"""
    s = (raw or "").strip().lower().replace("-", "_")
    if not s or s in ("c", "posix"):
        return None
    primary = s.split("_", 1)[0].split(".", 1)[0]
    if primary in ("zh", "cn"):
        return "zh"
    return primary if primary in _SUPPORTED_LANGS else None


def resolve_ui_lang() -> str:
    """设置页语言：ARGO_UI_LANG > ui-lang.txt > 系统语言 > zh。"""
    env_lang = _normalize_lang(os.environ.get("ARGO_UI_LANG", ""))
    if env_lang:
        return env_lang
    try:
        lang_file = argo_paths.state_path("ui-lang.txt")
        file_lang = _normalize_lang(lang_file.read_text(encoding="utf-8").strip())
        if file_lang:
            return file_lang
    except (OSError, UnicodeDecodeError):
        pass
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        sys_lang = _normalize_lang(os.environ.get(var, ""))
        if sys_lang:
            return sys_lang
    try:
        import locale as _locale

        sys_lang = _normalize_lang(_locale.getlocale()[0] or "")
        if sys_lang:
            return sys_lang
    except (ValueError, TypeError):
        pass
    return "zh"


def _strings(lang: str) -> dict[str, str]:
    return _UI_STRINGS.get(lang) or _UI_STRINGS["zh"]




def _version() -> str:
    """与 bin/argo --version 同一来源：根 package.json 的 version。"""
    try:
        root = Path(__file__).resolve().parent.parent
        with open(root / "package.json", encoding="utf-8") as f:
            return str(json.load(f).get("version") or "unknown")
    except Exception:
        return "unknown"


def _runtime_candidates(var: str) -> list[str]:
    """与 engine_env.missing_env_for 同序：ARGO_ 推荐名优先、裸名兜底。"""
    if var.startswith("ARGO_"):
        return [var, var[len("ARGO_"):]]
    return [f"ARGO_{var}", var]


def _effective_env(key: str) -> str:
    """开关现值：走 engine_env.get_env 同一候选链（进程 env 优先，envfile 兜底）。"""
    try:
        import engine_env
        return engine_env.get_env(key) or ""
    except Exception:
        return os.environ.get(key) or ""


def collect(lang: str | None = None) -> dict[str, Any]:
    """汇总设置页数据。任何一块失败都降级为占位说明，不拖垮整页。"""
    ui_lang = lang if lang in _SUPPORTED_LANGS else resolve_ui_lang()
    data: dict[str, Any] = {
        "lang": ui_lang,
        "strings": _strings(ui_lang),
        "version": _version(),
        "generated_at": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M"),
        "paths": {},
        "engine_counts": {"total": 0, "routable": 0},
        "key_rows": [],
        "switches": [],
    }
    try:
        data["paths"] = argo_paths.resolved_paths()
    except Exception as e:
        data["paths"] = {"error": f"路径诊断不可用：{type(e).__name__}"}

    try:
        from engines import available_engines
        names = available_engines()
        routable = available_engines(routable_only=True)
        data["engine_counts"] = {"total": len(names),
                                 "routable": len(routable)}
    except Exception:
        names = []

    # 密钥状态收集：覆盖全局核心服务、商业数据引擎、可选增强源
    try:
        from engines import get_engine_spec
        from engine_env import (required_env_for, missing_env_for, get_env,
                                PLACEHOLDER_ALIASES)

        # 1. 核心全局与管线服务
        for s_id, s_label, s_vars in _GLOBAL_SERVICES_KEYS:
            env_items = []
            for var in s_vars:
                val = get_env(var)
                env_items.append({
                    "name": var,
                    "status": env_store.mask(val) if val else "缺失",
                })
            data["key_rows"].append({
                "engine": s_id,
                "label": s_label,
                "kind": "service",
                "envs": env_items,
            })

        # 2. 商业与声明 required_env 的引擎
        for name in names:
            spec = get_engine_spec(name) or {}
            try:
                reqs = required_env_for(name, spec)
            except Exception:
                reqs = spec.get("required_env") or []
            if not reqs:
                continue
            try:
                missing = set(missing_env_for(name, spec))
            except Exception:
                missing = set(reqs)
            data["key_rows"].append({
                "engine": name,
                "label": spec.get("label") or name,
                "kind": "engine",
                "envs": [{"name": r,
                          "status": (env_store.mask(
                              get_env(PLACEHOLDER_ALIASES.get(r) or _runtime_candidates(r))
                              or "")
                                     if r not in missing else "缺失")}
                         for r in reqs],
            })

        # 3. 可选增强源
        for o_id, o_label, o_vars in _OPTIONAL_BOOST_KEYS:
            env_items = []
            for var in o_vars:
                val = get_env(var)
                env_items.append({
                    "name": var,
                    "status": env_store.mask(val) if val else "未配置(可选)",
                })
            data["key_rows"].append({
                "engine": o_id,
                "label": o_label,
                "kind": "optional",
                "envs": env_items,
            })
    except Exception:
        pass

    data["switches"] = [
        {"name": name, "desc": desc,
         "value": _effective_env(name) or "__DEFAULT__"}
        for name, desc in _KNOWN_SWITCHES
    ]
    try:
        data["mcp_launcher"] = str(
            Path(__file__).resolve().parent / "mcp_launch.sh")
    except Exception:
        data["mcp_launcher"] = "scripts/mcp_launch.sh"
    return data


# 两版页面（只读 / 编辑表单）共用的样式：单文件自包含，不引外部资源
_CSS = """
 body{font-family:-apple-system,'PingFang SC','Microsoft YaHei',sans-serif;
      max-width:860px;margin:24px auto;padding:0 16px;color:#1f2328;line-height:1.6}
 h1{font-size:20px} h2{font-size:16px;margin-top:28px;
   border-bottom:1px solid #d0d7de;padding-bottom:4px}
 table{border-collapse:collapse;width:100%;font-size:13px}
 td,th{border:1px solid #d0d7de;padding:5px 8px;text-align:left;
       vertical-align:top}
 code{background:#f6f8fa;padding:1px 5px;border-radius:4px;font-size:12px}
 .muted{color:#656d76;font-size:12px}
 .btn{font-size:12px;padding:2px 10px;cursor:pointer}
 .ok{color:#1a7f37} .miss{color:#cf222e}
 input[type=text],input[type=password]{font-size:13px;padding:3px 6px;
   border:1px solid #d0d7de;border-radius:4px;width:220px}
"""


def _status_text(status: str, strings: dict[str, str]) -> str:
    """状态文案本地化：collect 产出的三类中文状态在此翻译。"""
    if status == "缺失":
        return strings.get("missing", status)
    if status == "未配置(可选)":
        return strings.get("unconfigured_opt", status)
    if status == "__DEFAULT__":
        return strings.get("default_val", status)
    return status


def render_html(data: dict[str, Any]) -> str:
    """渲染单文件 HTML。所有动态值经 html.escape；本函数是唯一的拼接口。"""
    strings = data.get("strings") or _strings(data.get("lang") or resolve_ui_lang())
    lang_code = data.get("lang") or "zh"
    e = html.escape
    key_rows = "".join(
        "<tr><td>{eng}</td><td>{envs}</td></tr>".format(
            eng=e(r["engine"]),
            envs="、".join(
                f"<code>{e(v['name'])}</code> {e(_status_text(v['status'], strings))}"
                for v in r["envs"]))
        for r in data.get("key_rows", []))
    if not key_rows:
        key_rows = f'<tr><td colspan="2">{e(strings["no_registry"])}</td></tr>'

    switches = "".join(
        f"<tr><td><code>{e(s['name'])}</code></td>"
        f"<td>{e(_switch_desc(s, strings, lang_code))}</td><td>{e(_status_text(s['value'], strings))}</td></tr>"
        for s in data.get("switches", []))

    mcp_json = json.dumps({
        "mcpServers": {"argo": {
            "command": data.get("mcp_launcher", "scripts/mcp_launch.sh"),
            "args": [],
            "env": {"PYTHONIOENCODING": "utf-8"},
        }}}, ensure_ascii=False, indent=2)
    _cli_labels = _CLI_LABELS.get(lang_code) or {}
    cli_rows = "".join(
        f"<tr><td>{e(_cli_labels.get(label, label))}</td><td><code>{e(cmd)}</code></td></tr>"
        for label, cmd in _CLI_EXAMPLES)

    paths = data.get("paths") or {}
    path_rows = "".join(
        f"<tr><td><code>{e(k)}</code></td><td>{e(v)}</td></tr>"
        for k, v in sorted(paths.items()))

    return f"""<!DOCTYPE html>
<html lang="{_LANG_HTML.get(lang_code, 'zh-CN')}"><head><meta charset="utf-8">
<title>Argo {e(strings['settings'])} · {e(data.get('version', ''))}</title>
<style>{_CSS}</style></head><body>
<h1>Argo {e(strings['settings'])} <span class="muted">v{e(data.get('version', ''))} · {e(strings['readonly'])} ·
{e(strings['generated_at'])} {e(data.get('generated_at', ''))}</span></h1>
<p class="muted">{e(strings['intro'].format(cmd='argo settings'))}</p>

<h2>{e(strings['counts_title'])}</h2>
<p>{strings['counts'].format(total=data.get('engine_counts', {}).get('total', 0), routable=data.get('engine_counts', {}).get('routable', 0))}</p>

<h2>{e(strings['paths_title'])}</h2>
<table>{path_rows}</table>

<h2>{e(strings['keys_title'])}</h2>
<table><tr><th>{e(strings['col_engine'])}</th><th>{e(strings['col_env'])}</th></tr>{key_rows}</table>

<h2>{e(strings['integr_title'])}</h2>
<p><button class="btn" onclick="cp(this)">{e(strings['copy_mcp'])}</button></p>
<pre id="mcpjson" style="display:none">{e(mcp_json)}</pre>
<table><tr><th>{e(strings['col_purpose'])}</th><th>{e(strings['col_command'])}</th></tr>{cli_rows}</table>
<p class="muted">{e(strings['integr_note'].format(launcher='mcp_launch.sh'))}</p>

<h2>{e(strings['switches_title'])}</h2>
<table><tr><th>{e(strings['col_var'])}</th><th>{e(strings['col_desc'])}</th><th>{e(strings['col_value'])}</th></tr>{switches}</table>

<script>
function cp(btn){{
  var t=document.getElementById('mcpjson').textContent;
  (navigator.clipboard?navigator.clipboard.writeText(t):Promise.reject())
   .then(function(){{btn.textContent={strings['copied']!r};}})
   .catch(function(){{window.prompt({strings['manual_copy']!r},t);}});
  setTimeout(function(){{btn.textContent={strings['copy_mcp']!r};}},1500);
}}
</script>
</body></html>"""


def render_edit_html(data: dict[str, Any]) -> str:
    """渲染编辑表单页（--edit）。与只读页同一份数据，唯一区别：密钥行变成
    「掩码现值 + 新值输入 + 清除勾选」，页内导出变更 JSON 交给
    `argo settings apply` 写回——写回通道仍只有 env_store 一条，页面自身
    无服务、无鉴权、不携带任何现值明文。"""
    strings = data.get("strings") or _strings(data.get("lang") or resolve_ui_lang())
    lang_code = data.get("lang") or "zh"
    e = html.escape
    form_rows = "".join(
        "<tr><td>{eng}</td><td><code>{var}</code> {st}</td>"
        "<td><input type=\"password\" data-env=\"{var}\" "
        "placeholder=\"{ph}\"></td>"
        "<td>{unset_box}</td></tr>".format(
            eng=e(r["engine"]),
            var=e(v["name"]), st=e(_status_text(v["status"], strings)),
            ph=e(strings["placeholder_keep"]),
            unset_box=(f'<label><input type="checkbox" data-unset="{e(v["name"])}">'
                       f"{e(strings['clear'])}</label>" if ("已配置" in v["status"] or v["status"] not in (strings.get("missing", "缺失"), "缺失")) else ""))
        for r in data.get("key_rows", []) for v in r["envs"])
    if not form_rows:
        form_rows = f'<tr><td colspan="4">{e(strings["no_registry"])}</td></tr>'

    # 自定义新增变量行：不在 required_env 清单里的键也能加（预留 3 行）
    new_rows = "".join(
        f'<tr><td>{e(strings["new_var"])}</td>'
        f'<td><input type="text" data-newname placeholder="{e(strings["ph_name"])}"></td>'
        f'<td><input type="password" data-newvalue placeholder="{e(strings["ph_value"])}"></td>'
        f'<td></td></tr>'
        for _ in range(3))

    return f"""<!DOCTYPE html>
<html lang="{_LANG_HTML.get(lang_code, 'zh-CN')}"><head><meta charset="utf-8">
<title>Argo {e(strings['settings'])} · {e(strings['edit'])} · {e(data.get('version', ''))}</title>
<style>{_CSS}</style></head><body>
<h1>Argo {e(strings['settings'])} · {e(strings['edit'])} <span class="muted">v{e(data.get('version', ''))} ·
{e(strings['generated_at'])} {e(data.get('generated_at', ''))}</span></h1>
<p class="muted">{e(strings['edit_intro'].format(apply='argo settings apply'))}</p>

<h2>{e(strings['edit_keys_title'])}</h2>
<table>
<tr><th>{e(strings['col_engine'])}</th><th>{e(strings['col_var'])}</th><th>{e(strings['col_new'])}</th><th>{e(strings['col_clear'])}</th></tr>
{form_rows}
</table>

<h2>{e(strings['custom_title'])}</h2>
<table>
<tr><th>{e(strings['col_action'])}</th><th>{e(strings['col_name'])}</th><th>{e(strings['col_value2'])}</th><th></th></tr>
{new_rows}
</table>

<p><button class="btn" onclick="exportChanges()">{e(strings['export_btn'])}</button>
<span class="muted" id="summary"></span></p>

<script>
function exportChanges(){{
  var out = {{sets: {{}}, unsets: []}}, n = 0;
  document.querySelectorAll('[data-env]').forEach(function(inp){{
    if (inp.value) {{ out.sets[inp.dataset.env] = inp.value; n++; }}
  }});
  document.querySelectorAll('[data-unset]').forEach(function(cb){{
    if (cb.checked) {{ out.unsets.push(cb.dataset.unset); n++; }}
  }});
  var names = document.querySelectorAll('[data-newname]');
  var vals = document.querySelectorAll('[data-newvalue]');
  names.forEach(function(nameInp, i){{
    var name = nameInp.value.trim(), val = vals[i] ? vals[i].value : '';
    if (name && val) {{ out.sets[name] = val; n++; }}
  }});
  if (!n) {{ document.getElementById('summary').textContent =
    {strings['no_changes']!r}; return; }}
  var s = JSON.stringify(out, null, 2);
  var blob = new Blob([s], {{type: 'application/json'}});
  var a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'argo-settings-changes.json';
  a.click();
  document.getElementById('summary').textContent =
    {strings['exported'].replace('{n}', '')!r} + n + {strings['exported'].split('{n}')[1]!r};
  window.prompt({strings['export_prompt']!r}, s);
}}
</script>
</body></html>"""


def _run_page(args) -> int:
    """默认行为：生成设置页（--edit 为编辑表单版，其余只读透视）。"""
    data = collect(lang=getattr(args, "lang", None))
    page = render_edit_html(data) if args.edit else render_html(data)

    if args.out:
        out_path = Path(args.out).expanduser()
    else:
        out_path = Path(argo_paths.state_path(
            "settings-edit.html" if args.edit else "settings.html"))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    argo_paths.atomic_write_text(out_path, page)

    page_url = out_path.resolve().as_uri()
    if not args.no_open:
        try:
            webbrowser.open(page_url)
        except Exception:
            pass  # 无桌面环境的场景：路径照常打印，agent 可转述
    print(f"设置页已生成：{page_url}")
    if args.edit:
        print("填完点「导出变更 JSON」，然后执行 argo settings apply <文件> 写回。")
    else:
        print("多客户端共享同一份配置；修改请用 argo settings set/unset。")
    return 0


def _run_list() -> int:
    """纯文本透视（与设置页同一份 collect 数据，给终端与 agent 用）。"""
    data = collect()
    counts = data.get("engine_counts", {})
    print(f"Argo v{data.get('version', '?')} · "
          f"引擎收录 {counts.get('total', 0)} · 可路由 {counts.get('routable', 0)}")
    env_in_use = (data.get("paths") or {}).get("env_file_in_use")
    if env_in_use:
        print(f"密钥文件：{env_in_use}")

    services = [r for r in data.get("key_rows", []) if r.get("kind") == "service"]
    engines = [r for r in data.get("key_rows", []) if r.get("kind") == "engine"]
    optionals = [r for r in data.get("key_rows", []) if r.get("kind") == "optional"]

    if services:
        print("\n[核心与管线服务凭据]")
        for r in services:
            envs = "、".join(f"{v['name']} {v['status']}" for v in r["envs"])
            desc = f" ({r['label']})" if r.get("label") else ""
            print(f"  {r['engine']}{desc}: {envs}")

    if engines:
        print("\n[商业搜索与数据源密钥]")
        for r in engines:
            envs = "、".join(f"{v['name']} {v['status']}" for v in r["envs"])
            print(f"  {r['engine']}: {envs}")

    if optionals:
        print("\n[可选增强源凭据 (免 Key 可用，配置后提权)]")
        for r in optionals:
            envs = "、".join(f"{v['name']} {v['status']}" for v in r["envs"])
            desc = f" ({r['label']})" if r.get("label") else ""
            print(f"  {r['engine']}{desc}: {envs}")

    print("\n[常用功能开关]")
    for s in data.get("switches", []):
        print(f"  [{s['name']}] {s['value']} — {s['desc']}")
    print("\n修改：echo <值> | argo settings set <变量名>；"
          "清除：argo settings unset <变量名>。")
    return 0


def _read_secret(prompt: str) -> str:
    """值只从 stdin 进来：tty 用 getpass 不回显，管道或内存流直接读一行。
    值不进 argv——进程列表与 shell history 都不会留痕。"""
    from cli_io import stdin_is_memory_stream, stdin_is_piped
    if stdin_is_piped() or stdin_is_memory_stream():
        return sys.stdin.readline().rstrip("\r\n").strip()
    import getpass
    return getpass.getpass(prompt).strip()


def _run_set(args) -> int:
    try:
        value = _read_secret(f"请输入 {args.key} 的值（输入不回显）: ")
        report = env_store.apply_changes(sets={args.key: value})
    except env_store.EnvStoreError as e:
        print(f"settings set 失败：{e}", file=sys.stderr)
        return 1
    print(env_store.format_report(report))
    try:
        from engine_env import get_env
        print(f"现值：{env_store.mask(get_env(args.key) or '')}")
    except Exception:
        pass  # 回读失败不影响写回本身
    print("已生效：下一次调用即读到新值（envfile 热读，无需重启）。")
    return 0


def _run_unset(args) -> int:
    try:
        report = env_store.apply_changes(unsets=list(args.keys))
    except env_store.EnvStoreError as e:
        print(f"settings unset 失败：{e}", file=sys.stderr)
        return 1
    print(env_store.format_report(report))
    return 0


def _run_apply(args) -> int:
    """方案 B 写回口：读编辑页导出的变更 JSON（或 stdin 的 "-"）。"""
    try:
        if args.file == "-":
            raw = sys.stdin.read()
        else:
            raw = Path(args.file).expanduser().read_text(encoding="utf-8")
        changes = json.loads(raw)
        if not isinstance(changes, dict):
            raise env_store.EnvStoreError("JSON 顶层必须是对象")
        sets = changes.get("sets") or {}
        unsets = changes.get("unsets") or []
        if not isinstance(sets, dict) or not isinstance(unsets, list):
            raise env_store.EnvStoreError(
                '形状必须是 {"sets": {变量: 值}, "unsets": [变量]}')
        if len(sets) > 200 or len(unsets) > 200:
            raise env_store.EnvStoreError("变更条数超上限（200）")
        for k, v in sets.items():
            if not isinstance(k, str) or not isinstance(v, str):
                raise env_store.EnvStoreError(
                    f"sets 的键与值都必须是字符串：{k!r}")
        report = env_store.apply_changes(sets=sets, unsets=[str(u) for u in unsets])
    except (env_store.EnvStoreError, json.JSONDecodeError) as e:
        print(f"settings apply 失败：{e}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"settings apply 失败：读不到 {args.file}：{e}", file=sys.stderr)
        return 1
    print(env_store.format_report(report))
    if args.file != "-":
        print("提醒：变更 JSON 含新值明文，确认生效后请删除该文件。")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="本地只读设置页与配置写回（单文件 HTML，掩码展示密钥状态）")
    ap.add_argument("--out", default=None,
                    help="输出路径（默认 <state>/settings.html）")
    ap.add_argument("--no-open", action="store_true",
                    help="只生成不打开浏览器")
    ap.add_argument("--edit", action="store_true",
                    help="生成编辑表单页（导出变更 JSON 后用 apply 写回）")
    ap.add_argument("--lang", default=None, choices=list(_SUPPORTED_LANGS),
                    help="设置页语言（zh/en/ja/ko/es；缺省按 ARGO_UI_LANG / "
                         "ui-lang.txt / 系统语言解析）")
    sub = ap.add_subparsers(dest="cmd")

    sub.add_parser("list", help="纯文本透视：密钥状态 + 开关现值（不生成页面）")
    p_set = sub.add_parser("set", help="写入/覆盖一个环境变量（值从 stdin 读，"
                                        "不进 argv/history）")
    p_set.add_argument("key", help="变量名，如 ARGO_BOCHA_API_KEY")
    p_unset = sub.add_parser("unset", help="清除一个或多个环境变量（含历史裸名行）")
    p_unset.add_argument("keys", nargs="+", help="变量名列表")
    p_apply = sub.add_parser("apply", help="应用编辑页导出的变更 JSON（\"-\" 读 stdin）")
    p_apply.add_argument("file", help="变更 JSON 路径，或 - 表示 stdin")
    args = ap.parse_args()

    if args.cmd == "list":
        return _run_list()
    if args.cmd == "set":
        return _run_set(args)
    if args.cmd == "unset":
        return _run_unset(args)
    if args.cmd == "apply":
        return _run_apply(args)
    return _run_page(args)


if __name__ == "__main__":
    sys.exit(main())
