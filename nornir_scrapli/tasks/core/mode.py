"""Resolve modes from the loaded definition and preserve dry-run starting mode."""

from typing import Any, Dict, Optional

import regex
import yaml
from scrapli import Cli
from scrapli.exceptions import CancelledException, OperationException
from scrapli.ffi_types import Cancel

from nornir_scrapli.cleanup import cleanup_options


def load_definition(connection: Cli) -> Dict[str, Any]:
    """Read the definition already loaded by the native connection.

    Args:
        connection: Native CLI connection.

    Returns:
        Definition data.

    Raises:
        OperationException: If the loaded definition is not a mapping.
    """
    definition = yaml.safe_load(connection.definition_string)
    if not isinstance(definition, dict):
        raise OperationException("Loaded CLI definition is not a mapping")
    return definition


def match_mode(connection: Cli, prompt: str) -> str:
    """Identify the unique mode of the loaded definition that matches a prompt.

    Args:
        connection: Native CLI connection.
        prompt: Prompt read from the device.

    Returns:
        The uniquely matching mode name.

    Raises:
        OperationException: If a prompt pattern is unsupported or matching is ambiguous.
    """
    matches = []
    for mode in load_definition(connection).get("modes", []):
        try:
            matched = regex.search(mode["prompt_pattern"], prompt, regex.MULTILINE)
        except regex.error as exc:
            raise OperationException("Unsupported mode prompt pattern") from exc
        if matched and not any(text in prompt for text in mode.get("prompt_excludes", [])):
            matches.append(mode["name"])
    if len(matches) != 1:
        raise OperationException(
            "Cannot unambiguously determine starting mode from loaded definition"
        )
    return str(matches[0])


def get_current_mode(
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
    response = connection.get_prompt(operation_timeout_ns=operation_timeout_ns, cancel=cancel)
    if response.failed:
        raise OperationException("Failed to read starting prompt")
    return match_mode(connection, response.result)


def check_config_mode(
    connection: Cli,
    requested_mode: str,
    operation_timeout_ns: Optional[int],
    cancel: Optional[Cancel],
) -> None:
    """Enter a requested mode and restore the actual starting mode without sending config.

    A cancellation takes effect before the first mode change or after the restore. Scrapli
    does not track a mode change that is interrupted: it then reports a successful restore
    without sending anything, and the device stays in the requested mode.

    Args:
        connection: Native CLI connection.
        requested_mode: Configuration mode to test.
        operation_timeout_ns: Mode operation timeout in nanoseconds. 0 limits each mode
            change to 10 seconds, because a cancellation cannot interrupt it.
        cancel: Native cancellation context.

    Raises:
        OperationException: If a mode operation reports failure.
        CancelledException: If the operation is cancelled before the starting mode is restored.
    """
    starting = get_current_mode(connection, operation_timeout_ns, cancel)
    original: Optional[Exception] = None
    try:
        with cleanup_options(connection, operation_timeout_ns) as options:
            entered = connection.enter_mode(requested_mode=requested_mode, **options)
        if entered.failed:
            raise OperationException("Failed to enter requested configuration mode")
    except Exception as exc:
        original = exc
        raise
    finally:
        try:
            with cleanup_options(connection, operation_timeout_ns) as options:
                restored = connection.enter_mode(requested_mode=starting, **options)
            if restored.failed:
                raise OperationException("Failed to restore starting mode")
        except Exception as exc:
            if original is not None:
                raise original from exc
            raise
    if cancel is not None and cancel.cancelled:
        raise CancelledException("Dry run cancelled; the starting mode is restored")
