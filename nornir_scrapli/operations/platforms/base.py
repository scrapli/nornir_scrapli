"""Interface that each platform module implements for the configuration Operations.

Every method that talks to the device is a generator of `Send` commands that receives a
`Reply` for each one (see `nornir_scrapli.operations._io`). The shared rules in
`nornir_scrapli.operations.rules` call these methods and apply the catalog requirements
that are the same on every platform.
"""

from dataclasses import dataclass
from typing import Literal, Optional, Protocol, Tuple

from nornir_scrapli.operations._io import Steps
from nornir_scrapli.operations.state import Candidate


class DeviceRejected(Exception):
    """The device rejected a command.

    The rules turn it into the catalog error of the running Operation.
    """

    def __init__(self, device_output: str) -> None:
        """Keep the device output.

        Args:
            device_output: What the device returned.
        """
        super().__init__(device_output)
        self.device_output = device_output


class RollbackUnavailable(Exception):
    """No rollback file is on the device.

    The first argument, when given, is the device output that shows it.
    """


@dataclass(frozen=True)
class PendingCommit:
    """A commit that waits for confirmation on the device.

    Attributes:
        session: Name of the device session or commit that waits, where the platform has one.
    """

    session: Optional[str] = None


class Platform(Protocol):
    """Device commands of one platform for the configuration Operations.

    Attributes:
        name: Scrapli platform name, for example `arista_eos`.
        has_startup: Whether the platform has a startup configuration to copy running to.
        supports_message: Whether the platform stores a comment with a commit.
    """

    name: str
    has_startup: bool
    supports_message: bool

    def revert_in_problem(self, revert_in: int, replace: bool) -> Optional[str]:
        """Return why `revert_in` cannot be used exactly, or `None` when it can.

        Args:
            revert_in: Seconds after which the device reverts the commit.
            replace: Whether the candidate replaces the configuration.
        """
        ...

    def message_problem(self, message: str) -> Optional[str]:
        """Return why `message` cannot be sent as a commit comment, or `None` when it can.

        Only called when `supports_message` is `True`.

        Args:
            message: Comment to store with the commit.
        """
        ...

    def load(self, candidate: Candidate) -> Steps[None]:
        """Load the candidate on the device; may set `candidate.session`.

        On rejection, remove what was loaded, then raise `DeviceRejected`.

        Args:
            candidate: Candidate to load.
        """
        ...

    def diff(self, candidate: Candidate) -> Steps[Tuple[str, bool]]:
        """Return the device diff of the candidate and whether it changes the device.

        Args:
            candidate: Loaded candidate.
        """
        ...

    def discard(self, candidate: Candidate) -> Steps[None]:
        """Remove the candidate from the device.

        Args:
            candidate: Loaded candidate.
        """
        ...

    def commit(
        self,
        candidate: Candidate,
        message: Optional[str],
        revert_in: Optional[int],
        save: bool,
    ) -> Steps[None]:
        """Commit the candidate.

        Save the rollback file where the platform uses one, commit, remove the candidate
        file or session even when the commit fails, and copy running to startup when
        `save` is `True`. On rejection, restore the previous configuration where the
        platform allows it, then raise `DeviceRejected`.

        Args:
            candidate: Loaded candidate.
            message: Comment to store with the commit.
            revert_in: Seconds after which the device reverts the commit unless confirmed.
            save: Whether to copy running to startup after the commit.
        """
        ...

    def pending_commit(self, candidate: Optional[Candidate]) -> Steps[Optional[PendingCommit]]:
        """Return the commit that waits for confirmation on the device, or `None`.

        Args:
            candidate: Loaded candidate, or `None` when no candidate is loaded.
        """
        ...

    def confirm(self, pending: PendingCommit) -> Steps[None]:
        """Confirm the commit that waits for confirmation.

        Args:
            pending: The commit that waits.
        """
        ...

    def cancel_pending(self, pending: PendingCommit) -> Steps[None]:
        """Cancel the commit that waits for confirmation.

        Args:
            pending: The commit that waits.
        """
        ...

    def rollback(self) -> Steps[None]:
        """Restore the configuration from before the last commit.

        Raises `RollbackUnavailable` when there is nothing to restore, or `DeviceRejected`.
        """
        ...

    def save_startup(self) -> Steps[None]:
        """Copy the running configuration to the startup configuration."""
        ...

    def read_config(
        self,
        source: Literal["running", "startup", "candidate"],
        candidate: Optional[Candidate],
    ) -> Steps[str]:
        """Return the text of one configuration.

        Args:
            source: Configuration to read.
            candidate: Loaded candidate, or `None` when no candidate is loaded.
        """
        ...

    def clean(self, config: str) -> str:
        """Return the configuration without the lines that change on every read.

        Args:
            config: Configuration text.
        """
        ...
