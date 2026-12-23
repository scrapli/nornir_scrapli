import asyncio

import pytest
from conftest import asyncify
from scrapli import Cli, Netconf
from scrapli.exceptions import CancelledException
from scrapli.ffi_types import Cancel
from scrapli.netconf import DatastoreType

from nornir.core.exceptions import TaskCancelledError, TaskTimeoutError
from nornir.plugins.runners import AsyncioRunner
from nornir_scrapli import async_tasks


async def hang(self, **kwargs):
    await asyncio.sleep(30)


def native_operation(log, name, seconds, result):
    """Fake a scrapli operation that handles its cancel token as scrapli does.

    A cancelled token fails the operation at once, and cancelling the coroutine marks the
    token as cancelled.
    """

    async def operation(self, *, cancel=None, **kwargs):
        label = kwargs.get("requested_mode", name)
        if cancel is not None and cancel.cancelled:
            log.append(f"{label} refused")
            raise CancelledException
        try:
            await asyncio.sleep(seconds)
        except asyncio.CancelledError:
            log.append(f"{label} interrupted")
            if cancel is not None:
                cancel.cancel()
            raise
        log.append(f"{label} completed")
        return result

    return operation


DRY_RUN_EDIT = {
    "task": async_tasks.netconf_edit_config,
    "config": "<config/>",
    "dry_run": True,
    "target": DatastoreType.CANDIDATE,
}


@pytest.fixture
def dry_run_connections(monkeypatch):
    for driver in (Cli, Netconf):
        monkeypatch.setattr(driver, "open_async", asyncify(lambda self: None))
        monkeypatch.setattr(driver, "close_async", asyncify(lambda self, **kwargs: None))
    monkeypatch.setattr(
        "nornir_scrapli.async_tasks.core.mode.get_current_mode",
        asyncify(lambda *args: "privileged_exec"),
    )


@pytest.mark.asyncio
async def test_concurrent_subtasks_share_one_open(async_nornir, monkeypatch):
    opened = []

    async def open_async(self):
        opened.append(self)
        await asyncio.sleep(0)

    monkeypatch.setattr(Cli, "open_async", open_async)
    monkeypatch.setattr(Cli, "close_async", asyncify(lambda self, **kwargs: None))

    async def get_twice(task):
        return await asyncio.gather(
            task.host.aget_connection("scrapli", task.nornir.config),
            task.host.aget_connection("scrapli", task.nornir.config),
        )

    async with async_nornir as nr:
        result = (await nr.arun(task=get_twice))["sea-ios-1"][0]
    assert result.exception is None
    assert len(opened) == 1
    assert result.result[0] is result.result[1] is opened[0]


@pytest.mark.asyncio
async def test_per_host_timeout_stops_task_and_keeps_connection(nornir, monkeypatch):
    monkeypatch.setattr(Cli, "open_async", asyncify(lambda self: None))
    monkeypatch.setattr(Cli, "close_async", asyncify(lambda self, **kwargs: None))
    monkeypatch.setattr(Cli, "send_input_async", hang)
    nr = nornir.with_runner(AsyncioRunner(num_workers=2, per_host_timeout=0.05))
    host = nr.inventory.hosts["sea-ios-1"]
    async with nr:
        result = (await nr.arun(task=async_tasks.send_command, command="show version"))[
            "sea-ios-1"
        ][0]
        assert result.failed is True
        assert isinstance(result.exception, TaskTimeoutError)
        assert host.connection_mode("scrapli") == "asyncio"
    assert host.connection_mode("scrapli") is None


@pytest.mark.asyncio
async def test_per_host_timeout_during_open_releases_driver(nornir, monkeypatch):
    closed = []

    async def open_async(self):
        self.ptr = object()
        await asyncio.sleep(30)

    async def close_async(self, force=False, **kwargs):
        closed.append(force)
        self.ptr = None

    monkeypatch.setattr(Cli, "open_async", open_async)
    monkeypatch.setattr(Cli, "close_async", close_async)
    nr = nornir.with_runner(AsyncioRunner(num_workers=2, per_host_timeout=0.05))
    result = (await nr.arun(task=async_tasks.get_prompt))["sea-ios-1"][0]
    assert isinstance(result.exception, TaskTimeoutError)
    assert closed == [True]
    assert nr.inventory.hosts["sea-ios-1"].connection_mode("scrapli") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("token", [None, Cancel], ids=["no_token", "caller_token"])
async def test_timeout_during_dry_run_edit_discards_candidate(
    nornir, monkeypatch, make_netconf_result, dry_run_connections, token
):
    log = []
    reply = make_netconf_result()
    monkeypatch.setattr(Netconf, "edit_config_async", native_operation(log, "edit", 30, reply))
    monkeypatch.setattr(Netconf, "discard_async", native_operation(log, "discard", 0, reply))
    nr = nornir.with_runner(AsyncioRunner(num_workers=2, per_host_timeout=0.05))
    async with nr:
        result = (await nr.arun(**DRY_RUN_EDIT, cancel=token and token()))["sea-ios-1"][0]
    assert isinstance(result.exception, TaskTimeoutError)
    assert log == ["edit interrupted", "discard completed"]


@pytest.mark.asyncio
async def test_timeout_during_discard_lets_it_finish(
    nornir, monkeypatch, make_netconf_result, dry_run_connections
):
    log = []
    reply = make_netconf_result()
    monkeypatch.setattr(Netconf, "edit_config_async", native_operation(log, "edit", 0, reply))
    monkeypatch.setattr(Netconf, "discard_async", native_operation(log, "discard", 0.2, reply))
    nr = nornir.with_runner(AsyncioRunner(num_workers=2, per_host_timeout=0.05))
    async with nr:
        result = (await nr.arun(**DRY_RUN_EDIT))["sea-ios-1"][0]
    assert isinstance(result.exception, TaskTimeoutError)
    assert log == ["edit completed", "discard completed"]


@pytest.mark.asyncio
async def test_timeout_after_cancelled_run_lets_discard_finish(
    nornir, monkeypatch, make_netconf_result, dry_run_connections
):
    log = []
    reply = make_netconf_result()
    monkeypatch.setattr(Netconf, "edit_config_async", native_operation(log, "edit", 30, reply))
    monkeypatch.setattr(Netconf, "discard_async", native_operation(log, "discard", 0.3, reply))
    nr = nornir.with_runner(AsyncioRunner(num_workers=2, per_host_timeout=0.15))
    async with nr:
        handle = await nr.asubmit(**DRY_RUN_EDIT)
        await asyncio.sleep(0.05)
        handle.cancel()
        result = (await handle.result())["sea-ios-1"][0]
    assert isinstance(result.exception, TaskCancelledError)
    assert log == ["edit interrupted", "discard completed"]


@pytest.mark.asyncio
@pytest.mark.parametrize("token", [None, Cancel], ids=["no_token", "caller_token"])
@pytest.mark.parametrize("restore_fails", [False, True])
async def test_timeout_during_dry_run_config_restores_mode(
    nornir, monkeypatch, make_cli_result, dry_run_connections, restore_fails, token
):
    """Scrapli skips the restore when the mode change before it was interrupted."""
    log = []
    reply = make_cli_result(failed_indicator="error" if restore_fails else "")
    enter_configuration = native_operation(log, "enter", 0.2, make_cli_result())
    enter_starting_mode = native_operation(log, "enter", 0.2, reply)

    async def enter_mode(self, *, requested_mode, **kwargs):
        enter = enter_configuration if requested_mode == "configuration" else enter_starting_mode
        return await enter(self, requested_mode=requested_mode, **kwargs)

    monkeypatch.setattr(Cli, "enter_mode_async", enter_mode)
    nr = nornir.with_runner(AsyncioRunner(num_workers=2, per_host_timeout=0.05))
    async with nr:
        result = (
            await nr.arun(
                task=async_tasks.send_configs, configs=["a"], dry_run=True, cancel=token and token()
            )
        )["sea-ios-1"][0]
    assert isinstance(result.exception, TaskTimeoutError)
    assert log == ["configuration completed", "privileged_exec completed"]


@pytest.mark.asyncio
async def test_token_cancelled_during_dry_run_config_restores_mode(
    nornir, monkeypatch, make_cli_result, dry_run_connections
):
    log = []
    token = Cancel()
    enter = native_operation(log, "enter", 0.1, make_cli_result())
    monkeypatch.setattr(Cli, "enter_mode_async", enter)
    nr = nornir.with_runner(AsyncioRunner(num_workers=2))
    async with nr:
        handle = await nr.asubmit(
            task=async_tasks.send_configs, configs=["a"], dry_run=True, cancel=token
        )
        await asyncio.sleep(0.05)
        token.cancel()
        result = (await handle.result())["sea-ios-1"][0]
    assert isinstance(result.exception, CancelledException)
    assert log == ["configuration completed", "privileged_exec completed"]
