from types import SimpleNamespace

import pytest

from nornir_scrapli.connection import ScrapliCore
from nornir_scrapli.operations.state import Candidate, OperationState, get_state


class FakeConnection:
    def close(self):
        pass

    async def close_async(self):
        pass


def _task(plugin):
    return SimpleNamespace(host=SimpleNamespace(connections={"scrapli": plugin}))


def test_get_state_is_created_once_per_connection():
    plugin = ScrapliCore()
    assert plugin.operation_state is None
    task = _task(plugin)
    state = get_state(task)
    assert isinstance(state, OperationState)
    assert get_state(task) is state


def test_close_resets_operation_state():
    plugin = ScrapliCore()
    plugin.connection = FakeConnection()
    plugin.operation_state = OperationState(candidate=Candidate("x", False))
    plugin.close()
    assert plugin.operation_state is None


@pytest.mark.asyncio
async def test_aclose_resets_operation_state():
    plugin = ScrapliCore()
    plugin.connection = FakeConnection()
    plugin.operation_state = OperationState(candidate=Candidate("x", False))
    await plugin.aclose()
    assert plugin.operation_state is None


def test_open_resets_operation_state(monkeypatch):
    from scrapli import Cli

    monkeypatch.setattr(Cli, "open", lambda self: None)
    plugin = ScrapliCore()
    plugin.operation_state = OperationState(candidate=Candidate("x", False))
    plugin.open("router", "user", "secret", None, "ios", {"transport": {"kind": "telnet"}})
    assert plugin.operation_state is None
