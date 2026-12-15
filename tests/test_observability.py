import asyncio
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import backend.observability as observability


class TestObservability(unittest.TestCase):
    def tearDown(self):
        observability.reset_observability()

    def test_missing_response_requires_a_confirmed_disconnect_to_log_499(self):
        from fastapi import Request
        import backend.main as main

        app = main.create_server().app
        dispatch = next(item.kwargs["dispatch"] for item in app.user_middleware
                        if getattr(item.kwargs.get("dispatch"), "__name__", "") == "request_logging_middleware")

        async def run(disconnected, error):
            async def receive():
                if disconnected:
                    return {"type": "http.disconnect"}
                await asyncio.Event().wait()

            async def call_next(request):
                raise RuntimeError(error)

            request = Request({"type": "http", "method": "POST", "path": "/api/support/tickets/a/read",
                               "headers": [], "query_string": b""}, receive)
            return await dispatch(request, call_next)

        with patch("backend.main.log_event") as log:
            self.assertEqual(asyncio.run(run(True, "No response returned.")).status_code, 499)
            self.assertEqual(log.call_args.kwargs["status_code"], 499)
            for disconnected, error in [(False, "No response returned."), (True, "store failed")]:
                with self.assertRaises(RuntimeError):
                    asyncio.run(run(disconnected, error))
                self.assertEqual(log.call_args.kwargs["status_code"], 500)

    def test_log_event_writes_json_and_filters_secrets(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            observability.reset_observability()
            with patch("backend.config.log_dir", tmp_dir), patch("backend.config.log_to_stdout", False):
                observability.log_event(
                    "test.event",
                    api_key="secret-value",
                    nested={"token": "secret-token", "safe": "visible"},
                )
                observability.reset_observability()

            log_path = Path(tmp_dir) / "app.log"
            payload = json.loads(log_path.read_text(encoding="utf-8").splitlines()[0])

        self.assertEqual(payload["event"], "test.event")
        self.assertNotIn("api_key", payload)
        self.assertEqual(payload["nested"], {"safe": "visible"})

    def test_stdout_only_writes_to_stdout_and_never_creates_a_file(self):
        stream = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp_dir:
            nonexistent_dir = Path(tmp_dir) / "nested" / "logs"
            observability.reset_observability()
            with patch("backend.config.log_dir", str(nonexistent_dir)), patch(
                "backend.config.log_to_stdout", True
            ), patch("sys.stdout", stream):
                observability.log_event("stdout.event", safe="visible")
                observability.reset_observability()

            self.assertFalse(nonexistent_dir.exists())

        lines = [line for line in stream.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)
        payload = json.loads(lines[0])
        self.assertEqual(payload["event"], "stdout.event")
        self.assertEqual(payload["safe"], "visible")
        self.assertEqual(observability.logger.handlers, [])


if __name__ == "__main__":
    unittest.main()
