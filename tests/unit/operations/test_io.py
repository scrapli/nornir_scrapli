from types import SimpleNamespace

import pytest

from nornir_scrapli.operations._io import (
    LONG_TIMEOUT_NS,
    EnterMode,
    Reply,
    Send,
    run_async,
    run_sync,
)

from .scripted import drive


class FakeCli:
    def __init__(self, outputs, failed=False, raising=None):
        self.outputs = outputs
        self.raising = raising or {}
        self.failed = failed
        self.calls = []
        self.timeouts = []

    def _result(self, input_):
        return SimpleNamespace(result=self.outputs.get(input_, ""), failed=self.failed)

    def send_input(self, input_, requested_mode="", operation_timeout_ns=None):
        self.calls.append(("send_input", input_, requested_mode))
        self.timeouts.append(operation_timeout_ns)
        if input_ in self.raising:
            raise self.raising[input_]
        return self._result(input_)

    def send_prompted_input(
        self, input_, prompt, prompt_pattern, response, requested_mode="", operation_timeout_ns=None
    ):
        self.calls.append(
            ("send_prompted_input", input_, prompt, prompt_pattern, response, requested_mode)
        )
        self.timeouts.append(operation_timeout_ns)
        return self._result(input_)

    def enter_mode(self, requested_mode):
        self.calls.append(("enter_mode", requested_mode))
        if requested_mode in self.raising:
            raise self.raising[requested_mode]
        return SimpleNamespace(result="", failed=False)

    async def send_input_async(self, input_, requested_mode="", operation_timeout_ns=None):
        return self.send_input(input_, requested_mode, operation_timeout_ns)

    async def send_prompted_input_async(
        self, input_, prompt, prompt_pattern, response, requested_mode="", operation_timeout_ns=None
    ):
        return self.send_prompted_input(
            input_, prompt, prompt_pattern, response, requested_mode, operation_timeout_ns
        )

    async def enter_mode_async(self, requested_mode):
        return self.enter_mode(requested_mode)


def _steps():
    a = yield Send("show a", mode="privileged_exec")
    b = yield Send("copy x y", prompt_pattern=r"Destination filename", response="")
    return (a.text, b.failed)


EXPECTED_CALLS = [
    ("send_input", "show a", "privileged_exec"),
    ("send_prompted_input", "copy x y", "", r"Destination filename", "", ""),
]


def test_run_sync_sends_in_order_and_returns_value():
    cli = FakeCli({"show a": "A"})
    assert run_sync(cli, _steps()) == ("A", False)
    assert cli.calls == EXPECTED_CALLS


@pytest.mark.asyncio
async def test_run_async_matches_run_sync():
    cli = FakeCli({"show a": "A"})
    assert await run_async(cli, _steps()) == ("A", False)
    assert cli.calls == EXPECTED_CALLS


def test_reply_failed_follows_native_result():
    cli = FakeCli({}, failed=True)
    assert run_sync(cli, _steps()) == ("", True)


def test_drive_returns_value_and_sent_commands():
    value, sent = drive(_steps(), {"show a": "A", "copy x y": Reply("", True)})
    assert value == ("A", True)
    assert sent == [
        Send("show a", mode="privileged_exec"),
        Send("copy x y", prompt_pattern=r"Destination filename", response=""),
    ]


class Seen:
    def __init__(self):
        self.error = None
        self.closed = False


def _steps_with_cleanup(seen):
    try:
        yield Send("commit")
    except Exception as exc:
        seen.error = exc
        try:
            yield Send("cleanup 1")
            yield Send("cleanup 2")
        except GeneratorExit:
            seen.closed = True
            raise
        raise
    return "done"


def _no_handler():
    yield Send("commit")
    return "done"


async def _run(mode, cli, steps):
    if mode == "sync":
        return run_sync(cli, steps)
    return await run_async(cli, steps)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["sync", "async"])
async def test_connection_error_is_thrown_into_generator_and_cleanup_is_sent(mode):
    error = TimeoutError("timeout")
    cli = FakeCli({}, raising={"commit": error})
    seen = Seen()
    with pytest.raises(TimeoutError) as e:
        await _run(mode, cli, _steps_with_cleanup(seen))
    assert e.value is error and seen.error is error
    assert [call[1] for call in cli.calls] == ["commit", "cleanup 1", "cleanup 2"]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["sync", "async"])
async def test_second_connection_error_raises_original(mode):
    first, second = TimeoutError("first"), ConnectionError("second")
    cli = FakeCli({}, raising={"commit": first, "cleanup 1": second})
    seen = Seen()
    with pytest.raises(TimeoutError) as e:
        await _run(mode, cli, _steps_with_cleanup(seen))
    assert e.value is first and e.value.__context__ is second
    assert seen.closed is True
    assert [call[1] for call in cli.calls] == ["commit", "cleanup 1"]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["sync", "async"])
async def test_connection_error_without_handler_propagates(mode):
    error = TimeoutError("timeout")
    cli = FakeCli({}, raising={"commit": error})
    with pytest.raises(TimeoutError) as e:
        await _run(mode, cli, _no_handler())
    assert e.value is error


def _steps_with_timeouts_and_mode():
    yield Send("commit", mode="configuration", timeout_ns=LONG_TIMEOUT_NS)
    yield Send("copy x y", prompt_pattern=r"Destination", timeout_ns=LONG_TIMEOUT_NS)
    yield Send("show a", mode="privileged_exec")
    reply = yield EnterMode("exec")
    return reply


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["sync", "async"])
async def test_runner_passes_timeout_and_enters_mode(mode):
    cli = FakeCli({})
    reply = await _run(mode, cli, _steps_with_timeouts_and_mode())
    assert LONG_TIMEOUT_NS == 90_000_000_000
    assert cli.timeouts == [LONG_TIMEOUT_NS, LONG_TIMEOUT_NS, None]
    assert cli.calls[-1] == ("enter_mode", "exec")
    assert reply == Reply("", False)


def _steps_enter_mode_cleanup(seen):
    try:
        yield EnterMode("exec")
    except Exception as exc:
        seen.error = exc
        yield Send("cleanup 1")
        raise


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["sync", "async"])
async def test_enter_mode_error_is_thrown_into_generator(mode):
    error = TimeoutError("timeout")
    cli = FakeCli({}, raising={"exec": error})
    seen = Seen()
    with pytest.raises(TimeoutError) as e:
        await _run(mode, cli, _steps_enter_mode_cleanup(seen))
    assert e.value is error and seen.error is error
    assert cli.calls == [("enter_mode", "exec"), ("send_input", "cleanup 1", "")]


def test_drive_records_enter_mode():
    def steps():
        yield Send("exit configuration-mode", mode="configuration")
        yield EnterMode("exec")
        return "done"

    value, sent = drive(steps())
    assert value == "done"
    assert sent == [Send("exit configuration-mode", mode="configuration"), EnterMode("exec")]
