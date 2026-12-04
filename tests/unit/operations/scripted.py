"""Run platform step generators against scripted replies, without a connection."""

from typing import List, Mapping, Tuple, Union

import pytest

from nornir_scrapli.operations._io import Reply, Send, Steps, T


def drive(
    steps: Steps[T],
    replies: Mapping[str, Union[Reply, str]] = {},
    default: Reply = Reply("", False),
) -> Tuple[T, List[Send]]:
    """Answer each yielded `Send` from `replies`, keyed by command text.

    Args:
        steps: Generator that yields `Send` and receives `Reply`.
        replies: Reply per command; a string means a reply that did not fail.
        default: Reply for commands that are not in `replies`.

    Returns:
        The generator return value and the list of sent commands.
    """
    sent: List[Send] = []
    try:
        send = next(steps)
        while True:
            sent.append(send)
            reply = replies.get(send.input_, default)
            if isinstance(reply, str):
                reply = Reply(reply, False)
            send = steps.send(reply)
    except StopIteration as stop:
        return stop.value, sent


def drive_until_error(
    steps: Steps[T],
    replies: Mapping[str, Union[Reply, str]] = {},
    default: Reply = Reply("", False),
) -> Tuple[Exception, List[Send]]:
    """Answer each yielded `Send` like `drive`, for steps that must raise.

    Args:
        steps: Generator that yields `Send` and receives `Reply`.
        replies: Reply per command; a string means a reply that did not fail.
        default: Reply for commands that are not in `replies`.

    Returns:
        The exception that the steps raised and the list of sent commands, including
        the commands sent after the failure (for example to remove the candidate).
    """
    sent: List[Send] = []
    try:
        send = next(steps)
        while True:
            sent.append(send)
            reply = replies.get(send.input_, default)
            if isinstance(reply, str):
                reply = Reply(reply, False)
            send = steps.send(reply)
    except StopIteration:
        pytest.fail("the steps returned instead of raising")
    except Exception as exc:
        return exc, sent
