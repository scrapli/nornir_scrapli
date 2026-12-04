"""Command exchange between platform code and a scrapli connection.

Platform code is written once as a generator that yields `Send` and receives `Reply`.
`run_sync` and `run_async` drive that generator over a scrapli `Cli` connection.
"""

from dataclasses import dataclass
from typing import Generator, Optional, TypeVar

from scrapli import Cli

T = TypeVar("T")


@dataclass(frozen=True)
class Send:
    """One command to send to the device.

    Attributes:
        input_: Command text.
        mode: Scrapli mode to send in; an empty string sends in the current mode.
        prompt_pattern: Pattern of one confirmation prompt to answer with `response`.
        response: Answer to the confirmation prompt.
    """

    input_: str
    mode: str = ""
    prompt_pattern: Optional[str] = None
    response: str = ""


@dataclass(frozen=True)
class Reply:
    """Device answer to a `Send`.

    Attributes:
        text: Command output.
        failed: Whether scrapli matched a failure indicator in the output.
    """

    text: str
    failed: bool


Steps = Generator[Send, Reply, T]


def _send_sync(cli: Cli, send: Send) -> Reply:
    if send.prompt_pattern is None:
        result = cli.send_input(input_=send.input_, requested_mode=send.mode)
    else:
        result = cli.send_prompted_input(
            input_=send.input_,
            prompt="",
            prompt_pattern=send.prompt_pattern,
            response=send.response,
            requested_mode=send.mode,
        )
    return Reply(text=result.result, failed=result.failed)


async def _send_async(cli: Cli, send: Send) -> Reply:
    if send.prompt_pattern is None:
        result = await cli.send_input_async(input_=send.input_, requested_mode=send.mode)
    else:
        result = await cli.send_prompted_input_async(
            input_=send.input_,
            prompt="",
            prompt_pattern=send.prompt_pattern,
            response=send.response,
            requested_mode=send.mode,
        )
    return Reply(text=result.result, failed=result.failed)


def run_sync(cli: Cli, steps: Steps[T]) -> T:
    """Drive a generator of commands over a connection opened in sync mode.

    When the connection raises, the exception is thrown into the generator, so that its
    `except` and `finally` blocks run, and the commands it yields after that are sent. When
    the connection raises again while those commands are sent, the generator is closed and
    the first exception is raised, with the second one as its `__context__`.

    Args:
        cli: Open scrapli connection.
        steps: Generator that yields `Send` and receives `Reply`.

    Returns:
        The return value of the generator.
    """
    error: Optional[BaseException] = None
    try:
        send = next(steps)
        while True:
            try:
                reply = _send_sync(cli, send)
            except BaseException as exc:
                if error is not None:
                    steps.close()
                    raise error  # the second exception becomes its __context__
                error = exc
                send = steps.throw(exc)
                continue
            send = steps.send(reply)
    except StopIteration as stop:
        return stop.value  # type: ignore[no-any-return]


async def run_async(cli: Cli, steps: Steps[T]) -> T:
    """Drive a generator of commands over a connection opened in asyncio mode.

    The connection exceptions are handled as in `run_sync`.

    Args:
        cli: Open scrapli connection.
        steps: Generator that yields `Send` and receives `Reply`.

    Returns:
        The return value of the generator.
    """
    error: Optional[BaseException] = None
    try:
        send = next(steps)
        while True:
            try:
                reply = await _send_async(cli, send)
            except BaseException as exc:
                if error is not None:
                    steps.close()
                    raise error  # the second exception becomes its __context__
                error = exc
                send = steps.throw(exc)
                continue
            send = steps.send(reply)
    except StopIteration as stop:
        return stop.value  # type: ignore[no-any-return]
