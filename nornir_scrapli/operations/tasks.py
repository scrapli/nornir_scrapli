"""Sync Nornir tasks of the configuration Operations over the `scrapli` connection.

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
from nornir_scrapli.exceptions import NornirScrapliInvalidPlatform
from nornir_scrapli.operations import rules
from nornir_scrapli.operations._io import run_sync
from nornir_scrapli.operations.platforms import PLATFORMS
from nornir_scrapli.operations.platforms.base import Platform
from nornir_scrapli.operations.state import OperationState, get_state


def get_platform(task: Task) -> Platform:
    """Return the platform module for the `platform` of the host's scrapli connection.

    Args:
        task: Running Nornir task.

    Returns:
        The platform module.

    Raises:
        NornirScrapliInvalidPlatform: The platform has no configuration Operations.
    """
    name = task.host.get_connection_parameters("scrapli").platform
    try:
        platform: Platform = PLATFORMS[name or ""]
    except KeyError as exc:
        raise NornirScrapliInvalidPlatform(
            f"Platform `{name}` of host `{task.host.name}` has no configuration Operations; "
            f"use one of: {', '.join(sorted(PLATFORMS))}"
        ) from exc
    return platform


def _connect(task: Task) -> Tuple[Platform, Any, OperationState]:
    platform = get_platform(task)
    cli = task.host.get_connection("scrapli", task.nornir.config)
    return platform, cli, get_state(task)


def load_config(task: Task, params: LoadConfigInput) -> Result[LoadConfigOutput]:
    """Load a candidate configuration on the device without applying it.

    Args:
        task: Nornir task.
        params: Input of `load_config`.

    Returns:
        Result with the output of `load_config`; `changed` is `False`.
    """
    platform, cli, state = _connect(task)
    output = run_sync(cli, rules.load_config(state, platform, params))
    return Result(host=task.host, result=output, changed=False)


def diff_config(task: Task, params: DiffConfigInput) -> Result[DiffConfigOutput]:
    """Compare the loaded candidate with the running configuration.

    Args:
        task: Nornir task.
        params: Input of `diff_config`.

    Returns:
        Result with the output of `diff_config`; `changed` is `False` and `diff` is
        `device_diff`.
    """
    platform, cli, state = _connect(task)
    output = run_sync(cli, rules.diff_config(state, platform, params))
    return Result(host=task.host, result=output, changed=False, diff=output.device_diff)


def discard_config(task: Task, params: DiscardConfigInput) -> Result[DiscardConfigOutput]:
    """Remove the loaded candidate without applying it.

    Args:
        task: Nornir task.
        params: Input of `discard_config`.

    Returns:
        Result with the output of `discard_config`; `changed` is `False`.
    """
    platform, cli, state = _connect(task)
    output = run_sync(cli, rules.discard_config(state, platform, params))
    return Result(host=task.host, result=output, changed=False)


def commit_config(task: Task, params: CommitConfigInput) -> Result[CommitConfigOutput]:
    """Apply the loaded candidate.

    Args:
        task: Nornir task.
        params: Input of `commit_config`.

    Returns:
        Result with the output of `commit_config`; `changed` is `True`.
    """
    platform, cli, state = _connect(task)
    output = run_sync(cli, rules.commit_config(state, platform, params))
    return Result(host=task.host, result=output, changed=True)


def confirm_commit(task: Task, params: ConfirmCommitInput) -> Result[ConfirmCommitOutput]:
    """Confirm a commit that waits for confirmation, so the device keeps it.

    Args:
        task: Nornir task.
        params: Input of `confirm_commit`.

    Returns:
        Result with the output of `confirm_commit`; `changed` is `False`.
    """
    platform, cli, state = _connect(task)
    output = run_sync(cli, rules.confirm_commit(state, platform, params))
    return Result(host=task.host, result=output, changed=False)


def rollback_config(task: Task, params: RollbackConfigInput) -> Result[RollbackConfigOutput]:
    """Restore the configuration that was in place before the last commit.

    Args:
        task: Nornir task.
        params: Input of `rollback_config`.

    Returns:
        Result with the output of `rollback_config`; `changed` is `True`.
    """
    platform, cli, state = _connect(task)
    output = run_sync(cli, rules.rollback_config(state, platform, params))
    return Result(host=task.host, result=output, changed=True)


def get_commit_status(task: Task, params: GetCommitStatusInput) -> Result[GetCommitStatusOutput]:
    """Report whether a commit waits for confirmation.

    Args:
        task: Nornir task.
        params: Input of `get_commit_status`.

    Returns:
        Result with the output of `get_commit_status`; `changed` is `False`.
    """
    platform, cli, state = _connect(task)
    output = run_sync(cli, rules.get_commit_status(state, platform, params))
    return Result(host=task.host, result=output, changed=False)


def configure(task: Task, params: ConfigureInput) -> Result[ConfigureOutput]:
    """Load a candidate, compare it, then commit it, or discard it on a dry run or without change.

    Discards instead of committing when `task.is_dry_run()` is `True`.

    Args:
        task: Nornir task.
        params: Input of `configure`.

    Returns:
        Result with the output of `configure`; `changed` is `diff.changed` and `diff` is
        `diff.device_diff`, also on a dry run.
    """
    platform, cli, state = _connect(task)
    output = run_sync(cli, rules.configure(state, platform, params, task.is_dry_run()))
    return Result(
        host=task.host, result=output, changed=output.diff.changed, diff=output.diff.device_diff
    )


def get_config(task: Task, params: GetConfigInput) -> Result[GetConfigOutput]:
    """Read one configuration from the device.

    Args:
        task: Nornir task.
        params: Input of `get_config`.

    Returns:
        Result with the output of `get_config`; `changed` is `False`.
    """
    platform, cli, state = _connect(task)
    output = run_sync(cli, rules.get_config(state, platform, params))
    return Result(host=task.host, result=output, changed=False)
