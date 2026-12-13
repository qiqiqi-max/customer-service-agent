import io
import json

import pytest

from backend.tools import release_preflight, reply_handoff_alert


GOOD = "mysql+pymysql://app:synthetic@127.0.0.1:34612/csa_release_candidate"


@pytest.mark.parametrize("url,schema", [
    (GOOD, "production"),
    (GOOD.replace("127.0.0.1", "192.0.2.20"), "csa_release_candidate"),
    (GOOD.replace("34612", "3306"), "csa_release_candidate"),
    (GOOD.replace("app:", "root:"), "csa_release_candidate"),
    (GOOD + "?unix_socket=/somewhere", "csa_release_candidate"),
    (GOOD.replace("candidate", "other"), "csa_release_candidate"),
    (GOOD.replace(":34612", ""), "csa_release_candidate"),
    ("not a URL with SECRET", "csa_release_candidate"),
])
def test_preflight_blocks_unsafe_destination_before_connecting(url, schema, monkeypatch, capsys):
    def forbidden(*args, **kwargs):
        pytest.fail("An unvalidated destination must not be contacted")

    monkeypatch.setattr(release_preflight, "create_engine", forbidden)
    monkeypatch.setenv("CSA_RELEASE_DATABASE_URL", url)
    assert release_preflight.main(["--schema", schema]) == 2
    captured = capsys.readouterr()
    assert not captured.out and "SECRET" not in captured.err and "synthetic" not in captured.err


@pytest.mark.parametrize("actual", [[], ["unmatched"], ["fixture-revision"]])
def test_preflight_requires_same_migration_version(actual, monkeypatch, capsys):
    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, statement):
            assert str(statement) == "SET SESSION TRANSACTION READ ONLY"

        def scalar(self, statement):
            assert str(statement) == "SELECT DATABASE()"
            return "csa_release_candidate"

    class Engine:
        disposed = False

        def connect(self):
            return Connection()

        def dispose(self):
            self.disposed = True

    engine = Engine()
    monkeypatch.setenv("CSA_RELEASE_DATABASE_URL", GOOD)
    monkeypatch.setattr(release_preflight, "expected_heads", lambda: ["fixture-revision"])
    monkeypatch.setattr(release_preflight, "create_engine", lambda *_args, **_kwargs: engine)
    context = type("Context", (), {"get_current_heads": lambda _: actual})()
    monkeypatch.setattr(release_preflight.MigrationContext, "configure", lambda _conn: context)
    matches = actual == ["fixture-revision"]
    assert release_preflight.main(["--schema", "csa_release_candidate"]) == (0 if matches else 1)
    assert json.loads(capsys.readouterr().out) == {
        "ready": matches, "expected_heads": ["fixture-revision"], "observed_heads": actual}
    assert engine.disposed


def test_alert_cli_threshold_boundary_and_redaction(monkeypatch, capsys):
    now = 4_000_101

    def event(ts, **overrides):
        return json.dumps({
            "event": "ticket.reply.handoff_required", "reason": "agent_unavailable", "ts": ts,
            "ticket_id": "private-ticket-marker", "customer_message": "private-message-marker",
            **overrides,
        }) + "\n"

    ignored = (
        "not json\n"
        + event(now - 3_600_000)
        + event(now + 1)
        + event(now, reason="other")
        + event(now, event="ticket.reply.failed")
        + event(str(now))
    )
    monkeypatch.setattr(reply_handoff_alert.time, "time_ns", lambda: now * 1_000_000)
    for n in (2, 3):
        monkeypatch.setattr(reply_handoff_alert.sys, "stdin", io.StringIO(ignored + n * event(now)))
        assert reply_handoff_alert.main([]) == (n == 3)
        out = capsys.readouterr().out
        assert "private-" not in out
        report = json.loads(out)
        assert report["count"] == n
        assert report["state"] == ("firing" if n == 3 else "below_threshold")
        assert "staff queue" in report["action"]
