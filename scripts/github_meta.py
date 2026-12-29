#!/usr/bin/env python3
"""github_meta.py — GitHub 仓库页元数据提取（stars/forks/license/description）。

GitHub 仓库页的正文提取（readability）只拿到 README，仓库头部元数据在
嵌入 JSON 里（stargazerCount / forksCount / license / defaultBranch ...）。
不提取的话，star 数这类事实在 fetch 结果里不可见，focus 模式还会被导航样板
占满。本模块只读 HTML，不发网络请求。
"""
from __future__ import annotations
import json
import re
from urllib.parse import urlparse

_REPO_PATH_RE = re.compile(r"^/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/?$")
_RESERVED = {
    "settings", "notifications", "explore", "marketplace", "pricing", "login", "join",
    "topics", "trending", "collections", "sponsors", "features", "about", "security",
    "enterprise", "team", "orgs", "users", "search", "new", "organizations", "apps",
    "codespaces", "issues", "pulls", "discussions", "stars", "watching", "account",
}


def is_github_repo_url(url: str) -> bool:
    """仅匹配 github.com/{owner}/{repo} 仓库根页（不含子路径）。"""
    try:
        p = urlparse(url)
    except Exception:
        return False
    if p.netloc.lower() not in ("github.com", "www.github.com"):
        return False
    m = _REPO_PATH_RE.match(p.path or "")
    if not m:
        return False
    owner, repo = m.group(1), m.group(2)
    if owner.lower() in _RESERVED or repo.lower() in _RESERVED:
        return False
    if repo.endswith(".git"):
        return False
    return True


def _find_int(html: str, key: str):
    m = re.search(r'"%s":(\d+)' % re.escape(key), html)
    return int(m.group(1)) if m else None


def _find_str(html: str, key: str):
    m = re.search(r'"%s":"((?:[^"\\]|\\.)*)"' % re.escape(key), html)
    if not m:
        return None
    try:
        return json.loads('"%s"' % m.group(1))
    except Exception:
        return m.group(1)


def extract_github_repo_meta(html: str, url: str) -> dict | None:
    """从 GitHub 仓库页 HTML 的嵌入 JSON 提取仓库元数据；非仓库页返回 None。"""
    if not html or not is_github_repo_url(url):
        return None
    stars = _find_int(html, "stargazerCount")
    forks = _find_int(html, "forksCount")
    watchers = _find_int(html, "watcherCount")
    branch = _find_str(html, "defaultBranch")
    desc = _find_str(html, "description")
    lic = None
    m = re.search(r'"license":\{"spdxId":"([^"]+)"(?:,"name":"([^"]+)")?', html)
    if m:
        lic = m.group(2) or m.group(1)
    created = _find_str(html, "createdAt")
    archived = re.search(r'"isArchived":(true|false)', html)
    if stars is None and forks is None and lic is None and desc is None:
        return None
    return {
        "stars": stars, "forks": forks, "watchers": watchers, "license": lic,
        "default_branch": branch, "description": desc, "created_at": created,
        "archived": (archived.group(1) == "true") if archived else None,
    }


def format_metadata_block(meta: dict) -> str:
    """把元数据格式化成可被 focus/BM25 命中的文本块。"""
    parts = []
    if meta.get("stars") is not None:
        parts.append(f"stars: {meta['stars']}")
    if meta.get("forks") is not None:
        parts.append(f"forks: {meta['forks']}")
    if meta.get("watchers") is not None:
        parts.append(f"watchers: {meta['watchers']}")
    if meta.get("license"):
        parts.append(f"license: {meta['license']}")
    if meta.get("default_branch"):
        parts.append(f"default branch: {meta['default_branch']}")
    if meta.get("created_at"):
        parts.append(f"created: {meta['created_at']}")
    if meta.get("archived") is not None:
        parts.append(f"archived: {str(meta['archived']).lower()}")
    if meta.get("description"):
        parts.append(f"description: {meta['description']}")
    if not parts:
        return ""
    return "## Repository metadata\n" + "\n".join(f"- {p}" for p in parts) + "\n\n"


def apply_meta_to_result(result: dict, url: str) -> dict:
    """若 result 是 GitHub 仓库页且正文尚无元数据块，则前置元数据块并更新 length。"""
    if not isinstance(result, dict) or not result.get("success"):
        return result
    html = result.get("html") or ""
    if not html:
        return result
    content = result.get("content") or ""
    if "## Repository metadata" in content:
        return result
    meta = extract_github_repo_meta(html, url)
    if not meta:
        return result
    result["content"] = format_metadata_block(meta) + content
    result["length"] = len(result["content"])
    return result


def apply_meta_to_content(content: str, html: str, url: str) -> str:
    """若 URL 是 GitHub 仓库页且正文尚无元数据块，则前置元数据块（失败原样返回）。"""
    try:
        if not html or "## Repository metadata" in (content or ""):
            return content
        meta = extract_github_repo_meta(html, url)
        if not meta:
            return content
        return format_metadata_block(meta) + (content or "")
    except Exception:
        return content
