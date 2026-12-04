from types import SimpleNamespace

import pytest

from nornir_scrapli.operations._io import Reply, Send, run_async, run_sync

from .scripted import drive


class FakeCli:
    def __init__(self, outputs, failed=False):
        self.outputs = outputs
        self.failed = failed
        self.calls = []

    def _result(self, input_):
        return SimpleNamespace(result=self.outputs.get(input_, ""), failed=self.failed)

    def send_input(self, input_, requested_mode=""):
        self.calls.append(("send_input", input_, requested_mode))
        return self._result(input_)

    def send_prompted_input(self, input_, prompt, prompt_pattern, response, requested_mode=""):
        self.calls.append(
            ("send_prompted_input", input_, prompt, prompt_pattern, response, requested_mode)
        )
        return self._result(input_)

    async def send_input_async(self, input_, requested_mode=""):
        return self.send_input(input_, requested_mode)

    async def send_prompted_input_async(
        self, input_, prompt, prompt_pattern, response, requested_mode=""
    ):
        return self.send_prompted_input(input_, prompt, prompt_pattern, response, requested_mode)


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
