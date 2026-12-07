"""Catalog rules of the configuration Operations that are the same on every platform.

Each rule checks the state kept on the connection and the inputs, calls the platform
generators with `yield from`, turns `DeviceRejected` into the catalog error of the running
Operation, and updates the state. The rules follow `docs/implementing-operations.md` and
`docs/design/config-operations.md` of nornir-operations at commit f8c33f6.
"""

from contextlib import suppress
from typing import Optional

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
from nornir_operations.exceptions import (
    CandidateAlreadyLoaded,
    CommitConfigError,
    DeviceRejectedError,
    LoadConfigError,
    NoCandidateLoaded,
    NoPendingCommit,
    PendingCommitExists,
    RollbackConfigError,
    UnsupportedInput,
)
from nornir_operations.getters import GetConfigInput, GetConfigOutput

from nornir_scrapli.operations._io import Steps, T
from nornir_scrapli.operations.diff import client_diff
from nornir_scrapli.operations.platforms.base import DeviceRejected, Platform, RollbackUnavailable
from nornir_scrapli.operations.state import Candidate, OperationState


def _read(steps: Steps[T], operation: str) -> Steps[T]:
    """Run a platform step that reads the device, converting its rejection.

    Args:
        steps: `platform.diff`, `platform.read_config` or `platform.pending_commit`.
        operation: Name of the Operation that the error carries.

    Yields:
        Commands for the device; each one receives the device `Reply`.

    Returns:
        The return value of the step.

    Raises:
        DeviceRejectedError: The device rejected the command or its output is unreadable.
    """
    try:
        return (yield from steps)
    except DeviceRejected as exc:
        raise DeviceRejectedError(operation=operation, device_output=exc.device_output) from exc


def load_config(
    state: OperationState,
    platform: Platform,
    params: LoadConfigInput,
    *,
    operation: str = "load_config",
) -> Steps[LoadConfigOutput]:
    """Load a candidate and keep it in the state.

    Args:
        state: Operation state of the connection.
        platform: Platform of the host.
        params: Input of `load_config`.
        operation: Name of the Operation that the errors carry.

    Yields:
        Commands for the device; each one receives the device `Reply`.

    Returns:
        The output of `load_config`.

    Raises:
        CandidateAlreadyLoaded: A candidate is already loaded.
        LoadConfigError: The device rejected the configuration.
    """
    if state.candidate is not None:
        raise CandidateAlreadyLoaded(operation=operation)
    candidate = Candidate(config=params.config, replace=params.replace)
    try:
        yield from platform.load(candidate)
    except DeviceRejected as exc:
        raise LoadConfigError(operation=operation, device_output=exc.device_output) from exc
    state.candidate = candidate
    return LoadConfigOutput(replace=params.replace)


def diff_config(
    state: OperationState,
    platform: Platform,
    params: DiffConfigInput,
    *,
    operation: str = "diff_config",
) -> Steps[DiffConfigOutput]:
    """Compare the loaded candidate with the running configuration.

    The client diff of the cleaned running and candidate configurations is added only for
    a replace, because for a merge the candidate is not the resulting configuration.

    Args:
        state: Operation state of the connection.
        platform: Platform of the host.
        params: Input of `diff_config`.
        operation: Name of the Operation that the errors carry.

    Yields:
        Commands for the device; each one receives the device `Reply`.

    Returns:
        The output of `diff_config`.

    Raises:
        NoCandidateLoaded: No candidate is loaded.
    """
    candidate = state.candidate
    if candidate is None:
        raise NoCandidateLoaded(operation=operation)
    device_diff, changed = yield from _read(platform.diff(candidate), operation)
    if not candidate.replace:
        return DiffConfigOutput(device_diff=device_diff, changed=changed)
    running = yield from _read(platform.read_config("running", candidate), operation)
    unified, additions, subtractions = client_diff(
        platform.clean(running), platform.clean(candidate.config)
    )
    return DiffConfigOutput(
        device_diff=device_diff,
        unified_diff=unified,
        additions=additions,
        subtractions=subtractions,
        changed=changed,
    )


def discard_config(
    state: OperationState,
    platform: Platform,
    params: DiscardConfigInput,
    *,
    operation: str = "discard_config",
) -> Steps[DiscardConfigOutput]:
    """Remove the loaded candidate; reports `discarded=False` when none is loaded.

    Args:
        state: Operation state of the connection.
        platform: Platform of the host.
        params: Input of `discard_config`.
        operation: Name of the Operation that the errors carry.

    Yields:
        Commands for the device; each one receives the device `Reply`.

    Returns:
        The output of `discard_config`.

    Raises:
        DeviceRejectedError: The device rejected the discard; the candidate stays loaded.
    """
    candidate = state.candidate
    if candidate is None:
        return DiscardConfigOutput(discarded=False)
    try:
        yield from platform.discard(candidate)
    except DeviceRejected as exc:
        raise DeviceRejectedError(operation=operation, device_output=exc.device_output) from exc
    state.candidate = None
    return DiscardConfigOutput(discarded=True)


def commit_config(
    state: OperationState,
    platform: Platform,
    params: CommitConfigInput,
    *,
    operation: str = "commit_config",
) -> Steps[CommitConfigOutput]:
    """Commit the loaded candidate.

    The candidate stays loaded when a check fails before the commit, and is cleared once
    the commit is attempted. A commit that waits for confirmation does not save to startup.

    Args:
        state: Operation state of the connection.
        platform: Platform of the host.
        params: Input of `commit_config`.
        operation: Name of the Operation that the errors carry.

    Yields:
        Commands for the device; each one receives the device `Reply`.

    Returns:
        The output of `commit_config`.

    Raises:
        NoCandidateLoaded: No candidate is loaded.
        PendingCommitExists: A commit already waits for confirmation.
        UnsupportedInput: The platform cannot honor `message` or `revert_in`; raised before
            any device command.
        CommitConfigError: The device rejected the commit.
    """
    candidate = state.candidate
    if candidate is None:
        raise NoCandidateLoaded(operation=operation)
    # The inputs are checked before any device command, so a refused input never depends on
    # the device or follows a change on it.
    if params.message:
        if not platform.supports_message:
            raise UnsupportedInput(
                operation=operation,
                field="message",
                reason=f"{platform.name} does not store a comment with a commit",
            )
        problem = platform.message_problem(params.message)
        if problem is not None:
            raise UnsupportedInput(operation=operation, field="message", reason=problem)
    if params.revert_in is not None:
        problem = platform.revert_in_problem(params.revert_in, candidate.replace)
        if problem is not None:
            raise UnsupportedInput(operation=operation, field="revert_in", reason=problem)
    pending = yield from _read(platform.pending_commit(candidate), operation)
    if pending is not None:
        raise PendingCommitExists(operation=operation)
    save_now = params.save and params.revert_in is None and platform.has_startup
    try:
        yield from platform.commit(candidate, params.message, params.revert_in, save_now)
    except DeviceRejected as exc:
        raise CommitConfigError(operation=operation, device_output=exc.device_output) from exc
    finally:
        state.candidate = None
    if params.revert_in is not None:
        state.pending_save = params.save
    else:
        state.last_commit_saved = params.save
    return CommitConfigOutput(pending_confirmation=params.revert_in is not None, saved=save_now)


def confirm_commit(
    state: OperationState, platform: Platform, params: ConfirmCommitInput
) -> Steps[ConfirmCommitOutput]:
    """Confirm the commit that waits for confirmation.

    Running is copied to startup unless the connection knows that the commit had
    `save=False`. A loaded candidate must be committed or discarded first: on Junos and
    IOS-XR the confirmation is a plain commit, which would also commit the candidate, and
    reading the device outside configuration mode would leave uncommitted changes.

    Args:
        state: Operation state of the connection.
        platform: Platform of the host.
        params: Input of `confirm_commit`.

    Yields:
        Commands for the device; each one receives the device `Reply`.

    Returns:
        The output of `confirm_commit`.

    Raises:
        CandidateAlreadyLoaded: A candidate is loaded; no command is sent.
        NoPendingCommit: No commit waits for confirmation.
        CommitConfigError: The device rejected the confirmation or the copy to startup.
    """
    operation = "confirm_commit"
    if state.candidate is not None:
        raise CandidateAlreadyLoaded(operation=operation)
    pending = yield from _read(platform.pending_commit(None), operation)
    if pending is None:
        raise NoPendingCommit(operation=operation)
    saved = False
    try:
        yield from platform.confirm(pending)
        if platform.has_startup and state.pending_save is not False:
            yield from platform.save_startup()
            saved = True
    except DeviceRejected as exc:
        raise CommitConfigError(operation=operation, device_output=exc.device_output) from exc
    state.last_commit_saved = saved
    state.pending_save = None
    return ConfirmCommitOutput(saved=saved)


def rollback_config(
    state: OperationState, platform: Platform, params: RollbackConfigInput
) -> Steps[RollbackConfigOutput]:
    """Cancel the commit that waits for confirmation, or roll back the last commit.

    Running is then copied to startup unless the connection knows that the cancelled or
    rolled back commit had `save=False`. A loaded candidate must be committed or discarded
    first: on Junos the rollback replaces the candidate database, so the connection would
    still record a candidate that no longer exists.

    Args:
        state: Operation state of the connection.
        platform: Platform of the host.
        params: Input of `rollback_config`.

    Yields:
        Commands for the device; each one receives the device `Reply`.

    Returns:
        The output of `rollback_config`.

    Raises:
        CandidateAlreadyLoaded: A candidate is loaded; no command is sent.
        RollbackConfigError: Nothing to restore, or the device rejected the cancellation,
            the rollback or the copy to startup.
    """
    operation = "rollback_config"
    if state.candidate is not None:
        raise CandidateAlreadyLoaded(operation=operation)
    pending = yield from _read(platform.pending_commit(None), operation)
    try:
        if pending is not None:
            yield from platform.cancel_pending(pending)
            save_flag = state.pending_save
            state.pending_save = None
        else:
            yield from platform.rollback()
            save_flag = state.last_commit_saved
        if platform.has_startup and save_flag is not False:
            yield from platform.save_startup()
    except RollbackUnavailable as exc:
        raise RollbackConfigError(operation=operation, device_output=str(exc) or None) from exc
    except DeviceRejected as exc:
        raise RollbackConfigError(operation=operation, device_output=exc.device_output) from exc
    return RollbackConfigOutput(cancelled_pending_commit=pending is not None)


def get_commit_status(
    state: OperationState, platform: Platform, params: GetCommitStatusInput
) -> Steps[GetCommitStatusOutput]:
    """Report whether a commit waits for confirmation, as read from the device.

    Args:
        state: Operation state of the connection.
        platform: Platform of the host.
        params: Input of `get_commit_status`.

    Yields:
        Commands for the device; each one receives the device `Reply`.

    Returns:
        The output of `get_commit_status`; `revert_in` is always `None`.
    """
    operation = "get_commit_status"
    pending = yield from _read(platform.pending_commit(state.candidate), operation)
    return GetCommitStatusOutput(pending_confirmation=pending is not None, revert_in=None)


def configure(
    state: OperationState, platform: Platform, params: ConfigureInput, dry_run: bool
) -> Steps[ConfigureOutput]:
    """Load a candidate, compare it, then commit it, or discard it on a dry run or no change.

    When a step after the load fails, the candidate that `configure` loaded is discarded,
    errors of that discard are suppressed, and the error of the step is raised. A failed
    commit has already cleared the candidate, so it is not discarded again. A candidate
    loaded before `configure` ran is left in place.

    Args:
        state: Operation state of the connection.
        platform: Platform of the host.
        params: Input of `configure`.
        dry_run: Discard the candidate instead of committing it.

    Yields:
        Commands for the device; each one receives the device `Reply`.

    Returns:
        The output of `configure`.

    Raises:
        CandidateAlreadyLoaded: A candidate is already loaded.
    """
    operation = "configure"
    if state.candidate is not None:
        raise CandidateAlreadyLoaded(operation=operation)
    load = LoadConfigInput(config=params.config, replace=params.replace)
    yield from load_config(state, platform, load, operation=operation)
    try:
        diff = yield from diff_config(state, platform, DiffConfigInput(), operation=operation)
        commit: Optional[CommitConfigOutput] = None
        if not dry_run and diff.changed:
            commit_input = CommitConfigInput(
                message=params.message, revert_in=params.revert_in, save=params.save
            )
            commit = yield from commit_config(state, platform, commit_input, operation=operation)
    except Exception:
        if state.candidate is not None:
            with suppress(Exception):
                yield from discard_config(
                    state, platform, DiscardConfigInput(), operation=operation
                )
        raise
    if commit is None:
        yield from discard_config(state, platform, DiscardConfigInput(), operation=operation)
        return ConfigureOutput(diff=diff, committed=False, pending_confirmation=False, saved=False)
    return ConfigureOutput(
        diff=diff,
        committed=True,
        pending_confirmation=commit.pending_confirmation,
        saved=commit.saved,
    )


def get_config(
    state: OperationState, platform: Platform, params: GetConfigInput
) -> Steps[GetConfigOutput]:
    """Read one configuration from the device.

    Args:
        state: Operation state of the connection.
        platform: Platform of the host.
        params: Input of `get_config`.

    Yields:
        Commands for the device; each one receives the device `Reply`.

    Returns:
        The output of `get_config`.

    Raises:
        UnsupportedInput: `sanitized` is set, or the platform has no startup configuration.
        NoCandidateLoaded: `source` is `candidate` and no candidate is loaded.
    """
    operation = "get_config"
    if params.sanitized:
        raise UnsupportedInput(
            operation=operation,
            field="sanitized",
            reason="removing passwords and secrets is not implemented",
        )
    if params.source == "startup" and not platform.has_startup:
        raise UnsupportedInput(
            operation=operation,
            field="source",
            reason=f"{platform.name} has no startup configuration",
        )
    if params.source == "candidate" and state.candidate is None:
        raise NoCandidateLoaded(operation=operation)
    config = yield from _read(platform.read_config(params.source, state.candidate), operation)
    if params.clean:
        config = platform.clean(config)
    return GetConfigOutput(source=params.source, config=config)
