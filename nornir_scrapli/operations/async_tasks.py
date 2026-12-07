"""Asyncio Nornir tasks of the configuration Operations over the `scrapli` connection.

nornir_scrapli registers none of them. Register the ones you use, for example::

    OperationRegistry.register(
        operation="configure", platform="arista_eos", connection="scrapli", task=configure
    )
"""

from typing import Any, Tuple

from nornir_operations.config import (
    CommitConfigInput,
    CommitConfigOutput,
    ConfigureInput,
    ConfigureOutput,
    ConfirmCommitInput,
    ConfirmCommitOutput,
    DiffConfigInput,
    DiffConfigOutput,
    DiscardConfigInput,
    DiscardConfigOutput,
    GetCommitStatusInput,
    GetCommitStatusOutput,
    LoadConfigInput,
    LoadConfigOutput,
    RollbackConfigInput,
    RollbackConfigOutput,
)
from nornir_operations.getters import GetConfigInput, GetConfigOutput

from nornir.core.task import Result, Task
from nornir_scrapli.operations import rules
from nornir_scrapli.operations._io import run_async
from nornir_scrapli.operations.platforms.base import Platform
from nornir_scrapli.operations.state import OperationState, get_state
from nornir_scrapli.operations.tasks import get_platform


async def _aconnect(task: Task) -> Tuple[Platform, Any, OperationState]:
    platform = get_platform(task)
    cli = await task.host.aget_connection("scrapli", task.nornir.config)
    return platform, cli, get_state(task)


async def load_config(task: Task, params: LoadConfigInput) -> Result[LoadConfigOutput]:
    """Load a candidate configuration on the device without applying it.

    Args:
        task: Nornir task.
        params: Input of `load_config`.

    Returns:
        Result with the output of `load_config`; `changed` is `False`.
    """
    platform, cli, state = await _aconnect(task)
    output = await run_async(cli, rules.load_config(state, platform, params))
    return Result(host=task.host, result=output, changed=False)


async def diff_config(task: Task, params: DiffConfigInput) -> Result[DiffConfigOutput]:
    """Compare the loaded candidate with the running configuration.

    Args:
        task: Nornir task.
        params: Input of `diff_config`.

    Returns:
        Result with the output of `diff_config`; `changed` is `False` and `diff` is
        `device_diff`.
    """
    platform, cli, state = await _aconnect(task)
    output = await run_async(cli, rules.diff_config(state, platform, params))
    return Result(host=task.host, result=output, changed=False, diff=output.device_diff)


async def discard_config(task: Task, params: DiscardConfigInput) -> Result[DiscardConfigOutput]:
    """Remove the loaded candidate without applying it.

    Args:
        task: Nornir task.
        params: Input of `discard_config`.

    Returns:
        Result with the output of `discard_config`; `changed` is `False`.
    """
    platform, cli, state = await _aconnect(task)
    output = await run_async(cli, rules.discard_config(state, platform, params))
    return Result(host=task.host, result=output, changed=False)


async def commit_config(task: Task, params: CommitConfigInput) -> Result[CommitConfigOutput]:
    """Apply the loaded candidate.

    Args:
        task: Nornir task.
        params: Input of `commit_config`.

    Returns:
        Result with the output of `commit_config`; `changed` is `True`.
    """
    platform, cli, state = await _aconnect(task)
    output = await run_async(cli, rules.commit_config(state, platform, params))
    return Result(host=task.host, result=output, changed=True)


async def confirm_commit(task: Task, params: ConfirmCommitInput) -> Result[ConfirmCommitOutput]:
    """Confirm a commit that waits for confirmation, so the device keeps it.

    Args:
        task: Nornir task.
        params: Input of `confirm_commit`.

    Returns:
        Result with the output of `confirm_commit`; `changed` is `False`.
    """
    platform, cli, state = await _aconnect(task)
    output = await run_async(cli, rules.confirm_commit(state, platform, params))
    return Result(host=task.host, result=output, changed=False)


async def rollback_config(task: Task, params: RollbackConfigInput) -> Result[RollbackConfigOutput]:
    """Restore the configuration that was in place before the last commit.

    Args:
        task: Nornir task.
        params: Input of `rollback_config`.

    Returns:
        Result with the output of `rollback_config`; `changed` is `True`.
    """
    platform, cli, state = await _aconnect(task)
    output = await run_async(cli, rules.rollback_config(state, platform, params))
    return Result(host=task.host, result=output, changed=True)


async def get_commit_status(
    task: Task, params: GetCommitStatusInput
) -> Result[GetCommitStatusOutput]:
    """Report whether a commit waits for confirmation.

    Args:
        task: Nornir task.
        params: Input of `get_commit_status`.

    Returns:
        Result with the output of `get_commit_status`; `changed` is `False`.
    """
    platform, cli, state = await _aconnect(task)
    output = await run_async(cli, rules.get_commit_status(state, platform, params))
    return Result(host=task.host, result=output, changed=False)


async def configure(task: Task, params: ConfigureInput) -> Result[ConfigureOutput]:
    """Load a candidate, compare it, then commit it, or discard it on a dry run or without change.

    Discards instead of committing when `task.is_dry_run()` is `True`.

    Args:
        task: Nornir task.
        params: Input of `configure`.

    Returns:
        Result with the output of `configure`; `changed` is `diff.changed` and `diff` is
        `diff.device_diff`, also on a dry run.
    """
    platform, cli, state = await _aconnect(task)
    output = await run_async(cli, rules.configure(state, platform, params, task.is_dry_run()))
    return Result(
        host=task.host, result=output, changed=output.diff.changed, diff=output.diff.device_diff
    )


async def get_config(task: Task, params: GetConfigInput) -> Result[GetConfigOutput]:
    """Read one configuration from the device.

    Args:
        task: Nornir task.
        params: Input of `get_config`.

    Returns:
        Result with the output of `get_config`; `changed` is `False`.
    """
    platform, cli, state = await _aconnect(task)
    output = await run_async(cli, rules.get_config(state, platform, params))
    return Result(host=task.host, result=output, changed=False)
