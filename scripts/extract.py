#!/usr/bin/env python3
"""extract.py — 结构化数据提取（抓取走 fetch_v3 降级链）"""
import json, re, sys
from html.parser import HTMLParser
from cli_io import dumps, dumps_pretty
from fetch_v3 import fetch_v3 as _fetch3
def _extract_fetch(url: str, max_chars: int, timeout: int, raw: bool = True) -> dict:
    r = _fetch3(url, max_chars=max_chars, timeout=float(timeout), need_html=raw)
    out = {"url": r["url"], "content": r.get("content", ""), "success": r["success"], "error": r.get("error", "")}
    if raw: out["html"] = r.get("html", "")
    return out
class TableExtractor(HTMLParser):
    def __init__(self): super().__init__(); self.tables = []; self._table_depth = 0; self._rows = []; self._row = []; self._cell = []; self._in_cell = False
    def handle_starttag(self, tag, attrs):
        if tag == 'table':
            self._table_depth += 1
            if self._table_depth == 1: self._rows = []
        elif self._table_depth == 1 and tag in ('td','th'): self._in_cell = True; self._cell = []
        elif self._table_depth == 1 and tag == 'tr': self._row = []
    def handle_endtag(self, tag):
        if tag in ('td','th') and self._in_cell: self._in_cell = False; self._row.append(''.join(self._cell).strip())
        elif tag == 'tr' and self._table_depth == 1 and self._row: self._rows.append(self._row)
        elif tag == 'table' and self._table_depth:
            self._table_depth -= 1
            if self._table_depth == 0 and self._rows:
                headers = self._rows[0]
                table = [{headers[i]: row[i] if i < len(row) else '' for i in range(len(headers))} for row in self._rows[1:]]
                self.tables.append(table)
    def handle_data(self, data):
        if self._in_cell: self._cell.append(data)
def extract_tables(html): ext = TableExtractor(); ext.feed(html); return ext.tables
def extract_metadata(html):
    meta = {}; title_m = re.search(r'<title>(.*?)</title>', html, re.I|re.S)
    if title_m: meta['title'] = title_m.group(1).strip()
    for pattern in [r'<meta\s+name=["\']description["\']\s+content=["\'](.*?)["\']', r'<meta\s+content=["\'](.*?)["\']\s+name=["\']description["\']']:
        m = re.search(pattern, html, re.I)
        if m: meta['description'] = m.group(1).strip(); break
    for prop in ['og:title','og:description','og:image']:
        m = re.search(rf'property=["\']{prop}["\']\s+content=["\'](.*?)["\']', html, re.I)
        if m: meta[prop] = m.group(1).strip()
    return meta
def extract_jsonld(html):
    results = []
    for m in re.finditer(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.S|re.I):
        try: results.append(json.loads(m.group(1)))
        except Exception: pass  # 非 JSON 的 ld+json 块跳过；裸 except 会连 Ctrl-C 一起吞
    return results
def _load_schema_file(path: str) -> dict:
    import yaml
    doc = yaml.safe_load(open(path, encoding='utf-8')) or {}
    if not isinstance(doc, dict) or not isinstance(doc.get('fields'), list) or not doc.get('fields'):
        raise ValueError(f'schema 文件无效（需含 fields 列表）：{path}')
    return doc

if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser(); p.add_argument('target', nargs='?', metavar='URL'); p.add_argument('--url'); p.add_argument('--mode', default='all', choices=['tables','metadata','jsonld','all'])
    p.add_argument('--schema-file', default='', help='手动套用指定 YAML schema（不经 LLM，离线/测试场景）')
    p.add_argument('--describe', default='', help='自然语言描述 → 经本地 LLM 通道生成选择器 schema 并落盘到该 host 缓存')
    p.add_argument('--json', action='store_true', help='输出完整 JSON（默认为 3000 字符截断预览）'); args = p.parse_args(); url = args.url or args.target
    if not url: p.error('需要 URL：argo extract <url>，或 --url <url>')
    result = _extract_fetch(url, 50000, 15)
    if not result['success']: print(dumps({'error': result.get('error')})); sys.exit(1)
    html = result.get('html') or result.get('content') or ''; output = {}
    if args.mode in ('tables','all'): output['tables'] = extract_tables(html)
    if args.mode in ('metadata','all'): output['metadata'] = extract_metadata(html)
    if args.mode in ('jsonld','all'): output['jsonld'] = extract_jsonld(html)
    # schema 驱动套用：显式 --schema-file > --describe 生成（含落盘）> 同域缓存自动套用
    import extract_schema as _xs
    _schema = None; _schema_source = ''
    if args.schema_file:
        try:
            _schema = _load_schema_file(args.schema_file); _schema_source = 'file'
        except Exception as e:
            print(dumps({'error': str(e)[:300]})); sys.exit(1)
    if _schema is None and args.describe:
        try:
            _schema = _xs.generate_schema(html, args.describe)
            _path = _xs.save_schema(url, _schema); _schema_source = f'generated:{_path}'
        except Exception as e:
            print(dumps({'error': str(e)[:300]})); sys.exit(1)
    if _schema is None:
        _schema = _xs.load_schema(url); _schema_source = 'cache' if _schema else ''
    if _schema is not None:
        _structured = _xs.apply_schema(html, _schema)
        output['structured'] = _structured; output['schema_source'] = _schema_source
        if _schema_source == 'cache':
            _xs.record_outcome(url, _xs.schema_hit(_structured))
            _now = _xs.load_schema(url)
            if _now is not None and _now.get('disabled'):
                output['schema_auto_disabled'] = True
    out = dumps(output)
    print(out if args.json else out[:3000])
