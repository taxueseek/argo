#!/usr/bin/env python3
"""build_relevance_fixture.py — 用开放检索数据集搭「大样本」相关性标注。

## 为什么

`tests/golden/retrieval_judged.json` 只有 5 条人工判例，BM25 算子的开/关
结论在统计上站不住（n=5）。本脚本把 BEIR 的**人工 qrels** 转成 argo 评测
能吃的 (query, 候选行, 分级标签) 三元组，样本量可到几百条查询。

## 数据来源与许可

- SciFact（Wadden et al., 2020）：科学论断检索，5,183 篇摘要 / 1,109 查询；
- NFCorpus（Boteva et al., 2016）：营养学文献，3,633 篇 / 3,237 查询。
两者随 BEIR 以 CC BY-SA 4.0 分发（BEIR 论文 Appendix E）。**数据不落库**：
下载与派生物都写在 `~/.cache/argo-beir/`，仓库只保留本脚本；使用时自行
遵守 CC BY-SA 4.0（署名 + 相同方式共享）。

## 口径

每条查询先用 BM25（k1=1.2, b=0.75）在全集里取 top-`pool` 候选，模拟
真实检索结果列表；候选里 qrels 有分级的按原分级（SciFact 0/1/2），没被
判过的按 0（TREC 惯例）。这样既有人工正例，也有 BM25 自己排进来的困难
负例，不会出现「候选池天然全是相关文档」的虚高。

输出两个文件，直接喂 retrieval_isolation_eval.py：

    python3 scripts/build_relevance_fixture.py --dataset scifact --queries 120
    python3 scripts/retrieval_isolation_eval.py \
      --data ~/.cache/argo-beir/fixtures/scifact_bm25_120.cases.json \
      --judge ~/.cache/argo-beir/fixtures/scifact_bm25_120.judged.json \
      --labels judged --layer reranker --b-values -1,0,0.3,0.5,0.75
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import zipfile
from pathlib import Path

CACHE = Path.home() / ".cache" / "argo-beir"
URLS = {
    "scifact": "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/scifact.zip",
    "nfcorpus": "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/nfcorpus.zip",
}

_TOKEN = re.compile(r"[a-z0-9]+")
# 与 rank_signals 的按域默认开关对齐：这两个集就是「摘要型短文档」域的证据。
_DOMAIN = {"scifact": "academic", "nfcorpus": "medical"}


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall((text or "").lower())


class _BM25:
    def __init__(self, docs: list[tuple[str, str]], k1: float = 1.2,
                 b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self.ids = [d[0] for d in docs]
        self.tf: list[dict[str, int]] = []
        self.dlen: list[int] = []
        self.df: dict[str, int] = {}
        total = 0
        for _id, text in docs:
            toks = _tokens(text)
            counts: dict[str, int] = {}
            for t in toks:
                counts[t] = counts.get(t, 0) + 1
            self.tf.append(counts)
            self.dlen.append(len(toks))
            total += len(toks)
            for t in counts:
                self.df[t] = self.df.get(t, 0) + 1
        self.n = len(docs)
        self.avgdl = (total / self.n) if self.n else 0.0

    def idf(self, term: str) -> float:
        df = self.df.get(term, 0)
        return math.log(1 + (self.n - df + 0.5) / (df + 0.5))

    def score(self, qterms: list[str], i: int) -> float:
        k1, b, avg = self.k1, self.b, self.avgdl
        dl = self.dlen[i]
        norm = k1 * (1 - b + b * dl / avg) if avg else k1
        s = 0.0
        for term in qterms:
            f = self.tf[i].get(term, 0)
            if f:
                s += self.idf(term) * f * (k1 + 1) / (f + norm)
        return s


def _download(dataset: str) -> Path:
    root = CACHE / dataset
    if (root / dataset / "corpus.jsonl").is_file():
        return root / dataset
    CACHE.mkdir(parents=True, exist_ok=True)
    zip_path = CACHE / f"{dataset}.zip"
    url = URLS[dataset]
    print(f"[fixture] 下载 {url}")
    from net_proxy import open_url  # 走出口调度，认 config.yaml 的代理配置
    with open_url(url, timeout=60) as resp, open(zip_path, "wb") as fh:
        fh.write(resp.read())
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(root)
    return root / dataset


def _read_jsonl(path: Path) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _qrels(path: Path) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().strip().split("\t")
        idx = {name: i for i, name in enumerate(header)}
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < len(header):
                continue
            qid = parts[idx.get("query-id", 0)]
            did = parts[idx.get("corpus-id", 1)]
            grade = int(float(parts[idx.get("score", 2)]))
            out.setdefault(qid, {})[did] = grade
    return out


def build(dataset: str, n_queries: int, pool: int, seed: int,
          pool_method: str) -> tuple[dict, dict]:
    root = _download(dataset)
    corpus = _read_jsonl(root / "corpus.jsonl")
    queries = _read_jsonl(root / "queries.jsonl")
    qrels = _qrels(root / "qrels" / "test.tsv")
    by_q = {q["_id"]: q["text"] for q in queries}
    doc_ids = [d["_id"] for d in corpus]
    doc_title = {d["_id"]: (d.get("title") or "").strip() for d in corpus}
    doc_body = {d["_id"]: (d.get("text") or "").strip() for d in corpus}
    doc_text = {d["_id"]: f"{doc_title[d['_id']]} {doc_body[d['_id']]}".strip()
                for d in corpus}
    bm25 = (_BM25([(d["_id"], doc_text[d["_id"]]) for d in corpus])
            if pool_method == "bm25" else None)

    rng = random.Random(seed)
    qids = [q for q in by_q if q in qrels and qrels[q]]
    if n_queries > 0 and len(qids) > n_queries:
        qids = rng.sample(qids, n_queries)
    qids.sort()

    cases, judged = [], {}
    judge_query: dict[str, str] = {}
    for qid in qids:
        qtext = by_q[qid]
        if pool_method == "bm25":
            qterms = _tokens(qtext)
            scored = [(bm25.score(qterms, i), i) for i in range(len(doc_ids))]
            top = sorted(scored, reverse=True)[:pool]
            # 保证所有人工正例都进候选（TREC 池化惯例）
            picked = {doc_ids[i] for _s, i in top}
            picked |= set(qrels[qid])
            cand = [doc_ids[i] for _s, i in top if doc_ids[i] in picked]
            for did in sorted(set(qrels[qid]) - set(cand)):
                cand.append(did)
            cand = cand[:max(pool, len(qrels[qid]))]
        else:
            # overlap 口径：按查询词覆盖率取 top，避开 BM25 自证
            qterms = sorted(set(_tokens(qtext)))
            scored = []
            for i, did in enumerate(doc_ids):
                dt = set(_tokens(doc_text[did]))
                scored.append((sum(1 for t in qterms if t in dt) / (len(qterms) or 1), i))
            top = [doc_ids[i] for _s, i in sorted(scored, reverse=True)[:pool]]
            extra = sorted(set(qrels[qid]) - set(top))
            cand = (top + extra)[:max(pool, len(qrels[qid]))]

        rows = []
        for did in cand:
            body = doc_body[did]
            title = doc_title[did] or body.split(". ")[0]
            rows.append({
                "title": title[:160] or did,
                "snippet": (body or doc_text[did])[:320],
                "url": f"https://{dataset}.local/d/{did}",
                "source": dataset,
            })
        cid = f"{dataset}-{qid}"
        cases.append({"id": cid, "query": qtext,
                      "domain": _DOMAIN[dataset],
                      "engines": {dataset: [rows]}})
        judged[cid] = {r["url"]: int(qrels[qid].get(did, 0))
                       for r, did in zip(rows, cand)}
        judge_query[cid] = qtext
    judge_doc = {
        "note": f"BEIR {dataset} qrels test 分级（0/1/2）；未判过=0",
        "cases": [
            {"id": cid, "query": judge_query[cid], "relevant": rel}
            for cid, rel in judged.items()
        ],
    }
    cases_doc = {
        "note": f"BEIR {dataset} 派生（CC BY-SA 4.0），pool={pool}, "
                f"method={pool_method}, seed={seed}",
        "cases": cases,
    }
    return cases_doc, judge_doc


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", choices=sorted(URLS), default="scifact")
    ap.add_argument("--queries", type=int, default=120)
    ap.add_argument("--pool", type=int, default=20)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--pool-method", choices=["bm25", "overlap"], default="overlap")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    cases, judge = build(args.dataset, args.queries, args.pool, args.seed,
                         args.pool_method)
    tag = f"{args.dataset}_{args.pool_method}_{len(cases['cases'])}"
    out = Path(args.out) if args.out else CACHE / "fixtures"
    out.mkdir(parents=True, exist_ok=True)
    cases_path = out / f"{tag}.cases.json"
    judge_path = out / f"{tag}.judged.json"
    cases_path.write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")
    judge_path.write_text(json.dumps(judge, ensure_ascii=False), encoding="utf-8")
    print(f"[fixture] {len(cases['cases'])} 条查询 × ≤{args.pool} 候选")
    print(f"[fixture] cases: {cases_path}")
    print(f"[fixture] judged: {judge_path}")


if __name__ == "__main__":
    main()
