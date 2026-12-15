"""Static assertions for the production Compose and Dockerfile configuration."""

import json
from pathlib import Path

import pytest
import yaml

from backend.app.workers.ticket_worker import SHUTDOWN_GRACE

PROJECT_ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILE = PROJECT_ROOT / "compose.yaml"
DOCKERFILE = PROJECT_ROOT / "Dockerfile"


@pytest.fixture(scope="module")
def compose():
    return yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))


def _parse_dockerfile_cmd() -> list[str]:
    for line in DOCKERFILE.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("CMD "):
            return json.loads(stripped[4:])
    raise AssertionError("Dockerfile CMD not found")


def test_compose_app_uses_bounded_json_file_logging(compose):
    app = compose["services"]["app"]
    logging_config = app["logging"]
    assert logging_config["driver"] == "json-file"
    options = logging_config["options"]
    assert options["max-size"].endswith("m")
    assert 1 <= int(options["max-size"][:-1]) <= 100
    assert 1 <= int(options["max-file"]) <= 10


def test_compose_app_grace_period_exceeds_uvicorn_and_worker_shutdown(compose):
    cmd = _parse_dockerfile_cmd()
    idx = cmd.index("--timeout-graceful-shutdown")
    uvicorn_grace = int(cmd[idx + 1])

    grace = compose["services"]["app"]["stop_grace_period"]
    assert grace.endswith("s")
    compose_grace = int(grace[:-1])

    assert uvicorn_grace + SHUTDOWN_GRACE < compose_grace


def test_compose_keeps_stdout_logging_enabled(compose):
    assert compose["services"]["app"]["environment"]["LOG_TO_STDOUT"] == "true"
