#!/usr/bin/env python3
"""anchors.py — 全域锚点层（方案甲前置的「锚定优先」，本轮方案乙）。

与 identifier.py 的分工（奥卡姆剃刀，不另立第二套判据）：
- identifier.detect_identifier 是学术强标识的专有判据（DOI/arXiv/PMID…），
  语义为「整串恰为强标识符」；其纯数字 PMID 形态与全球数字代码空间碰撞，
  本层负责跨域消歧：普通查询中纯数字串一律多解释并列，禁止据此单义拦截。
- 本模块只判形态与生成候选描述符：{kind, value, canonical, span, engine_hint,
  resolve_mode（direct|disambiguate|compute|object）}。真正的权威记录解析仍归
  identifier.resolve_identifier（owner 层 resolve）；非学术族只做「引擎提示 +
  有限字段回显」，不自建第二套解析器。
- 只读、无网络、无状态：调用方决定是否拦截、如何展示候选。fastpath 在
  search.py 统一消费（见 _anchor_fastpath）。

第一性原理三条：
1. 形态唯一才可单义（带字母前缀的规范号直达；纯数字禁单义）。
2. 查无即诚实，不回退关键词噪声冒充本体（假 CVE/假专利号同理）。
3. 一手源按号直查优先于全文关键词碰巧命中（真号本体第一）。
"""
from __future__ import annotations

import ast
import math
import re
import urllib.parse
from typing import Any

# --------------------------------------------------------------------------
# 形态表（MECE 按解析源穷尽；新族只在此登记加一行加一个分支）
# --------------------------------------------------------------------------

# 带字母前缀的强形态：整串匹配（允许句中抽取时用 finditer 版本）。
_RE_CVE = re.compile(r"(CVE-\d{4}-\d{4,7})", re.I)
_RE_GHSA = re.compile(r"(GHSA-[a-z0-9]{4}-[a-z0-9]{4}-[a-z0-9]{4})", re.I)
_RE_NCT = re.compile(r"(NCT\d{8})", re.I)
_RE_DOI_INLINE = re.compile(r"((?:doi:\s*)?(?:https?://(?:dx\.)?doi\.org/)?10\.\d{4,9}/[^\s\"'<>]+)", re.I)
_RE_ISBN13 = re.compile(r"\b(97[89]\d{10})\b")
_RE_ISBN13_DASH = re.compile(r"\b(97[89](?:-\d+){2,4})\b")
_RE_ISBN10 = re.compile(r"\b(\d{9}[\dXx])\b")
_RE_PATENT_US = re.compile(r"\b(US\d{7,11}[A-Z]\d?)\b", re.I)
_RE_PATENT_CN = re.compile(r"\b(CN\d{9,13}[AYUB])\b", re.I)
_RE_PATENT_EPWO = re.compile(r"\b((?:EP|WO)\d{6,10}[A-Z]\d?)\b", re.I)
_RE_LEI = re.compile(r"\b([0-9A-Z]{18}\d{2})\b")
_RE_CREDIT_CODE = re.compile(r"\b([0-9A-HJ-NPQRTUWXY]{18})\b")
_RE_COORD = re.compile(r"(-?\d{1,3}(?:\.\d+)?)\s*[,，]\s*(-?\d{1,3}(?:\.\d+)?)")
_RE_TICKER_US = re.compile(r"^([A-Z]{1,5}(?:\.[A-Z])?)$")
# 算术表达式：仅当整串像一段可求值的式子时才算锚（窗口、运算符与函数）。
# 纯数字、年份、经纬度对、版本号在 eval 前拦截（见 is_calc_expression）。
_RE_CALC_CHARS = re.compile(r"^[0-9a-z\s\.\+\-\*/%\(\)\^,，×÷π√]+$", re.I)
_RE_CALC_OP = re.compile(r"[\+\-\*/%×÷\^]|\b(?:sqrt|log|ln|sin|cos|tan|pow|abs|pi)\b|π|√", re.I)
_RE_MATH_WORD = re.compile(
    r"\b(?:sqrt|log|ln|sin|cos|tan|pow|abs|pi)\b|(?:平方根|根号|幂|\^|×|÷|\*\*|π|等于多少|等于几)", re.I)
_CALC_ALLOWED_WORDS = frozenset({"sqrt", "log", "ln", "sin", "cos", "tan", "pow", "abs", "pi", "e"})

# 纯数字串形态族：一律候选并列，禁止单义 fastpath（形态碰撞防线）。
_RE_DIGITS = re.compile(r"^(\d{4,10})$")
# 六位标准 A 股码头：0/3 深市、6/9 沪市、8 北京所（688 科创归 6），见 _is_ashare6。


def _is_ashare6(digits: str) -> bool:
    return bool(re.fullmatch(r"[03689]\d{5}", digits or ""))


def _isbn13_valid(digits: str) -> bool:
    """ISBN-13 校验位（mod 10 交替权重）。无连字符的 13 位串还可能是普通长数字，
    校验位通过才作 ISBN 候选（防误判纯数字串）。"""
    d = re.sub(r"\D", "", digits or "")
    if len(d) != 13 or not d.isdigit():
        return False
    s = sum(int(ch) * (1 if i % 2 == 0 else 3) for i, ch in enumerate(d[:12]))
    check = (10 - (s % 10)) % 10
    return check == int(d[12])


def _isbn10_valid(code: str) -> bool:
    """ISBN-10 校验位（mod 11 递减权重）：防止 10 位纯数字串（如时间戳/手机号前缀）绕过纯数字禁单义防线。"""
    c = re.sub(r"[^0-9Xx]", "", code or "")
    if len(c) != 10 or not c[:9].isdigit():
        return False
    total = sum((10 - i) * int(ch) for i, ch in enumerate(c[:9]))
    last = 10 if c[9] in ("X", "x") else int(c[9])
    return (total + last) % 11 == 0


def _coord_valid(a: str, b: str) -> bool:
    """坐标对判据：须各含小数点（防「1,2」整数对与「2024+编号」误吞）且在经纬度域内。"""
    if "." not in str(a) or "." not in str(b):
        return False
    try:
        lat, lon = float(a), float(b)
    except ValueError:
        return False
    return -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0


def _clean_doi_value(raw: str) -> str:
    """句中 DOI 清洗：去 doi:/doi.org 前缀与尾随标点并小写（与 identifier.canonical_doi 同口径，句中版不依赖整串清洗）。"""
    s = str(raw or "").strip().strip("\"'“”")
    while s and s[-1] in ".,;:!?":
        s = s[:-1]
    s = re.sub(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", "", s, flags=re.I)
    return s.rstrip(". ").casefold()


def _desc(kind: str, value: str, canonical: str, mode: str,
          engine_hint: str = "", span: tuple[int, int] | None = None,
          extra: dict[str, Any] | None = None) -> dict[str, Any]:
    d: dict[str, Any] = {
        "kind": kind, "value": value, "canonical": canonical,
        "resolve_mode": mode, "engine_hint": engine_hint,
    }
    if span is not None:
        d["span"] = list(span)
    if extra:
        d.update(extra)
    return d


_STRONG_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("cve", _RE_CVE, "nvd"),
    ("ghsa", _RE_GHSA, "nvd"),
    ("patent", _RE_PATENT_US, "google_patents"),
    ("patent", _RE_PATENT_CN, "google_patents"),
    ("patent", _RE_PATENT_EPWO, "google_patents"),
    ("lei", _RE_LEI, "gleif"),
    ("nct", _RE_NCT, "clinicaltrials"),
)


def find_strong_anchors(text: str) -> list[dict[str, Any]]:
    """句中抽取强形态锚（CVE/GHSA/专利号/LEI 等带前缀规范号），去重保序。

    抽取范围刻意收窄到「前缀已自证形态」的一族；纯数字与裸代码不在此抽取
    （它们形态不自证，句中出现属普通文本，见 detect_anchor 的整串门控）。
    ISBN 须带连字符或通过校验位（_isbn13_valid），纯 13 位数字串两者皆无时
    不抽取，避免把长数字 ID 误当书号。
    """
    s = str(text or "")
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def _add(kind: str, m: re.Match[str], hint: str, canon: str | None = None) -> None:
        val = m.group(1)
        key = (kind, (canon or val).upper())
        if key in seen:
            return
        seen.add(key)
        out.append(_desc(kind, val, canon or val.upper(), "direct", hint,
                          (m.start(1), m.end(1))))

    for kind, pat, hint in _STRONG_PATTERNS:
        for m in pat.finditer(s):
            _add(kind, m, hint)
    for m in _RE_DOI_INLINE.finditer(s):
        # 句中 DOI 须带前缀或带期刊路径斜杠才算锚：裸 `10.xxxx/…` 已经是强形态；
        # 尾随标点由 _clean_doi_value 剥除，避免句号吞入 canonical。
        canon = _clean_doi_value(m.group(1))
        if canon and "/" in canon:
            val = m.group(1)
            key = ("doi", canon.upper())
            if key not in seen:
                seen.add(key)
                out.append(_desc("doi", val, canon, "direct", "", (m.start(1), m.end(1))))
    for m in _RE_ISBN13_DASH.finditer(s):
        if m.group(1).count("-") >= 2:
            _add("isbn", m, "open_library", re.sub(r"\D", "", m.group(1)))
    for m in _RE_ISBN13.finditer(s):
        if _isbn13_valid(m.group(1)):
            _add("isbn", m, "open_library")
    for m in _RE_ISBN10.finditer(s):
        if _isbn10_valid(m.group(1)):
            _add("isbn", m, "open_library", m.group(1).upper())
    return out


def is_calc_expression(text: str) -> bool:
    """整串是否为可独立求值的算术表达式（供 calc 锚与 calc 意图门控共用）。

    拦截线：纯数字、经纬度对（坐标锚处理后另行判定）、版本号（1.2.3 点段）、
    百分比与任意含非数学英文词的自然语言短语，均不算表达式。
    """
    s = str(text or "").strip()
    if not s or len(s) > 120:
        return False
    if _RE_DIGITS.fullmatch(s.replace(" ", "")):
        return False
    if re.fullmatch(r"\d{1,3}(?:\.\d+)?\s*[,，]\s*-?\d{1,3}(?:\.\d+)?", s):
        return False  # 经纬度对归坐标锚
    if re.fullmatch(r"v?\d+(?:\.\d+){1,3}", s, re.I):
        return False  # 版本号
    if not _RE_CALC_CHARS.fullmatch(s):
        return False
    if not _RE_CALC_OP.search(s):
        return False
    # 词表白名单防线：表达式内所有 ASCII 字母词必须属于允许的数学函数/常量集合，
    # 彻底杜绝 logging/single/cost/standard/blog/power 等普通英文词误触发 calc 锚。
    words = [w.lower() for w in re.findall(r"[A-Za-z]+", s)]
    if any(w not in _CALC_ALLOWED_WORDS for w in words):
        return False
    if "-" in s and re.search(r"[A-Za-z]\s*-\s*[A-Za-z]", s):
        return False
    # 至少含数字，或显式运算符连接两个常量（如 pi * e）
    has_digit = bool(re.search(r"\d", s))
    if not has_digit and not (len(words) >= 2 and re.search(r"[\+\-\*/%×÷\^]", s)):
        return False
    return len(re.findall(r"\d+(?:\.\d+)?", s)) >= 2 or bool(_RE_MATH_WORD.search(s))


_CALC_FNS = {"sqrt": math.sqrt, "log": math.log10, "ln": math.log,
             "sin": math.sin, "cos": math.cos, "tan": math.tan,
             "pow": pow, "abs": abs, "pi": math.pi, "π": math.pi,
             "e": math.e}


# 中文数字读法窄口径：单个汉字数字（0-9）与「十/百」数位词（十、十五、一百二十三 ≤999）。
# 只服务算式归一，不做通用中文数字解析器，避免把普通中文句误吞进计算路。
_CN_NUM_CHARS = "零一二三四五六七八九"
# 「十/百」是数位词不是数字字符：并入 token 字符集。入口判据因此也会因它们命中，
# 但归一后仍须过 is_calc_expression 白名单，故「十万个为什么」「百分之五十」
# 这类含数位词但无运算结构的普通句依旧不触发（有钉子测试）。
_CN_UNIT_CHARS = "十百"
_CN_NUM_TOKEN_CHARS = _CN_NUM_CHARS + _CN_UNIT_CHARS
_CN_DIGIT_VAL = {"零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
def _cn_number_token(tok: str) -> int | None:
    """窄口径中文数字读法转整数：≤999（含「十」「十五」「一百零五」「一百二十」）。

    只服务算式归一，不做通用中文数字解析器；「万/亿」与小数读法（零点五）不认，
    越界或形态不符一律 None，由调用方原样保留并交给白名单兜底。
    """
    if not tok or set(tok) - set(_CN_NUM_TOKEN_CHARS):
        return None
    if tok in _CN_DIGIT_VAL:
        return _CN_DIGIT_VAL[tok]
    if tok == "十":
        return 10
    # 百位段：一百 / 一百零五 / 一百二十 / 一百二十三
    if "百" in tok:
        head, _, rest = tok.partition("百")
        if head:
            if head not in _CN_DIGIT_VAL:
                return None
            base = _CN_DIGIT_VAL[head] * 100
        else:
            base = 100
        if not rest:
            return base
        if rest == "十":
            return base + 10
        if len(rest) == 1:
            return base + _CN_DIGIT_VAL[rest] if rest in _CN_DIGIT_VAL else None
        if len(rest) == 2 and rest[1] == "十":
            a = _CN_DIGIT_VAL.get(rest[0])
            return base + a * 10 if a is not None and a > 0 else None
        if len(rest) == 3 and rest[1] == "十":
            a, b = _CN_DIGIT_VAL.get(rest[0]), _CN_DIGIT_VAL.get(rest[2])
            return base + a * 10 + b if a is not None and a > 0 and b is not None else None
        return None
    # 十位段：十五 / 二十 / 二十三
    if "十" in tok:
        if len(tok) == 2 and tok[0] == "十":
            return 10 + _CN_DIGIT_VAL[tok[1]] if tok[1] in _CN_DIGIT_VAL else None
        if len(tok) == 2 and tok[1] == "十":
            a = _CN_DIGIT_VAL.get(tok[0])
            return a * 10 if a is not None and a > 0 else None
        if len(tok) == 3 and tok[1] == "十":
            a, b = _CN_DIGIT_VAL.get(tok[0]), _CN_DIGIT_VAL.get(tok[2])
            return a * 10 + b if a is not None and a > 0 and b is not None else None
    return None


def normalize_chinese_calc(text: str) -> str | None:
    """中文算式归一：把「根号2加对数10等于多少」「3除以2等于多少」这类中文说法转回可求值式子。

    结构判据（2026-12-24 由四词白名单扩面）：含数字（阿拉伯或窄口径中文读法）
    + 二元运算词（加/减/乘/除以/乘以）或次方结构，归一后必须通过
    is_calc_expression 白名单才返回，否则 None。
    普通中文查询（「根号是什么」无数字、「对数函数怎么求导」无运算词收尾）不命中。
    """
    s = str(text or "").strip()
    if not s or len(s) > 120:
        return None
    _has_cn_num = bool(re.search(rf"[{_CN_NUM_TOKEN_CHARS}]", s))
    if not re.search(r"\d", s) and not _has_cn_num:
        return None
    _has_op_word = bool(re.search(r"(加|减|乘以|乘|除以|除号)|[\+\-\*/×÷\^]", s))
    _has_pow = bool(re.search(rf"(?:\d+|[{_CN_NUM_TOKEN_CHARS}]+)的(?:\d+|[{_CN_NUM_TOKEN_CHARS}]+)次方", s))
    if not _has_op_word and not _has_pow and not re.search(r"(根号|平方根|对数|自然对数)", s):
        # 无中文运算结构时只认 ASCII 函数式（如 ln2等于多少）：剥收尾后须为
        # 「数学函数名紧跟数字」形态，补括号归一后过白名单才放行（裸 ln2 过不了
        # is_calc_expression 的 \b 数学词检查，故在此先补括号）。
        _stripped = re.sub(r"(等于多少|等于几|是多少|多少)\s*[？?]?$", "", s).strip()
        if not re.fullmatch(r"(?:sqrt|log|ln|sin|cos|tan|abs)\s*\(?\s*-?\d+(?:\.\d+)?\s*\)?", _stripped):
            return None
    if not re.search(r"(等于多少|等于几|是多少|多少|=|？|\?)\s*$", s):
        # 无收尾问号时仍可归一，但须含明确运算词，避免把「对数表 10」误当算式；
        # 这里要求至少出现一个二元运算词（加/减/乘/除/根号后接数字已由上覆盖）。
        if not _has_op_word:
            return None
    t = s
    t = re.sub(r"(等于多少|等于几|是多少|多少)\s*[？?]?$", "", t).strip()
    t = re.sub(r"[？?]\s*$", "", t).strip()
    # 中文读法先归一：「二的五次方」→ 2**5；二元运算两侧的单个汉字数字/两位数读法转阿拉伯。
    def _pow_sub(m: re.Match[str]) -> str:
        a = m.group(1) if m.group(1).isdigit() else _cn_number_token(m.group(1))
        b = m.group(2) if m.group(2).isdigit() else _cn_number_token(m.group(2))
        return f"{a}**{b}" if a is not None and b is not None else m.group(0)
    t = re.sub(rf"(\d+|[{_CN_NUM_TOKEN_CHARS}]+)的(\d+|[{_CN_NUM_TOKEN_CHARS}]+)次方", _pow_sub, t)
    def _cn_num_sub(m: re.Match[str]) -> str:
        v = _cn_number_token(m.group(1))
        return str(v) if v is not None else m.group(0)
    # 长读法优先（百位段可达三位、十位段最长三位），单字读法兜底；
    # 两侧断言防把「一百二十三」拆成 1 和 23。
    t = re.sub(rf"(?<![\d{_CN_NUM_TOKEN_CHARS}])([{_CN_NUM_TOKEN_CHARS}]+)(?![\d{_CN_NUM_TOKEN_CHARS}])", _cn_num_sub, t)
    t = t.replace("自然对数", "ln").replace("对数", "log")
    t = re.sub(r"(平方根|根号)\s*(\d+(?:\.\d+)?)", r"sqrt(\2)", t)
    # 函数名补括号：此前只前瞻补开括号（`(?=\d)`），闭括号按「总开括号数 - 总闭括号数」
    # 一律追加到串尾，于是「log2加log2」被归一为 log(2+log(2))、sin30加cos60 被归一为
    # sin(30+cos(60)) —— 运算结果静默错误（2026-12-24 实测 log2+log2 得 0.362，应为 0.602）。
    # 现改为：仅当函数名后无括号时，用「参数原子（数字或已带括号的函数调用）」整体
    # 包裹成 `fn(参数)`，使后续运算词替换落在括号外，函数只吃自己的参数。
    _fn_atom = r"-?\d+(?:\.\d+)?|(?:log|ln|sqrt|sin|cos|tan|abs)\(\d+(?:\.\d+)?\)"
    # 断言只排 ASCII 字母数字下划线：中文是 \w，用 (?<!\w) 会把「加对数10」里的
    # log 误判为「前面有词」而跳过（2026-12-24 实测漏补，导致 log10 被当常量）。
    t = re.sub(rf"(?<![A-Za-z0-9_])(log|ln|sqrt|sin|cos|tan|abs)\s*(?=-?\d)({_fn_atom})", r"\1(\2)", t)
    # 口语运算词先吃掉趋向补语与复合词（「十五减去三」→ 15-3、「十乘以十」→ 10*10），
    # 否则「减去」被拆成 -去、「乘以」里的「乘」先被替换后残留「以」。
    t = re.sub(r"减去", "-", t); t = re.sub(r"加上", "+", t); t = re.sub(r"乘上", "*", t)
    t = re.sub(r"乘以", "*", t); t = re.sub(r"除以|除号", "/", t)
    t = t.replace("加", "+").replace("减", "-")
    t = re.sub(r"乘", "*", t)
    t = t.replace("等于", "=").replace(" ", "")
    if "=" in t:
        t = t.split("=")[0]
    t = t.replace("，", ",").replace("。", "")
    if is_calc_expression(t):
        return t
    return None


def eval_calc_expression(expr: str) -> float:
    """安全求值算术表达式（AST 白名单，禁 eval）：仅允许 +-*/%、括号、
    一元负号、sqrt/log/ln/sin/cos/tan/pow/abs 函数与 pi/π 常量。
    任何越界节点抛 ValueError，由调用方诚实降级（禁静默冒充计算）。"""
    s = str(expr or "").replace("×", "*").replace("÷", "/").replace("，", ",")
    _zh = normalize_chinese_calc(s) if any("一" <= c <= "鿿" for c in s) else None
    if _zh is not None:
        s = _zh
    s = re.sub(r"√\s*(\d+(?:\.\d+)?)", r"sqrt(\1)", s)
    s = s.replace("^", "**")
    try:
        tree = ast.parse(s, mode="eval")
    except SyntaxError as e:
        raise ValueError(f"表达式不可解析：{s}") from e

    def _ev(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _ev(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
                return float(node.value)
            raise ValueError("仅允许数字常量")
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            v = _ev(node.operand)
            return -v if isinstance(node.op, ast.USub) else v
        if isinstance(node, ast.BinOp):
            a, b = _ev(node.left), _ev(node.right)
            if isinstance(node.op, ast.Add):
                return a + b
            if isinstance(node.op, ast.Sub):
                return a - b
            if isinstance(node.op, ast.Mult):
                return a * b
            if isinstance(node.op, ast.Div):
                if b == 0:
                    raise ValueError("除零")
                return a / b
            if isinstance(node.op, ast.Mod):
                if b == 0:
                    raise ValueError("取模除零")
                return a % b
            if isinstance(node.op, ast.Pow):
                if abs(b) > 1000 or (abs(a) > 1e6 and abs(b) > 100):
                    raise ValueError("指数超出安全上限")
                res = a ** b
                if not math.isfinite(res):
                    raise ValueError("计算结果溢出")
                return res
            raise ValueError("不支持的运算符")
        if isinstance(node, ast.Name):
            if node.id in _CALC_FNS:
                v = _CALC_FNS[node.id]
                return float(v) if isinstance(v, (int, float)) else (_ for _ in ()).throw(ValueError("函数名不可作常量"))
            if node.id == "e":
                return math.e
            raise ValueError(f"未知常量：{node.id}")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            fn = _CALC_FNS.get(node.func.id)
            if fn is None or not callable(fn):
                raise ValueError(f"未知函数：{node.func.id}")
            if node.keywords:
                raise ValueError("不支持关键字参数")
            return float(fn(*[_ev(a) for a in node.args]))
        raise ValueError(f"不允许的表达式节点：{type(node).__name__}")

    return _ev(tree)


def detect_anchor(text: Any, *, intent: str | None = None) -> dict[str, Any] | None:
    """整串锚定判据：返回锚描述符或 None（None = 普通关键词查询，走原管线）。

    force_intent（显式 --intent 已钉域）时：纯数字串在 academic 语境下可判为
    pmid（用户已声明语境，碰撞由声明消解）；其余语境（含无意图普通查询）纯
    数字只返回 disambiguate 候选（ashare/hkcode/pmid 三族并列），由调用方
    决定是否并列交付，绝不单义拦截到某一族。带前缀强形态（CVE/专利号/ISBN/
    LEI/GHSA）与坐标对、整串算式为单义直达；URL 与学术强标识不在本层判定
    （归 identifier 与 plan 分流），避免双真源。
    """
    s = str(text or "").strip()
    if not s or len(s) > 300:
        return None
    if any(ch.isspace() for ch in s):
        # 含空格（词组/句子）只认算式（式子含空格合法）与坐标（中英文逗号两端可带空格且须在经纬度域内）。
        if is_calc_expression(s):
            return _desc("calc", s, s, "compute", "wolframalpha")
        m = _RE_COORD.fullmatch(s)
        if m and _coord_valid(m.group(1), m.group(2)):
            return _desc("coordinate", s, f"{m.group(1)},{m.group(2)}", "object",
                         "local_openstreetmap")
        # 中文算式（根号2加对数10等于多少）：归一成功才算锚，普通中文句不触发。
        _zh_calc = normalize_chinese_calc(s)
        if _zh_calc is not None:
            return _desc("calc", s, _zh_calc, "compute", "wolframalpha")
        # 句中单强锚收口（NCT/DOI）：整串含恰一个强形态且其余为短语境词时直达，
        # 让「NCTxxxx 临床试验」「请核查 DOI 是否真实」回到核验路而非通用冒充；
        # 多锚句仍回 None 交正常管线多路召回（避免单锚截胡多问句）。
        _strong = find_strong_anchors(s)
        if len(_strong) == 1 and _strong[0]["kind"] in ("nct", "doi"):
            return _strong[0]
        return None
    s_clean = s.strip("\"'“”")
    # 强形态（前缀自证）：CVE/GHSA/专利/LEI——其余 ISBN 须校验位或连字符。
    for kind, pat, hint in _STRONG_PATTERNS:
        m = pat.fullmatch(s_clean)
        if m:
            return _desc(kind, m.group(1), m.group(1).upper(), "direct", hint)
    m = _RE_ISBN13_DASH.fullmatch(s_clean)
    if m:
        return _desc("isbn", m.group(1), re.sub(r"\D", "", m.group(1)), "direct", "open_library")
    if _RE_ISBN13.fullmatch(s_clean) and _isbn13_valid(s_clean):
        return _desc("isbn", s_clean, s_clean, "direct", "open_library")
    m = _RE_ISBN10.fullmatch(s_clean)
    if m and _isbn10_valid(m.group(1)):
        return _desc("isbn", m.group(1), m.group(1).upper(), "direct", "open_library")
    m = _RE_COORD.fullmatch(s_clean)
    if m and _coord_valid(m.group(1), m.group(2)):
        return _desc("coordinate", s_clean, s_clean, "object", "local_openstreetmap")
    if is_calc_expression(s_clean):
        return _desc("calc", s_clean, s_clean, "compute", "wolframalpha")
    _zh_calc2 = normalize_chinese_calc(s_clean)
    if _zh_calc2 is not None:
        return _desc("calc", s_clean, _zh_calc2, "compute", "wolframalpha")
    md = _RE_DIGITS.fullmatch(s_clean)
    if md:
        digits = md.group(1)
        if (intent or "") == "academic" and len(digits) >= 5:
            return _desc("pmid", digits, digits, "direct", "europepmc")
        # 四位年份（1900-2099）不进任何候选：年份是最常见的纯数字查询语义，
        # 判为 pmid/hkcode 候选只会污染普通检索（年份防线与 identifier 同步）。
        if len(digits) == 4 and 1900 <= int(digits) <= 2099:
            return None
        cands: list[dict[str, str]] = []
        if _is_ashare6(digits):
            cands.append({"kind": "ashare", "engine_hint": "sina_quote"})
        if len(digits) >= 5:
            cands.append({"kind": "pmid", "engine_hint": "europepmc"})
        if len(digits) in (4, 5):
            cands.append({"kind": "hkcode", "engine_hint": "sina_quote"})
        if not cands:
            return None
        return _desc("numeric_code", digits, digits, "disambiguate", "",
                     extra={"candidates": cands})
    mt = _RE_TICKER_US.fullmatch(s_clean)
    if mt and len(s_clean) >= 1 and any(c.isalpha() for c in s_clean):
        # 裸字母代码形态多义（单词/缩略语/股票代码），只在短串（<=5 含点号）时提示，
        # 不拦截：其判读归路由层（us_stock 硬编码名单），锚层仅回显候选供展示。
        return _desc("ticker", s_clean, s_clean.upper(), "disambiguate", "finviz",
                     extra={"candidates": [{"kind": "ticker", "engine_hint": "finviz"}]})
    return None


def anchor_object_url(anchor: dict[str, Any]) -> str:
    """由锚生成一手源对象 URL（供行回显与跳转；无 URL 时回空串）。"""
    kind = str(anchor.get("kind") or "")
    canon = str(anchor.get("canonical") or "")
    if kind == "cve":
        return f"https://nvd.nist.gov/vuln/detail/{canon}"
    if kind == "ghsa":
        return f"https://github.com/advisories/{canon}"
    if kind == "patent":
        # Google Patents 以号本体寻址，尾随种类码（B1/B2/A1）须剥除（实测带码 404）。
        base = re.sub(r"[A-Z][0-9]*$", "", canon.upper())
        return f"https://patents.google.com/patent/{base}"
    if kind == "isbn":
        return f"https://openlibrary.org/isbn/{canon}"
    if kind == "lei":
        return f"https://search.gleif.org/#/record/{canon}"
    if kind == "nct":
        return f"https://clinicaltrials.gov/study/{canon.upper()}"
    if kind == "doi":
        return f"https://doi.org/{canon}"
    if kind == "coordinate":
        lat, _, lon = canon.partition(",")
        return f"https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map=14/{lat}/{lon}"
    if kind == "calc":
        return "https://www.wolframalpha.com/input?i=" + urllib.parse.quote(str(anchor.get("value") or ""))
    return ""


__all__ = [
    "detect_anchor", "find_strong_anchors", "is_calc_expression",
    "eval_calc_expression", "anchor_object_url", "normalize_chinese_calc",
]
