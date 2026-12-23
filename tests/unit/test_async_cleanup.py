import asyncio
from unittest.mock import Mock

import pytest
from scrapli.driver.core import AsyncIOSXEDriver

from nornir_scrapli.connection import ScrapliCore


@pytest.mark.parametrize("error", [RuntimeError, asyncio.CancelledError])
@pytest.mark.asyncio
async def test_interrupted_logout_releases_async_resources(monkeypatch, tmp_path, error):
    async def open_without_io(self):
        self.channel.open()

    async def fail_logout(self):
        raise error("logout interrupted")

    monkeypatch.setattr(AsyncIOSXEDriver, "open", open_without_io)
    plugin = ScrapliCore()
    await plugin.aopen(
        "router",
        None,
        None,
        None,
        "ios",
        extras={"on_close": fail_logout, "channel_log": str(tmp_path / "channel.log")},
    )
    driver = plugin.connection
    monkeypatch.setattr(driver, "isalive", lambda: True)
    close_transport = Mock()
    monkeypatch.setattr(driver.transport, "close", close_transport)

    with pytest.raises(error, match="logout interrupted"):
        await plugin.aclose()
    close_transport.assert_called_once_with()
    assert driver.channel.channel_log.closed


@pytest.mark.asyncio
async def test_dead_async_transport_skips_device_close_hook(monkeypatch):
    async def open_without_io(self):
        pass

    async def device_hook(self):
        raise AssertionError("device hook must not run on a closed transport")

    monkeypatch.setattr(AsyncIOSXEDriver, "open", open_without_io)
    plugin = ScrapliCore()

    await plugin.aopen("router", None, None, None, "ios", extras={"on_close": device_hook})
    assert not plugin.connection.isalive()
    await plugin.aclose()
    assert plugin.connection is None


@pytest.mark.asyncio
async def test_partial_async_open_closes_channel_log(monkeypatch, tmp_path):
    drivers = []

    async def fail_after_channel_open(self):
        self.channel.open()
        drivers.append(self)
        raise RuntimeError("open failed")

    monkeypatch.setattr(AsyncIOSXEDriver, "open", fail_after_channel_open)
    plugin = ScrapliCore()

    with pytest.raises(RuntimeError, match="open failed"):
        await plugin.aopen(
            "router",
            None,
            None,
            None,
            "ios",
            extras={"channel_log": str(tmp_path / "channel.log")},
        )
    assert drivers[0].channel.channel_log.closed
