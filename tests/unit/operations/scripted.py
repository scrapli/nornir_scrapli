"""Run platform step generators against scripted replies, without a connection."""

from typing import List, Mapping, Tuple, Union

import pytest

from nornir_scrapli.operations._io import EnterMode, Reply, Step, Steps, T


def _reply(step: Step, replies: Mapping[str, Union[Reply, str]], default: Reply) -> Reply:
    if isinstance(step, EnterMode):
        return Reply("", False)
    reply = replies.get(step.input_, default)
    return Reply(reply, False) if isinstance(reply, str) else reply


def drive(
    steps: Steps[T],
    replies: Mapping[str, Union[Reply, str]] = {},
    default: Reply = Reply("", False),
) -> Tuple[T, List[Step]]:
    """Answer each yielded `Send` from `replies`, keyed by command text.

    An `EnterMode` is recorded in the list of sent steps, where it was yielded, and
    receives an empty reply that did not fail.

    Args:
        steps: Generator that yields `Send` or `EnterMode` and receives `Reply`.
        replies: Reply per command; a string means a reply that did not fail.
        default: Reply for commands that are not in `replies`.

    Returns:
        The generator return value and the list of sent steps.
    """
    sent: List[Step] = []
    try:
        send = next(steps)
        while True:
            sent.append(send)
            send = steps.send(_reply(send, replies, default))
    except StopIteration as stop:
        return stop.value, sent


def drive_until_error(
    steps: Steps[T],
    replies: Mapping[str, Union[Reply, str]] = {},
    default: Reply = Reply("", False),
) -> Tuple[Exception, List[Step]]:
    """Answer each yielded `Send` like `drive`, for steps that must raise.

    Args:
        steps: Generator that yields `Send` or `EnterMode` and receives `Reply`.
        replies: Reply per command; a string means a reply that did not fail.
        default: Reply for commands that are not in `replies`.

    Returns:
        The exception that the steps raised and the list of sent commands, including
        the commands sent after the failure (for example to remove the candidate).
    """
    sent: List[Step] = []
    try:
        send = next(steps)
        while True:
            sent.append(send)
            send = steps.send(_reply(send, replies, default))
    except StopIteration:
        pytest.fail("the steps returned instead of raising")
    except Exception as exc:
        return exc, sent
