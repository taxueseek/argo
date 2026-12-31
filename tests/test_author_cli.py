#!/usr/bin/env python3
"""test_author_cli.py — argo author（作者级文献索引）离线用例。

判据（每条对应 author_cli.py 的「自明性契约」）：
  1. 只给姓名 → 只出候选（ORCID + S2），不选人、不拉书目（stage=candidates）。
  2. 按编号收书目时三键合并：DOI、arXiv 号、多词/长题名；Mask R-CNN 的 5 条 S2
     记录并成 1 条，dois/arxiv/sources 记全。
  3. 每源一账：任一源 429 → status=error 带 http_status，整体 outcome=partial，
     退出码仍 0；全源失败才 outcome=error、退出码 1。
  4. 身份锚定两级：ORCID 过滤源 → identity=anchored / needsIdentityCheck=false；
     只在 S2 簇或 arXiv 姓名检索命中 → name_only / true。
  5. 边界：arXiv 结果须作者名命中才收；短单词题名不并；非法编号/空参数退出码 2。
  6. 漏姓名时按编号回填（S2 author name）。

回退验证：把 merge_records 的题名键摘掉 → Mask R-CNN 用例红（4 条而不是 1 条）；
把 collect 的异常记账改成直接抛出 → partial 用例红。
"""
from __future__ import annotations

import json
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import author_cli as A  # noqa: E402

ORCID = "0000-0001-6298-0874"
S2 = "39353098"


def _b(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


CAND_ORCID = {
    "num-found": 2,
    "expanded-result": [
        {"orcid-id": "0000-0002-7735-569X", "given-names": "Kaiming", "family-names": "He",
         "institution-name": ["Shantou University", "Southern Medical University"]},
        {"orcid-id": "0000-0001-7318-9658", "given-names": "Kaiming", "family-names": "He",
         "institution-name": []},
    ],
}
CAND_S2 = {"data": [{
    "authorId": "39353098", "name": "Kaiming He", "affiliations": ["Facebook AI Research"],
    "paperCount": 86, "hIndex": 67, "externalIds": {"ORCID": "0000-0001-7318-9658"},
}]}


def _mask_row(**over):
    row = {
        "title": "Mask R-CNN", "year": 2017, "venue": "ICCV",
        "externalIds": {"DOI": "10.1109/ICCV.2017.322"},
        "authors": [{"name": "Kaiming He"}, {"name": "Georgia Gkioxari"}],
    }
    row.update(over)
    return row


S2_PAPERS = {"data": [
    _mask_row(),
    _mask_row(externalIds={"ArXiv": "1703.06870v2"}),
    _mask_row(externalIds={}, year=2020, venue="TPAMI"),
    _mask_row(externalIds={}, year=2017, venue="arXiv"),
    _mask_row(externalIds={"DOI": "10.1109/ICCV.2017.322"}),
    {"title": "Exploring Simple Siamese Representation Learning", "year": 2021,
     "venue": "CVPR", "externalIds": {"ArXiv": "2011.10566"},
     "authors": [{"name": "Xinlei Chen"}, {"name": "Kaiming He"}]},
]}


def _atom(title: str, aid: str, authors: list[str]) -> str:
    people = "".join(f"<author><name>{a}</name></author>" for a in authors)
    return (f"<entry><id>http://arxiv.org/abs/{aid}</id><title>{title}</title>"
            f"<published>2017-03-20T00:00:00Z</published>{people}</entry>")


ARXIV_FEED = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<feed xmlns="http://www.w3.org/2005/Atom">'
    + _atom("Mask R-CNN", "1703.06870v3", ["Kaiming He", "Georgia Gkioxari"])
    + _atom("Exploring Simple Siamese Representation Learning", "2011.10566v1", ["Xinlei Chen", "Kaiming He"])
    + _atom("A Different Paper By A Namesake", "1703.99999v1", ["Somebody Else"])
    + "</feed>"
)


def _router(url: str) -> bytes:
    if "expanded-search" in url:
        return _b(CAND_ORCID)
    if "author/search" in url:
        return _b(CAND_S2)
    if "/author/" + S2 + "/papers" in url:
        return _b(S2_PAPERS)
    if "export.arxiv.org" in url:
        return ARXIV_FEED.encode("utf-8")
    raise AssertionError("unexpected url: " + url)


def _run(monkeypatch, argv: list[str], router=_router):
    monkeypatch.setattr(A, "_fetch", lambda url: router(url))
    return A.main(argv)


def test_candidates_only_when_name_given(monkeypatch, capsys):
    rc = _run(monkeypatch, ["Kaiming He", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0 and payload["stage"] == "candidates"
    assert payload["outcome"] == "ok"
    assert "papers" not in payload
    sources = {c["source"] for c in payload["candidates"]}
    assert sources == {"orcid", "semantic_scholar"}
    s2 = next(c for c in payload["candidates"] if c["source"] == "semantic_scholar")
    assert s2["id"] == S2 and s2["paperCount"] == 86 and s2["orcid"] == "0000-0001-7318-9658"
    assert payload["hint"]


def test_bibliography_merges_mask_rcnn_versions_to_one(monkeypatch, capsys):
    rc = _run(monkeypatch, ["Kaiming He", "--s2", S2, "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0 and payload["stage"] == "bibliography"
    assert payload["outcome"] == "ok"
    assert payload["counts"]["records"] == 6 + 2  # S2 6 条 + arXiv 名命中 2 条
    mask = [p for p in payload["papers"] if p["title"] == "Mask R-CNN"]
    assert len(mask) == 1, f"S2 的 5 条 Mask R-CNN 应并成 1 条，实得 {len(mask)}"
    m = mask[0]
    assert m["dois"] == ["10.1109/iccv.2017.322"]
    assert m["arxiv"] == ["1703.06870"]
    assert set(m["sources"]) == {"semantic_scholar", "arxiv"}
    assert m["identity"] == "name_only" and m["needsIdentityCheck"] is True
    assert m["url"] == "https://doi.org/10.1109/iccv.2017.322"


def test_arxiv_name_filter_drops_namesake(monkeypatch):
    recs = A.fetch_arxiv_author("Kaiming He", x=lambda url: ARXIV_FEED.encode("utf-8"))
    titles = {r["title"] for r in recs}
    assert "A Different Paper By A Namesake" not in titles
    assert len(recs) == 2


def _orcid_works():
    return {"group": [
        {"work-summary": [{
            "title": {"title": {"value": "Mask R-CNN"}},
            "publication-date": {"year": {"value": "2017"}},
            "external-ids": {"external-id": [{"external-id-type": "doi", "external-id-value": "10.1109/ICCV.2017.322"}]},
            "url": {"value": "https://doi.org/10.1109/iccv.2017.322"},
        }]},
        {"work-summary": [{
            "title": {"title": {"value": "Group Normalization"}},
            "publication-date": {"year": {"value": "2018"}},
            "external-ids": {"external-id": [{"external-id-type": "doi", "external-id-value": "10.1007/s11263-019-01198-w"}]},
            "url": None,
        }]},
    ]}


def test_orcid_anchored_and_partial_on_429(monkeypatch):
    def router(url):
        if "pub.orcid.org" in url and "/works" in url:
            return _b(_orcid_works())
        if "crossref" in url:
            raise urllib.error.HTTPError(url, 429, "Too Many Requests", {"Retry-After": "60"}, None)
        if "openalex" in url:
            return _b({"results": [], "meta": {"next_cursor": None}})
        if "europepmc" in url:
            return _b({"resultList": {"result": []}, "nextCursorMark": None})
        raise AssertionError("unexpected url: " + url)

    payload = A.collect(orcid=ORCID, x=router)
    assert payload["outcome"] == "partial"
    by = {s["source"]: s for s in payload["sources"]}
    assert by["orcid"]["status"] == "ok" and by["orcid"]["count"] == 2
    assert by["crossref"]["status"] == "error" and by["crossref"]["http_status"] == 429
    assert by["crossref"]["retry_after"] == "60"
    assert by["openalex"]["status"] == "empty"
    assert payload["counts"]["unique"] == 2
    assert all(p["identity"] == "anchored" and p["needsIdentityCheck"] is False for p in payload["papers"])
    assert payload["counts"]["needsIdentityCheck"] == 0


def test_all_sources_error_sets_outcome_error(monkeypatch, capsys):
    def boom(url):
        raise urllib.error.URLError("dns down")

    monkeypatch.setattr(A, "_fetch", boom)
    rc = A.main(["--orcid", ORCID, "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 1 and payload["outcome"] == "error"
    assert all(s["status"] == "error" for s in payload["sources"])


def test_short_single_token_title_is_not_a_merge_key():
    a = {"source": "semantic_scholar", "anchored": False, "title": "BERT", "year": 2019,
         "doi": "10.1/a", "arxiv": "", "url": "", "venue": "", "authors": []}
    b = dict(a, doi="10.1/b")
    c = dict(a, title="Mask R-CNN", doi="", arxiv="", year=2017)
    d = dict(c, year=2020)
    entries = A.merge_records([a, b, c, d])
    bert = [e for e in entries if e["title"] == "BERT"]
    mask = [e for e in entries if e["title"] == "Mask R-CNN"]
    assert len(bert) == 2 and len(mask) == 1


def test_name_backfilled_from_s2_when_missing(monkeypatch, capsys):
    def router(url):
        if "/author/" + S2 + "?fields=name" in url:
            return _b({"name": "Kaiming He"})
        if "/author/" + S2 + "/papers" in url:
            return _b({"data": []})
        if "export.arxiv.org" in url:
            return ARXIV_FEED.encode("utf-8")
        raise AssertionError("unexpected url: " + url)

    monkeypatch.setattr(A, "_fetch", router)
    assert A.derive_name(s2=S2) == "Kaiming He"
    rc = A.main(["--s2", S2, "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0 and payload["name"] == "Kaiming He"
    assert payload["sources"][-1]["source"] == "arxiv" and payload["sources"][-1]["count"] == 2


@pytest.mark.parametrize("argv", [
    [],
    ["--orcid", "12345", "--json"],
    ["--s2", "abc", "--json"],
    ["Kaiming He", "--max-per-source", "0", "--json"],
])
def test_bad_arguments_exit_2(argv):
    with pytest.raises(SystemExit) as exc:
        A.main(argv)
    assert exc.value.code == 2

