"""Create, backfill and incrementally synchronize a dedicated FAQ search index."""

import argparse
import time

from sqlalchemy import BigInteger, Column, Integer, MetaData, Table, delete, func, select, text

from backend import config
from backend.app.knowledge import elastic, embedding
from backend.database import faq_documents as faq, get_engine, init_db

# Optional infrastructure. Only setup installs the table and triggers, so local
# deployments do not accumulate unused events or require TRIGGER privileges.
events = Table(
    "faq_index_events", MetaData(),
    Column("id", BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True),
    Column("faq_id", Integer, nullable=False),
    sqlite_autoincrement=True,
)
BATCH = 128


def install_queue(engine):
    with engine.begin() as conn:
        events.create(conn, checkfirst=True)
        sqlite = conn.dialect.name == "sqlite"
        for action in ("INSERT", "UPDATE", "DELETE"):
            name = "faq_index_" + action.lower()
            if not sqlite and conn.scalar(text(
                "SELECT COUNT(*) FROM information_schema.TRIGGERS "
                "WHERE TRIGGER_SCHEMA = DATABASE() AND TRIGGER_NAME = :name"
            ), {"name": name}):
                continue
            target = "OLD" if action == "DELETE" else "NEW"
            statement = f"INSERT INTO faq_index_events (faq_id) VALUES ({target}.id)"
            if sqlite:
                statement = f"BEGIN {statement}; END"
            conn.exec_driver_sql(
                f"CREATE TRIGGER {'IF NOT EXISTS ' if sqlite else ''}{name} "
                f"AFTER {action} ON faq_documents FOR EACH ROW {statement}"
            )


def bulk(ids, rows, encoder):
    approved = {r["id"]: r for r in rows if r["status"] == "approved"}
    vectors = dict(zip(approved, encoder.documents(list(approved.values())), strict=True)) if approved else {}
    lines = []
    for key in ids:
        if key in approved:
            lines.append({"index": {"_id": str(key)}})
            lines.append(elastic.document(approved[key], vectors[key]))
        else:
            lines.append({"delete": {"_id": str(key)}})
    result = elastic.request("POST", "/_bulk", lines=lines)
    for key, item in zip(ids, result["items"], strict=True):
        operation = "index" if key in approved else "delete"
        entry = item[operation]
        missing = operation == "delete" and entry.get("result") == "not_found"
        if (str(key) != entry["_id"] or "error" in entry
                or (entry["status"] not in (200, 201) and not missing)):
            raise RuntimeError(f"FAQ bulk operation failed for ID {key}")


def backfill(engine, encoder):
    # Install triggers before taking the high watermark. Changes during this
    # scan are re-read by the same writer after the last page.
    with engine.connect() as conn:
        end = conn.scalar(select(func.max(faq.c.id))) or 0
    cursor = 0
    while cursor < end:
        with engine.connect() as conn:
            rows = conn.execute(select(faq).where(
                faq.c.id > cursor, faq.c.id <= end
            ).order_by(faq.c.id).limit(BATCH)).mappings().all()
        if not rows:
            break
        bulk([r["id"] for r in rows], rows, encoder)
        cursor = rows[-1]["id"]
        print(f"Backfilled through FAQ {cursor}/{end}", flush=True)


def sync_batch(engine, encoder):
    with engine.connect() as conn:
        pending = conn.execute(select(events).order_by(events.c.id).limit(BATCH)).all()
        if not pending:
            return 0
        ids = list(dict.fromkeys(row.faq_id for row in pending))
        rows = conn.execute(select(faq).where(faq.c.id.in_(ids))).mappings().all()
    # No connection held during inference or HTTP. A crash before acknowledgement
    # replays the same document IDs. Never acknowledge concurrently added events.
    bulk(ids, rows, encoder)
    with engine.begin() as conn:
        conn.execute(delete(events).where(events.c.id.in_([row.id for row in pending])))
    return len(pending)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["setup", "backfill", "sync", "watch"])
    command = parser.parse_args().command
    if not config.faq_es_url or not config.faq_embedding_enabled:
        parser.error("Set FAQ_ES_URL and enable FAQ embeddings.")
    encoder = embedding.load(config.faq_embedding_dir)
    init_db()
    engine = get_engine()
    if command == "setup":
        install_queue(engine)
        elastic.request("PUT", "", body={"mappings": elastic.MAPPING})
    mapping = elastic.request("GET", "/_mapping")[config.faq_es_index]["mappings"]
    if mapping.get("_meta") != elastic.MAPPING["_meta"]:
        raise RuntimeError("Incompatible FAQ index. Create a new index with setup.")
    if command in ("setup", "backfill"):
        backfill(engine, encoder)
    delay = 1
    while True:
        try:
            count = sync_batch(engine, encoder)
        except Exception as exc:
            if command != "watch":
                raise
            print(f"FAQ sync failed ({type(exc).__name__}), retrying in {delay}s", flush=True)
            time.sleep(delay)
            delay = min(delay * 2, 60)
            continue
        delay = 1
        if not count:
            if command != "watch":
                elastic.request("POST", "/_refresh")
                return
            time.sleep(1)


if __name__ == "__main__":
    main()
