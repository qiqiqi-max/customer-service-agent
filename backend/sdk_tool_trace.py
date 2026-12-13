"""Capture SDK callback results in the workbench's existing tool-usage format."""

import asyncio
import inspect
import time
from functools import wraps
from typing import Callable

from arkitect.types.llm.model import ActionDetail, ToolDetail


def capture_sdk_tool_calls(functions: list[Callable], *, trace=None) -> tuple[list[Callable], ActionDetail]:
    action = ActionDetail(name='tool_calling', count=0)

    def capture(function: Callable) -> Callable:
        signature = inspect.signature(function)

        @wraps(function)
        async def invoke(*args, **kwargs):
            started = time.perf_counter()
            succeeded = False
            parameters = dict(signature.bind(*args, **kwargs).arguments)
            detail = ToolDetail(name=function.__name__, input=parameters, output=None,
                                created_at=int(time.time() * 1000))
            action.tool_details.append(detail)
            action.count += 1
            try:
                result = await function(*args, **kwargs)
            except BaseException as exc:
                detail.output = {
                    'status': 'cancelled' if isinstance(exc, asyncio.CancelledError) else 'failed',
                    'error_type': type(exc).__name__, 'message': str(exc),
                }
                raise
            else:
                succeeded = True
                detail.output = result
                return result
            finally:
                if trace:
                    trace.tool(function.__name__, started, succeeded)
                detail.completed_at = int(time.time() * 1000)

        return invoke

    return [capture(function) for function in functions], action
