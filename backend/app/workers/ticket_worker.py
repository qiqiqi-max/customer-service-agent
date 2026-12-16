"""Application-scoped dispatcher for durable ticket replies."""

import asyncio
from contextlib import asynccontextmanager
from http.client import HTTPException
from urllib.error import URLError

from volcenginesdkarkruntime._exceptions import ArkAPIConnectionError

from backend.app.repositories import reply_jobs
from backend.app.services.traces import ticket_run
from backend.observability import log_event

CONCURRENCY = 4
POLL_SECONDS = 1
MODEL_TIMEOUT = 45
SHUTDOWN_GRACE = 10


def retryable(exc):
    # Provider wrappers preserve the original HTTP or transport error as cause.
    while exc is not None:
        code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
        if isinstance(code, int) and 400 <= code < 600:
            return code in (408, 429) or code >= 500
        if isinstance(exc, (asyncio.TimeoutError, TimeoutError, ConnectionError, URLError, HTTPException,
                            ArkAPIConnectionError)):
            return True
        exc = exc.__cause__
    return False


async def execute(item, agent):
    if item.attempts > reply_jobs.MAX_ATTEMPTS:
        await asyncio.to_thread(reply_jobs.finish, item, error="LeaseExpired")
        return
    context = await asyncio.to_thread(reply_jobs.prepare, item)
    if context is None:
        return
    account, history, order_id = context
    try:
        with ticket_run(item.ticket_id, item.message_id, item.attempts):
            result = await asyncio.wait_for(agent(account, item.ticket_id, history, order_id), MODEL_TIMEOUT)
    except Exception as exc:
        await asyncio.to_thread(reply_jobs.finish, item, error=type(exc).__name__, retryable=retryable(exc))
    else:
        await asyncio.to_thread(reply_jobs.finish, item, result)


async def dispatch(state, stop):
    wake = state.ticket_wake
    active = state.ticket_tasks
    backoff = 1

    def done(task):
        active.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            log_event("ticket.reply.worker_error", level="error", error_type=type(error).__name__)
        wake.set()

    while not stop.is_set():
        wake.clear()
        try:
            while len(active) < CONCURRENCY and not stop.is_set():
                item = await asyncio.to_thread(reply_jobs.claim)
                if not item or stop.is_set():
                    break
                task = asyncio.create_task(execute(item, state.ticket_agent))
                active.add(task)
                task.add_done_callback(done)
            backoff = 1
        except Exception as exc:
            log_event("ticket.reply.scan_error", level="error", error_type=type(exc).__name__)
            try:
                await asyncio.wait_for(stop.wait(), backoff)
            except asyncio.TimeoutError:
                backoff = min(backoff * 2, 30)
            continue
        try:
            await asyncio.wait_for(wake.wait(), POLL_SECONDS)
        except asyncio.TimeoutError:
            pass


def install_worker(app):
    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app):
        async with original(app) as resources:
            state = app.state
            state.ticket_wake = asyncio.Event()
            state.ticket_tasks = set()
            stop = asyncio.Event()
            dispatcher = asyncio.create_task(dispatch(state, stop))
            try:
                yield resources
            finally:
                stop.set()
                state.ticket_wake.set()
                tasks = {dispatcher, *state.ticket_tasks}
                _, pending = await asyncio.wait(tasks, timeout=SHUTDOWN_GRACE)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    app.router.lifespan_context = lifespan
