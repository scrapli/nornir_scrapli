r"""Configuration Operations on Cisco IOS-XE (`cisco_iosxe`).

The candidate is the file `flash:nornir_scrapli_candidate.cfg`, written through the Tcl
shell (see `nornir_scrapli.operations.platforms._tcl`). A replace commits it with
`configure replace`; a merge copies it to running. `commit_config` copies running to
`flash:nornir_scrapli_rollback.cfg` first, and `rollback_config` replaces running with that
file. A revert timer uses the configuration archive of the device: `configure confirm`
confirms the commit and `configure revert now` cancels it.

IOS-XE prints many errors with a leading `%` that are not in the scrapli failure
indicators (for example `%Error opening ...`). Where the result of a command matters, such
text is treated as a failure.

The `copy` commands expect the default `file prompt alert`, where IOS-XE asks one
`Destination filename [...]?` question, answered with an empty line. `file prompt quiet`
(no question) and `file prompt noisy` (more questions) are not supported. Because a copy to
an existing file also asks `Do you want to over write? [confirm]`, `commit_config` deletes
the rollback file (`delete /force`, reply ignored) before it copies running to it.

Vendor documentation of each command. No Cisco page that describes these commands for
IOS-XE could be found on 2026-12-04: the configuration replace page found by search
(cisco.com/en/US/docs/ios-xml/ios/config-mgmt/configuration/12-2sx/cm-config-rollback.html)
now redirects to a product listing. So no command is verified against Cisco documentation.

| Command | Documentation |
|---|---|
| `tclsh`, `set f [open "<file>" w]`, `puts $f "<line>"`, `close $f` | not verified |
| `show archive config differences system:running-config <file>` | not verified (NAPALM) |
| `show archive config incremental-diffs <file> ignorecase` | not verified (scrapli_cfg, NAPALM) |
| `delete /force <file>` | not verified (scrapli_cfg) |
| `copy running-config <file>`, `copy <file> running-config` | not verified (scrapli_cfg, NAPALM) |
| `configure replace <file> force [revert timer <minutes>]` | not verified (scrapli_cfg, NAPALM) |
| `configure terminal revert timer <minutes>` | not verified (NAPALM) |
| `copy running-config startup-config` | not verified (scrapli_cfg) |
| `show archive config rollback timer` | not verified (NAPALM) |
| `configure confirm`, `configure revert now` | not verified (NAPALM) |
| `dir <file>` | not verified (NAPALM) |
| `show running-config`, `show startup-config` | not verified (scrapli_cfg) |
| `more <file>` | not verified (NAPALM) |

The rules that decide whether a diff changes the device, and the text
`No Rollback Confirmed Change pending`, come from NAPALM `ios.py` and scrapli_cfg; they are
not verified either. `revert_in_problem` follows NAPALM `CISCO_TIMER_MIN` and
`CISCO_TIMER_MAX` (1 to 120 minutes).
"""

import re
from typing import Literal, Optional, Tuple

from nornir_scrapli.operations._io import LONG_TIMEOUT_NS, Reply, Send, Steps
from nornir_scrapli.operations.platforms._tcl import write_file_steps
from nornir_scrapli.operations.platforms.base import (
    DeviceRejected,
    PendingCommit,
    RollbackUnavailable,
)
from nornir_scrapli.operations.state import Candidate

PRIVILEGED_EXEC = "privileged_exec"
CANDIDATE_FILE = "flash:nornir_scrapli_candidate.cfg"
ROLLBACK_FILE = "flash:nornir_scrapli_rollback.cfg"
DESTINATION_PROMPT = r"Destination filename"
NO_PENDING_COMMIT = "No Rollback Confirmed Change pending"
# NAPALM `_get_pending_commits` reads these fields of a pending commit.
PENDING_COMMIT_FIELDS = ("Time configured", "Timer type", "Timer value")
TIMER_MIN_SECONDS = 1 * 60
TIMER_MAX_SECONDS = 120 * 60
# Text that NAPALM `commit_config` reads as a failed `configure replace`.
REPLACE_FAILURES = ("original configuration has been successfully restored", "error", "failed")
REPLACE_INVALID_FILE = "not a valid config file"

# scrapli_cfg platform/core/cisco_iosxe/patterns.py
OUTPUT_HEADER_PATTERN = re.compile(
    pattern=r".*(?=(version \d+\.\d+))", flags=re.IGNORECASE | re.DOTALL
)


def _has_error_line(text: str) -> bool:
    return any(line.lstrip().startswith("%") for line in text.splitlines())


def _first_line_is_error(text: str) -> bool:
    for line in text.splitlines():
        if line.strip():
            return line.lstrip().startswith("%")
    return False


def _status(reply: Reply) -> str:
    """Return the output of a command whose output is a status message.

    Raises:
        DeviceRejected: scrapli flagged the output, or a line starts with `%`.
    """
    if reply.failed or _has_error_line(reply.text):
        raise DeviceRejected(reply.text)
    return reply.text


def _read(reply: Reply) -> str:
    """Return the output of a command that prints configuration text.

    Only the first line is checked for `%`, because configuration text (a banner, for
    example) can contain lines that start with `%`; the error messages come first.

    Raises:
        DeviceRejected: scrapli flagged the output, or its first line starts with `%`.
    """
    if reply.failed or _first_line_is_error(reply.text):
        raise DeviceRejected(reply.text)
    return reply.text


def _replaced(reply: Reply) -> str:
    """Return the output of `configure replace`, checked as NAPALM checks it.

    Raises:
        DeviceRejected: The replace failed.
    """
    text = _status(reply).lower()
    if any(word in text for word in REPLACE_FAILURES) or REPLACE_INVALID_FILE in text:
        raise DeviceRejected(reply.text)
    return reply.text


def _copy(source: str, destination: str, timeout_ns: Optional[int] = None) -> Send:
    return Send(
        f"copy {source} {destination}",
        PRIVILEGED_EXEC,
        prompt_pattern=DESTINATION_PROMPT,
        response="",
        timeout_ns=timeout_ns,
    )


def _replace(path: str) -> Send:
    command = f"configure replace {path} force"
    return Send(command, PRIVILEGED_EXEC, timeout_ns=LONG_TIMEOUT_NS)


def _merge_changes(output: str) -> bool:
    """Return whether `incremental-diffs` lists a command, as scrapli_cfg reads it.

    Args:
        output: Output of `show archive config incremental-diffs`.

    Returns:
        Whether any line is not blank, is not a `!` comment and is not `end`.
    """
    for line in output.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("!") and stripped != "end":
            return True
    return False


class CiscoIosxe:
    """Device commands of Cisco IOS-XE for the configuration Operations."""

    name = "cisco_iosxe"
    has_startup = True
    supports_message = False

    def revert_in_problem(self, revert_in: int, replace: bool) -> Optional[str]:
        """Return why `revert_in` cannot be used as an IOS-XE revert timer.

        Args:
            revert_in: Seconds after which the device reverts the commit.
            replace: Whether the candidate replaces the configuration.

        Returns:
            The reason, or `None` when the timer can be set exactly.
        """
        if revert_in % 60 or not TIMER_MIN_SECONDS <= revert_in <= TIMER_MAX_SECONDS:
            return "IOS-XE revert timers are whole minutes from 1 to 120"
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
        """Write the candidate file on flash.

        When the device rejects the write, the file is deleted (ignoring the reply) and the
        `DeviceRejected` of the write is raised.

        Args:
            candidate: Candidate to load.

        Yields:
            Commands for the device.
        """
        try:
            yield from write_file_steps(CANDIDATE_FILE, candidate.config)
        except Exception:
            yield self._delete_candidate()
            raise

    def diff(self, candidate: Candidate) -> Steps[Tuple[str, bool]]:
        """Return the archive diff of the candidate file.

        Args:
            candidate: Loaded candidate.

        Yields:
            Commands for the device.

        Returns:
            The device diff and whether it changes the device.
        """
        if candidate.replace:
            command = f"show archive config differences system:running-config {CANDIDATE_FILE}"
            output = _read((yield Send(command, PRIVILEGED_EXEC)))
            return output, "No changes were found" not in output
        command = f"show archive config incremental-diffs {CANDIDATE_FILE} ignorecase"
        output = _read((yield Send(command, PRIVILEGED_EXEC)))
        return output, _merge_changes(output)

    def discard(self, candidate: Candidate) -> Steps[None]:
        """Delete the candidate file.

        Args:
            candidate: Loaded candidate.

        Yields:
            Commands for the device.
        """
        _status((yield self._delete_candidate()))

    def commit(
        self,
        candidate: Candidate,
        message: Optional[str],
        revert_in: Optional[int],
        save: bool,
    ) -> Steps[None]:
        """Replace the rollback file with a copy of running, then apply the candidate file.

        When the replace or the merge fails, running is replaced with the rollback file,
        ignoring the reply. The candidate file is deleted in every case, ignoring the
        reply: the next load overwrites it anyway.

        Args:
            candidate: Loaded candidate.
            message: Not supported on IOS-XE; the rules reject it before this call.
            revert_in: Seconds after which the device reverts the commit unless confirmed.
            save: Whether to copy running to startup after the commit.

        Yields:
            Commands for the device.
        """
        minutes = None if revert_in is None else revert_in // 60
        applying = False
        try:
            # The copy would ask to overwrite an existing file, which `Send` cannot answer.
            yield Send(f"delete /force {ROLLBACK_FILE}", PRIVILEGED_EXEC)
            _status((yield _copy("running-config", ROLLBACK_FILE)))
            if candidate.replace:
                command = f"configure replace {CANDIDATE_FILE} force"
                if minutes is not None:
                    command += f" revert timer {minutes}"
                applying = True
                _replaced((yield Send(command, PRIVILEGED_EXEC, timeout_ns=LONG_TIMEOUT_NS)))
            else:
                if minutes is not None:
                    timer = f"configure terminal revert timer {minutes}"
                    reply = yield Send(timer, PRIVILEGED_EXEC)
                    # scrapli recorded privileged_exec for the timer command, which it sent
                    # as input, so `end` gets no mode change and leaves configuration mode.
                    yield Send("end", PRIVILEGED_EXEC)
                    _status(reply)
                applying = True
                _status((yield _copy(CANDIDATE_FILE, "running-config", LONG_TIMEOUT_NS)))
        except Exception:
            if applying:
                yield _replace(ROLLBACK_FILE)
            yield self._delete_candidate()
            raise
        yield self._delete_candidate()
        if save:
            yield from self.save_startup()

    def pending_commit(self, candidate: Optional[Candidate]) -> Steps[Optional[PendingCommit]]:
        """Return the commit whose revert timer runs, read from the device.

        Only `No Rollback Confirmed Change pending` means that no commit waits. Any other
        output that does not show the timer raises, so that a commit or a rollback never
        runs while a revert timer may run.

        Args:
            candidate: Loaded candidate, or `None`; not used.

        Yields:
            Commands for the device.

        Returns:
            The commit that waits for confirmation, or `None`.

        Raises:
            DeviceRejected: The output is failed, blank or not recognised.
        """
        reply = yield Send("show archive config rollback timer", PRIVILEGED_EXEC)
        if not reply.failed and NO_PENDING_COMMIT in reply.text:
            return None
        output = _status(reply)
        if any(field in output for field in PENDING_COMMIT_FIELDS):
            return PendingCommit()
        raise DeviceRejected(reply.text)

    def confirm(self, pending: PendingCommit) -> Steps[None]:
        """Confirm the commit, which stops its revert timer.

        Args:
            pending: The commit that waits.

        Yields:
            Commands for the device.
        """
        _status((yield Send("configure confirm", PRIVILEGED_EXEC)))

    def cancel_pending(self, pending: PendingCommit) -> Steps[None]:
        """Revert the commit now.

        Args:
            pending: The commit that waits.

        Yields:
            Commands for the device.
        """
        _status((yield Send("configure revert now", PRIVILEGED_EXEC)))

    def rollback(self) -> Steps[None]:
        """Replace running with the rollback file that the last commit saved.

        Yields:
            Commands for the device.

        Raises `DeviceRejected` when the device rejects a command.

        Raises:
            RollbackUnavailable: The rollback file is not on flash.
        """
        reply = yield Send(f"dir {ROLLBACK_FILE}", PRIVILEGED_EXEC)
        if "%Error" in reply.text or "No such file" in reply.text:
            raise RollbackUnavailable(reply.text)
        _status(reply)
        _replaced((yield _replace(ROLLBACK_FILE)))

    def save_startup(self) -> Steps[None]:
        """Copy running to startup.

        Yields:
            Commands for the device.
        """
        _status((yield _copy("running-config", "startup-config", LONG_TIMEOUT_NS)))

    def read_config(
        self,
        source: Literal["running", "startup", "candidate"],
        candidate: Optional[Candidate],
    ) -> Steps[str]:
        """Return the running or startup configuration, or the candidate file.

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
            command = f"more {CANDIDATE_FILE}"
        else:
            command = f"show {source}-config"
        return _read((yield Send(command, PRIVILEGED_EXEC)))

    def clean(self, config: str) -> str:
        """Remove the header before `version` and blank lines, as scrapli_cfg does.

        Args:
            config: Configuration text.

        Returns:
            The cleaned configuration.
        """
        config = re.sub(pattern=OUTPUT_HEADER_PATTERN, repl="", string=config, count=1)
        return "\n".join(line for line in config.splitlines() if line)

    @staticmethod
    def _delete_candidate() -> Send:
        return Send(f"delete /force {CANDIDATE_FILE}", PRIVILEGED_EXEC)
