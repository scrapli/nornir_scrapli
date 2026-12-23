"""Operation state kept on the scrapli connection between tasks."""

from dataclasses import dataclass
from typing import Any, Optional

from nornir.core.task import Task


@dataclass
class Candidate:
    """Configuration loaded on the device and not yet committed.

    Attributes:
        config: Candidate configuration text.
        replace: Whether the candidate replaces the configuration instead of merging.
        session: Name of the device configuration session, where the platform uses one.
    """

    config: str
    replace: bool
    session: Optional[str] = None


@dataclass
class OperationState:
    """What the connection knows about the Operations run on it.

    Attributes:
        candidate: Loaded candidate, or `None` when no candidate is loaded.
        pending_save: Whether the commit that waits for confirmation saved to startup.
        last_commit_saved: Whether the last commit saved to startup.
    """

    candidate: Optional[Candidate] = None
    pending_save: Optional[bool] = None
    last_commit_saved: Optional[bool] = None


def get_state(task: Task) -> OperationState:
    """Return the operation state of the task host's scrapli connection.

    Call after the task has opened the connection. The state is created on first use and
    is discarded when the connection closes.

    Args:
        task: Running Nornir task.

    Returns:
        The operation state of the connection.
    """
    plugin: Any = task.host.connections["scrapli"]
    if plugin.operation_state is None:
        plugin.operation_state = OperationState()
    state: OperationState = plugin.operation_state
    return state
