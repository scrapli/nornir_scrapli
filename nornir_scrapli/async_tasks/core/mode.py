"""Resolve modes and preserve the dry-run starting mode on an asyncio connection."""

from typing import Optional

from scrapli import Cli
from scrapli.exceptions import CancelledException, OperationException
from scrapli.ffi_types import Cancel

from nornir_scrapli.cleanup import cleanup_options, finish_cleanup
from nornir_scrapli.tasks.core.mode import match_mode


async def get_current_mode(
    connection: Cli,
    operation_timeout_ns: Optional[int] = None,
    cancel: Optional[Cancel] = None,
) -> str:
    """Identify the current prompt's unique mode before any mode changes.

    Args:
        connection: Native CLI connection.
        operation_timeout_ns: Prompt operation timeout in nanoseconds.
        cancel: Native cancellation context.

    Returns:
        The uniquely matching mode name.

    Raises:
        OperationException: If prompt retrieval fails or mode matching is ambiguous.
    """
    response = await connection.get_prompt_async(
        operation_timeout_ns=operation_timeout_ns, cancel=cancel
    )
    if response.failed:
        raise OperationException("Failed to read starting prompt")
    return match_mode(connection, response.result)


async def _enter_and_restore(
    connection: Cli, requested_mode: str, starting: str, operation_timeout_ns: Optional[int]
) -> None:
    original: Optional[Exception] = None
    try:
        with cleanup_options(connection, operation_timeout_ns) as options:
            entered = await connection.enter_mode_async(requested_mode=requested_mode, **options)
        if entered.failed:
            raise OperationException("Failed to enter requested configuration mode")
    except Exception as exc:
        original = exc
        raise
    finally:
        try:
            with cleanup_options(connection, operation_timeout_ns) as options:
                restored = await connection.enter_mode_async(requested_mode=starting, **options)
            if restored.failed:
                raise OperationException("Failed to restore starting mode")
        except Exception as exc:
            if original is not None:
                raise original from exc
            raise


async def check_config_mode(
    connection: Cli,
    requested_mode: str,
    operation_timeout_ns: Optional[int],
    cancel: Optional[Cancel],
) -> None:
    """Enter a requested mode and restore the actual starting mode without sending config.

    A cancellation takes effect before the first mode change or after the restore. Scrapli
    does not track a mode change that is interrupted: it then reports a successful restore
    without sending anything, and the device stays in the requested mode. A mode operation
    that reports failure raises ``OperationException``.

    Args:
        connection: Native CLI connection.
        requested_mode: Configuration mode to test.
        operation_timeout_ns: Mode operation timeout in nanoseconds. 0 limits each mode
            change to 10 seconds, because a cancellation cannot interrupt it.
        cancel: Native cancellation context.

    Raises:
        CancelledException: If the operation is cancelled before the starting mode is restored.
    """
    starting = await get_current_mode(connection, operation_timeout_ns, cancel)
    await finish_cleanup(
        _enter_and_restore(connection, requested_mode, starting, operation_timeout_ns)
    )
    if cancel is not None and cancel.cancelled:
        raise CancelledException("Dry run cancelled; the starting mode is restored")
