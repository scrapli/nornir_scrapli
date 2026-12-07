r"""Configuration Operations on Arista EOS (`arista_eos`).

The candidate is a configuration session with a new name at each load. `commit_config`
copies running to a rollback file on flash before it commits the session, and
`rollback_config` replaces running with that file.

The scrapli `arista_eos` definition has no mode for configuration sessions: the session
prompt `host(config-s-<name>)#` matches its `configuration` mode, and requesting that mode
from privileged exec sends `configure terminal`. scrapli records the mode that a command
requests and reads the prompt only when a command requests a different mode. So
`configure session` and the lines that follow it, up to `end`, are all sent with mode
`privileged_exec`: scrapli still records `privileged_exec` after `configure session`, and
sends no mode change. The lines are sent only once the reply to `configure session` shows
no error.

Vendor documentation of each command. Arista's documentation site (arista.com/en/um-eos)
refused automated reading on 2026-12-04 (HTTP 406 and a page that needs a browser), so no
command could be checked against it.

| Command | Documentation |
|---|---|
| `configure session <name>` | not verified (scrapli_cfg, NAPALM) |
| `rollback clean-config` | not verified (scrapli_cfg, NAPALM) |
| `show session-config named <name> diffs` | not verified |
| `configure session <name> abort` | not verified (scrapli_cfg, NAPALM) |
| `copy running-config flash:nornir_scrapli_rollback.cfg` | not verified |
| `configure session <name> commit` | not verified (scrapli_cfg, NAPALM) |
| `configure session <name> commit timer <hh:mm:ss>` | not verified (NAPALM) |
| `copy running-config startup-config` | not verified (scrapli_cfg) |
| `show configuration sessions detail \| json` | not verified (NAPALM) |
| `dir flash:nornir_scrapli_rollback.cfg` | not verified |
| `configure replace flash:nornir_scrapli_rollback.cfg` | not verified (NAPALM) |
| `show running-config`, `show startup-config` | not verified (scrapli_cfg) |
| `show session-config named <name>` | not verified |

`revert_in_problem` follows the `hh:mm:ss` format of the commit timer, as NAPALM writes it
with `time.strftime("%H:%M:%S", time.gmtime(revert_in))`; the upper limit is not verified.
"""

import json
import re
import uuid
from typing import List, Literal, Optional, Tuple

from nornir_scrapli.operations._io import LONG_TIMEOUT_NS, Reply, Send, Steps
from nornir_scrapli.operations.platforms.base import (
    DeviceRejected,
    PendingCommit,
    RollbackUnavailable,
)
from nornir_scrapli.operations.state import Candidate

PRIVILEGED_EXEC = "privileged_exec"
ROLLBACK_FILE = "flash:nornir_scrapli_rollback.cfg"
MAX_REVERT_IN = 24 * 60 * 60

# scrapli_cfg platform/core/arista_eos/patterns.py
GLOBAL_COMMENT_LINE_PATTERN = re.compile(pattern=r"^\! .*$", flags=re.IGNORECASE | re.MULTILINE)


def new_session_name() -> str:
    """Return a configuration session name that no earlier load used.

    Returns:
        `nornir_scrapli_` followed by eight random hexadecimal digits.
    """
    return f"nornir_scrapli_{uuid.uuid4().hex[:8]}"


def _session(candidate: Candidate) -> str:
    if candidate.session is None:
        raise ValueError("the candidate has no configuration session")
    return candidate.session


def _checked(send: Send) -> Steps[str]:
    """Send one command and return its output.

    Args:
        send: Command to send.

    Yields:
        The command.

    Returns:
        The command output.

    Raises:
        DeviceRejected: scrapli flagged the output as failed.
    """
    reply = yield send
    if reply.failed:
        raise DeviceRejected(reply.text)
    return reply.text


def _session_entered(reply: Reply) -> bool:
    """Return whether the reply to `configure session` shows that the session was entered.

    EOS prints nothing when it enters the session, and starts its error messages with `%`.
    Some of those messages are not in the scrapli failure indicators.

    Args:
        reply: Reply to `configure session <name>`.

    Returns:
        Whether the session was entered.
    """
    if reply.failed:
        return False
    return not any(line.lstrip().startswith("%") for line in reply.text.splitlines())


def _config_lines(config: str) -> List[str]:
    """Return the lines to send in the session.

    Blank lines are left out. `end` lines are left out because they leave the session, so
    the lines after them would be sent in privileged exec (as scrapli_cfg does).

    Args:
        config: Candidate configuration text.

    Returns:
        The lines to send.
    """
    return [line for line in config.splitlines() if line.strip() and line.strip() != "end"]


def _timer(seconds: int) -> str:
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _pending_session(output: str) -> Optional[str]:
    """Return the name of the session whose commit timer runs, read as NAPALM does.

    NAPALM `eos.py` `_get_pending_commits` reads `commitTimerSessionName` (EOS 4.32 and
    later) or the session whose `state` contains `pendingCommitTimer`.

    Args:
        output: JSON output of `show configuration sessions detail | json`.

    Returns:
        The session name, or `None` when no commit waits for confirmation.

    Raises:
        DeviceRejected: The output is blank or is not the expected JSON. The device always
            lists its sessions, so reading such output as "no pending commit" could let a
            commit or a rollback run while a commit timer runs.
    """
    try:
        data = json.loads(output)
        name = data.get("commitTimerSessionName")
        if name:
            return str(name)
        for session, details in data.get("sessions", {}).items():
            if "pendingCommitTimer" in details.get("state", ""):
                return str(session)
    except (ValueError, AttributeError, TypeError) as exc:
        raise DeviceRejected(output) from exc
    return None


class AristaEos:
    """Device commands of Arista EOS for the configuration Operations."""

    name = "arista_eos"
    has_startup = True
    supports_message = False

    def revert_in_problem(self, revert_in: int, replace: bool) -> Optional[str]:
        """Return why `revert_in` cannot be used as an EOS commit timer.

        Args:
            revert_in: Seconds after which the device reverts the commit.
            replace: Whether the candidate replaces the configuration.

        Returns:
            The reason, or `None` when the timer can be set exactly.
        """
        if revert_in >= MAX_REVERT_IN:
            return "EOS commit timers are set as hh:mm:ss, below 24 hours"
        return None

    def message_problem(self, message: str) -> Optional[str]:
        """Return `None`: the rules refuse every message, because `supports_message` is `False`.

        Args:
            message: Comment to store with the commit.

        Returns:
            `None`.
        """
        return None

    def load(self, candidate: Candidate) -> Steps[None]:
        """Open a new configuration session and send the candidate lines in it.

        Args:
            candidate: Candidate to load; its `session` is set once the lines are in.

        Yields:
            Commands for the device.

        Raises:
            DeviceRejected: The device did not open the session or rejected a line. When a
                line is rejected, the session is aborted first.
        """
        session = new_session_name()
        reply = yield Send(f"configure session {session}", PRIVILEGED_EXEC)
        if not _session_entered(reply):
            raise DeviceRejected(reply.text)
        # scrapli recorded `privileged_exec` for `configure session`, which it sent as
        # input, so the lines sent with that mode get no mode change and reach the session.
        try:
            if candidate.replace:
                yield from _checked(Send("rollback clean-config", PRIVILEGED_EXEC))
            for line in _config_lines(candidate.config):
                yield from _checked(Send(line, PRIVILEGED_EXEC))
            yield from _checked(Send("end", PRIVILEGED_EXEC))
        except Exception:
            # `abort` leaves the session from inside it. `configure session <name> abort`
            # then removes the session if the device was already back in privileged exec.
            # Both replies are ignored.
            yield Send("abort", PRIVILEGED_EXEC)
            yield Send(f"configure session {session} abort", PRIVILEGED_EXEC)
            raise
        candidate.session = session

    def diff(self, candidate: Candidate) -> Steps[Tuple[str, bool]]:
        """Return the session diff; any output means a change.

        Args:
            candidate: Loaded candidate.

        Yields:
            Commands for the device.

        Returns:
            The device diff and whether it changes the device.
        """
        command = f"show session-config named {_session(candidate)} diffs"
        output = yield from _checked(Send(command, PRIVILEGED_EXEC))
        return output, bool(output.strip())

    def discard(self, candidate: Candidate) -> Steps[None]:
        """Abort the configuration session.

        Args:
            candidate: Loaded candidate.

        Yields:
            Commands for the device.
        """
        yield from _checked(Send(f"configure session {_session(candidate)} abort", PRIVILEGED_EXEC))

    def commit(
        self,
        candidate: Candidate,
        message: Optional[str],
        revert_in: Optional[int],
        save: bool,
    ) -> Steps[None]:
        """Copy running to the rollback file, then commit the session.

        When the copy or the commit fails, the session is aborted, so the candidate is
        removed. A session commit applies all of its lines or none, so there is nothing to
        restore.

        Args:
            candidate: Loaded candidate.
            message: Not supported on EOS; the rules reject it before this call.
            revert_in: Seconds after which the device reverts the commit unless confirmed.
            save: Whether to copy running to startup after the commit.

        Yields:
            Commands for the device.
        """
        session = _session(candidate)
        command = f"configure session {session} commit"
        if revert_in is not None:
            command += f" timer {_timer(revert_in)}"
        try:
            yield from _checked(Send(f"copy running-config {ROLLBACK_FILE}", PRIVILEGED_EXEC))
            yield from _checked(Send(command, PRIVILEGED_EXEC, timeout_ns=LONG_TIMEOUT_NS))
        except Exception:
            yield Send(f"configure session {session} abort", PRIVILEGED_EXEC)
            raise
        if save:
            yield from self.save_startup()

    def pending_commit(self, candidate: Optional[Candidate]) -> Steps[Optional[PendingCommit]]:
        """Return the session whose commit timer runs, read from the device.

        Args:
            candidate: Loaded candidate, or `None`; not used, the device lists every session.

        Yields:
            Commands for the device.

        Returns:
            The commit that waits for confirmation, or `None`.
        """
        command = "show configuration sessions detail | json"
        output = yield from _checked(Send(command, PRIVILEGED_EXEC))
        session = _pending_session(output)
        return None if session is None else PendingCommit(session=session)

    def confirm(self, pending: PendingCommit) -> Steps[None]:
        """Commit the session again, which stops its commit timer.

        Args:
            pending: The commit that waits.

        Yields:
            Commands for the device.
        """
        command = f"configure session {pending.session} commit"
        yield from _checked(Send(command, PRIVILEGED_EXEC, timeout_ns=LONG_TIMEOUT_NS))

    def cancel_pending(self, pending: PendingCommit) -> Steps[None]:
        """Abort the session whose commit timer runs, which reverts its commit.

        Args:
            pending: The commit that waits.

        Yields:
            Commands for the device.
        """
        yield from _checked(Send(f"configure session {pending.session} abort", PRIVILEGED_EXEC))

    def rollback(self) -> Steps[None]:
        """Replace running with the rollback file that the last commit saved.

        Yields:
            Commands for the device.

        Raises:
            RollbackUnavailable: The rollback file is not on flash.
            DeviceRejected: The device rejected a command.
        """
        reply = yield Send(f"dir {ROLLBACK_FILE}", PRIVILEGED_EXEC)
        if "No such file" in reply.text:
            raise RollbackUnavailable(reply.text)
        if reply.failed:
            raise DeviceRejected(reply.text)
        command = f"configure replace {ROLLBACK_FILE}"
        yield from _checked(Send(command, PRIVILEGED_EXEC, timeout_ns=LONG_TIMEOUT_NS))

    def save_startup(self) -> Steps[None]:
        """Copy running to startup.

        Yields:
            Commands for the device.
        """
        command = "copy running-config startup-config"
        yield from _checked(Send(command, PRIVILEGED_EXEC, timeout_ns=LONG_TIMEOUT_NS))

    def read_config(
        self,
        source: Literal["running", "startup", "candidate"],
        candidate: Optional[Candidate],
    ) -> Steps[str]:
        """Return the running or startup configuration, or the session configuration.

        Args:
            source: Configuration to read.
            candidate: Loaded candidate; needed for `candidate`.

        Yields:
            Commands for the device.

        Returns:
            The configuration text.

        Raises:
            ValueError: `source` is `candidate` and no candidate is given.
        """
        if source == "candidate":
            if candidate is None:
                raise ValueError("no candidate is loaded")
            command = f"show session-config named {_session(candidate)}"
        else:
            command = f"show {source}-config"
        return (yield from _checked(Send(command, PRIVILEGED_EXEC)))

    def clean(self, config: str) -> str:
        """Remove top-level comment lines and blank lines, as scrapli_cfg `clean_config` does.

        Args:
            config: Configuration text.

        Returns:
            The cleaned configuration.
        """
        config = re.sub(pattern=GLOBAL_COMMENT_LINE_PATTERN, repl="", string=config)
        return "\n".join(line for line in config.splitlines() if line)
