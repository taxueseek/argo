#!/usr/bin/env python3
"""local-seek 评估体系：检查式回归测试。"""
import argparse, subprocess, sys, time
from pathlib import Path
SEEK = Path(__file__).resolve().parent / "seek.py"
CORPUS = str(Path.home() / ".agents" / "skills")
LOCAL_SEEK = str(Path.home() / ".agents" / "skills" / "argo" / "sub-skills" / "local-seek")
EVALS = [
    {"name": "基线-markdown", "args": ["markdown", "--path", CORPUS, "--max", "3"], "expect_hit": ["SKILL.md"], "elapsed_lt": 2000},
    {"name": "基线-抓取", "args": ["抓取", "--path", CORPUS, "--max", "3"], "expect_hit": ["skill"], "elapsed_lt": 2000},
    {"name": "精确优先-数据抓取", "args": ["数据抓取", "--path", CORPUS, "--max", "3"], "expect_mode": "fast", "expect_hit": ["数据抓取"], "elapsed_lt": 2000},
    {"name": "扩展兜底-抽取清洗", "args": ["抽取清洗", "--path", CORPUS, "--max", "3"], "expect_mode": "fast+扩展", "expect_hit": ["清洗"], "elapsed_lt": 2000},
    {"name": "exact关闭-抽取清洗", "args": ["抽取清洗", "--path", CORPUS, "--exact", "--max", "3"], "expect_rc": 1, "expect_msg": "未找到匹配"},
    {"name": "空格噪音回归", "args": ["樯橹 灰飞烟灭", "--path", CORPUS, "--max", "3"], "expect_rc": 1, "expect_msg": "未找到匹配"},
    {"name": "regex回退-interface", "args": ["interface{}", "--path", CORPUS, "--max", "2"], "expect_hit": ["seek.py"], "elapsed_lt": 2000},
    {"name": "PCRE2可用-lookbehind", "args": ["(?<=x)y", "--path", CORPUS, "--max", "2"], "expect_rc": 0, "elapsed_lt": 2000},
    {"name": "outline-结构", "args": ["--outline", str(SEEK)], "expect_msg": "结构"},
    {"name": "lines-按行读取", "args": ["--lines", "100-105", str(SEEK)], "expect_msg": "第 100-105 行"},
    {"name": "结构-裸except", "args": ["裸except", "--structural", "--path", CORPUS, "--max", "3"], "expect_hit": [".py"], "expect_mode": "structural"},
    {"name": "结构-空catch", "args": ["empty-catch", "--structural", "--path", CORPUS, "--max", "3"], "expect_hit": [".js"], "expect_mode": "structural"},
    {"name": "结构-函数定义", "args": ["function-def", "--structural", "--path", LOCAL_SEEK, "--max", "3"], "expect_hit": ["seek.py"], "expect_mode": "structural"},
    {"name": "结构-未知语义", "args": ["不存在语义", "--structural", "--path", CORPUS, "--max", "3"], "expect_rc": 1, "expect_msg": "未知结构查询"},
    {"name": "结构-后端标注", "args": ["裸except", "--structural", "--path", CORPUS, "--max", "3"], "expect_any_msg": ["astgrep-structural", "rg-structural"]},
    {"name": "git-log", "args": ["--git-log", str(SEEK)], "expect_msg": "最近"},
    {"name": "git-blame", "args": ["--git-blame", "1", str(SEEK)], "expect_msg": "第 1 行"},
    {"name": "git-无提交历史", "args": ["--git-log", str(Path.home() / ".taxue" / "whisper.md")], "expect_msg": "无提交历史"},
    {"name": "count-分布", "args": ["html", "--path", CORPUS, "--count", "--max", "3"], "expect_msg": "命中"},
    {"name": "doc场景含md", "args": ["结构", "--scope", "doc", "--path", LOCAL_SEEK, "--max", "3"], "expect_rc": 0, "expect_hit": [".md"]},
    {"name": "无命中提示", "args": ["樯橹灰飞烟灭", "--path", CORPUS, "--max", "3"], "expect_rc": 1, "expect_msg": "未找到匹配"},
]
def run_one(ev):
    cmd = [sys.executable, str(SEEK), "--exclude", "eval_seek.py", "--exclude", "tests/"] + ev["args"]; start = time.time()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return ev["name"], ["超时 60s"], 60000, -1
    elapsed = int((time.time() - start) * 1000); out = proc.stdout; fails = []
    if "expect_rc" in ev and proc.returncode != ev["expect_rc"]: fails.append(f"rc={proc.returncode} 应为 {ev['expect_rc']}")
    for frag in ev.get("expect_hit", []):
        if frag not in out: fails.append(f"缺少命中「{frag}」")
    for frag in ev.get("expect_no_hit", []):
        if frag in out: fails.append(f"不应命中「{frag}」")
    if "expect_mode" in ev and f"模式 {ev['expect_mode']}" not in out: fails.append(f"模式非「{ev['expect_mode']}」")
    if "expect_msg" in ev and ev["expect_msg"] not in out: fails.append(f"缺少提示「{ev['expect_msg']}」")
    if "expect_any_msg" in ev and not any(m in out for m in ev["expect_any_msg"]): fails.append(f"缺少任一标注「{' 或 '.join(ev['expect_any_msg'])}」")
    if "elapsed_lt" in ev and elapsed > ev["elapsed_lt"]: fails.append(f"耗时 {elapsed}ms 超限 {ev['elapsed_lt']}ms")
    return ev["name"], fails, elapsed, proc.returncode
def main():
    ap = argparse.ArgumentParser(prog="eval_seek", description="local-seek 回归评估"); ap.add_argument("--filter", default="", help="只跑名称含此关键字的用例"); ap.add_argument("--list", action="store_true", help="列出用例")
    args = ap.parse_args(); evals = [e for e in EVALS if args.filter in e["name"]] if args.filter else EVALS
    if args.list:
        for e in EVALS: print(f"  {e['name']}")
        return
    passed = failed = 0
    for ev in evals:
        name, fails, elapsed, rc = run_one(ev)
        if fails:
            failed += 1
            print(f"✗ {name} ({elapsed}ms): {'；'.join(fails)}")
        else:
            passed += 1; print(f"✓ {name} ({elapsed}ms)")
    print(f"\nlocal-seek eval: {passed}/{len(evals)} 通过" + ("" if not failed else f"，{failed} 失败"))
    return 0 if not failed else 1
if __name__ == "__main__": sys.exit(main())
