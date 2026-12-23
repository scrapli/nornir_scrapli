"""Finish device cleanup even when a task is cancelled or has no time limit."""

import asyncio
import threading
from collections.abc import Awaitable, Iterator
from contextlib import contextmanager
from typing import Any, Dict, Optional, TypeVar, Union

from scrapli import Cli, Netconf
from scrapli.exceptions import CancelledException, TimeoutException
from scrapli.ffi_types import Cancel

T = TypeVar("T")

CLEANUP_TIMEOUT_S = 10.0


@contextmanager
def cleanup_options(
    connection: Union[Cli, Netconf], operation_timeout_ns: Optional[int]
) -> Iterator[Dict[str, Any]]:
    """Provide the options of one operation that cancellation cannot interrupt.

    A scrapli limit of 0 disables the limit, so a device that stops responding would block
    the run indefinitely. A timer then cancels the operation after 10 seconds, which is
    scrapli's default limit. The timer is used instead of a scrapli limit because scrapli
    does not disable the limit of the connection again after an operation that sets one.

    Args:
        connection: Native connection that runs the operation.
        operation_timeout_ns: Limit passed to the task, or None for the connection's limit.

    Yields:
        Keyword arguments for the operation.

    Raises:
        TimeoutException: If the timer cancelled the operation.
    """
    limit = operation_timeout_ns
    if limit is None:
        limit = connection.session_options.operation_timeout_ns
    if limit != 0:
        yield {"operation_timeout_ns": operation_timeout_ns}
        return
    cancel = Cancel()
    timer = threading.Timer(CLEANUP_TIMEOUT_S, cancel.cancel)
    timer.daemon = True
    timer.start()
    try:
        yield {"operation_timeout_ns": operation_timeout_ns, "cancel": cancel}
    except CancelledException as exc:
        raise TimeoutException(
            f"The operation did not finish within {CLEANUP_TIMEOUT_S:g} seconds"
        ) from exc
    finally:
        timer.cancel()


async def finish_cleanup(cleanup: Awaitable[T]) -> T:
    """Await cleanup to its end, however often the calling task is cancelled.

    Nornir can cancel a host more than once: at its own time limit, at the time limit of the
    run, and when every other host has finished. The cancellation is raised after the cleanup
    ends, and replaces an error of the cleanup.

    Args:
        cleanup: Operation to run to its end. Give it a time limit, and do not pass it the
            caller's cancel token: scrapli marks that token as cancelled when it interrupts
            an operation, and then does not wait for any operation that uses it.

    Returns:
        The result of the cleanup.
    """
    task = asyncio.ensure_future(cleanup)
    cancellation: Optional[asyncio.CancelledError] = None
    while not task.done():
        try:
            await asyncio.wait([task])
        except asyncio.CancelledError as exc:  # noqa: PERF203
            cancellation = exc
    if cancellation is not None:
        if not task.cancelled():
            task.exception()
        raise cancellation
    return task.result()
