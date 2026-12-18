"""Elasticsearch candidate retrieval. Only current SQL rows may become evidence."""

import hashlib
import json
from functools import lru_cache

import httpx

from backend import config
from backend.app.knowledge import embedding, hybrid
from backend.database import faq_documents, get_engine

WINDOW = 50
MAPPING = {
    "dynamic": "strict",
    "_meta": {"encoder": embedding.REVISION},
    "properties": {
        "account_id": {"type": "keyword"},
        "status": {"type": "keyword"},
        "source": {"type": "keyword"},
        "models": {"type": "keyword", "ignore_above": 256},
        "fingerprint": {"type": "keyword", "index": False, "doc_values": False},
        "exact": {"type": "keyword"},
        "terms": {"type": "text", "analyzer": "whitespace", "similarity": "BM25"},
        "vector": {"type": "dense_vector", "dims": 512, "index": True, "similarity": "cosine",
                   "index_options": {"type": "hnsw", "m": 16, "ef_construction": 100}},
    },
}


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def fingerprint(row):
    return digest(json.dumps([row[k] for k in ("account_id", "source", "question", "answer")],
                             ensure_ascii=False))


def document(row, vector):
    question = hybrid.normalize(row["question"])
    answer = hybrid.normalize(row["answer"])
    terms = [*hybrid.tokens(question), *hybrid.tokens(answer[:512]), *sorted(hybrid.concepts(question))]
    return {
        "account_id": row["account_id"], "status": row["status"], "source": row["source"],
        "models": sorted(set(hybrid.MODEL.findall(question + " " + answer))),
        "fingerprint": fingerprint(row), "exact": digest(question),
        "terms": " ".join(terms), "vector": vector.tolist(),
    }


@lru_cache(maxsize=1)
def client(url, key):
    if not url:
        raise ValueError("Set FAQ_ES_URL before indexing.")
    headers = {"Authorization": "ApiKey " + key} if key else {}
    return httpx.Client(base_url=url + "/", headers=headers, trust_env=False)


def request(method, endpoint, *, lines=None, body=None, timeout=60):
    kwargs = {"json": body}
    if lines is not None:
        payload = "".join(json.dumps(line, ensure_ascii=False, allow_nan=False) + "\n" for line in lines)
        kwargs = {"content": payload.encode(), "headers": {"Content-Type": "application/x-ndjson"}}
    response = client(config.faq_es_url, config.faq_es_api_key).request(
        method, config.faq_es_index + endpoint, timeout=timeout, **kwargs)
    response.raise_for_status()
    return response.json()


def candidates(query, account_id, reviewed_only):
    value = hybrid.normalize(query)
    filters = [{"term": {"account_id": account_id}}, {"term": {"status": "approved"}}]
    if reviewed_only:
        filters.append({"term": {"source": "reviewed"}})
    filters.extend({"term": {"models": model}} for model in sorted(set(hybrid.MODEL.findall(value[:256]))))
    terms = " ".join(hybrid.candidate_terms(value))
    common = {"size": WINDOW, "_source": ["fingerprint"], "track_total_hits": False}
    lexical = {**common, "query": {"bool": {
        "filter": filters, "minimum_should_match": 1,
        "should": [
            {"term": {"exact": {"value": digest(value), "boost": 1000}}},
            {"match": {"terms": terms}},
        ],
    }}}
    vector = embedding.load(config.faq_embedding_dir).encode([query[:1024]])[0]
    semantic = {**common, "knn": {
        "field": "vector", "query_vector": vector.tolist(), "filter": filters,
        "k": WINDOW, "num_candidates": WINDOW * 4, "similarity": config.faq_embedding_min_score,
    }}
    result = request("POST", "/_msearch", lines=[{}, lexical, {}, semantic], timeout=config.faq_es_timeout)
    sparse, dense = result["responses"]
    channels = []
    for response in (sparse, dense):
        if "error" in response or response["timed_out"] or response["_shards"]["failed"]:
            raise RuntimeError("Incomplete FAQ search")
        scores = {}
        for hit in response["hits"]["hits"][:WINDOW]:
            # ES returns (1 + cosine) / 2 for indexed cosine vectors.
            score = hit["_score"]
            if response is dense:
                score = 2 * score - 1
            scores[int(hit["_id"])] = (score, hit["_source"]["fingerprint"])
        channels.append(scores)
    return channels


def search(query, account_id, reviewed_only, scoped_stmt, limit):
    sparse, dense = candidates(query, account_id, reviewed_only)
    ids = sparse.keys() | dense.keys()
    if not ids:
        return []
    with get_engine().connect() as conn:
        rows = conn.execute(scoped_stmt.where(faq_documents.c.id.in_(ids))).mappings().all()
    # A changed FAQ can still have its old vector until the worker catches up.
    current = {row["id"]: fingerprint(row) for row in rows}

    def verified(channel):
        return {key: score for key, (score, stamp) in channel.items() if current.get(key) == stamp}

    return hybrid.rank(query, rows, limit, sparse_scores=verified(sparse), dense_scores=verified(dense),
                       threshold=config.faq_embedding_min_score)
