"""Command exchange between platform code and a scrapli connection.

Platform code is written once as a generator that yields `Send` or `EnterMode` and
receives `Reply`. `run_sync` and `run_async` drive that generator over a scrapli `Cli`
connection.

scrapli records the mode that it last requested, and reads the prompt only when a command
requests a different mode. A command sent with an empty mode requests the default mode of
the platform (`privileged_exec`, or `exec` on Junos), not the current mode.
"""

from dataclasses import dataclass
from typing import Generator, Optional, TypeVar, Union

from scrapli import Cli

T = TypeVar("T")

# Timeout of the commands that can take long on a device: commits, configuration replaces,
# rollbacks and copies of the configuration. Other commands use the connection timeout.
LONG_TIMEOUT_NS = 90_000_000_000


@dataclass(frozen=True)
class Send:
    """One command to send to the device.

    Attributes:
        input_: Command text.
        mode: Scrapli mode to send in. An empty string requests the default mode of the
            platform (`privileged_exec`, or `exec` on Junos); scrapli sends no mode change
            when the mode that it last recorded is that mode.
        prompt_pattern: Pattern of one confirmation prompt to answer with `response`.
        response: Answer to the confirmation prompt.
        timeout_ns: Timeout of this command in nanoseconds; `None` uses the timeout of the
            connection.
    """

    input_: str
    mode: str = ""
    prompt_pattern: Optional[str] = None
    response: str = ""
    timeout_ns: Optional[int] = None


@dataclass(frozen=True)
class EnterMode:
    """Make scrapli read the prompt and enter a mode.

    Used after a command that changes the mode without scrapli knowing it, such as
    `exit configuration-mode` on Junos: scrapli still records the mode of that command, so
    without this step it would send the next command of that mode at the wrong prompt.
    When the device is already in `mode`, scrapli sends no command.

    Attributes:
        mode: Scrapli mode to enter.
    """

    mode: str


@dataclass(frozen=True)
class Reply:
    """Device answer to a `Send`.

    Attributes:
        text: Command output.
        failed: Whether scrapli matched a failure indicator in the output.
    """

    text: str
    failed: bool


Step = Union[Send, EnterMode]
Steps = Generator[Step, Reply, T]


def _send_sync(cli: Cli, step: Step) -> Reply:
    if isinstance(step, EnterMode):
        result = cli.enter_mode(step.mode)
    elif step.prompt_pattern is None:
        result = cli.send_input(
            input_=step.input_, requested_mode=step.mode, operation_timeout_ns=step.timeout_ns
        )
    else:
        result = cli.send_prompted_input(
            input_=step.input_,
            prompt="",
            prompt_pattern=step.prompt_pattern,
            response=step.response,
            requested_mode=step.mode,
            operation_timeout_ns=step.timeout_ns,
        )
    return Reply(text=result.result, failed=result.failed)


async def _send_async(cli: Cli, step: Step) -> Reply:
    if isinstance(step, EnterMode):
        result = await cli.enter_mode_async(step.mode)
    elif step.prompt_pattern is None:
        result = await cli.send_input_async(
            input_=step.input_, requested_mode=step.mode, operation_timeout_ns=step.timeout_ns
        )
    else:
        result = await cli.send_prompted_input_async(
            input_=step.input_,
            prompt="",
            prompt_pattern=step.prompt_pattern,
            response=step.response,
            requested_mode=step.mode,
            operation_timeout_ns=step.timeout_ns,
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
        steps: Generator that yields `Send` or `EnterMode` and receives `Reply`.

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
        steps: Generator that yields `Send` or `EnterMode` and receives `Reply`.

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
