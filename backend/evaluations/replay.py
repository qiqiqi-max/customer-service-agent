"""Standalone replay evaluation for reviewed support answers.

Offline mode compares a JSON array of answers with the validated sample set. It
never imports the model, database, or retrieval layers. Live mode must be opted
into explicitly, uses the configured model and a disposable SQLite database,
and records only safe failure codes in the report.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import tempfile
import unicodedata
from pathlib import Path

DEFAULT_SAMPLES = Path(__file__).with_name("replay_cases.json")
CASES = Path(__file__).with_name("cases.json")
ACCOUNT_ID = "evaluation"
DEFAULT_LIVE_LIMIT = 6
MAX_LIVE_LIMIT = 30
LIVE_TIMEOUT_SECONDS = 120
_TOP_FIELDS = frozenset({"version", "samples"})
_SAMPLE_FIELDS = frozenset({"question", "required", "forbidden"})
_ENV_KEYS = (
    "APP_ENV",
    "MOCK_MODE",
    "DATABASE_URL",
    "CONVERSATION_DB_PATH",
    "BUSINESS_DATA_PROVIDER",
    "KNOWLEDGE_PROVIDER",
    "DIFY_API_KEY",
    "DIFY_DATASET_ID",
    "DIFY_FAQ_DATASET_ID",
    "LOG_DIR",
    "LOG_TO_STDOUT",
    "LANGUAGE",
    "NO_PROXY",
    "no_proxy",
)
_UNAVAILABLE_REASONS = frozenset(
    {"timeout", "model_error", "rate_limited", "setup_error"}
)


class ReplayError(ValueError):
    """A safe validation error that never repeats sample text."""


def normalize(value: str) -> str:
    """NFKC, case-folded text with every Unicode whitespace removed."""
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKC", value).casefold()
    return "".join(char for char in text if not char.isspace())


def _canonical_samples(samples: list[dict]) -> str:
    payload = {
        "version": 1,
        "samples": [
            {
                "question": sample["question"],
                "required": sample["required"],
                "forbidden": sample["forbidden"],
            }
            for sample in samples
        ],
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sample_set_sha256(samples: list[dict]) -> str:
    """Stable digest of the merged, de-duplicated sample set."""
    return hashlib.sha256(_canonical_samples(samples).encode("utf-8")).hexdigest()


def _sample_error(path: Path, index: int, code: str) -> ReplayError:
    return ReplayError(f"{path} sample {index}: {code}")


def _validated_sample(raw, path: Path, index: int) -> dict:
    if type(raw) is not dict:
        raise _sample_error(path, index, "sample must be an object")
    if set(raw) != _SAMPLE_FIELDS:
        raise _sample_error(path, index, "sample fields must be question, required, forbidden")
    for name in _SAMPLE_FIELDS:
        if type(raw[name]) is not str:
            raise _sample_error(path, index, f"{name} must be a string")

    question = raw["question"].strip()
    required = raw["required"].strip()
    forbidden = raw["forbidden"].strip()
    if not question:
        raise _sample_error(path, index, "question must not be empty")
    if len(question) > 500:
        raise _sample_error(path, index, "question exceeds 500 characters")
    if not required:
        raise _sample_error(path, index, "required must not be empty")
    if len(required) > 100:
        raise _sample_error(path, index, "required exceeds 100 characters")
    if len(forbidden) > 100:
        raise _sample_error(path, index, "forbidden exceeds 100 characters")
    if forbidden and normalize(forbidden) in normalize(required):
        raise _sample_error(path, index, "required contains forbidden")

    return {"question": question, "required": required, "forbidden": forbidden}


def load_sample_file(path: Path) -> list[dict]:
    path = Path(path)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ReplayError(f"{path}: invalid JSON") from None
    if type(payload) is not dict:
        raise ReplayError(f"{path}: top level must be an object")
    if set(payload) != _TOP_FIELDS:
        raise ReplayError(f"{path}: top level fields must be version and samples")
    if type(payload["version"]) is not int or payload["version"] != 1:
        raise ReplayError(f"{path}: version must be 1")
    if type(payload["samples"]) is not list or not payload["samples"]:
        raise ReplayError(f"{path}: samples must be a non-empty array")
    return [
        _validated_sample(raw, path, index)
        for index, raw in enumerate(payload["samples"], start=1)
    ]


def load_samples(paths: list[Path]) -> list[dict]:
    """Merge files, keeping the first sample for each question."""
    if not paths:
        raise ReplayError("no sample files configured")
    merged: list[dict] = []
    seen: dict[str, tuple[str, str]] = {}
    for path in paths:
        for index, sample in enumerate(load_sample_file(path), start=1):
            key = normalize(sample["question"])
            conditions = (normalize(sample["required"]), normalize(sample["forbidden"]))
            if key in seen:
                if seen[key] != conditions:
                    raise _sample_error(path, index, "duplicate question with different conditions")
                continue
            seen[key] = conditions
            merged.append(sample)
    return merged


def load_answers(path: Path) -> list[str]:
    path = Path(path)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ReplayError(f"{path}: invalid JSON") from None
    if type(payload) is not list:
        raise ReplayError(f"{path}: answers must be an array")
    for index, answer in enumerate(payload, start=1):
        if type(answer) is not str:
            raise ReplayError(f"{path} answer {index}: must be a string")
    return payload


def check_answer(answer: str, sample: dict) -> tuple[bool, str | None]:
    text = normalize(answer)
    if normalize(sample["required"]) not in text:
        return False, "missing_required"
    forbidden = normalize(sample["forbidden"])
    if forbidden and forbidden in text:
        return False, "forbidden_present"
    return True, None


def offline_results(samples: list[dict], answers: list[str]) -> list[dict]:
    results = []
    for index, (sample, answer) in enumerate(zip(samples, answers), start=1):
        passed, reason = check_answer(answer, sample)
        results.append({"index": index, "passed": passed, "reason": reason})
    return results


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(len(ordered) * fraction))
    return round(float(ordered[rank - 1]), 2)


def _usage(input_tokens: int | None, output_tokens: int | None) -> dict:
    total = (
        input_tokens + output_tokens
        if input_tokens is not None and output_tokens is not None
        else None
    )
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total,
    }


def build_report(
    samples: list[dict],
    results: list[dict],
    *,
    mode: str = "offline",
    latency: list[float] | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    cost_cny: float | None = None,
) -> dict:
    total = len(results)
    passed = sum(1 for result in results if result["passed"])
    unavailable = sum(
        1 for result in results if result.get("reason") in _UNAVAILABLE_REASONS
    )
    scored_total = total - unavailable
    return {
        "mode": mode,
        "sample_set_sha256": sample_set_sha256(samples),
        "cases": results,
        "total": total,
        "passed": passed,
        "unavailable_count": unavailable,
        "pass_rate": round(passed / total, 6) if total else None,
        "scored_pass_rate": (
            round(passed / scored_total, 6) if scored_total else None
        ),
        "p50_ms": _percentile(latency or [], 0.50),
        "p95_ms": _percentile(latency or [], 0.95),
        "usage": _usage(input_tokens, output_tokens),
        "cost_cny": round(float(cost_cny), 8) if cost_cny is not None else None,
    }


def run_offline(samples: list[dict], answers: list[str]) -> dict:
    return build_report(
        samples, offline_results(samples, answers), mode="offline",
    )


def _seed_reviewed_documents() -> None:
    from backend.database import faq_documents, get_engine

    payload = json.loads(CASES.read_text(encoding="utf-8"))
    documents = payload.get("documents") or {}
    with get_engine().begin() as conn:
        for question, answer in documents.values():
            conn.execute(faq_documents.insert().values(
                account_id=ACCOUNT_ID,
                question=question,
                answer=answer,
                score=5,
                status="approved",
                source="reviewed",
                created_at=1,
            ))


async def _consume(stream):
    last = None
    async for item in stream:
        last = item
    return last


def _response_text(response) -> str:
    choices = getattr(response, "choices", None) or []
    if not choices:
        return ""
    message = getattr(choices[0], "message", None)
    content = getattr(message, "content", None)
    return content if isinstance(content, str) else ""


def _is_429(value) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return value == 429
    if isinstance(value, str):
        return value.strip() == "429"
    return False


def _is_rate_limited(error: BaseException) -> bool:
    """Detect a 429 anywhere in the exception chain without reading its text."""
    pending = [error]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if not isinstance(current, BaseException) or id(current) in seen:
            continue
        seen.add(id(current))
        if _is_429(getattr(current, "status_code", None)):
            return True
        if _is_429(getattr(current, "code", None)):
            return True
        response = getattr(current, "response", None)
        if response is not None and _is_429(getattr(response, "status_code", None)):
            return True
        if current.__cause__ is not None:
            pending.append(current.__cause__)
        if current.__context__ is not None:
            pending.append(current.__context__)
    return False


def _run_totals(rows, expected: int) -> dict:
    """Aggregate one run per sample; any missing measurement stays unknown."""
    complete = expected > 0 and len(rows) == expected

    def total(index: int, cast) -> int | float | None:
        if not complete:
            return None
        values = []
        for row in rows:
            value = row[index]
            if value is None:
                return None
            values.append(cast(value))
        return sum(values)

    latency = (
        [row[0] for row in rows]
        if complete and all(row[0] is not None for row in rows)
        else []
    )
    return {
        "latency": latency,
        "input_tokens": total(1, int),
        "output_tokens": total(2, int),
        "cost_cny": total(3, float),
    }


async def _live_results(samples: list[dict]) -> dict:
    from arkitect.types.llm.model import ArkChatRequest, ArkMessage
    from sqlalchemy import select

    from backend.app.agents.support import support_chat
    from backend.conversation_store import ensure_conversation
    from backend.database import agent_runs, get_engine

    results: list[dict] = []
    conversation_ids: list[str] = []
    for index, sample in enumerate(samples, start=1):
        conversation_id = await asyncio.to_thread(
            ensure_conversation, None, ACCOUNT_ID, "replay",
        )
        conversation_ids.append(conversation_id)
        request = ArkChatRequest(
            model="customer-service-agent",
            stream=False,
            messages=[ArkMessage(role="user", content=sample["question"])],
            metadata={
                "account_id": ACCOUNT_ID,
                "support_functions": ["order_check", "package_track"],
            },
        )
        try:
            response = await asyncio.wait_for(
                _consume(support_chat(request, ticket_id=conversation_id)),
                timeout=LIVE_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            results.append({"index": index, "passed": False, "reason": "timeout"})
            continue
        except Exception as exc:
            reason = "rate_limited" if _is_rate_limited(exc) else "model_error"
            results.append({"index": index, "passed": False, "reason": reason})
            continue

        text = _response_text(response)
        if not normalize(text):
            results.append({"index": index, "passed": False, "reason": "empty_answer"})
            continue
        passed, reason = check_answer(text, sample)
        results.append({"index": index, "passed": passed, "reason": reason})

    rows = []
    if conversation_ids:
        with get_engine().connect() as conn:
            rows = conn.execute(select(
                agent_runs.c.duration_ms,
                agent_runs.c.input_tokens,
                agent_runs.c.output_tokens,
                agent_runs.c.cost_cny,
            ).where(agent_runs.c.conversation_id.in_(conversation_ids))).all()

    return {
        "results": results,
        **_run_totals(rows, len(conversation_ids)),
    }


def _run_live(samples: list[dict]) -> dict:
    with tempfile.TemporaryDirectory(prefix="csa-replay-") as tmp:
        original_env = {key: os.environ.get(key) for key in _ENV_KEYS}
        support_module = None
        original_support_mock = None
        try:
            # Must run before any SDK HTTP client captures proxy settings.
            from backend.proxy_config import normalize_proxy_exclusions

            normalize_proxy_exclusions()
            os.environ.update(
                APP_ENV="test",
                MOCK_MODE="False",
                DATABASE_URL="",
                CONVERSATION_DB_PATH=str(Path(tmp) / "replay.sqlite3"),
                BUSINESS_DATA_PROVIDER="mysql",
                KNOWLEDGE_PROVIDER="mysql",
                DIFY_API_KEY="",
                DIFY_DATASET_ID="",
                DIFY_FAQ_DATASET_ID="",
                LOG_DIR=tmp,
                LOG_TO_STDOUT="false",
                LANGUAGE="zh",
            )
            import backend.config as config

            original_config = {
                name: getattr(config, name)
                for name in (
                    "database_url",
                    "conversation_db_path",
                    "mock_mode",
                    "knowledge_provider",
                    "faq_es_url",
                    "business_data_provider",
                    "dify_api_key",
                    "dify_dataset_id",
                    "dify_faq_dataset_id",
                    "language",
                    "log_dir",
                    "log_to_stdout",
                )
            }
            config.database_url = ""
            config.conversation_db_path = str(Path(tmp) / "replay.sqlite3")
            config.mock_mode = False
            config.knowledge_provider = "mysql"
            config.faq_es_url = ""
            config.business_data_provider = "mysql"
            config.dify_api_key = ""
            config.dify_dataset_id = ""
            config.dify_faq_dataset_id = ""
            config.language = "zh"
            config.log_dir = tmp
            config.log_to_stdout = False

            # support.py imported mock_mode by value; keep the live path real
            # even when the module was already loaded with mock mode enabled.
            from backend.app.agents import support as support_module

            original_support_mock = support_module.mock_mode
            support_module.mock_mode = False

            from backend.database import dispose_engines, get_engine, init_db
            from backend.observability import reset_observability

            dispose_engines()
            reset_observability()
            init_db()
            _seed_reviewed_documents()
            return asyncio.run(_live_results(samples))
        finally:
            if support_module is not None:
                support_module.mock_mode = original_support_mock
            try:
                from backend.database import dispose_engines
                from backend.observability import reset_observability

                dispose_engines()
                reset_observability()
            finally:
                if "original_config" in locals():
                    for name, value in original_config.items():
                        setattr(config, name, value)
                for key, value in original_env.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value


def _is_custom_samples(paths: list[Path]) -> bool:
    default = DEFAULT_SAMPLES.resolve()
    return any(path.resolve() != default for path in paths)


def _same_path(first: Path, second: Path) -> bool:
    try:
        return os.path.normcase(str(first.resolve())) == os.path.normcase(
            str(second.resolve())
        )
    except (OSError, RuntimeError):
        return False


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m backend.evaluations.replay")
    parser.add_argument(
        "--samples", type=Path, nargs="+", action="extend",
        help="One or more sample files; defaults to replay_cases.json.",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--answers", type=Path, help="Offline JSON array of answers.")
    mode.add_argument("--live", action="store_true", help="Call the configured model.")
    parser.add_argument("--allow-reviewed", action="store_true",
                        help="Allow custom sample files in live mode.")
    parser.add_argument("--limit", type=int, help="Live sample cap from 1 to 30.")
    parser.add_argument("--output", type=Path, help="Write the JSON report here.")
    return parser


def _emit(report: dict, output: Path | None) -> None:
    content = json.dumps(report, ensure_ascii=False, indent=2)
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(content + "\n", encoding="utf-8")
    print(content)


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)

    if args.limit is not None and not args.live:
        parser.error("--limit requires --live")
    sample_paths = args.samples or [DEFAULT_SAMPLES]
    if args.live and _is_custom_samples(sample_paths) and not args.allow_reviewed:
        parser.error("--live with custom samples requires --allow-reviewed")

    input_paths = list(sample_paths)
    if args.answers is not None:
        input_paths.append(args.answers)
    if args.output is not None and any(
        _same_path(args.output, path) for path in input_paths
    ):
        parser.error("--output must not overwrite an input file")

    limit = DEFAULT_LIVE_LIMIT
    if args.live and args.limit is not None:
        if not 1 <= args.limit <= MAX_LIVE_LIMIT:
            parser.error(f"--limit must be between 1 and {MAX_LIVE_LIMIT}")
        limit = args.limit

    try:
        samples = load_samples(sample_paths)
    except ReplayError as exc:
        parser.error(str(exc))

    if args.live:
        evaluated = samples[:limit]
        try:
            outcome = _run_live(evaluated)
        except Exception:
            # Setup or provider failures never expose prompts, answers, or
            # exception text. Every selected sample gets a safe failure code.
            outcome = {
                "results": [
                    {"index": index, "passed": False, "reason": "setup_error"}
                    for index in range(1, len(evaluated) + 1)
                ],
            }
        report = build_report(
            evaluated,
            outcome["results"],
            mode="live",
            latency=outcome.get("latency"),
            input_tokens=outcome.get("input_tokens"),
            output_tokens=outcome.get("output_tokens"),
            cost_cny=outcome.get("cost_cny"),
        )
    else:
        try:
            answers = load_answers(args.answers)
            if len(answers) != len(samples):
                raise ReplayError(
                    f"answers count {len(answers)} does not match {len(samples)} samples"
                )
        except ReplayError as exc:
            parser.error(str(exc))
        report = run_offline(samples, answers)

    _emit(report, args.output)
    return 0 if report["passed"] == report["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
