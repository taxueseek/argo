#!/usr/bin/env python3
"""readability_extract.py — 正文提取（readability 密度法，纯标准库）"""
from __future__ import annotations
import re
from html.parser import HTMLParser
from typing import Any, Callable, Sequence
from net_proxy import open_url  # 出口调度唯一入口（issue #13 同类修复）
SKIP_TAGS = {"script", "style", "nav", "header", "footer", "aside", "noscript", "iframe", "form", "button", "dialog"}
CONTAINER_TAGS = {"div", "article", "main", "section", "blockquote"}
# th 与 td 同等对待：表头是表格的一等公民。FORMER BUG（2026-12-19 实测
# commandcode.ai/models）：th 不在 BLOCK_TAGS 时，表头文字不会 flush 成块，
# 会滞留在 _current 里黏到首个 td 上（「EndpointMethodFormat`...chat/completions`」），
# 页首行因此读不出列名。th 在 _flush_block 里与 td 同走 min_chars=2 的短块通道。
BLOCK_TAGS = {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "pre", "td", "th"}
TAG_WEIGHT = {
    "article": 1.5, "main": 1.5, "blockquote": 1.2, "p": 1.1,
    "td": 1.0, "div": 1.0, "section": 0.9, "pre": 1.0,
    "h1": 0.6, "h2": 0.6, "h3": 0.6, "h4": 0.6, "h5": 0.6, "h6": 0.6,
    "li": 0.5, "tr": 0.5,
}
MIN_BLOCK_CHARS = 30  # 短块直接丢弃（按钮/面包屑/导航项）
MAX_BLOCK_CHARS = 6000  # 超过视为容器包全页，不额外加分（防 div 吞全页）
MIN_DENSITY = 0.55
EDGE_DEPTH_SLACK = 2          # 标题/导语常比正文段落浅 1~2 层
INTERIOR_MAX_LINK = 0.5       # 核心组之间：链接占比低于一半即正文
EDGE_MAX_LINK = 0.5           # 两侧扩展的同一上限（标签云/分享/相关文章在此被拦）
EDGE_TRAILING_LONE_MAX = 80   # 尾部孤立短块上限：版权行、备案号不成段
EDGE_CROSS_BARRIER_MIN = 3    # 跨过尾部屏障的最小块数：一行文内链接不至于截断正文
# 表格组保底（2026-12-19 实测 commandcode.ai/docs/provider 修复）：_group_score 按
# 块数开方归一后，长表格（上百格）的单格均分会被摊薄到正文阈值之下而整表丢失，
# 典型的「44 格大表 6.2 分 vs 3 格小表 3.1 分」——归一惩罚的正是信息最密的表。
# 下方 _is_substantial_table_group 用「纯文本总量」而非归一分判保底：组内非链接
# 纯文本 >= 该门槛的表格组，其归一分按组内最大单格分计（下限），不再被块数摊薄；
# 文本不足的豆芽表格仍按原阈值过滤，正文区的导航小表不会因此泛滥进正文。
TABLE_KEEP_MIN_PLAIN_CHARS = 400  # 表格组保底门槛：组内非链接纯文本下限（字符）
SKIP_BARRIER_MIN_CHARS = 20   # 被跳过区域（nav/form/iframe…）至少含这么多字才算屏障
EDGE_SKIP = "skip"            # 向前扩展：这组不要，但不是终点（见 _edge_ok）
TRAILER_HEADING_RE = re.compile(
    r"(?i)(\d+\s*)?\b(comments?|replies|responses|discussion|trackbacks?|"
    r"leave (a |your )?(reply|comment)|add (a |your )?comment|reader interactions?)\b"
    r"|发表评论|留下评论|添加评论|条评论|评论|留言|迴響"
)

class TextBlock:
    """一个正文候选块。"""
    __slots__ = ("text", "link_chars", "depth", "weight", "start", "end",
                 "is_heading", "is_code", "kind", "row_id", "plain_chars",
                 "after_barrier", "container")
    def __init__(self, text: str, link_chars: int, depth: int, weight: float,
                 is_heading: bool = False, kind: str = "text", row_id: int = -1):
        self.text = text; self.link_chars = link_chars; self.depth = depth; self.weight = weight
        self.start = -1  # 文档序占位，由收集器赋值
        self.end = -1; self.is_heading = is_heading
        self.is_code = False  # <pre> 代码块：尾部的短代码块不按「孤立短句」处理
        self.plain_chars = len(text); self.after_barrier = ""
        self.container: tuple[int, ...] = ()
        self.kind = kind; self.row_id = row_id
    @property
    def chars(self) -> int:
        return len(self.text)
    @property
    def density(self) -> float:
        """去空格字符占比（块文本的紧凑度）。"""
        non_space = len(self.text.replace(" ", "").replace("\n", "")); return non_space / max(self.chars, 1)
    @property
    def score(self) -> float:
        """readability 密度分：惩罚链接文本，加权标签。"""
        base = (self.chars - 2 * self.link_chars) / max(self.chars + 1, 1); base *= self.density / (MIN_DENSITY * 1.2); base *= self.weight
        if self.chars < 80 and not self.is_heading:
            base *= 0.6  # 短块降权（可能是导航项）；标题短但信息密度高，不降权
        if self.chars > MAX_BLOCK_CHARS:
            base *= MAX_BLOCK_CHARS / self.chars  # 超长块降权（容器吞全页）
        return base

class ReadabilityExtractor(HTMLParser):
    """基于 readability 密度法的正文提取器（保持文档顺序）。"""
    def __init__(self):
        super().__init__(); self._in_skip = 0; self._link_depth = 0
        self._current: list[str] = []
        self._current_link: list[str] = []
        self._depth = 0
        self._blocks: list[TextBlock] = []
        self._container_stack: list[tuple[int, int]] = []  # 当前容器层级的 (块索引起点, 容器序号)
        self._container_seq = 0                           # 容器开标签计数：块所属最近容器的身份证
        self._row_id = 0; self.title = ""; self._in_title = False; self._barrier_pending = ""; self._skip_chars = 0
        self._current_plain: list[str] = []   # 与 _current 同步，但不含 Markdown 语法
        self._inline_stack: list[dict] = []   # 行内包裹（a / code）
        self._pre_depth = 0                   # 处于 <pre> 内的深度
        self._code_buf: list[str] = []        # <pre> 内的原始文本
        self._code_lang = ""                  # code 的 language-xxx
        self._list_stack: list[str] = []      # "ul" / "ol"
        self._ol_count: list[int] = []        # 有序列表计数器
        self._quote_depth = 0                 # 引用嵌套深度
        self._edit_section_depth = 0
    def handle_starttag(self, tag, attrs):
        if tag == "title": self._in_title = True
        if tag in SKIP_TAGS:
            self._in_skip += 1; return
        if self._in_skip: return
        a = dict(attrs)
        if self._edit_section_depth:
            if tag == "span": self._edit_section_depth += 1
            return
        if tag == "span" and "mw-editsection" in (a.get("class") or "").split():
            self._edit_section_depth = 1; return
        if tag == "img":
            alt = (a.get("alt") or "").strip(); src = (a.get("src") or "").strip()
            if src:
                self._current.append(f"![{alt}]({src})")
                if alt:
                    self._current_plain.append(alt)
        if tag in CONTAINER_TAGS | BLOCK_TAGS: self._depth += 1
        if tag == "a":
            self._link_depth += 1
            self._inline_stack.append({"kind": "a", "href": (a.get("href") or "").strip(),
                                       "buf": []})
        elif tag == "code":
            cls = a.get("class") or ""
            m = re.search(r"language-([\w+#-]+)", cls)
            if self._pre_depth:
                if m: self._code_lang = m.group(1)
            else:
                self._inline_stack.append({"kind": "code", "href": "", "buf": []})
        elif tag == "pre":
            self._pre_depth += 1; self._code_buf = []; self._code_lang = ""
        elif tag in ("ul", "ol"):
            self._list_stack.append(tag)
            if tag == "ol":
                self._ol_count.append(0)
        elif tag == "blockquote": self._quote_depth += 1
        if tag in CONTAINER_TAGS:
            self._container_seq += 1; self._container_stack.append((len(self._blocks), self._container_seq))
    def handle_endtag(self, tag):
        if self._edit_section_depth:
            if tag == "span": self._edit_section_depth -= 1
            return
        if tag == "title": self._in_title = False
        if tag in SKIP_TAGS:
            if self._in_skip and self._skip_chars >= SKIP_BARRIER_MIN_CHARS: self._barrier_pending = "skip"
            self._in_skip = max(0, self._in_skip - 1); self._skip_chars = 0; return
        if self._in_skip: return
        if tag == "a": self._link_depth = max(0, self._link_depth - 1)
        if tag in ("a", "code") and self._inline_stack:
            w = self._inline_stack.pop(); txt = "".join(w["buf"]).strip()
            if txt:
                self._current_plain.append(txt)
            if txt:
                if w["kind"] == "a" and w["href"]:
                    self._current.append(f"[{txt}]({w['href']})")
                elif w["kind"] == "code":
                    self._current.append(f"`{txt}`")
                else:
                    self._current.append(txt)
        if tag == "pre":
            self._pre_depth = max(0, self._pre_depth - 1)
            if self._pre_depth == 0:
                raw = "".join(self._code_buf).strip("\n"); self._code_buf = []
                if raw:
                    fence = f"```{self._code_lang}" if self._code_lang else "```"; self._current.append(f"{fence}\n{raw}\n```")
                self._code_lang = ""
        if tag in ("ul", "ol") and self._list_stack:
            popped = self._list_stack.pop()
            if popped == "ol" and self._ol_count:
                self._ol_count.pop()
        if tag == "blockquote":
            self._quote_depth = max(0, self._quote_depth - 1)
            if self._current and "".join(self._current).strip():
                self._flush_block("blockquote")
        if tag in CONTAINER_TAGS:
            start = self._container_stack.pop()[0] if self._container_stack else None
            if start is not None and len(self._blocks) == start:
                self._current = []; self._current_link = []; self._current_plain = []
        if tag == "tr": self._row_id += 1
        elif tag in BLOCK_TAGS:
            self._flush_block(tag)
        if tag in CONTAINER_TAGS | BLOCK_TAGS: self._depth = max(0, self._depth - 1)
    def handle_data(self, data):
        if self._edit_section_depth: return
        if self._in_title:
            self.title += data; return
        if self._in_skip:
            self._skip_chars += len(data.strip()); return
        if not data.strip(): return
        if self._pre_depth:
            self._code_buf.append(data); self._current_plain.append(data); return
        if self._inline_stack:
            self._inline_stack[-1]["buf"].append(data)
        else:
            self._current.append(data); self._current_plain.append(data)
        if self._link_depth > 0:
            self._current_link.append(data)
    def _struct_prefix(self, tag: str) -> str:
        """块级结构前缀（Markdown）。`li` 会推进有序列表计数。"""
        if tag.startswith("h") and len(tag) == 2 and tag[1].isdigit():
            return "#" * int(tag[1]) + " "
        if tag == "li":
            if self._list_stack and self._list_stack[-1] == "ol" and self._ol_count:
                self._ol_count[-1] += 1
                return f"{self._ol_count[-1]}. "
            return "- "
        return ""
    def _flush_block(self, tag: str) -> None:
        raw = "".join(self._current).strip(); plain = "".join(self._current_plain).strip(); link_chars = len("".join(self._current_link).strip()); self._current = []; self._current_link = []
        self._current_plain = []; is_heading = tag.startswith("h") and len(tag) == 2 and tag[1].isdigit()
        if link_chars and link_chars >= len(plain) and not is_heading:
            self._barrier_pending = "links"; return
        min_chars = 2 if tag in ("td", "th") else (6 if is_heading else MIN_BLOCK_CHARS)
        if len(plain) < min_chars: return
        if tag == "blockquote": text = "\n".join("> " + ln for ln in raw.split("\n") if ln.strip())
        else:
            text = self._struct_prefix(tag) + raw
        weight = TAG_WEIGHT.get(tag, 1.0); kind = "cell" if tag in ("td", "th") else "text"
        block = TextBlock(text, link_chars, self._depth, weight,
                          is_heading=is_heading, kind=kind, row_id=self._row_id)
        block.start = len(self._blocks); block.end = block.start + 1; block.plain_chars = len(plain); block.is_code = tag == "pre"; block.container = tuple(seq for _, seq in self._container_stack)
        block.after_barrier = self._barrier_pending; self._barrier_pending = ""; self._blocks.append(block)
    def extract(self, max_chars: int = 8000) -> list[str]:
        """按文档顺序返回正文段（容器归并后）。"""
        if not self._blocks: return []
        merged = self._build_groups()
        if not merged: return []
        max_score = max(s for s, _ in merged); threshold = max_score * 0.6; keep = [s >= threshold for s, _ in merged]
        # 表格保底：纯文本总量达标的表格组，其归一化分组分会被长表摊薄而误杀。
        # 这类组直接保底保留（下限取组内最大单格分），正文选择仍由后续 span 补全
        # 与 _edge_ok 统一收口——保底只放宽「是否入选」，不跳过链接/屏障纪律。
        for i, (s, g) in enumerate(merged):
            if not keep[i] and self._is_substantial_table_group(g):
                merged[i] = (max(s, max(b.score for b in g)), g)
                keep[i] = True
        self._complete_article_span(merged, keep); kept = [g for (_, g), k in zip(merged, keep) if k]
        kept.sort(key=lambda g: g[0].start)  # 文档顺序
        parts: list[str] = []
        total = 0
        for group in kept:
            text = self._join_group(group)
            if not text.strip(): continue
            if max_chars > 0 and total + len(text) > max_chars:
                remaining = max_chars - total
                if remaining > 200:
                    parts.append(text[:remaining].rstrip())
                break
            parts.append(text); total += len(text)
        return parts
    def _build_groups(self) -> list[tuple[float, list[TextBlock]]]:
        """按容器深度分组归并：同一深度且相邻的块合并成一段，返回 (得分, 块列表)。"""
        merged: list[tuple[float, list[TextBlock]]] = []
        current_group: list[TextBlock] = []
        current_depth = 0
        for block in self._blocks:
            if not current_group:
                current_group = [block]; current_depth = block.depth; continue
            crossed = block.after_barrier == "skip" or (block.after_barrier == "links" and not self._same_lineage(current_group[-1], block)); trailer = (block.is_heading
                       and TRAILER_HEADING_RE.search(block.text) is not None)
            if block.depth == current_depth and not crossed and not trailer:
                current_group.append(block); continue
            merged.append((self._group_score(current_group), current_group)); current_group = [block]; current_depth = block.depth
        if current_group:
            merged.append((self._group_score(current_group), current_group))
        return merged
    @staticmethod
    def _join_group(blocks: Sequence[TextBlock]) -> str:
        """组装一组块：同行单元格用 ` | ` 连接，其余块逐行。"""
        parts: list[str] = []
        cells: list[str] = []
        cur_row = None
        for b in blocks:
            if b.kind == "cell":
                if cells and b.row_id != cur_row:
                    parts.append(" | ".join(cells)); cells = []
                cells.append(b.text); cur_row = b.row_id; continue
            if cells:
                parts.append(" | ".join(cells)); cells = []; cur_row = None
            parts.append(b.text)
        if cells:
            parts.append(" | ".join(cells))
        return "\n".join(parts)
    @staticmethod
    def _is_substantial_table_group(group: Sequence[TextBlock]) -> bool:
        """是否够格被保底的「实例表格」组：全部成员为单元格，且非链接纯文本总量达标。

        纯文本（plain_chars）只数非链接锚文本，导航小表的链接占比高、总量小，
        双重条件下基本进不来；门槛之下的豆芽表格走原阈值路径，不受影响。
        """
        if not group or any(b.kind != "cell" for b in group): return False
        return sum(b.plain_chars - b.link_chars for b in group) >= TABLE_KEEP_MIN_PLAIN_CHARS
    @staticmethod
    def _group_score(blocks: Sequence[TextBlock]) -> float:
        """一组块的总分：求和归一化到块数，避免容器内块数虚高。"""
        if not blocks: return 0.0
        return sum(b.score for b in blocks) / max(len(blocks) ** 0.5, 1)
    @staticmethod
    def _link_ratio(group: Sequence[TextBlock]) -> float:
        """一组块的链接文字占比（按纯文本视图算，Markdown 语法不计入分母）。"""
        plain = sum(b.plain_chars for b in group if not b.is_heading)
        if not plain: return 0.0
        return sum(b.link_chars for b in group if not b.is_heading) / plain
    def _complete_article_span(self, merged: Sequence[tuple[float, list[TextBlock]]],
                               keep: list[bool]) -> None:
        """把被长度阈值误杀的正文组补回来，就地改写 keep。"""
        if not any(keep): return
        groups = [g for _, g in merged]; lo = keep.index(True)
        hi = len(keep) - 1 - keep[::-1].index(True)
        for i in range(lo + 1, hi):
            if not keep[i] and self._link_ratio(groups[i]) < INTERIOR_MAX_LINK: keep[i] = True
        floor_depth = max(1, min(g[0].depth for g, k in zip(groups, keep) if k)
                          - EDGE_DEPTH_SLACK)
        i = lo - 1
        while i >= 0:
            verdict = self._edge_ok(groups[i], floor_depth, leading=True,
                                    anchor=groups[i + 1][0])
            if verdict is False: break
            if verdict is True: keep[i] = True
            i -= 1
        i = hi + 1
        while i < len(groups) and self._edge_ok(groups[i], floor_depth, leading=False,
                                                anchor=groups[i - 1][-1]):
            keep[i] = True; i += 1
        last = i - 1
        if last > hi and all(b.is_heading for b in groups[last]): keep[last] = False
        self._strip_trailing_strays(groups, keep)
    @staticmethod
    def _same_lineage(a: TextBlock, b: TextBlock) -> bool:
        """两块是否在同一容器的祖先链上（同容器，或一方是另一方的父/子容器）。"""
        x, y = a.container, b.container
        return x[:len(y)] == y or y[:len(x)] == x
    @staticmethod
    def _has_prose_at_depth(group: Sequence[TextBlock], depth: int) -> bool:
        """这组里有没有一段「正文深度上」的成段文字（非标题、非代码、≥40 字）。"""
        return any(not b.is_heading and not b.is_code and b.depth >= depth
                   and b.plain_chars >= 40 for b in group)
    def _near_title(self, group: Sequence[TextBlock]) -> bool:
        """这组是否紧贴页面主标题（<h1> 或与 <title> 相符的标题）："""
        title_key = re.sub(r"[\W_]+", "", self.title).lower(); lo = max(0, group[0].start - 2)
        for b in self._blocks[lo:group[-1].end]:
            if not b.is_heading: continue
            body = b.text.lstrip()
            if body.startswith("# ") and not body.startswith("## "):
                return True
            key = re.sub(r"[\W_]+", "", body.lstrip("#")).lower()
            if len(key) >= 4 and key in title_key: return True
        return False
    def _strip_trailing_strays(self, groups: Sequence[list[TextBlock]],
                               keep: list[bool]) -> None:
        """去掉正文末尾的孤立短句：版权行、备案号、推广语。"""
        for g, k in reversed(list(zip(groups, keep))):
            if not k: continue
            blocks = g
            while len(blocks) >= 2:
                last, prev = blocks[-1], blocks[-2]
                if (last.is_heading or last.is_code
                        or last.plain_chars >= EDGE_TRAILING_LONE_MAX
                        or self._same_lineage(last, prev)):
                    break
                blocks.pop()
            break
    def _edge_ok(self, group: Sequence[TextBlock], floor_depth: int,
                 leading: bool, anchor: TextBlock) -> bool | str:
        """核心组外侧的一组能否并入正文；anchor 是已并入的相邻组的那一块。"""
        if group[0].depth < floor_depth or self._link_ratio(group) >= EDGE_MAX_LINK: return False
        if leading:
            nxt = group[-1].end
            if nxt < len(self._blocks) and self._blocks[nxt].after_barrier:
                lead_ok = (self._has_prose_at_depth(group, floor_depth + EDGE_DEPTH_SLACK)
                           and self._near_title(group))
                if not lead_ok and len(group) < EDGE_CROSS_BARRIER_MIN: return False
        else:
            if any(b.is_heading and TRAILER_HEADING_RE.search(b.text) for b in group): return False
            if group[0].after_barrier and len(group) < EDGE_CROSS_BARRIER_MIN: return False
        if len(group) == 1:
            block = group[0]
            if block.is_heading: return True
            if block.is_code: return True
            if block.plain_chars < EDGE_TRAILING_LONE_MAX: return EDGE_SKIP if leading else False
            if (not self._same_lineage(block, anchor)
                    and not (leading and block.depth >= floor_depth + EDGE_DEPTH_SLACK)):
                return False
        return True

def extract_readability(html: str, max_chars: int = 8000) -> tuple[str, str]:
    """提取正文（readability 密度法）与标题。

    主路保持纯标准库实现（契约见 tests/test_readability_extract.py）。仅当主路
    返回空正文时，用可选依赖 trafilatura 救回畸形 HTML 等主路漏掉的页面；
    未安装、开关关闭或救回结果仍为空时原样返回空，不改主路行为。
    """
    ext = ReadabilityExtractor()
    try:
        ext.feed(html)
    except Exception:
        pass
    parts = ext.extract(max_chars=max_chars)
    content = "\n\n".join(parts)
    if content.strip():
        return content, ext.title.strip()
    fallback = _trafilatura_fallback(html, max_chars)
    return (fallback, ext.title.strip()) if fallback else ("", ext.title.strip())


def _trafilatura_fallback(html: str, max_chars: int) -> str:
    """仅救主路空结果的可选兜底：畸形页等主路无产出时才尝试。

    实测（2026-12-15，Python 3.14 / trafilatura 2.4.0，6 个真实页面 + 37 条契约夹具）：
    整替换会丢 12/37 条契约（纯链接块、按钮页、面包屑、评论区尾巴全会漏入），
    且大页耗时 3.5~4.5 倍，故只作空结果兜底。未装依赖时静默返回空。
    开关：ARGO_TRAFILATURA_FALLBACK=0 关闭（默认开）。
    """
    import os as _os
    if _os.environ.get("ARGO_TRAFILATURA_FALLBACK", "1").strip().lower() in ("0", "false", "no", "off"):
        return ""
    try:
        import trafilatura
    except ImportError:
        return ""
    try:
        out = trafilatura.extract(
            html, output_format="markdown", include_links=True,
            include_images=True, favor_recall=True)
    except Exception:
        return ""
    if not out or not out.strip():
        return ""
    # 救回守卫：纯链接页 / 纯按钮页 trafilatura 本身会把标签文字当正文漏出，
    # 而主路契约要求这两类页面返回空（见 TestReadabilityExtract 两条空页契约）。
    # 只放行「含成段正文（>=40 字非链接行）」的救回结果，余者保持空。
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    if not any(len(re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", ln).strip()) >= 40
               and not ln.startswith(("[", "-", "*", "#"))
               for ln in lines):
        return ""
    return out[:max_chars] if max_chars and max_chars > 0 else out

def score_blocks(query: str, parts: Sequence[str]) -> list[tuple[float, str]]:
    """P1 预留：按 query 对正文段精排（BM25/余弦占位，未实现）。"""
    _ = query; return [(0.0, p) for p in parts]
if __name__ == "__main__":
    import sys
    import urllib.request
    url = sys.argv[1] if len(sys.argv) > 1 else "https://docs.python.org/3/"
    req = urllib.request.Request(url, headers={"User-Agent": "unified-search/2.5"})
    with open_url(req, timeout=10) as r:
        raw = r.read(400000).decode("utf-8", errors="replace")
    content, title = extract_readability(raw, max_chars=2000)
    print(f"标题: {title}")
    print(f"正文长度: {len(content)}")
    print(content[:600])
