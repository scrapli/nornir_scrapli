import asyncio

import pytest
from conftest import asyncify
from scrapli import Cli, Netconf
from scrapli.exceptions import CancelledException, FFIException, TimeoutException

from nornir.core.exceptions import ConnectionModeMismatchError
from nornir_scrapli import cleanup
from nornir_scrapli.connection import ScrapliCore, ScrapliNetconf


@pytest.mark.parametrize("plugin", [ScrapliCore, ScrapliNetconf])
def test_dual_capabilities(plugin):
    assert plugin().get_capabilities() == frozenset({"sync", "asyncio"})
    assert plugin().connection is None


@pytest.mark.asyncio
async def test_aopen_builds_same_driver_as_open(monkeypatch):
    calls = []
    monkeypatch.setattr(Cli, "open", lambda self: calls.append("open"))
    monkeypatch.setattr(Cli, "open_async", asyncify(lambda self: calls.append("open_async")))
    monkeypatch.setattr(
        Cli, "close_async", asyncify(lambda self, **kwargs: calls.append("close_async"))
    )
    sync_plugin, async_plugin = ScrapliCore(), ScrapliCore()
    args = ("router", "user", "secret", None, "ios", {"transport": {"kind": "telnet"}})
    sync_plugin.open(*args)
    await async_plugin.aopen(*args)
    for attribute in ("host", "port", "definition_file_or_name", "definition_string"):
        assert getattr(async_plugin.connection, attribute) == getattr(
            sync_plugin.connection, attribute
        )
    assert async_plugin.connection.auth_options.username == "user"
    await async_plugin.aclose()
    await async_plugin.aclose()
    assert async_plugin.connection is None
    assert calls == ["open", "open_async", "close_async"]


@pytest.mark.asyncio
async def test_netconf_aopen_default_port(monkeypatch):
    monkeypatch.setattr(Netconf, "open_async", asyncify(lambda self: None))
    plugin = ScrapliNetconf()
    await plugin.aopen("router", "user", "secret", None, None)
    assert plugin.connection.port == 830


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [OSError("refused"), asyncio.CancelledError()])
async def test_failed_aopen_releases_partial_driver(monkeypatch, failure):
    closed = []

    async def open_async(self):
        self.ptr = object()
        raise failure

    async def close_async(self, force=False, **kwargs):
        closed.append(force)
        self.ptr = None

    monkeypatch.setattr(Cli, "open_async", open_async)
    monkeypatch.setattr(Cli, "close_async", close_async)
    plugin = ScrapliCore()
    with pytest.raises(type(failure)):
        await plugin.aopen("router", None, None, None, None)
    assert closed == [True]
    assert plugin.connection is None


@pytest.mark.asyncio
async def test_failed_aopen_cleanup_error_keeps_original(monkeypatch):
    async def open_async(self):
        self.ptr = object()
        raise OSError("refused")

    async def close_async(self, force=False, **kwargs):
        raise RuntimeError("cleanup failed")

    monkeypatch.setattr(Cli, "open_async", open_async)
    monkeypatch.setattr(Cli, "close_async", close_async)
    with pytest.raises(OSError, match="refused"):
        await ScrapliCore().aopen("router", None, None, None, None)


@pytest.mark.asyncio
async def test_failed_aopen_without_driver_skips_cleanup(monkeypatch):
    closed = []

    async def open_async(self):
        raise OSError("refused")

    monkeypatch.setattr(Cli, "open_async", open_async)
    monkeypatch.setattr(Cli, "close_async", asyncify(lambda self, **kw: closed.append(True)))
    with pytest.raises(OSError):
        await ScrapliCore().aopen("router", None, None, None, None)
    assert closed == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "plugin,driver,mapping",
    [(ScrapliCore, Cli, "cli_mapping"), (ScrapliNetconf, Netconf, "netconf_mapping")],
)
async def test_failed_native_open_does_not_close_freed_driver(monkeypatch, plugin, driver, mapping):
    """Scrapli allocates and frees the native driver for real; only the open call fails."""
    freed, closed = [], []
    native_open, native_free = driver._open, driver._free

    def refuse(**kwargs):
        raise FFIException("failed submitting open operation")

    def open_(self, **kwargs):
        monkeypatch.setattr(getattr(self.ffi_mapping, mapping), "open", refuse)
        native_open(self, **kwargs)

    def free(self):
        freed.append(self.ptr)
        native_free(self)

    monkeypatch.setattr(driver, "_open", open_)
    monkeypatch.setattr(driver, "_free", free)
    monkeypatch.setattr(driver, "close_async", asyncify(lambda self, **kw: closed.append(self.ptr)))
    with pytest.raises(FFIException, match="failed submitting"):
        await plugin().aopen("router", "user", "secret", None, None)
    assert len(freed) == 1
    assert closed == []


@pytest.mark.asyncio
async def test_cancellation_while_releasing_failed_open_propagates(monkeypatch):
    closing, closed = asyncio.Event(), []

    async def open_async(self):
        self.ptr = object()
        raise OSError("refused")

    async def close_async(self, force=False, **kwargs):
        closing.set()
        await asyncio.sleep(0.05)
        closed.append(force)

    monkeypatch.setattr(Cli, "open_async", open_async)
    monkeypatch.setattr(Cli, "close_async", close_async)
    opening = asyncio.ensure_future(ScrapliCore().aopen("router", None, None, None, None))
    await closing.wait()
    opening.cancel()
    with pytest.raises(asyncio.CancelledError):
        await opening
    assert closed == [True]


@pytest.mark.asyncio
async def test_failed_aclose_can_be_retried_on_plugin_directly(monkeypatch):
    attempts = []

    async def close_async(self, **kwargs):
        attempts.append(True)
        if len(attempts) == 1:
            raise OSError("close failed")

    monkeypatch.setattr(Cli, "open_async", asyncify(lambda self: None))
    monkeypatch.setattr(Cli, "close_async", close_async)
    plugin = ScrapliCore()
    await plugin.aopen("router", None, None, None, None)
    with pytest.raises(OSError):
        await plugin.aclose()
    assert plugin.connection is not None
    await plugin.aclose()
    assert plugin.connection is None
    assert len(attempts) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("name,driver", [("scrapli", Cli), ("scrapli_netconf", Netconf)])
async def test_host_opens_new_connection_after_failed_close(nornir, monkeypatch, name, driver):
    host = nornir.inventory.hosts["sea-ios-1"]

    async def close_async(self, **kwargs):
        if self is first:
            raise OSError("close failed")

    monkeypatch.setattr(driver, "open_async", asyncify(lambda self: None))
    monkeypatch.setattr(driver, "close_async", close_async)
    first = await host.aget_connection(name, nornir.config)
    with pytest.raises(OSError, match="close failed"):
        await host.aclose_connection(name)
    assert host.connection_mode(name) is None
    assert await host.aget_connection(name, nornir.config) is not first
    await host.aclose_connection(name)


@pytest.mark.asyncio
async def test_cancelling_host_close_finishes_driver_cleanup(nornir, monkeypatch):
    host = nornir.inventory.hosts["sea-ios-1"]
    closing, resume, closed = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def close_async(self, **kwargs):
        closing.set()
        await resume.wait()
        closed.set()

    monkeypatch.setattr(Cli, "open_async", asyncify(lambda self: None))
    monkeypatch.setattr(Cli, "close_async", close_async)
    await host.aget_connection("scrapli", nornir.config)
    plugin = host.connections["scrapli"]
    close = asyncio.create_task(host.aclose_connection("scrapli"))
    await closing.wait()
    assert host.connection_mode("scrapli") is None
    close.cancel()
    resume.set()
    with pytest.raises(asyncio.CancelledError):
        await close
    assert closed.is_set()
    assert plugin.connection is None


@pytest.mark.asyncio
async def test_aclose_limits_cleanup_when_session_timeout_is_disabled(monkeypatch):
    async def close_async(self, *, cancel, **kwargs):
        while not cancel.cancelled:
            await asyncio.sleep(0.01)
        raise CancelledException

    monkeypatch.setattr(cleanup, "CLEANUP_TIMEOUT_S", 0.05)
    monkeypatch.setattr(Cli, "open_async", asyncify(lambda self: None))
    monkeypatch.setattr(Cli, "close_async", close_async)
    plugin = ScrapliCore()
    await plugin.aopen("router", None, None, None, None, {"session": {"operation_timeout_ns": 0}})
    with pytest.raises(TimeoutException, match=r"0\.05 seconds"):
        await plugin.aclose()


@pytest.mark.asyncio
async def test_connection_is_bound_to_opening_mode(nornir, monkeypatch):
    calls = []
    monkeypatch.setattr(Cli, "open", lambda self: calls.append("open"))
    monkeypatch.setattr(Cli, "close", lambda self: calls.append("close"))
    monkeypatch.setattr(Cli, "open_async", asyncify(lambda self: calls.append("open_async")))
    monkeypatch.setattr(
        Cli, "close_async", asyncify(lambda self, **kwargs: calls.append("close_async"))
    )
    host = nornir.inventory.hosts["sea-ios-1"]
    connection = await host.aget_connection("scrapli", nornir.config)
    assert isinstance(connection, Cli)
    assert host.connection_mode("scrapli") == "asyncio"
    with pytest.raises(ConnectionModeMismatchError):
        host.get_connection("scrapli", nornir.config)
    await host.aclose_connection("scrapli")
    assert host.get_connection("scrapli", nornir.config) is not connection
    assert host.connection_mode("scrapli") == "sync"
    host.close_connection("scrapli")
    assert calls == ["open_async", "close_async", "open", "close"]


@pytest.mark.asyncio
async def test_async_with_nornir_closes_connections(async_nornir, monkeypatch):
    closed = []
    monkeypatch.setattr(Cli, "open_async", asyncify(lambda self: None))
    monkeypatch.setattr(Netconf, "open_async", asyncify(lambda self: None))
    monkeypatch.setattr(Cli, "close_async", asyncify(lambda self, **kwargs: closed.append("cli")))
    monkeypatch.setattr(
        Netconf, "close_async", asyncify(lambda self, **kwargs: closed.append("netconf"))
    )

    async def open_both(task):
        await task.host.aget_connection("scrapli", task.nornir.config)
        await task.host.aget_connection("scrapli_netconf", task.nornir.config)

    async with async_nornir as nr:
        result = await nr.arun(task=open_both)
        assert not result.failed
    assert sorted(closed) == ["cli", "netconf"]
    assert nornir_connections(async_nornir) == {}


def nornir_connections(nr):
    return dict(nr.inventory.hosts["sea-ios-1"].connections)
