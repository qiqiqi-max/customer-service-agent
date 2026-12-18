"""Offline comparison of BM25, domain concepts and optional local BGE rankers.

All rankers see the same full document set for a corpus. Documents get stable
ids and a fixed score of 5, unpublished cases are excluded, and multi-turn
queries go through the existing context resolver. No network calls.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter

from backend.app.knowledge import context, embedding, hybrid
from backend.evaluations.scenarios import build_cases

CASES = Path(__file__).with_name("cases.json")
LIMIT = 5
ACCOUNT = "offline-compare"
LEXICAL = "lexical_bm25"
RANKERS = (LEXICAL, "hybrid")
DENSE = "embedding"
DUAL = "bm25_embedding_rrf"


@dataclass(frozen=True)
class Turn:
    """Minimal message shape accepted by context.resolve."""

    role: str
    content: str


def _document_id(corpus: str, index: int, question: str, answer: str) -> str:
    payload = f"{corpus}\0{index}\0{question}\0{answer}".encode("utf8")
    return f"{corpus}-{index:03d}-{hashlib.sha256(payload).hexdigest()[:8]}"


def _documents(corpus: str, rows) -> list[dict]:
    return [
        {
            "id": _document_id(corpus, index, question, answer),
            "question": question,
            "answer": answer,
            "score": 5,
        }
        for index, (question, answer) in enumerate(rows)
    ]


def load_cases_corpus(path: Path = CASES) -> dict:
    """Load cases.json as one document set and its 17 single-turn queries."""
    payload = json.loads(Path(path).read_text(encoding="utf8"))
    documents = _documents("cases", payload["documents"].values())
    examples = []
    for index, (query, key) in enumerate(payload["queries"]):
        target = payload["documents"][key][0] if key is not None else None
        examples.append({
            "index": index,
            "group": key if key is not None else "无答案",
            "case": query,
            "turns": (query,),
            "target": target,
        })
    return {
        "documents": documents,
        "examples": examples,
        "unpublished_excluded": len(payload.get("unpublished_documents", [])),
    }


def load_scenario_corpus() -> dict:
    """Load all 220 synthetic knowledge cases and their 43 documents."""
    payload = build_cases()
    documents = _documents(
        "scenarios", ((row["question"], row["answer"]) for row in payload["documents"])
    )
    examples = []
    for index, case in enumerate(payload["knowledge"]):
        examples.append({
            "index": index,
            "group": case["group"],
            "case": case["case"],
            "turns": tuple(case["turns"]),
            "target": case["target"],
        })
    return {"documents": documents, "examples": examples, "unpublished_excluded": 0}


def resolve_example(example: dict) -> context.Resolution:
    messages = [
        Turn("user" if index % 2 == 0 else "assistant", turn)
        for index, turn in enumerate(example["turns"])
    ]
    return context.resolve(messages, {"conds": [ACCOUNT]})


def bm25_scores(query: str, documents) -> dict[str, float]:
    """Score the whole corpus with the lexical weights used by hybrid.rank."""
    value = hybrid.normalize(query)
    lexical = set(hybrid.tokens(value[:256]))
    if not documents or not lexical:
        return {}

    terms, df = [], Counter()
    for document in documents:
        question = hybrid.normalize(document["question"])
        answer = hybrid.normalize(document["answer"])
        counts = Counter(hybrid.tokens(question)) + Counter(hybrid.tokens(answer[:512]))
        terms.append((document, counts))
        df.update(counts.keys())

    count = len(terms)
    average = sum(counts.total() for _, counts in terms) / count or 1
    scores = {}
    for document, counts in terms:
        norm = 1.2 * (0.25 + 0.75 * counts.total() / average)
        scores[document["id"]] = sum(
            math.log(1 + (count - df[term] + 0.5) / (df[term] + 0.5))
            * counts[term] * 2.2 / (counts[term] + norm)
            for term in sorted(lexical & counts.keys())
        )
    return scores


def lexical_rank(query: str, documents, limit: int = LIMIT) -> list[dict]:
    """Return positive BM25 scores in descending order, capped at limit."""
    scores = bm25_scores(query, documents)
    ranked = [(scores[document["id"]], document) for document in documents
              if scores.get(document["id"], 0) > 0]
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [dict(document) for _, document in ranked[:limit]]


def hybrid_rank(query: str, documents, limit: int = LIMIT) -> list[dict]:
    """Call the unmodified production ranker."""
    return hybrid.rank(query, documents, limit)


def _rank(hits, target):
    if target is None:
        return 0
    for index, document in enumerate(hits, 1):
        if document["question"] == target:
            return index
    return 0


def evaluate_examples(examples, documents, encoder=None, threshold=0.65) -> list[dict]:
    """Warm document vectors once. Each timed encoder path embeds the query independently."""
    rankers = {LEXICAL: lexical_rank, "hybrid": hybrid_rank}
    if encoder is not None:
        encoder.documents(documents)
        rankers[DENSE] = lambda q, docs: hybrid.dense_rank(docs, encoder.scores(q, docs), LIMIT, threshold)
        rankers[DUAL] = lambda q, docs: hybrid.rank(q, docs, LIMIT, dense_scores=encoder.scores(q, docs),
                                                   threshold=threshold)
    rows = []
    for example in examples:
        resolution = resolve_example(example)
        row = {
            **example,
            "query": resolution.query,
            "ambiguous": resolution.ambiguous,
        }
        for name, ranker in rankers.items():
            start = perf_counter()
            hits = [] if resolution.ambiguous else ranker(resolution.query, documents)
            row[name] = {
                "hits": hits,
                "rank": _rank(hits, example["target"]),
                "latency_ms": round((perf_counter() - start) * 1000, 6),
            }
        rows.append(row)
    return rows


def _ratio(numerator: int, count: int) -> float | None:
    return numerator / count if count else None


def _metric_block(rows, name: str) -> dict:
    positives = [row for row in rows if row["target"] is not None]
    negatives = [row for row in rows if row["target"] is None]
    ranks = [row[name]["rank"] for row in positives]
    no_hits = [not row[name]["hits"] for row in negatives]
    return {
        "positives": len(positives),
        "negatives": len(negatives),
        "top1": _ratio(sum(rank == 1 for rank in ranks), len(ranks)),
        "recall_at_5": _ratio(sum(1 <= rank <= 5 for rank in ranks), len(ranks)),
        "mrr": _ratio(sum(1 / rank for rank in ranks if rank), len(ranks)),
        "no_hit_accuracy": _ratio(sum(no_hits), len(no_hits)),
    }


def _group_metrics(rows, rankers) -> dict[str, dict]:
    grouped = {}
    for row in rows:
        grouped.setdefault(row["group"], []).append(row)
    return {
        group: {
            "positives": sum(row["target"] is not None for row in members),
            "negatives": sum(row["target"] is None for row in members),
            "metrics": {name: _metric_block(members, name) for name in rankers},
        }
        for group, members in grouped.items()
    }


def _quality(row, name: str) -> int:
    """Smaller is better. Positives rank 1..5, misses rank 6; negatives only hit."""
    if row["target"] is not None:
        return row[name]["rank"] or LIMIT + 1
    return 0 if not row[name]["hits"] else 1


def _changes(rows, before=LEXICAL, after="hybrid") -> dict:
    improved, declined, unchanged, details = [], [], [], []
    for row in rows:
        baseline, candidate = _quality(row, before), _quality(row, after)
        direction = ("improved" if candidate < baseline
                     else "declined" if candidate > baseline else "unchanged")
        if direction == "improved":
            improved.append(row["index"])
        elif direction == "declined":
            declined.append(row["index"])
        else:
            unchanged.append(row["index"])
            continue
        details.append({
            "index": row["index"],
            "group": row["group"],
            "case": row["case"],
            "kind": "positive" if row["target"] is not None else "negative",
            "target": row["target"],
            "resolved": row["query"],
            "ambiguous": row["ambiguous"],
            **{f"{key}_rank": row[key]["rank"] for key in (before, after)},
            **{f"{key}_hit": bool(row[key]["hits"]) for key in (before, after)},
            **{f"{key}_first": next((hit.get("question") for hit in row[key]["hits"]), None)
               for key in (before, after)},
            "direction": direction,
        })
    return {
        "baseline": before,
        "candidate": after,
        "improved": len(improved),
        "declined": len(declined),
        "unchanged": len(unchanged),
        "improved_indices": improved,
        "declined_indices": declined,
        "changed_indices": sorted(improved + declined),
        "changed_examples": details,
    }


def _percentile(samples, fraction: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    value = ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)
    return round(value, 6)


def _latency(rows, name: str) -> dict:
    samples = [row[name]["latency_ms"] for row in rows if not row["ambiguous"]]
    return {
        "samples": len(samples),
        "p50": _percentile(samples, 0.50),
        "p95": _percentile(samples, 0.95),
    }


def _digest(documents, examples) -> str:
    payload = {
        "documents": documents,
        "queries": [
            {key: example[key] for key in ("index", "group", "case", "turns", "target")}
            for example in examples
        ],
    }
    content = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(content.encode("utf8")).hexdigest()


def _corpus_report(corpus: dict, rows, rankers=RANKERS) -> dict:
    documents, examples = corpus["documents"], corpus["examples"]
    positives = sum(example["target"] is not None for example in examples)
    return {
        "documents": len(documents),
        "queries": len(examples),
        "positives": positives,
        "negatives": len(examples) - positives,
        "unpublished_excluded": corpus["unpublished_excluded"],
        "sha256": _digest(documents, examples),
        "metrics": {name: _metric_block(rows, name) for name in rankers},
        "groups": _group_metrics(rows, rankers),
        "changes": _changes(rows),
        **({"dual_changes": _changes(rows, "hybrid", DUAL)} if DUAL in rankers else {}),
        "latency_ms": {name: _latency(rows, name) for name in rankers},
    }


def compare_corpus(corpus: dict) -> dict:
    rows = evaluate_examples(corpus["examples"], corpus["documents"])
    return _corpus_report(corpus, rows)


def build_report(encoder=None, threshold=0.65) -> dict:
    rankers = RANKERS if encoder is None else (*RANKERS, DENSE, DUAL)
    corpora = {
        "cases": load_cases_corpus(),
        "scenarios": load_scenario_corpus(),
    }
    rows = {
        name: evaluate_examples(corpus["examples"], corpus["documents"], encoder, threshold)
        for name, corpus in corpora.items()
    }
    merged = [row for name in ("cases", "scenarios") for row in rows[name]]
    changes = _changes(merged)
    return {
        "mode": "offline",
        "limit": LIMIT,
        "rankers": list(rankers),
        **(_supplement(encoder, threshold, rankers, merged) if encoder is not None else {}),
        "corpora": {
            name: _corpus_report(corpus, rows[name], rankers)
            for name, corpus in corpora.items()
        },
        "overall": {
            "positives": sum(row["target"] is not None for row in merged),
            "negatives": sum(row["target"] is None for row in merged),
            "metrics": {name: _metric_block(merged, name) for name in rankers},
            "latency_ms": {name: _latency(merged, name) for name in rankers},
            "changes": {
                key: changes[key] for key in ("improved", "declined", "unchanged")
            },
        },
    }


def _supplement(encoder, threshold, rankers, merged):
    # Keep the pre-existing 237-query benchmark and supplemental paraphrases separate.
    corpus = load_cases_corpus()
    questions = json.loads(CASES.read_text(encoding="utf8"))["documents"]
    queries = json.loads(CASES.with_name("paraphrases.json").read_text(encoding="utf8"))
    corpus["examples"] = [
        dict(index=i, group=key or "无答案", case=query, turns=(query,),
             target=questions[key][0] if key else None)
        for i, (query, key) in enumerate(queries)
    ]
    rows = evaluate_examples(corpus["examples"], corpus["documents"], encoder, threshold)
    changes = _changes(merged, "hybrid", DUAL)
    return {
        "encoder": {"model": embedding.MODEL, "revision": embedding.REVISION, "min_score": threshold},
        "dual_changes": {key: changes[key] for key in ("improved", "declined", "unchanged")},
        "paraphrases": _corpus_report(corpus, rows, rankers),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Write the JSON report to this file")
    parser.add_argument("--embedding", action="store_true", help="Require local BGE and compare all four rankers")
    parser.add_argument("--model-dir", type=Path, default=embedding.DEFAULT_DIR)
    parser.add_argument("--min-score", type=float, default=0.65)
    args = parser.parse_args(argv)
    if not 0 < args.min_score <= 1:
        parser.error("--min-score must be in (0, 1]")
    if args.embedding and not args.model_dir.is_dir():
        parser.error("Install weights with python -m backend.tools.download_embedding or specify --model-dir")
    report = build_report(embedding.load(args.model_dir), args.min_score) if args.embedding else build_report()
    content = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(content + "\n", encoding="utf8")
    print(content)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
