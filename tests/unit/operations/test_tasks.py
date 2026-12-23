from types import SimpleNamespace

import pytest
from nornir_operations.config import (
    CommitConfig,
    CommitConfigInput,
    Configure,
    ConfigureInput,
    ConfigureOutput,
    DiffConfigOutput,
    LoadConfig,
    LoadConfigInput,
)

from nornir.core import Nornir
from nornir.core.inventory import Defaults, Groups, Host, Hosts, Inventory
from nornir.core.operations import OperationRegistry
from nornir.core.plugins.connections import (
    CapabilityConnectionPluginRegister,
    ConnectionPluginRegister,
)
from nornir.plugins.runners import AsyncioRunner, ThreadedRunner
from nornir_scrapli.connection import ScrapliCore
from nornir_scrapli.exceptions import NornirScrapliInvalidPlatform
from nornir_scrapli.operations import async_tasks, tasks
from nornir_scrapli.operations.platforms import PLATFORMS

from .test_rules import FakePlatform

OPERATION_NAMES = [
    "load_config",
    "diff_config",
    "discard_config",
    "commit_config",
    "confirm_commit",
    "rollback_config",
    "get_commit_status",
    "configure",
    "get_config",
]


class FakeCli:
    """Scrapli `Cli` stand-in that records the commands it receives."""

    def __init__(self):
        self.sent = []

    def open(self):
        pass

    def close(self):
        pass

    async def open_async(self):
        pass

    async def close_async(self):
        pass

    def send_input(self, *, input_, requested_mode="", operation_timeout_ns=None):
        self.sent.append(input_)
        return SimpleNamespace(result="", failed=False)

    async def send_input_async(self, *, input_, requested_mode="", operation_timeout_ns=None):
        return self.send_input(input_=input_, requested_mode=requested_mode)


@pytest.fixture
def fake(monkeypatch):
    clis = []

    def build(self, *args):
        clis.append(FakeCli())
        return clis[-1]

    monkeypatch.setattr(ScrapliCore, "_build", build)
    platform = FakePlatform()
    monkeypatch.setitem(PLATFORMS, "arista_eos", platform)
    return SimpleNamespace(platform=platform, clis=clis)


@pytest.fixture
def register():
    keys = []

    def add(operation, task, platform="arista_eos"):
        OperationRegistry.register(
            operation=operation, platform=platform, connection="scrapli", task=task, replace=True
        )
        keys.append((operation, platform))

    yield add
    for operation, platform in keys:
        OperationRegistry.deregister(operation=operation, platform=platform, connection="scrapli")


def _nornir(runner, platform="arista_eos"):
    ConnectionPluginRegister.auto_register()
    CapabilityConnectionPluginRegister.auto_register()
    host = Host(name="r1", hostname="r1", platform=platform)
    inventory = Inventory(hosts=Hosts({"r1": host}), groups=Groups(), defaults=Defaults())
    return Nornir(inventory=inventory, runner=runner)


def _expected_dry_run_output():
    return ConfigureOutput(
        diff=DiffConfigOutput(device_diff="+ hostname r2", changed=True),
        committed=False,
        pending_confirmation=False,
        saved=False,
    )


@pytest.mark.parametrize("module", [tasks, async_tasks])
def test_every_operation_has_a_task(module):
    for name in OPERATION_NAMES:
        assert callable(getattr(module, name))


def test_configure_dry_run(fake, register):
    register("configure", tasks.configure)
    nr = _nornir(ThreadedRunner(num_workers=1))
    nr.data.dry_run = True
    with nr:
        results = nr.run_operation(
            Configure, ConfigureInput(config="x"), connection="scrapli"
        ).result()
    result = results["r1"][0]
    assert result.exception is None
    assert result.result == _expected_dry_run_output()
    assert result.changed is True and result.diff == "+ hostname r2"
    assert fake.platform.calls == ["load", "diff", "discard"]
    assert fake.clis[0].sent == ["load", "diff", "discard"]


@pytest.mark.asyncio
async def test_async_configure_dry_run(fake, register):
    register("configure", async_tasks.configure)
    nr = _nornir(AsyncioRunner(num_workers=1))
    nr.data.dry_run = True
    async with nr:
        stream = nr.arun_operation(Configure, ConfigureInput(config="x"), connection="scrapli")
        results = await stream.result()
    result = results["r1"][0]
    assert result.exception is None
    assert result.result == _expected_dry_run_output()
    assert result.changed is True and result.diff == "+ hostname r2"
    assert fake.clis[0].sent == ["load", "diff", "discard"]


def test_state_is_kept_between_runs(fake, register):
    register("load_config", tasks.load_config)
    register("commit_config", tasks.commit_config)
    nr = _nornir(ThreadedRunner(num_workers=1))
    with nr:
        load = nr.run_operation(LoadConfig, LoadConfigInput(config="x"), connection="scrapli")
        assert load.result()["r1"][0].changed is False
        commit = nr.run_operation(CommitConfig, CommitConfigInput(), connection="scrapli")
        result = commit.result()["r1"][0]
    assert result.exception is None and result.changed is True
    assert fake.platform.calls == ["load", "pending_commit", "commit"]
    assert len(fake.clis) == 1


def test_unknown_platform_raises_invalid_platform(fake, register):
    register("configure", tasks.configure, platform="eos")
    nr = _nornir(ThreadedRunner(num_workers=1), platform="eos")
    with nr:
        results = nr.run_operation(
            Configure, ConfigureInput(config="x"), connection="scrapli", raise_on_error=False
        ).result()
    assert isinstance(results["r1"][0].exception, NornirScrapliInvalidPlatform)
    assert fake.clis == []


@pytest.mark.asyncio
async def test_async_unknown_platform_raises_invalid_platform(fake, register):
    register("configure", async_tasks.configure, platform="eos")
    nr = _nornir(AsyncioRunner(num_workers=1), platform="eos")
    async with nr:
        stream = nr.arun_operation(
            Configure, ConfigureInput(config="x"), connection="scrapli", raise_on_error=False
        )
        results = await stream.result()
    assert isinstance(results["r1"][0].exception, NornirScrapliInvalidPlatform)
    assert fake.clis == []
