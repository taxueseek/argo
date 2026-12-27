#!/usr/bin/env python3
"""local-seek: 本地高效搜索统一入口。零第三方依赖，仅用 Python 标准库。"""
from __future__ import annotations
import argparse
import heapq
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
from seek_rank import _ZH_EN_ALIASES  # 中英工程词对齐（词源单点在 seek_rank）
CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"
DOMAINS_FILE = CONFIG_DIR / "domains.yaml"
DEFAULT_EXCLUDES = ["node_modules", ".git", ".svn", ".hg", "__pycache__", ".venv", "venv", "dist", "build", "target", ".next", ".cache", "Pods", "vendor", ".DS_Store", "*.min.js", "*.map", "*.lock", ".terraform", ".pytest_cache", ".mypy_cache", ".ruff_cache", "coverage", "htmlcov", ".idea", ".vscode", ".venv", "venv", "env", ".env", "site-packages", "node_modules/.cache"]
NOISE_TIER = [
    "repos", "repo", "third_party", "thirdparty", "vendors",
    "__tests__", "__test__", "tests", "test", "testdata", "test_data",
    "fixtures", "fixture", "__mocks__", "__snapshots__", "e2e",
    "benchmark", "benchmarks",
    "tmp", "temp", ".tmp", "tmpdir", "archive", "archives", ".trash",
    "2026-*",   # 本工作区的日期归档目录：研究产物，非源码
]
_NOISE_SET = frozenset(n for n in NOISE_TIER if not n.endswith("*"))
DOC_EXTS = {"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "md", "txt", "rtf", "html", "htm", "epub", "csv", "json", "yaml", "yml", "log"}
OFFICE_ZIP_EXTS = {"docx", "pptx", "xlsx"}
CONFIG_EXTS = {"yaml", "yml", "json", "toml", "ini", "env", "conf", "xml", "properties"}
CODE_EXTS = {"py", "js", "ts", "tsx", "jsx", "go", "rs", "java", "c", "h", "cpp", "hpp", "cs", "rb", "php", "swift", "kt", "sh", "bash", "zsh", "sql", "vue", "svelte", "lua", "r", "scala", "dart", "ex"}
REGEX_META = re.compile(r'[.*+?\[\](){}^$|\\]')
LOOKAROUND = re.compile(r'\(\?[=!<]|\\[1-9]')
CJK_RE = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+')  # 汉字扩展A/汉字/日假名/韩谚文（多语言 2-gram 扩展）
_pcre2_ok = None
def is_literal(query: str) -> bool:
    """查询是否纯字面量（无 regex 元字符），决定是否用 rg -F 固定字符串模式。"""
    return not REGEX_META.search(query)
def needs_pcre2(query: str) -> bool:
    """查询是否需要 PCRE2（look-around / 反向引用），默认引擎不支持。"""
    return bool(LOOKAROUND.search(query))
def pcre2_supported() -> bool:
    """本机 rg 是否编译了 pcre2 特性（模块级缓存，只测一次）。"""
    global _pcre2_ok
    if _pcre2_ok is None: proc = run(["rg", "--version"]); _pcre2_ok = bool(proc is not None and "+pcre2" in (proc.stdout or ""))
    return _pcre2_ok
def build_patterns(query: str, exact: bool = False):
    """构建搜索 pattern 列表。零依赖中文扩展：对长度>=3 的中文段补滑动二元组，"""
    if exact: return [query], is_literal(query)
    tokens, pos = [], 0
    for m in CJK_RE.finditer(query):
        if m.start() > pos: tokens.append(query[pos:m.start()])
        tokens.append(m.group(0)); pos = m.end()
    if pos < len(query): tokens.append(query[pos:])
    parts = []
    for t in tokens:
        if CJK_RE.fullmatch(t) and len(t) >= 3:
            parts.append(t)
            for i in range(len(t) - 1): parts.append(t[i:i + 2])
        elif t.strip():
            for word in t.strip().split():
                if word: parts.append(word)
    seen, out = set(), []
    for p in parts:
        if p not in seen: seen.add(p); out.append(p)
    return out, all(is_literal(p) for p in out)
_EXCLUDES_MEMO: tuple[int, list[str]] | None = None
def load_excludes() -> list:
    """解析 domains.yaml 的排除规则（极简段感知解析，不引入 YAML 依赖；mtime 记忆化）。"""
    global _EXCLUDES_MEMO
    try:
        mtime_ns = DOMAINS_FILE.stat().st_mtime_ns
    except OSError:
        return list(DEFAULT_EXCLUDES)
    if _EXCLUDES_MEMO is not None and _EXCLUDES_MEMO[0] == mtime_ns: return list(_EXCLUDES_MEMO[1])
    excludes = list(DEFAULT_EXCLUDES); section = None
    for raw in DOMAINS_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("exclude") and ":" in line: section = "exclude"; continue
        if line.startswith("knowledge_domains") and ":" in line: section = "knowledge"; continue
        if line.startswith(("max_results", "snippet", "doc_exts")) and ":" in line: section = None; continue
        m = re.match(r"^-\s+(.+?)\s*$", line)
        if m and section == "exclude":
            item = m.group(1).strip().strip("\"'")
            if item and item not in excludes: excludes.append(item)
    _EXCLUDES_MEMO = (mtime_ns, excludes); return list(excludes)
def run(cmd, cwd=None, timeout=30):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=cwd, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None
    except (FileNotFoundError, PermissionError, OSError):
        return None
def tool_exists(name: str) -> bool: return shutil.which(name) is not None
_RUN_DEFAULT_TIMEOUT_S = 30.0
def truncate(text: str, n: int = 120) -> str:
    text = text.strip()
    return text if len(text) <= n else text[: n - 1] + "…"
def _norm_root(root, cwd: str) -> str:
    """搜索根归一化成绝对、无冗余分隔符的字符串（纯字符串运算，零 syscall）。"""
    return os.path.normpath(root if os.path.isabs(root) else os.path.join(cwd, root))
def _is_noise_path(fp: str, root: str, root_abs: str | None = None, cwd: str | None = None) -> bool:
    """该命中是否落在噪声档目录（相对**搜索根**判定）。"""
    if cwd is None: cwd = os.getcwd()
    if root_abs is None: root_abs = _norm_root(root, cwd)
    afp = os.path.normpath(fp if os.path.isabs(fp) else os.path.join(cwd, fp))
    if afp == root_abs: return False
    prefix = root_abs + os.sep
    if afp.startswith(prefix): parts = afp[len(prefix):].split(os.sep)
    elif os.path.isabs(fp):
        parts = afp.split(os.sep)   # 绝对但不在根下：退回整条绝对路径
    else:
        parts = fp.split(os.sep)    # 相对但不在根下：退回原始相对路径
    if not parts: return False
    for p in parts[:-1]:         # 最后一段是文件名，不参与目录判定
        if p in _NOISE_SET: return True
        if p[:4].isdigit() and p[4:5] in "-_" and len(p) >= 5: return True
    return False
def _apply_noise_floor(rows, root, max_results):
    """噪声档结果排到真源之后；真源够数时直接不返回噪声档。"""
    try:
        cwd = os.getcwd()
    except OSError:
        cwd = "."
    root_abs = _norm_root(root, cwd); clean, noisy = [], []
    for r in rows: (noisy if _is_noise_path(r[0], root, root_abs, cwd) else clean).append(r)
    return (clean + noisy)[:max_results]
_ENV_FALSY = ("0", "off", "no", "false", "disable", "disabled")
_POOL_CAP_MAX = 800
def _rerank_wanted(raw_query: str, context: int, count: bool, fixed: bool) -> bool:
    """内容重排是否应该启用（只做**廉价判定**，不导入打分模块）。"""
    if (os.environ.get("ARGO_SEEK_CONTENT_RERANK", "").strip().lower() in _ENV_FALSY): return False
    return bool(fixed) and not count and context <= 0 and bool(raw_query)
def _rerank_content(rows, raw_query: str, context: int, count: bool, fixed: bool = True):
    """BM25F 相关度重排的**闸门**：条件全过才真正打分，否则原样返回。"""
    if not _rerank_wanted(raw_query, context, count, fixed): return rows
    try:
        import seek_rank
        return seek_rank.rank_rows(rows, raw_query)
    except Exception:
        return rows
_POOL_ZH_EN: dict[str, str] = {
    "\u672c\u5730": "local", "\u641c\u7d22": "search", "\u68c0\u7d22": "seek", "\u7f13\u5b58": "cache",
    "\u8def\u7531": "route", "\u6392\u5e8f": "rank", "\u91cd\u6392": "rerank", "\u566a\u58f0": "noise",
    "\u62fc\u97f3": "pinyin", "\u8bc1\u636e": "evidence", "\u6293\u53d6": "fetch", "\u7194\u65ad": "breaker",
    "\u805a\u5408": "search_engines", "\u5e76\u53d1": "concurrency", "\u9650\u6d41": "ratelimit",
    "\u8d85\u65f6": "timeout", "\u91cd\u8bd5": "retry", "\u5f02\u6b65": "async", "\u961f\u5217": "queue",
    "\u7d22\u5f15": "index", "\u5411\u91cf": "vector", "\u6743\u91cd": "weight", "\u9608\u503c": "threshold",
    "\u5ef6\u8fdf": "latency", "\u541e\u5410": "throughput", "\u6743\u9650": "permission", "\u8ba4\u8bc1": "auth",
    "\u52a0\u5bc6": "crypto", "\u89e3\u6790": "parse", "\u5e8f\u5217": "serialize", "\u8fdb\u7a0b": "process",
    "\u7ebf\u7a0b": "thread", "\u9501": "lock", "\u8c03\u5ea6": "dispatch", "\u964d\u7ea7": "fallback",
    "\u6062\u590d": "recovery", "\u53bb\u91cd": "dedup", "\u65f6\u6548": "freshness", "\u6743\u5a01": "authority",
    "\u914d\u989d": "quota", "\u95e8\u7981": "gate", "\u6570\u636e": "data", "\u5b9a\u65f6": "schedule",
    "\u7b56\u7565": "policy", "\u6307\u6807": "metrics", "\u7ec8\u7aef": "cli", "\u63a5\u53e3": "api",
    "\u6e32\u67d3": "render", "\u89c6\u9891": "video", "\u5b57\u5e55": "subtitle", "\u7ec4\u4ef6": "component",
    "\u5185\u5b58": "memory", "\u65e5\u5fd7": "log", "\u90e8\u7f72": "deploy", "\u7f51\u7edc": "network",
    "\u4ee3\u7406": "proxy", "\u6570\u636e\u5e93": "db",
}
_DEF_LINE_RE = re.compile(r"^\s*(?:(?:async|pub|export|public|private|protected|static|inline|const)\s+)*" r"(?:def|class|fn|func|struct|interface|enum|type|trait|mod)\s+[A-Za-z_]")
def _line_buf_key(item: tuple[int, str]) -> tuple[int, int, str]:
    ln, txt = item
    if _DEF_LINE_RE.match(txt): pri = 0
    elif txt.lstrip().startswith(("#", "//", "/*", "*")):
        pri = 2
    else:
        pri = 1
    return pri, ln, txt
def _select_pool(candidates, cap: int, per_file: int = 8, raw_query: str = "") -> list:
    """有界池的**按文件轮转配额 + 词覆盖度优先**选择（2026-10-07 方案甲，2026-10-30 升级）。"""
    raw_by_file: dict[str, list[tuple[int, str]]] = {}
    buf_limit = max(per_file * 4, 32); total_cands = 0
    for fp, ln, txt in candidates:
        total_cands += 1; rows = raw_by_file.setdefault(fp, [])
        if len(rows) < buf_limit: rows.append((ln, txt))
        elif buf_limit > 1:
            worst = max(rows, key=_line_buf_key)
            if _line_buf_key((ln, txt)) < _line_buf_key(worst): rows[rows.index(worst)] = (ln, txt)
    if not raw_by_file: return []
    if total_cands <= cap and all(len(v) <= per_file for v in raw_by_file.values()): return [(fp, ln, txt) for fp in sorted(raw_by_file) for ln, txt in sorted(raw_by_file[fp])]
    q_terms: list[str] = []
    if raw_query:
        pats, _ = build_patterns(raw_query, exact=False)
        for p in pats:
            pl = p.lower()
            if len(pl) >= 2 and pl not in q_terms: q_terms.append(pl)
            en = _POOL_ZH_EN.get(pl)
            if en and en not in q_terms: q_terms.append(en)
        q_terms = q_terms[:8]
    by_file: dict[str, list[tuple[int, str]]] = {}
    file_cov: dict[str, int] = {}
    for fp, rows in raw_by_file.items():
        if not q_terms:
            rows.sort()
            by_file[fp] = rows[:per_file]
            file_cov[fp] = 0; continue
        fp_low = fp.lower(); p_mask = 0
        for idx, qt in enumerate(q_terms):
            if qt in fp_low: p_mask |= 1 << idx
        f_mask = p_mask
        scored: list[tuple[int, int, int, str]] = []
        for ln, txt in rows:
            txt_low = (txt or "").lower(); l_mask = 0
            for idx, qt in enumerate(q_terms):
                if qt in txt_low: l_mask |= 1 << idx
            f_mask |= l_mask
            scored.append((-(p_mask | l_mask).bit_count(), -(l_mask & ~p_mask).bit_count(), ln, txt))
        scored.sort()
        by_file[fp] = [(ln, txt) for _, _, ln, txt in scored[:per_file]]
        file_cov[fp] = f_mask.bit_count()
    ordered_files = sorted(by_file, key=lambda fp: (-file_cov[fp], fp))
    out: list = []
    consumed: dict[str, int] = {fp: 0 for fp in by_file}
    while len(out) < cap:
        progressed = False
        for fp in ordered_files:
            i = consumed[fp]
            if i < len(by_file[fp]):
                ln, txt = by_file[fp][i]; out.append((fp, ln, txt)); consumed[fp] = i + 1; progressed = True
                if len(out) >= cap: break
        if not progressed: break
    return out
def _finish_content(candidates, raw_query, context, count, fixed, path, max_results, drop_noise):
    """内容搜索的共用收尾：有界池 → 确定性排序 → BM25F 重排 → 噪声地板。"""
    cap = max(max_results, min(max_results * 4, 400)); want_rerank = _rerank_wanted(raw_query, context, count, fixed)
    if want_rerank:
        cap = max(cap, _POOL_CAP_MAX)  # 重排开启：池子放宽，深行进得了评分视野
    out = _select_pool(candidates, cap, raw_query=raw_query if want_rerank else "")
    out.sort()  # 基准序 = (路径,行号,内容)：重排关闭时与 2026-10-06 口径逐位一致
    out = _rerank_content(out, raw_query, context, count, fixed)
    if drop_noise: return _apply_noise_floor(out, path, max_results)
    return out[:max_results]
def rg_search(patterns, path, excludes, exts, context, count, max_results, fixed, raw_query="", dots=False, drop_noise=True, timeout=None, since_ts=None, until_ts=None, symbol=False):
    timeout = _RUN_DEFAULT_TIMEOUT_S if timeout is None else timeout
    if not count and context == 0 and len(patterns) == 1:
        try:
            import seek_trigram
        except ImportError:
            seek_trigram = None
        if seek_trigram is not None and seek_trigram.query_suitable(patterns[0], fixed=fixed, dots=dots):
            trows = seek_trigram.content_candidates(patterns[0], path, exts=exts, excludes=excludes, dots=dots, fixed=fixed, symbol=symbol, since_ts=since_ts, until_ts=until_ts, truncate_fn=truncate)
            if trows is not None: return _finish_content(iter(trows), raw_query, context, count, fixed, path, max_results, drop_noise), None
    def build(fixed, drop_noise=True):
        cmd = ["rg", "--line-number", "--no-heading", "-i", "--color", "never", "--max-filesize", "4M"]
        if dots: cmd += ["--hidden", "--follow"]
        if fixed: cmd.append("-F")
        elif needs_pcre2(raw_query):
            if pcre2_supported(): cmd.append("--pcre2")
            else:
                return None, ("本机 rg 未编译 PCRE2，不支持 look-around/反向引用语法，" "请简化查询（如去掉 (?=、(?! 等结构）")
        if symbol: cmd.append("-w")
        if count: cmd.append("--count-matches")
        elif context > 0: cmd += ["-C", str(context)]
        for ex in excludes: cmd += ["-g", f"!{ex}"]
        if exts:
            for e in exts: cmd += ["-g", f"*.{e}"]
        for p in patterns: cmd += ["-e", p]
        cmd.append(str(path)); return cmd, None
    cmd, err = build(fixed, drop_noise=drop_noise)
    if err: return [], err
    proc = run(cmd, timeout=timeout)
    if (proc is not None and proc.returncode == 2 and not fixed and "regex parse error" in (proc.stderr or "")): cmd2, _ = build(True, drop_noise=drop_noise); proc = run(cmd2, timeout=timeout)
    if proc is None or proc.returncode not in (0, 1, 2): return [], "rg 执行失败"
    if proc.returncode == 1:
        return [], None  # 无匹配，正常
    if proc.returncode == 2:
        if not (proc.stdout or "").strip():
            err = (proc.stderr or "").strip()
            return [], f"rg 错误: {err[:200]}" if err else "rg 执行错误"
    if count:
        counts = []
        for line in proc.stdout.splitlines():
            if ":" in line:
                fp, _, n = line.rpartition(":")
                if _in_time_window(fp, since_ts, until_ts): counts.append((fp, int(n) if n.isdigit() else 0, ""))
        counts.sort(key=lambda t: (-t[1], t[0]))
        return _apply_noise_floor(counts, path, max_results) if drop_noise \
            else counts[:max_results], None
    out = []
    candidates = ((m.group(1), int(m.group(2)), truncate(m.group(3))) for line in proc.stdout.splitlines() if (m := re.match(r"^(.*?):(\d+):(.*)$", line)) and _in_time_window(m.group(1), since_ts, until_ts))
    return _finish_content(candidates, raw_query, context, count, fixed, path, max_results, drop_noise), None
def _extract_office_items(file_path: Path) -> list[tuple[int, str]]:
    """从 docx/pptx/xlsx 等 Office zip 容器中免依赖流式提取 (序号, 文本)。"""
    ext = file_path.suffix.lower().lstrip(".")
    if ext not in OFFICE_ZIP_EXTS: return []
    import zipfile
    import xml.etree.ElementTree as ET
    items: list[tuple[int, str]] = []
    try:
        with zipfile.ZipFile(file_path, "r") as z:
            namelist = set(z.namelist())
            if ext == "docx" and "word/document.xml" in namelist:
                tree = ET.fromstring(z.read("word/document.xml")); p_count = 0
                for p in tree.iter():
                    if p.tag.endswith("}p"):
                        texts = [node.text for node in p.iter() if node.tag.endswith("}t") and node.text]
                        if texts:
                            p_text = "".join(texts).strip()
                            if p_text: p_count += 1; items.append((p_count, f"[段落{p_count}] {p_text}"))
            elif ext == "pptx":
                slide_names = sorted([n for n in namelist if n.startswith("ppt/slides/slide") and n.endswith(".xml")], key=lambda x: [int(c) if c.isdigit() else c for c in re.split(r'(\d+)', x)])
                for s_idx, s_name in enumerate(slide_names):
                    tree = ET.fromstring(z.read(s_name)); texts = [node.text for node in tree.iter() if node.tag.endswith("}t") and node.text]
                    if texts:
                        s_text = " ".join(texts).strip()
                        if s_text: items.append((s_idx + 1, f"[幻灯片{s_idx + 1}] {s_text}"))
            elif ext == "xlsx":
                shared_strings: list[str] = []
                if "xl/sharedStrings.xml" in namelist:
                    tree = ET.fromstring(z.read("xl/sharedStrings.xml"))
                    for si in tree.iter():
                        if si.tag.endswith("}si"): texts = [node.text for node in si.iter() if node.tag.endswith("}t") and node.text]; shared_strings.append("".join(texts))
                sheet_names = sorted([n for n in namelist if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")], key=lambda x: [int(c) if c.isdigit() else c for c in re.split(r'(\d+)', x)])
                item_idx = 0
                for s_idx, s_name in enumerate(sheet_names):
                    tree = ET.fromstring(z.read(s_name))
                    for c in tree.iter():
                        if c.tag.endswith("}c"):
                            cell_ref = c.attrib.get("r", ""); cell_type = c.attrib.get("t", ""); v_node = [node.text for node in c.iter() if node.tag.endswith("}v") and node.text]; val = ""
                            if v_node:
                                v_str = v_node[0]
                                if cell_type == "s" and v_str.isdigit() and int(v_str) < len(shared_strings): val = shared_strings[int(v_str)]
                                else:
                                    val = v_str
                            if val and val.strip():
                                item_idx += 1; r_match = re.search(r'\d+', cell_ref); row_num = int(r_match.group(0)) if r_match else item_idx
                                items.append((row_num, f"[Sheet{s_idx + 1}:{cell_ref}] {val.strip()}"))
    except Exception:
        return []
    return items
def office_search(patterns: list[str], path: Path, excludes: list[str], exts: list[str], count: bool, max_results: int, fixed: bool, raw_query: str = "", dots: bool = False, drop_noise: bool = True, since_ts: float | None = None, until_ts: float | None = None) -> list[tuple[str, int, str]]:
    """扫描目标路径下的 Office 容器文件并提取匹配文本。"""
    active_exts = (set(exts) & OFFICE_ZIP_EXTS) if exts else OFFICE_ZIP_EXTS
    if not active_exts: return []
    compiled = []
    for p in patterns:
        try:
            pattern_str = re.escape(p) if fixed else p; compiled.append(re.compile(pattern_str, re.IGNORECASE))
        except re.error:
            pass
    if not compiled: return []
    candidates = []; counts = []
    if path.is_file(): files_to_scan = [path] if path.suffix.lower().lstrip(".") in active_exts else []
    else:
        files_to_scan = []
        for root, dirs, files in os.walk(path):
            if not dots: dirs[:] = [d for d in dirs if not d.startswith(".")]
            if any(exc in root for exc in excludes if exc): continue
            for f in files:
                ext = f.rsplit(".", 1)[-1].lower() if "." in f else ""
                if ext in active_exts:
                    fp = Path(root) / f
                    if _in_time_window(str(fp), since_ts, until_ts): files_to_scan.append(fp)
    for fp in files_to_scan:
        fp_str = str(fp); items = _extract_office_items(fp); matched_in_file = 0
        for line_num, txt in items:
            if any(c.search(txt) for c in compiled):
                matched_in_file += 1
                if not count: candidates.append((fp_str, line_num, truncate(txt)))
        if count and matched_in_file > 0: counts.append((fp_str, matched_in_file, ""))
    if count:
        counts.sort(key=lambda t: (-t[1], t[0]))
        return counts[:max_results]
    if not candidates: return []
    return _finish_content(iter(candidates), raw_query, 0, count, fixed, path, max_results, drop_noise)
def _merge_content_dedup(a: list, b: list, limit: int) -> list:
    """按 (文件路径, 行号) 去重合并两组正文搜索结果。"""
    seen, out = set(), []
    for it in list(a) + list(b):
        key = (it[0], it[1]) if isinstance(it, (list, tuple)) and len(it) >= 2 else str(it)
        if key not in seen: seen.add(key); out.append(it)
        if len(out) >= limit: break
    return out
_SCORE_MATCH = 16
_GAP_START = -3
_GAP_EXT = -1
_BONUS_BOUNDARY = _SCORE_MATCH // 2              # 8：串首/路径段/词边界
_BONUS_NON_WORD = _SCORE_MATCH // 2              # 8：其他非词字符之后
_BONUS_CAMEL = _BONUS_BOUNDARY + _GAP_EXT        # 7：驼峰大写/字母→数字
_BONUS_CONSECUTIVE = -(_GAP_START + _GAP_EXT)    # 4：连续命中
_FIRST_CHAR_MULT = 2                             # 首个模式字符的边界加成翻倍
_EXACT_CASE_BONUS = _SCORE_MATCH                 # 全等（区分大小写）
_EXACT_BONUS = _SCORE_MATCH // 2                 # 全等（仅忽略大小写）
def _match_bonus(prev: str | None, ch: str) -> int:
    """n[j] 作为匹配点时的边界加成（fzf 的 bonusFor 口径）。"""
    if prev is None: return _BONUS_BOUNDARY
    if prev in "/-_. ": return _BONUS_BOUNDARY
    if prev.islower() and ch.isupper(): return _BONUS_CAMEL
    if prev.isalpha() and ch.isdigit(): return _BONUS_CAMEL
    if not prev.isalnum(): return _BONUS_NON_WORD
    return 0
def _fzf_score(name: str, pattern: str) -> int:
    """fzf FuzzyMatchV2 文件名匹配评分（smart case + DP 最优对齐）。0 表示不匹配。"""
    if not pattern or not name: return 0
    p, n = pattern, name
    if not any(c.isupper() for c in p):  # smart case：无大写则忽略大小写
        p, n = p.lower(), n.lower()
    m, ln = len(p), len(n)
    if m > ln: return 0
    NEG = float("-inf")
    prev_m: list[float] = [NEG] * ln   # 上一模式字符的 M 值（按 n 下标）
    prev_h: list[float] = [NEG] * ln   # 上一行 M 的前缀最大值
    prev_pm: list[float] = [NEG] * ln  # max_{j'≤k}(prev_h[j'] + j')，仿射 gap 用
    for i in range(m):
        pc = p[i]
        cur_m: list[float] = [NEG] * ln
        cur_h: list[float] = [NEG] * ln
        for j in range(ln):
            if n[j] != pc: continue
            if i == 0:
                cur_m[j] = _SCORE_MATCH + \
                    _match_bonus(n[j - 1] if j else None, n[j]) * _FIRST_CHAR_MULT
            else:
                best = NEG
                if j >= 1 and prev_m[j - 1] != NEG: best = prev_m[j - 1] + _SCORE_MATCH + _BONUS_CONSECUTIVE
                if j >= 2 and prev_pm[j - 2] != NEG: best = max(best, prev_pm[j - 2] + _GAP_START + 2 - j)
                if best != NEG:
                    cur_m[j] = best + _SCORE_MATCH + \
                        _match_bonus(n[j - 1] if j else None, n[j])
            if cur_m[j] != NEG: cur_h[j] = max(cur_h[j - 1] if j else NEG, cur_m[j])
        run = NEG
        for j in range(ln):
            if cur_h[j] != NEG: run = max(run, cur_h[j] + j)
            prev_pm[j] = run
        prev_m, prev_h = cur_m, cur_h
    best = max(prev_h) if ln else NEG
    if best == NEG: return 0
    score = int(best)
    if p == n: score += _EXACT_CASE_BONUS
    elif p == n.lower(): score += _EXACT_BONUS
    return score
_GB2312_SECTIONS = (
    (0xB0A1, 0xB0C4, "a"), (0xB0C5, 0xB2C0, "b"), (0xB2C1, 0xB4ED, "c"),
    (0xB4EE, 0xB6E9, "d"), (0xB6EA, 0xB7A1, "e"), (0xB7A2, 0xB8C0, "f"),
    (0xB8C1, 0xB9FD, "g"), (0xB9FE, 0xBBF6, "h"), (0xBBF7, 0xBFA5, "j"),
    (0xBFA6, 0xC0AB, "k"), (0xC0AC, 0xC2E7, "l"), (0xC2E8, 0xC4C2, "m"),
    (0xC4C3, 0xC5B5, "n"), (0xC5B6, 0xC5BD, "o"), (0xC5BE, 0xC6D9, "p"),
    (0xC6DA, 0xC8BA, "q"), (0xC8BB, 0xC8F5, "r"), (0xC8F6, 0xCBF9, "s"),
    (0xCBFA, 0xCDD9, "t"), (0xCDDA, 0xCEF3, "w"), (0xCEF4, 0xD1B8, "x"),
    (0xD1B9, 0xD4D0, "y"), (0xD4D1, 0xD7F9, "z"),
)
def _gb2312_initial(b1: int, b2: int) -> str:
    code = (b1 << 8) | b2
    for lo, hi, letter in _GB2312_SECTIONS:
        if lo <= code <= hi: return letter
    return "?"
_PYPINYIN_FN = None
_PYPINYIN_PROBED = False
def pinyin_initials(text: str) -> str:
    """文本的拼音首字母（中文→首字母，非中文保留原字符），用于「xjj→新建夹」。"""
    global _PYPINYIN_FN, _PYPINYIN_PROBED
    if not text: return text
    if not _PYPINYIN_PROBED:
        _PYPINYIN_PROBED = True
        try:
            from pypinyin import lazy_pinyin, Style  # type: ignore
            _PYPINYIN_FN = lambda s: "".join(  # noqa: E731
                lazy_pinyin(s, style=Style.FIRST_LETTER, errors="default")
            )
        except Exception:
            _PYPINYIN_FN = None
    if _PYPINYIN_FN is not None:
        try:
            return _PYPINYIN_FN(text)
        except Exception:
            pass
    out = []
    for ch in text:
        if "\u4e00" <= ch <= "\u9fff":
            try:
                b = ch.encode("gb2312"); out.append(_gb2312_initial(b[0], b[1]))
            except (UnicodeEncodeError, IndexError):
                out.append(ch)
        else:
            out.append(ch)
    return "".join(out)
def _looks_like_pinyin_abbrev(q: str) -> bool:
    """疑似中文拼音缩写（如 xjj）：纯 ASCII 字母、2-4 位。"""
    q = (q or "").strip(); return bool(q and q.isascii() and q.isalpha() and 2 <= len(q) <= 4)
def _file_pinyin_bonus(path: str, query: str, query_initials: str | None = None) -> int:
    """文件名拼音首字母与查询呼应 → 加分（「新建夹」↔ xjj）。"""
    q = query.strip().lower()
    if not q: return 0
    base = Path(path).name; has_cjk_query = any("\u4e00" <= c <= "\u9fff" for c in query); is_abbrev = (not has_cjk_query and q.isascii() and q.isalpha() and 2 <= len(q) <= 4 and any("\u4e00" <= c <= "\u9fff" for c in base))
    if not has_cjk_query and not is_abbrev: return 0
    initials = pinyin_initials(base).lower()
    if not initials: return 0
    if has_cjk_query: qs = (query_initials if query_initials is not None else pinyin_initials(query).strip().lower()); return 50 if qs and qs in initials else 0
    return 8 if q in initials else 0
def _rank_path_results(results, query: str):
    """按文件名相关性排序：fzf V2 评分 + 拼音加分 + mtime 新优先。"""
    q_low = query.lower(); q_init = (pinyin_initials(query).strip().lower() if any("\u4e00" <= c <= "\u9fff" for c in query) else "")
    def key(it):
        fp = it[0] if isinstance(it, (list, tuple)) else str(it); sc = _fzf_score(Path(fp).name, query); sc += _file_pinyin_bonus(fp, query, query_initials=q_init); sc += max(0, _fzf_score(fp, q_low)) // 16
        try:
            mt = os.path.getmtime(fp)
        except OSError:
            mt = 0.0
        return (-sc, -mt, fp)
    return sorted(results, key=key)
def _merge_dedup(a: list, b: list, limit: int) -> list:
    """按路径去重合并两组结果（fd 中文 + 拼音双查）。"""
    seen, out = set(), []
    for it in list(a) + list(b):
        fp = it[0] if isinstance(it, (list, tuple)) else str(it)
        if fp not in seen: seen.add(fp); out.append(it)
        if len(out) >= limit: break
    return out
def fd_search(query, path, exts, max_results, dots=False, timeout=None, since_ts=None, until_ts=None):
    timeout = _RUN_DEFAULT_TIMEOUT_S if timeout is None else timeout; cmd = ["fd", "-i", "-t", "f", "--color", "never"]
    if dots:
        cmd += ["-H", "-L"]  # -H 进以 . 开头的目录、-L 跟软链，和 rg 的两个开关对应
    for ex in DEFAULT_EXCLUDES: cmd += ["-E", ex]
    if exts:
        for e in exts: cmd += ["-e", e]
    cmd += [query, str(path)]; proc = run(cmd, timeout=timeout)
    if proc is None: return [], "fd 执行失败"
    if proc.returncode not in (0, 1) and not (proc.stdout or "").strip(): return [], "fd 执行失败"
    lines = [p for p in proc.stdout.splitlines() if _in_time_window(p, since_ts, until_ts)]
    return [(p, 0, "") for p in lines[:max_results]], None
def resolve_grep():
    p = shutil.which("grep")
    if p: return p
    if os.name == "nt":
        git = shutil.which("git")
        if git:
            cand = Path(git).resolve().parent.parent / "usr" / "bin" / "grep.exe"
            if cand.exists(): return str(cand)
    return None
def grep_search(grep_exe, patterns, path, excludes, exts, context, count, max_results, fixed, raw_query="", dots=False, timeout=None, since_ts=None, until_ts=None):
    timeout = _RUN_DEFAULT_TIMEOUT_S if timeout is None else timeout
    def build(fixed):
        cmd = [grep_exe, "-R" if dots else "-r", "-n", "-i", "-I", "--color=never"]
        if fixed: cmd.append("-F")
        elif needs_pcre2(raw_query): return None, ("grep 不支持 look-around/反向引用语法，" "请简化查询（如去掉 (?=、(?! 等结构）或安装 ripgrep")
        if count: cmd.append("-c")
        elif context > 0: cmd += ["-C", str(context)]
        for ex in excludes:
            if any(c in ex for c in "*?["): cmd += ["--exclude", ex]
            else:
                cmd += ["--exclude-dir", ex]
        if exts:
            for e in exts: cmd += ["--include", f"*.{e}"]
        for p in patterns: cmd += ["-e", p]
        cmd.append(str(path)); return cmd, None
    cmd, err = build(fixed)
    if err: return [], err
    proc = run(cmd, timeout=timeout)
    if (proc is not None and proc.returncode == 2 and not fixed and "grep:" in (proc.stderr or "")): cmd2, _ = build(True); proc = run(cmd2, timeout=timeout)
    if proc is None or proc.returncode not in (0, 1, 2): return [], "grep 执行失败"
    if proc.returncode == 1 and not proc.stdout.strip(): return [], None
    if count:
        counts = []
        for line in proc.stdout.splitlines():
            if ":" in line:
                fp, _, n = line.rpartition(":")
                if n.isdigit() and int(n) > 0 and _in_time_window(fp, since_ts, until_ts): counts.append((fp, int(n), ""))
        counts.sort(key=lambda t: (-t[1], t[0]))
        return counts[:max_results], None
    candidates = ((m.group(1), int(m.group(2)), truncate(m.group(3))) for line in proc.stdout.splitlines() if (m := re.match(r"^(.*?):(\d+):(.*)$", line)) and _in_time_window(m.group(1), since_ts, until_ts))
    # 与 rg_search 同款收尾：有界池 → 基准序 → BM25F 重排 → 噪声地板。
    # 此前直接按 (路径,行号) 取前 N，定义行会被调用行在字典序上挤掉（快门禁同款故障）。
    return _finish_content(candidates, raw_query, context, count, fixed, path, max_results, drop_noise=True), None
def mdfind_search(query, path, max_results, timeout=None, since_ts=None, until_ts=None):
    timeout = _RUN_DEFAULT_TIMEOUT_S if timeout is None else timeout; cmd = ["mdfind"]
    if path and str(path) != ".": cmd += ["-onlyin", str(Path(path).expanduser())]
    cmd += [query]; proc = run(cmd, timeout=timeout)
    if proc is None: return [], "mdfind 执行失败"
    lines = [p for p in proc.stdout.splitlines() if _in_time_window(p, since_ts, until_ts)]
    return [(p, 0, "") for p in lines[:max_results]], None
_BINARY_EXTS = frozenset({"exe", "dll", "so", "dylib", "bin", "o", "a", "lib", "png", "jpg", "jpeg", "gif", "ico", "webp", "bmp", "psd", "mp3", "mp4", "mov", "avi", "mkv", "flv", "wav", "zip", "tar", "gz", "7z", "bz2", "xz", "rar", "pyc", "pyo", "pyd", "class", "db", "sqlite", "sqlite3"})
def py_walk_filename(query: str, path: Path, exts: list[str], max_results: int, dots: bool = False, timeout: float | None = None, since_ts: float | None = None, until_ts: float | None = None) -> tuple[list, str | None]:
    """纯 Python 标准库文件名检索（无 fd 时的全平台保底，零外部依赖）。"""
    timeout = _RUN_DEFAULT_TIMEOUT_S if timeout is None else timeout; deadline = (time.time() + timeout) if timeout else None; q_low = query.lower(); matches = []; excludes = set(load_excludes())
    root_str = str(Path(path).expanduser())
    for root, dirs, files in os.walk(root_str):
        if deadline and time.time() > deadline: break
        if not dots: dirs[:] = [d for d in dirs if not d.startswith(".")]
        dirs[:] = [d for d in dirs if d not in excludes and not any(ex in d for ex in excludes if "*" in ex)]
        for f in files:
            if not dots and f.startswith("."): continue
            if exts:
                suffix = f.rsplit(".", 1)[-1].lower() if "." in f else ""
                if suffix not in exts: continue
            if not query or q_low in f.lower():
                fp = os.path.join(root, f)
                if _in_time_window(fp, since_ts, until_ts):
                    matches.append((fp, 0, ""))
                    if len(matches) >= max_results * 4: break
        if len(matches) >= max_results * 4: break
    ranked = _rank_path_results(matches, query) if matches else []
    return ranked[:max_results], None
def py_walk_search(patterns: list[str], path: Path, excludes: list[str], exts: list[str], context: int, count: bool, max_results: int, fixed: bool, raw_query: str = "", dots: bool = False, timeout: float | None = None, since_ts: float | None = None, until_ts: float | None = None) -> tuple[list, str | None]:
    """纯 Python 标准库文件内容检索（无 rg 与 grep 时的全平台保底，零外部依赖）。"""
    timeout = _RUN_DEFAULT_TIMEOUT_S if timeout is None else timeout; deadline = (time.time() + timeout) if timeout else None; ex_set = set(excludes); pats = patterns or ([raw_query] if raw_query else [])
    if not pats: return [], None
    regexes = None
    if not fixed:
        regexes = []
        for p in pats:
            try:
                regexes.append(re.compile(p, re.IGNORECASE))
            except re.error:
                regexes.append(re.compile(re.escape(p), re.IGNORECASE))
    pats_lower = [p.lower() for p in pats]; counts = []; candidates = []; root_str = str(Path(path).expanduser())
    for root, dirs, files in os.walk(root_str):
        if deadline and time.time() > deadline: break
        if not dots: dirs[:] = [d for d in dirs if not d.startswith(".")]
        dirs[:] = [d for d in dirs if d not in ex_set]
        for f in files:
            if deadline and time.time() > deadline: break
            if not dots and f.startswith("."): continue
            suffix = f.rsplit(".", 1)[-1].lower() if "." in f else ""
            if exts:
                if suffix not in exts: continue
            elif suffix in _BINARY_EXTS: continue
            fp = os.path.join(root, f)
            try:
                st = os.stat(fp)
                if st.st_size > 5 * 1024 * 1024 or st.st_size == 0: continue
            except OSError:
                continue
            if not _in_time_window(fp, since_ts, until_ts): continue
            file_matched_lines = 0
            try:
                with open(fp, "r", encoding="utf-8", errors="replace") as fh:
                    for line_idx, line in enumerate(fh, start=1):
                        matched = False
                        if fixed: line_low = line.lower(); matched = any(p in line_low for p in pats_lower)
                        elif regexes: matched = any(rgx.search(line) for rgx in regexes)
                        if matched:
                            file_matched_lines += 1
                            if not count:
                                candidates.append((fp, line_idx, truncate(line)))
                                if len(candidates) >= _POOL_CAP_MAX: break
            except (OSError, UnicodeError):
                continue
            if count and file_matched_lines > 0:
                counts.append((fp, file_matched_lines, ""))
                if len(counts) >= max_results * 2: break
        if (count and len(counts) >= max_results * 2) or (not count and len(candidates) >= _POOL_CAP_MAX): break
    if count:
        counts.sort(key=lambda t: (-t[1], t[0]))
        return counts[:max_results], None
    if not candidates: return [], None
    return _finish_content(iter(candidates), raw_query, context, count, fixed, root_str, max_results, drop_noise=True), None
def format_output(results, engine, mode, path, elapsed_ms, query, total):
    lines = [f"local-seek: {total} 处命中（{engine} · {path} · {elapsed_ms}ms · 模式 {mode}）"]
    base = os.path.abspath(os.path.expanduser(path))
    for fp, ln, txt in results:
        afp = os.path.abspath(fp)
        try:
            rel = os.path.relpath(afp, base)
        except ValueError:
            rel = afp  # 跨挂载点无法计算相对路径
        shown = rel if not rel.startswith("..") else afp
        if ln: lines.append(f"{shown}:{ln}: {txt}" if txt else f"{shown}:{ln}")
        else:
            lines.append(f"{shown}")
    return "\n".join(lines)
def _cluster_results(results):
    """为同一文件紧邻（行号差 <= 4）的命中分配逻辑聚簇 ID。"""
    if not results: return []
    clusters = []; cid = 1
    for i, (fp, ln, _txt) in enumerate(results):
        assigned = None
        if i > 0 and ln and ln > 0:
            prev_fp, prev_ln, _ = results[i - 1]
            if prev_fp == fp and prev_ln and prev_ln > 0 and abs(ln - prev_ln) <= 4: assigned = clusters[i - 1]
        if assigned is None: assigned = cid; cid += 1
        clusters.append(assigned)
    return clusters
def to_json(results, engine, mode, scope, path, elapsed_ms, query, since=None, until=None):
    clusters = _cluster_results(results)
    return json.dumps({"query": query, "engine": engine, "mode": mode, "scope": scope, "path": str(path), "elapsed_ms": elapsed_ms, "count": len(results), "since": since, "until": until, "results": [{"path": fp, "line": ln, "snippet": txt, "mtime": _file_mtime(fp), "cluster": cid} for (fp, ln, txt), cid in zip(results, clusters)]}, ensure_ascii=False, indent=2)
_SEEK_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SEEK_SCRIPTS_DIR not in sys.path: sys.path.insert(0, _SEEK_SCRIPTS_DIR)
# 主仓 scripts/ 先入 path：seek_time 复用 time_utils 的时间窗判据（与主搜索同一真源），
# local_doc_index 的 FTS5 文档索引也在那里。两者都是跨子技能受信依赖。
_UNIFIED_SCRIPTS_DIR = str(Path(__file__).resolve().parents[3] / "scripts")
if Path(_UNIFIED_SCRIPTS_DIR).is_dir() and _UNIFIED_SCRIPTS_DIR not in sys.path:
    sys.path.append(_UNIFIED_SCRIPTS_DIR)  # noqa: E402  # time_utils / local_doc_index 在主仓 scripts/
from seek_time import (  # noqa: E402
    file_mtime as _file_mtime,
    filter_by_mtime,
    in_time_window as _in_time_window,
    is_valid_time,
    parse_time,
    parse_time_window,
)
from seek_inspect import (  # noqa: E402
    _OUTLINE_RULES,
    _compute_outline_entries,
    _outline_level,
    outline_file,
    read_lines,
    read_symbol_body,
)
from seek_git import (  # noqa: E402
    git_blame as _git_blame_impl,
    git_log as _git_log_impl,
)
from seek_structural import (  # noqa: E402,F401
    STRUCTURAL_RULES,
    describe_backend as describe_structural_backend,
    resolve_rule as resolve_structural_rule,
    sg_available,
    structural_search as _structural_search_impl,
)


def _doc_index_enabled() -> bool:
    return os.environ.get("ARGO_LOCAL_DOC_INDEX", "1").strip().lower() not in ("0", "false", "off")


def _fts5_doc_hits(query, path, max_results, *, since_ts=None, until_ts=None):
    """正文检索前的 FTS5 文档索引快路（与搜索管道/MCP 同口径）。

    只服务纯正文（非 --filename/--spotlight）检索；索引缺失、损坏、查询不
    适合（exact / 结构 / 多跳）或模块不可用时静默回退 rg，不改变既有行为。
    时间窗下推到 search_docs，避免前 max_results 条全被旧文档占满后截断。
    返回 [(path, line, snippet), ...]，失败或无命中返回 []。
    """
    if not _doc_index_enabled(): return []
    try:
        from local_doc_index import search_docs
    except ImportError:
        return []
    try:
        payload = search_docs(query, path, max_results=max_results, since_ts=since_ts, until_ts=until_ts)
    except Exception:
        return []  # noqa: RET504  # 索引缺失/损坏/查询不适合都静默回退 rg
    out = []
    seen: set = set()
    base_prefix = os.path.realpath(os.path.expanduser(str(path))).rstrip("/\\")
    prefix_is_rel = not os.path.isabs(str(path))
    disp_prefix = "" if prefix_is_rel and str(path).rstrip("/\\") in (".", "") else str(path).rstrip("/\\")
    for r in payload.get("results") or []:
        p = r.get("path")
        if not p: continue
        try:
            rp = os.path.relpath(p, base_prefix)
            # 与 rg/trigram 命中同形态：相对根且根为 "." 时用 `./rel`，否则保留根前缀
            disp = f"./{rp}" if disp_prefix == "" else os.path.join(disp_prefix, rp)
        except (OSError, ValueError):
            disp = p
        key = os.path.realpath(p)
        if key in seen: continue
        seen.add(key)
        out.append((disp, int(r.get("line") or 0), r.get("snippet") or ""))
    return out

def structural_search(rule_name, path, excludes, max_results, dots=False, timeout=None):
    """结构搜索（实现见 seek_structural.py；此处只做 runner 注入转发）。"""
    return _structural_search_impl(rule_name, path, excludes, max_results, dots=dots, timeout=timeout, runner=run)
def git_log(path, n=10, timeout=None):
    """输出文件的最近提交历史（委托至 seek_git，注入本模块 run 以兼容单测 monkeypatch）。"""
    return _git_log_impl(path, n=n, timeout=timeout, runner=run)
def git_blame(path, line, timeout=None):
    """输出文件第 N 行的 blame 信息（委托至 seek_git）。"""
    return _git_blame_impl(path, line, timeout=timeout, runner=run)
def _run_grep_fallback(args, patterns, fixed, path, excludes, exts, max_results, timeout=None, since_ts=None, until_ts=None):
    """rg 缺失时的 grep 保底（目录内/全盘共用）。"""
    dots = getattr(args, "dot", False)
    grep_exe = resolve_grep()
    if not grep_exe:
        results, err = py_walk_search(patterns, path, excludes, exts, args.context, args.count, max_results, fixed, raw_query=args.query, dots=dots, timeout=timeout, since_ts=since_ts, until_ts=until_ts)
        if results: return results, None, "py-walk"
        return None, "本机无 rg 与 grep 可用（纯 Python 保底亦无匹配），请安装 ripgrep", ""
    mode = "fast"
    if not args.exact and len(patterns) > 1:
        results, err = grep_search(grep_exe, [args.query], path, excludes, exts, args.context, args.count, max_results, is_literal(args.query), raw_query=args.query, dots=dots, timeout=timeout, since_ts=since_ts, until_ts=until_ts)
        if not results and not err:
            results, err = grep_search(grep_exe, patterns, path, excludes, exts, args.context, args.count, max_results, fixed, raw_query=args.query, dots=dots, timeout=timeout, since_ts=since_ts, until_ts=until_ts)
            if results: mode += "+扩展"
    else:
        results, err = grep_search(grep_exe, patterns, path, excludes, exts, args.context, args.count, max_results, fixed, raw_query=args.query, dots=dots, timeout=timeout, since_ts=since_ts, until_ts=until_ts)
    return results, err, mode
def run_query(argv=None, time_budget=None, *, include_doc_index=True) -> tuple[str, int]:
    """执行一次 seek 查询，返回 (输出文本, 退出码)。"""
    ap = argparse.ArgumentParser(prog="seek", description="本地高效搜索统一入口"); ap.add_argument("query", nargs="?", help="搜索查询词"); ap.add_argument("--path", default=".", help="搜索目录（默认当前目录）")
    ap.add_argument("--scope", choices=["code", "doc", "office", "config", "all"], default="code", help="code=正文+代码；doc/office=办公与文档；config=配置文件；all=Spotlight 兜底"); ap.add_argument("--filename", action="store_true", help="按文件名查找（fd）")
    ap.add_argument("--spotlight", action="store_true", help="Spotlight 全盘兜底"); ap.add_argument("--dot", action="store_true", help="连以 . 开头的目录和软链一起搜（默认关；搜 ~/.agents、~/.zcode 时要加）")
    ap.add_argument("--include-noise", action="store_true", help="不降权：repos/、tests/、tmp/、日期归档目录与真源平权" "（默认排在真源之后，但仍可达，故通常无需显式加）"); ap.add_argument("--type", default="", help="限定扩展名，逗号分隔（py,ts,md）")
    ap.add_argument("--count", action="store_true", help="只输出每文件命中数"); ap.add_argument("--context", type=int, default=0, help="上下文行数（默认 0）"); ap.add_argument("--json", action="store_true", help="JSON 输出")
    ap.add_argument("--agent", action="store_true", help="Agent 消费单开关：等价 --json + 紧凑序列化 + 默认 --max 20 上限"); ap.add_argument("--max", type=int, default=0, help="最大结果数（默认读配置）")
    ap.add_argument("--exact", action="store_true", help="关闭中文扩展（精确匹配）"); ap.add_argument("--symbol", action="store_true", help="符号/词边界精确匹配（rg -w，过滤子串噪音）")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB", help="额外排除 glob（可重复指定，如 --exclude eval_seek.py）"); ap.add_argument("--since", default=None, type=_window_arg, help="文件修改时间下限（7d / 2026-08-01 / YYYYMMDD / epoch 秒），过滤命中文件的 mtime")
    ap.add_argument("--until", default=None, type=_window_arg, help="文件修改时间上限（7d / 2026-08-01 / YYYYMMDD / epoch 秒），过滤命中文件的 mtime"); ap.add_argument("--outline", action="store_true", help="输出文件或目录结构大纲（单文件精确起止行，目录导出面/文档章节）")
    ap.add_argument("--items", default="auto", choices=["auto", "structure", "exports", "imports"], help="--outline 筛选：auto/structure/exports/imports"); ap.add_argument("--lines", default="", metavar="N-M", help="按行读取文件（文件路径为位置参数）")
    ap.add_argument("--symbol-body", default="", metavar="NAME", help="按符号名一跳读取定义区间源码，≤200 行封顶（文件路径为位置参数）"); ap.add_argument("--block", action="store_true", help="一跳附带命中行所属函数/类/章节的起止行边界与签名（省去再调 --outline）")
    ap.add_argument("--structural", action="store_true", help="结构搜索：按语义检索（裸except/空catch/装饰函数/函数定义等）"); ap.add_argument("--multihop", action="store_true", help="本地 FTS5 两跳桥接多跳检索")
    ap.add_argument("--git-log", action="store_true", help="输出文件的最近提交历史（文件路径为位置参数）"); ap.add_argument("--git-blame", default="", metavar="N", help="输出文件第 N 行的 blame 信息（文件路径为位置参数）")
    ap.add_argument("--domains", action="store_true", help="列出知识域与排除规则"); args = ap.parse_args(argv)
    if args.agent:
        args.json = True
        if not args.max: args.max = 20
    _active_modes: list[str] = []
    if args.outline or args.lines or args.symbol_body: _active_modes.append("精读模式(--outline/--lines/--symbol-body)")
    if args.git_log or args.git_blame: _active_modes.append("历史模式(--git-log/--git-blame)")
    if args.structural: _active_modes.append("结构搜索(--structural)")
    if args.multihop: _active_modes.append("多跳检索(--multihop)")
    if args.filename: _active_modes.append("文件名搜索(--filename)")
    if args.spotlight: _active_modes.append("Spotlight(--spotlight)")
    if len(_active_modes) > 1: return f"local-seek: 动作模式互斥（{' 与 '.join(_active_modes)} 不能同时指定）", 2
    if (args.outline or args.lines or args.symbol_body) and (args.count or args.context): return "local-seek: 精读模式与 --count/--context 互斥", 2
    if args.domains:
        if DOMAINS_FILE.exists(): return DOMAINS_FILE.read_text(encoding="utf-8"), 0
        return "未找到 config/domains.yaml，使用内置默认规则", 0
    if args.outline or args.lines or args.symbol_body:
        target = args.query or str(args.path)
        if args.symbol_body: cap = args.max if (args.max and not args.agent) else 200; return read_symbol_body(target, args.symbol_body, max_lines=cap, as_json=args.json)
        if args.lines: return read_lines(target, args.lines, as_json=args.json)
        return outline_file(target, as_json=args.json, items=args.items, scope=args.scope, max_files=args.max or 30, excludes=load_excludes() + args.exclude, dots=args.dot)
    if args.git_log or args.git_blame:
        target = args.query or str(args.path)
        if args.git_blame: return git_blame(target, args.git_blame, timeout=time_budget)
        return git_log(target, timeout=time_budget)
    if args.structural:
        if not args.query: return ap.format_help(), 0
        start = time.time(); results, err = structural_search(args.query, Path(args.path).expanduser(), load_excludes() + args.exclude, args.max or 30, args.dot, timeout=time_budget); elapsed = int((time.time() - start) * 1000)
        results = filter_by_mtime(results, args.since, args.until); _backend = "astgrep-structural" if sg_available() else "rg-structural"
        if err:
            if args.json: return json.dumps({"ok": False, "query": args.query, "engine": _backend, "mode": "structural", "error": err}, ensure_ascii=False), 1
            return f"local-seek: {err}", 1
        if not results:
            if args.json: return json.dumps({"query": args.query, "engine": _backend, "mode": "structural", "scope": args.scope, "path": str(args.path), "elapsed_ms": elapsed, "count": 0, "results": []}, ensure_ascii=False), 1
            return f"local-seek: 未找到匹配（{_backend} · {args.path} · {elapsed}ms）", 1
        if args.json: return to_json(results, _backend, "structural", args.scope, args.path, elapsed, args.query, since=args.since, until=args.until), 0
        return format_output(results, _backend, "structural", args.path, elapsed, args.query, len(results)), 0
    if args.multihop:
        import seek_multihop
        return seek_multihop.run_cli(args, ap)
    if not args.query: return ap.format_help(), 0
    max_results = args.max or 30; excludes = load_excludes() + args.exclude; exts = [e.strip().lstrip(".") for e in args.type.split(",") if e.strip()]; scope = args.scope
    if args.spotlight: scope = "all"
    if scope in ("doc", "office") and not exts:
        exts = sorted(DOC_EXTS | OFFICE_ZIP_EXTS); scope = "code"
        if not tool_exists("rg"): scope = "all"
    elif scope == "config" and not exts:
        exts = sorted(CONFIG_EXTS); scope = "code"
        if not tool_exists("rg"): scope = "all"
    path = Path(args.path).expanduser()
    if not path.exists(): return f"local-seek: 目录不存在 {path}", 1
    engine = "rg"; mode = "fast"; start = time.time(); results, err = [], None; patterns, fixed = build_patterns(args.query, args.exact)
    if args.symbol: patterns, fixed = [args.query], is_literal(args.query)
    since_ts, until_ts = parse_time_window(args.since, args.until)
    if scope == "all":
        if tool_exists("mdfind"): engine, mode = "mdfind", "deep"; results, err = mdfind_search(args.query, None if args.spotlight else path, max_results, timeout=time_budget, since_ts=since_ts, until_ts=until_ts)
        else:
            results, err, gmode = _run_grep_fallback(args, patterns, fixed, path, excludes, exts, max_results, timeout=time_budget, since_ts=since_ts, until_ts=until_ts)
            if results is None: engine, mode = "none", "fast"
            else:
                engine, mode = "grep", gmode
    elif args.filename:
        engine, mode = "fd", "fast"
        if tool_exists("fd"):
            results, err = fd_search(args.query, path, exts, max_results, args.dot, timeout=time_budget, since_ts=since_ts, until_ts=until_ts)
            if not err and len(results or []) < 3:
                _cjk_len = sum(1 for c in args.query if "\u4e00" <= c <= "\u9fff"); q_py = pinyin_initials(args.query)
                if _cjk_len >= 2 and q_py and q_py.lower() != args.query.strip().lower():
                    py_res, py_err = fd_search(q_py, path, exts, max_results, args.dot, timeout=time_budget, since_ts=since_ts, until_ts=until_ts)
                    if not py_err and py_res: results = _merge_dedup(results or [], py_res, max_results)
            if not err and (not results or len(results) < 3) and _looks_like_pinyin_abbrev(args.query):
                all_res, all_err = fd_search("", path, exts, 3000, args.dot, timeout=time_budget, since_ts=since_ts, until_ts=until_ts)
                if not all_err and all_res:
                    py_hits = [it for it in all_res if _file_pinyin_bonus(it[0], args.query) > 0]
                    if py_hits: results = _merge_dedup(results or [], py_hits, max_results)
        else:
            results, err = py_walk_filename(args.query, path, exts, max_results, dots=args.dot, timeout=time_budget, since_ts=since_ts, until_ts=until_ts); engine = "py-walk"
            if not err and len(results or []) < 3:
                _cjk_len = sum(1 for c in args.query if "\u4e00" <= c <= "\u9fff"); q_py = pinyin_initials(args.query)
                if _cjk_len >= 2 and q_py and q_py.lower() != args.query.strip().lower():
                    py_res, py_err = py_walk_filename(q_py, path, exts, max_results, dots=args.dot, timeout=time_budget, since_ts=since_ts, until_ts=until_ts)
                    if not py_err and py_res: results = _merge_dedup(results or [], py_res, max_results)
            if not results and not err: err = "fd 未安装（纯 Python 扫描亦无匹配）：按文件名搜索建议安装 fd"
    elif not tool_exists("rg"):
        results, err, gmode = _run_grep_fallback(args, patterns, fixed, path, excludes, exts, max_results, timeout=time_budget, since_ts=since_ts, until_ts=until_ts)
        if results is None: engine, mode = "none", "fast"
        elif gmode.startswith("py-walk"): engine, mode = "py-walk", gmode
        else:
            engine, mode = "grep", gmode
    else:
        mode = "deep" if (args.context > 0 or args.count) else "fast"
        if not args.exact and len(patterns) > 1:
            _dn = not args.include_noise
            results, err = rg_search([args.query], path, excludes, exts, args.context, args.count, max_results, is_literal(args.query), args.query, args.dot, drop_noise=_dn, timeout=time_budget, since_ts=since_ts, until_ts=until_ts, symbol=args.symbol)
            if not results and not err:
                results, err = rg_search(patterns, path, excludes, exts, args.context, args.count, max_results, fixed, args.query, args.dot, drop_noise=_dn, timeout=time_budget, since_ts=since_ts, until_ts=until_ts, symbol=args.symbol)
                if results: mode += "+扩展"
        else:
            results, err = rg_search(patterns, path, excludes, exts, args.context, args.count, max_results, fixed, args.query, args.dot, drop_noise=not args.include_noise, timeout=time_budget, since_ts=since_ts, until_ts=until_ts, symbol=args.symbol)
        if not results and not err:
            alias_pats = list(patterns) + [en for p in patterns for en in _ZH_EN_ALIASES.get(p, ()) if en not in patterns]
            if alias_pats != patterns:
                results, err = rg_search(alias_pats, path, excludes, exts, args.context, args.count, max_results, fixed, args.query, args.dot, drop_noise=not args.include_noise, timeout=time_budget, since_ts=since_ts, until_ts=until_ts, symbol=args.symbol)
                if results: mode += "+中英"
    if not args.filename and (args.scope in ("doc", "office") or (exts and any(e in OFFICE_ZIP_EXTS for e in exts))):
        office_res = office_search(patterns, path, excludes, exts, args.count, max_results, fixed, args.query, args.dot, drop_noise=not args.include_noise, since_ts=since_ts, until_ts=until_ts)
        if office_res:
            results = _merge_content_dedup(results or [], office_res, max_results)
            if "office" not in engine: engine = f"{engine}+office"
    if (args.filename or args.spotlight) and results: results = _rank_path_results(results, args.query)
    # FTS5 文档索引与代码/正文命中合并（与搜索管道/MCP 同口径）：文档命中在前、
    # 代码/正文命中在后，按真实路径去重；exact/结构/多跳/文件名/Spotlight/count
    # 路径不启用，避免语义冲突。两类来源各自先过 --since/--until mtime 窗再合并，
    # 索引文档常是历史沉淀内容（mtime 早于窗口），不得把窗口外的旧文档并进来。
    if (include_doc_index and not args.exact and not args.filename and not args.spotlight and not args.count
            and not (exts and all(e not in DOC_EXTS for e in exts))
            and scope not in ("config", "all")):
        _fts = filter_by_mtime(_fts5_doc_hits(args.query, path, max_results, since_ts=since_ts, until_ts=until_ts), args.since, args.until)
        if _fts:
            results = _merge_content_dedup(_fts, filter_by_mtime(results or [], args.since, args.until), max_results)
            engine = f"fts5+{engine}" if engine not in ("none",) else engine
            if "fts5" not in mode: mode = f"{mode}+fts5" if mode != "fast" else "fts5"
    else:
        results = filter_by_mtime(results, args.since, args.until)
    elapsed = int((time.time() - start) * 1000)
    if err:
        if args.agent: return json.dumps({"ok": False, "query": args.query, "engine": engine, "error": err}, ensure_ascii=False), 1
        return f"local-seek: {err}", 1
    if not results:
        if args.agent:
            handoff = {"expand_path": f'argo seek "{args.query}" --path ~ --spotlight', "web_fallback": f'argo search "{args.query}" --agent'}
            return json.dumps({"query": args.query, "engine": engine, "mode": mode, "scope": scope, "path": str(path), "elapsed_ms": elapsed, "count": 0, "results": [], "handoff_hint": handoff}, ensure_ascii=False), 1
        return f"local-seek: 未找到匹配（{engine} · {path} · {elapsed}ms）", 1
    if args.json:
        raw_json = to_json(results, engine, mode, scope, path, elapsed, args.query, since=args.since, until=args.until)
        if args.block or args.agent:
            payload = json.loads(raw_json)
            if args.block:
                from seek_inspect import resolve_enclosing_block
                blk_cache: dict = {}
                for item in payload.get("results") or []:
                    if isinstance(item, dict) and item.get("path") and item.get("line"):
                        blk = resolve_enclosing_block(item["path"], int(item["line"]), cache=blk_cache)
                        if blk: item["block"] = blk
            if args.agent:
                table_exts = {".csv", ".tsv", ".parquet", ".xlsx", ".jsonl", ".ndjson", ".sqlite", ".db"}; first_table = None; first_pdf = None
                for r in results:
                    fp = r[0] if isinstance(r, (list, tuple)) and r else str(r); ext = Path(fp).suffix.lower()
                    if first_table is None and ext in table_exts: first_table = fp
                    elif first_pdf is None and ext == ".pdf": first_pdf = fp
                    if first_table and first_pdf: break
                hints: dict[str, str] = {}
                if first_table: hints["table_profile"] = f'argo table profile "{first_table}" --agent'
                if first_pdf: hints["pdf_outline"] = f'argo pdf "{first_pdf}" --outline'
                if hints: payload["handoff_hint"] = hints
                return json.dumps(payload, ensure_ascii=False, separators=(",", ":")), 0
            return json.dumps(payload, ensure_ascii=False, indent=2), 0
        return raw_json, 0
    out_text = format_output(results, engine, mode, path, elapsed, args.query, len(results))
    if args.block and results and isinstance(results[0], (list, tuple)):
        from seek_inspect import resolve_enclosing_block
        blk_cache = {}; extra_lines = []
        for r in results[:20]:
            if len(r) >= 2 and isinstance(r[1], int) and r[1] > 0:
                blk = resolve_enclosing_block(r[0], r[1], cache=blk_cache)
                if blk: extra_lines.append(f"  ↳ [{Path(r[0]).name}:{r[1]}] {blk['symbol']} (L{blk['start_line']}-{blk['end_line']}, {blk['span']}L)")
        if extra_lines: out_text = out_text + "\n" + "\n".join(extra_lines)
    return out_text, 0
def _window_arg(value: str) -> str:
    """--since/--until 入参门禁：与主搜索同口径，无法解析的时间窗直接拒绝。

    此前 seek 的时间窗是纯字符串，`--since 2026-02-30` / `--since garbage` 静默
    变成「不设窗」照常返回结果，调用方以为已经筛过；现在与主搜索 search_cli 一致
    报 rc=2 并提示可接受写法。
    """
    if not is_valid_time(value):
        raise argparse.ArgumentTypeError(
            f"无法解析的时间窗 {value!r}：支持 7d/24h/2w、2026-09-01、YYYY-MM、"
            "YYYYMMDD、epoch 秒或 ISO 8601")
    return value
def main(argv=None):
    """CLI 薄壳：print + exit code（进程内调用方直接用 run_query）。"""
    text, rc = run_query(argv)
    if text: print(text)
    return rc
if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        try:
            if _s.encoding and _s.encoding.lower().replace("-", "") != "utf8": _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    sys.exit(main())
