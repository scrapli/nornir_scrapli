"""Interrupt a dry run on a real scrapli connection."""

import asyncio

import pytest

from functional.helpers import expected_default_prompt
from nornir.core.exceptions import TaskCancelledError
from nornir.plugins.runners import AsyncioRunner
from nornir_scrapli.async_tasks import get_prompt, send_configs


@pytest.mark.parametrize("platform", ["cisco_iosxe"])
@pytest.mark.parametrize("delay", [0.06, 0.1, 0.2])
def test_cancelled_config_dry_run_restores_mode(healthy_platform_nornir, platform, delay):
    async def cancel_dry_run():
        async with healthy_platform_nornir.with_runner(AsyncioRunner()) as nr:
            assert not (await nr.arun(task=get_prompt)).failed
            handle = await nr.asubmit(task=send_configs, configs=["hostname changed"], dry_run=True)
            await asyncio.sleep(delay)
            handle.cancel()
            return await handle.result(), await nr.arun(task=get_prompt, on_failed=True)

    result, prompts = asyncio.run(cancel_dry_run())
    for host_name, multi_result in result.items():
        assert isinstance(multi_result[0].exception, TaskCancelledError)
        assert prompts[host_name][0].result == expected_default_prompt(host_name, platform)
