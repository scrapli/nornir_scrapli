r"""Configuration Operations on Cisco NX-OS (`cisco_nxos`).

The candidate is the file `bootflash:nornir_scrapli_candidate.cfg`, written through the Tcl
shell (see `nornir_scrapli.operations.platforms._tcl`). In the Tcl shell the same file is
`/bootflash/nornir_scrapli_candidate.cfg`, the form scrapli_cfg uses with Tcl `open`. A
replace commits it with `rollback running-config file`; a merge copies it to running.
`commit_config` saves running to the checkpoint file `bootflash:nornir_scrapli_rollback.cfg`
first, and `rollback_config` rolls running back to that file. NX-OS has no commit that waits
for confirmation, so `revert_in` is not supported.

Mode handling: scrapli matches the NX-OS Tcl prompt `host-tcl#` with its `privileged_exec`
pattern, so it never sends `tclquit` when it leaves the `tclsh` mode. `load` sends `tclquit`
itself and accepts only an empty reply or `Exiting Tcl` (the reply recorded on NX-OS 9.2(4)
in the scrapli_cfg integration sessions). From `privileged_exec`, scrapli enters `tclsh` as
expected (checked on FakeNOS).

Confirmation questions: every sequence that deletes, copies, saves a checkpoint or rolls
back starts with `terminal dont-ask`, as NAPALM and scrapli_cfg do. Cisco documents that the
command takes the default answer; the answer to an overwrite question can be "no", so
`commit_config` deletes the rollback file (reply ignored) before it saves the checkpoint, as
NAPALM `nxos.py` does before `checkpoint file sot_file`. `terminal dont-ask` stays set for the
rest of the connection.

Error text: NX-OS prints errors that are not in the scrapli failure indicators, for example
`ERROR: Rollback patch computation failed ...`. Where the result of a command matters, a
line that starts with `%` or `ERROR` counts as a failure.

Limits found in Cisco documentation and in the scrapli_cfg integration sessions:

- "A rollback to files on bootflash is supported only on files that are created using the
  checkpoint checkpoint_name command and not on any other type of ASCII file" (rollback
  guide below). On NX-OS 9.2(4), `show diff rollback-patch` and `rollback running-config` on
  a candidate written through Tcl answered `ERROR: Rollback patch computation failed ...
  The checkpoint file was not created using checkpoint CLI`. So a replace may work only
  when the candidate has the content of a checkpoint file (not verified); otherwise
  `diff_config` and `commit_config` raise with that device output.
- `show diff rollback-patch` output starts with `Collecting Running-Config` and
  `#Generating Rollback Patch` (firewall.cx example below), and NAPALM `nxos.py` removes the
  text `Rollback Patch is Empty`. So the replace diff reads only the lines after
  `Generating Rollback Patch` and ignores `Rollback Patch is Empty`, in addition to the rule
  of the plan (lines that are blank or start with `#` or `!` are not changes).

Vendor documentation of each command, checked on 2026-12-04:

| Command | Documentation |
|---|---|
| `tclsh`, `tclquit` | [Scripting with Tcl, 9.3(x)][tcl] |
| `set f [open "<file>" w]`, `puts $f "<line>"`, `close $f` | not verified (scrapli_cfg) |
| `terminal dont-ask` | [Configuration Commands, 9.3(x)][t-cmds] |
| `checkpoint file <file>` | [Configuring Rollback, 10.3(x)][rollback] |
| `rollback running-config file <file>` | [Configuring Rollback, 10.3(x)][rollback] |
| `show diff rollback-patch running-config file <file>` | [Rollback, 10.3(x)][rollback] |
| `delete <file> no-prompt` | [File Systems, 9.2(x)][files]; `no-prompt` not verified |
| `dir <file>`, `show file <file>` | [File Systems, 9.2(x)][files] |
| `copy <file> running-config` | [File Systems, 9.2(x)][files] |
| `copy running-config startup-config` | [File Systems, 9.2(x)][files] |
| `show running-config`, `show startup-config` | not verified (scrapli_cfg) |

Output texts not described by Cisco and taken from other sources, so not verified:
`Rollback completed successfully` and `Rollback failed` (NAPALM `nxos_ssh.py`), `Copy
complete` after `copy running-config startup-config` (NAPALM `nxos_ssh.py`
`_copy_run_start`, scrapli_cfg session) and after `copy <file> running-config` (assumed to
be the same text; no recorded output found), `No such file or
directory` from `dir` (NAPALM `nxos.py`), `Exiting Tcl` (scrapli_cfg session),
`Rollback Patch is Empty` (NAPALM `nxos.py`).

[tcl]: https://www.cisco.com/c/en/us/td/docs/switches/datacenter/nexus9000/sw/93x/progammability/guide/b-cisco-nexus-9000-series-nx-os-programmability-guide-93x/b-cisco-nexus-9000-series-nx-os-programmability-guide-93x_chapter_0100111.html
[t-cmds]: https://www.cisco.com/c/en/us/td/docs/switches/datacenter/nexus9000/sw/93x/command/reference/config/b_N9K_Config_Commands_93x/b_N9K_Config_Commands_93x_chapter_010100.html
[rollback]: https://www.cisco.com/c/en/us/td/docs/dcn/nx-os/nexus9000/103x/configuration/system-management/cisco-nexus-9000-series-nx-os-system-management-configuration-guide-103x/m-configuring-rollback-10x.html
[files]: https://www.cisco.com/c/en/us/td/docs/switches/datacenter/nexus9000/sw/92x/fundamentals/configuration/guide/b-cisco-nexus-9000-nx-os-fundamentals-configuration-guide-92x/b-cisco-nexus-9000-nx-os-fundamentals-configuration-guide-92x_chapter_01001.html
The firewall.cx example of `show diff rollback-patch`:
https://www.firewall.cx/cisco/cisco-data-center/cisco-nexus-checkpoint-rollback-feature.html
"""

import re
from typing import List, Literal, Optional, Tuple

from nornir_scrapli.operations._io import LONG_TIMEOUT_NS, Reply, Send, Steps
from nornir_scrapli.operations.platforms._tcl import write_file_steps
from nornir_scrapli.operations.platforms.base import (
    DeviceRejected,
    PendingCommit,
    RollbackUnavailable,
)
from nornir_scrapli.operations.state import Candidate

PRIVILEGED_EXEC = "privileged_exec"
CANDIDATE_FILE = "bootflash:nornir_scrapli_candidate.cfg"
TCL_CANDIDATE_FILE = "/bootflash/nornir_scrapli_candidate.cfg"
ROLLBACK_FILE = "bootflash:nornir_scrapli_rollback.cfg"
DONT_ASK = "terminal dont-ask"
NO_REVERT_IN = "NX-OS has no commit that waits for confirmation"
TCL_EXIT_TEXT = "Exiting Tcl"
PATCH_START = "Generating Rollback Patch"
EMPTY_PATCH = "Rollback Patch is Empty"
ROLLBACK_DONE = "completed"
ROLLBACK_FAILED = "failed"
COPY_DONE = "complete"
NO_SUCH_FILE = "No such file"

_ERROR_LINE = re.compile(r"^\s*(%|ERROR)")

# scrapli_cfg platform/core/cisco_nxos/patterns.py
BUILD_CONFIG_PATTERN = re.compile(r"(^!command:.*$)", flags=re.IGNORECASE | re.MULTILINE)
CONFIG_VERSION_PATTERN = re.compile(
    r"(^!running configuration last done.*$)", flags=re.IGNORECASE | re.MULTILINE
)
CONFIG_CHANGE_PATTERN = re.compile(r"(^!time.*$)", flags=re.IGNORECASE | re.MULTILINE)
OUTPUT_HEADER_PATTERN = re.compile(
    pattern=rf"{BUILD_CONFIG_PATTERN.pattern}|"
    rf"{CONFIG_VERSION_PATTERN.pattern}|"
    rf"{CONFIG_CHANGE_PATTERN.pattern}",
    flags=re.IGNORECASE | re.MULTILINE,
)
CHECKPOINT_LINE = re.compile(pattern=r"^\s*!#.*$", flags=re.MULTILINE)


def _has_error_line(text: str) -> bool:
    return any(_ERROR_LINE.match(line) for line in text.splitlines())


def _status(reply: Reply) -> str:
    """Return the output of a command whose output is a status message.

    Raises:
        DeviceRejected: scrapli flagged the output, or a line starts with `%` or `ERROR`.
    """
    if reply.failed or _has_error_line(reply.text):
        raise DeviceRejected(reply.text)
    return reply.text


def _read(reply: Reply) -> str:
    """Return the output of a command that prints configuration text.

    Only the first line that is not blank is checked, because configuration text (a banner,
    for example) can contain lines that start with `%`; the error messages come first.

    Raises:
        DeviceRejected: scrapli flagged the output, or its first line is an error.
    """
    first = next((line for line in reply.text.splitlines() if line.strip()), "")
    if reply.failed or _ERROR_LINE.match(first) or NO_SUCH_FILE in first:
        raise DeviceRejected(reply.text)
    return reply.text


def _rolled_back(reply: Reply) -> None:
    """Check the output of `rollback running-config`, as NAPALM `nxos_ssh` checks it.

    Raises:
        DeviceRejected: The output shows an error, or does not show that the rollback
            completed.
    """
    text = _status(reply).lower()
    if ROLLBACK_DONE not in text or ROLLBACK_FAILED in text:
        raise DeviceRejected(reply.text)


def _copied(reply: Reply) -> None:
    """Check the output of a `copy`, as NAPALM checks `copy running-config startup-config`.

    An empty reply or error text that does not start with `%` or `ERROR` does not show that
    the copy completed, so it fails too.

    Raises:
        DeviceRejected: The output shows an error, or does not show that the copy completed.
    """
    if COPY_DONE not in _status(reply).lower():
        raise DeviceRejected(reply.text)


def _left_tcl(reply: Reply) -> bool:
    """Return whether the reply of `tclquit` shows that the Tcl shell was left."""
    lines = [line.strip() for line in reply.text.splitlines() if line.strip()]
    return not reply.failed and all(line == TCL_EXIT_TEXT for line in lines)


def _line_paths(config: str) -> List[Tuple[str, ...]]:
    """Return each configuration line with the lines it is nested under.

    A line is nested under the nearest line above it that is less indented, as
    `mtu 9216` under `interface Ethernet1/5`. Lines that are blank or start with `!` are
    left out. The lines are stripped, so a different indentation of the same nesting gives
    the same path.

    Args:
        config: Configuration text.

    Returns:
        One tuple per line: its parent lines, outermost first, then the line itself.
    """
    paths: List[Tuple[str, ...]] = []
    parents: List[Tuple[int, str]] = []
    for line in config.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("!"):
            continue
        indent = len(line) - len(line.lstrip())
        while parents and parents[-1][0] >= indent:
            parents.pop()
        paths.append((*(text for _, text in parents), stripped))
        parents.append((indent, stripped))
    return paths


def _replace_changes(output: str) -> bool:
    """Return whether the rollback patch contains a command.

    Args:
        output: Output of `show diff rollback-patch`.

    Returns:
        Whether a line after `Generating Rollback Patch` is not blank, does not start with
        `#` or `!` and is not `Rollback Patch is Empty`.
    """
    lines = output.splitlines()
    starts = [index for index, line in enumerate(lines) if PATCH_START in line]
    if starts:
        lines = lines[starts[-1] + 1 :]
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith(("#", "!")) and stripped != EMPTY_PATCH:
            return True
    return False


class CiscoNxos:
    """Device commands of Cisco NX-OS for the configuration Operations."""

    name = "cisco_nxos"
    has_startup = True
    supports_message = False

    def revert_in_problem(self, revert_in: int, replace: bool) -> Optional[str]:
        """Return why `revert_in` cannot be used: NX-OS has no confirmed commit.

        Args:
            revert_in: Seconds after which the device reverts the commit.
            replace: Whether the candidate replaces the configuration.

        Returns:
            The reason.
        """
        return NO_REVERT_IN

    def message_problem(self, message: str) -> Optional[str]:
        """Return `None`: the rules refuse every message, because `supports_message` is `False`.

        Args:
            message: Comment to store with the commit.

        Returns:
            `None`.
        """
        return None

    def load(self, candidate: Candidate) -> Steps[None]:
        """Write the candidate file on bootflash, then leave the Tcl shell.

        When the device rejects the write or `tclquit`, the file is deleted (ignoring the
        replies) and the `DeviceRejected` is raised.

        Args:
            candidate: Candidate to load.

        Yields:
            Commands for the device.

        Raises:
            DeviceRejected: The device rejected the write, or `tclquit` did not answer as
                expected.
        """
        # `tclquit` is sent with an empty mode, which requests privileged_exec. scrapli
        # reads the `host-tcl#` prompt as privileged_exec, so it sends no mode change and
        # `tclquit` reaches the Tcl shell.
        try:
            yield from write_file_steps(TCL_CANDIDATE_FILE, candidate.config)
        except Exception:
            yield Send("tclquit")
            yield from self._delete_candidate()
            raise
        reply = yield Send("tclquit")
        if not _left_tcl(reply):
            yield from self._delete_candidate()
            raise DeviceRejected(reply.text)

    def diff(self, candidate: Candidate) -> Steps[Tuple[str, bool]]:
        """Return the rollback patch of a replace, or the merge lines missing from running.

        A merge line is missing when running has no line with the same text under the same
        parent lines (see `_line_paths`). The diff lists the missing lines without their
        parent lines.

        Args:
            candidate: Loaded candidate.

        Yields:
            Commands for the device.

        Returns:
            The device diff and whether it changes the device.
        """
        if candidate.replace:
            command = f"show diff rollback-patch running-config file {CANDIDATE_FILE}"
            output = _status((yield Send(command, PRIVILEGED_EXEC)))
            return output, _replace_changes(output)
        running = _read((yield Send("show running-config", PRIVILEGED_EXEC)))
        present = set(_line_paths(running))
        candidate_paths = _line_paths(self.clean(candidate.config))
        missing = [path[-1] for path in candidate_paths if path not in present]
        return "\n".join(missing), bool(missing)

    def discard(self, candidate: Candidate) -> Steps[None]:
        """Delete the candidate file.

        Args:
            candidate: Loaded candidate.

        Yields:
            Commands for the device.
        """
        _status((yield Send(DONT_ASK, PRIVILEGED_EXEC)))
        _status((yield self._delete(CANDIDATE_FILE)))

    def commit(
        self,
        candidate: Candidate,
        message: Optional[str],
        revert_in: Optional[int],
        save: bool,
    ) -> Steps[None]:
        """Save running to the rollback checkpoint file, then apply the candidate file.

        When the replace or the merge fails, running is rolled back to the checkpoint file,
        ignoring the reply. The candidate file is deleted in every case, ignoring the reply:
        the next load overwrites it anyway.

        Args:
            candidate: Loaded candidate.
            message: Not supported on NX-OS; the rules reject it before this call.
            revert_in: Not supported on NX-OS; the rules reject it before this call.
            save: Whether to copy running to startup after the commit.

        Yields:
            Commands for the device.
        """
        applying = False
        try:
            _status((yield Send(DONT_ASK, PRIVILEGED_EXEC)))
            # `checkpoint file` onto an existing file could ask a question whose default
            # answer is no.
            yield self._delete(ROLLBACK_FILE)
            checkpoint = f"checkpoint file {ROLLBACK_FILE}"
            _status((yield Send(checkpoint, PRIVILEGED_EXEC, timeout_ns=LONG_TIMEOUT_NS)))
            applying = True
            if candidate.replace:
                command = f"rollback running-config file {CANDIDATE_FILE}"
                _rolled_back((yield Send(command, PRIVILEGED_EXEC, timeout_ns=LONG_TIMEOUT_NS)))
            else:
                command = f"copy {CANDIDATE_FILE} running-config"
                _copied((yield Send(command, PRIVILEGED_EXEC, timeout_ns=LONG_TIMEOUT_NS)))
        except Exception:
            if applying:
                yield self._restore()
            yield self._delete(CANDIDATE_FILE)
            raise
        yield self._delete(CANDIDATE_FILE)
        if save:
            _copied((yield self._copy_running_to_startup()))

    def pending_commit(self, candidate: Optional[Candidate]) -> Steps[Optional[PendingCommit]]:
        """Return `None`: NX-OS has no commit that waits for confirmation.

        Args:
            candidate: Loaded candidate, or `None`; not used.

        Yields:
            Nothing: no command is sent.

        Returns:
            `None`.
        """
        return None
        yield  # makes this function a generator  # pragma: no cover

    def confirm(self, pending: PendingCommit) -> Steps[None]:
        """Never called, because `pending_commit` always returns `None`.

        Args:
            pending: The commit that waits.

        Yields:
            Nothing: the method raises first.

        Raises:
            NotImplementedError: Always.
        """
        raise NotImplementedError(NO_REVERT_IN)
        yield  # makes this function a generator  # pragma: no cover

    def cancel_pending(self, pending: PendingCommit) -> Steps[None]:
        """Never called, because `pending_commit` always returns `None`.

        Args:
            pending: The commit that waits.

        Yields:
            Nothing: the method raises first.

        Raises:
            NotImplementedError: Always.
        """
        raise NotImplementedError(NO_REVERT_IN)
        yield  # makes this function a generator  # pragma: no cover

    def rollback(self) -> Steps[None]:
        """Roll running back to the checkpoint file that the last commit saved.

        Yields:
            Commands for the device.

        Raises `DeviceRejected` when the device rejects a command.

        Raises:
            RollbackUnavailable: The rollback file is not on bootflash.
        """
        _status((yield Send(DONT_ASK, PRIVILEGED_EXEC)))
        reply = yield Send(f"dir {ROLLBACK_FILE}", PRIVILEGED_EXEC)
        if NO_SUCH_FILE in reply.text:
            raise RollbackUnavailable(reply.text)
        _status(reply)
        _rolled_back((yield self._restore()))

    def save_startup(self) -> Steps[None]:
        """Copy running to startup.

        Yields:
            Commands for the device.
        """
        _status((yield Send(DONT_ASK, PRIVILEGED_EXEC)))
        _copied((yield self._copy_running_to_startup()))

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
            command = f"show file {CANDIDATE_FILE}"
        else:
            command = f"show {source}-config"
        return _read((yield Send(command, PRIVILEGED_EXEC)))

    def clean(self, config: str) -> str:
        """Remove checkpoint lines, header lines and blank lines, as scrapli_cfg does.

        Args:
            config: Configuration text.

        Returns:
            The cleaned configuration.
        """
        config = re.sub(pattern=CHECKPOINT_LINE, string=config, repl="")
        config = re.sub(pattern=OUTPUT_HEADER_PATTERN, string=config, repl="")
        return "\n".join(line for line in config.splitlines() if line)

    def _delete_candidate(self) -> Steps[None]:
        """Delete the candidate file after a failed load, ignoring the replies.

        Yields:
            Commands for the device.
        """
        yield Send(DONT_ASK, PRIVILEGED_EXEC)
        yield self._delete(CANDIDATE_FILE)

    @staticmethod
    def _delete(path: str) -> Send:
        return Send(f"delete {path} no-prompt", PRIVILEGED_EXEC)

    @staticmethod
    def _restore() -> Send:
        command = f"rollback running-config file {ROLLBACK_FILE}"
        return Send(command, PRIVILEGED_EXEC, timeout_ns=LONG_TIMEOUT_NS)

    @staticmethod
    def _copy_running_to_startup() -> Send:
        command = "copy running-config startup-config"
        return Send(command, PRIVILEGED_EXEC, timeout_ns=LONG_TIMEOUT_NS)
