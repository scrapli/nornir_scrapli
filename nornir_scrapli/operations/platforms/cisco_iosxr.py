r"""Configuration Operations on Cisco IOS-XR (`cisco_iosxr`).

The candidate exists only in the configuration session of the open connection: `load`
enters configuration mode with `configure terminal` and sends each line there. Nothing is
written to a file. `commit_config` runs `commit` (`commit replace` for a replace) and
leaves with `abort`; `discard_config` runs `abort`. IOS-XR has no startup configuration: a
commit persists, so `save` is ignored.

Commits that wait for confirmation are not supported: `revert_in` raises `UnsupportedInput`,
as on NX-OS. The plan requires the pending commit to be read from the device, and the Cisco
command references read (below) document no command that shows a commit waiting for
confirmation. So `pending_commit` returns `None` without sending a command, and `confirm`
and `cancel_pending` are never called. A trial commit made outside these tasks (for example
`commit confirmed` typed by hand) is therefore not detected: `rollback_config` rolls back
the last commit instead of cancelling it. This was a controller ruling on 2026-12-04, for
the user to revisit.

Search for a command that shows a commit waiting for confirmation, on 2026-12-04:

- Pages read: the [8000 reference][ref-8000] (all of it), the [ASR 9000
  reference][ref-9000] (first part), the [CRS 5.3 reference][ref-crs] (all of it) and the
  [IOS XR 3.7 reference][ref-37] (first part), plus web searches restricted to cisco.com.
- `commit confirmed`: "During the trial configuration period, enter the commit command to
  confirm the configuration. If the commit command is not entered, then the system reverts
  to the previous configuration when the trial time period expires."
- The sample output of `show configuration commit list [number-of-commits] [detail]` has
  the columns `SNo. Label/ID User Line Client Time Stamp`; the sample output of
  `show configuration sessions` has `Current Configuration Session Line User Date Lock`.
  Neither shows a trial commit. No page names a command that shows the remaining trial time
  or that cancels the trial.

Mode handling:

- Leaving configuration mode with uncommitted changes asks "Uncommitted changes found,
  commit them before exiting(yes/no/cancel)?[cancel]:" ([8000 reference][ref-8000], `end`
  and `exit`). The scrapli definition leaves `configuration` with `end` and does not expect
  that question, so the run would wait until its timeout. While a candidate is loaded,
  every command is sent in mode `configuration`: `show` commands run there as they are.
- scrapli reads the prompt only when the requested mode differs from the mode it last
  recorded (checked on FakeNOS). `abort` is sent with mode `configuration`, so scrapli
  still records `configuration` after it. Each `abort` whose reply is not flagged as
  failed is therefore followed by an `EnterMode` of `privileged_exec`: scrapli reads the
  prompt and records `privileged_exec`, so a later command of mode `configuration` on the
  same connection, such as the `send_configs` task, makes scrapli send `configure
  terminal` again. After a failed `abort` the device may still hold uncommitted changes,
  and entering privileged exec would send `end`, which asks a question.
- `load` sends `configure terminal` itself in mode `privileged_exec`, then the lines in
  mode `configuration`: scrapli reads the prompt before the first line and sends no mode
  change.

Error text: scrapli flags `% Invalid input detected`, `% Incomplete command` and
`% Ambiguous command`, but not `% Failed to commit` (Review Focus 4). A commit fails when
scrapli flags the reply or the reply contains `% Failed to commit`. A read fails when
scrapli flags the reply or its first line that is not blank starts with `%`. A rollback
fails unless its output contains `Configuration successfully rolled back`.

Vendor documentation of each command, checked on 2026-12-04:

| Command | Documentation |
|---|---|
| `configure terminal` | not verified (scrapli definition) |
| `abort` | [8000 reference][ref-8000], [ASR 9000 reference][ref-9000] |
| `commit`, `commit replace`, `comment` | [8000][ref-8000], [ASR 9000][ref-9000] |
| `show configuration failed` | [8000 reference][ref-8000], [CRS 5.3 reference][ref-crs] |
| `show configuration changes diff` | [8000 reference][ref-8000] (scrapli_cfg) |
| `show commit changes diff` | [CRS 5.3 reference][ref-crs] (scrapli_cfg) |
| `show configuration merge` | [8000 reference][ref-8000] (NAPALM pyIOSXR) |
| `show running-config` in configuration mode | not verified (scrapli_cfg) |
| `rollback configuration last 1` | [8000 reference][ref-8000] |

What the pages say, and where this module differs from the plan:

- `confirmed`: "commit a configuration on a trial basis for a minimum of 30 seconds and a
  maximum of 300 seconds (5 minutes)" (all four references). NAPALM pyIOSXR applies the
  same range. The range is not used, because `commit confirmed` is not sent (above); the
  plan had given 30 to 65535 seconds.
- Keyword order: the syntax line lists the keywords in alphabetical order (`commit
  [best-effort] [comment line] [confirmed [seconds | minutes minutes]] [force] [label line]
  [replace]`). No example combines them. `comment` takes a `line`, which is assumed to take
  the rest of the command, so it is sent last: not verified.
- `comment`: no page found says which characters the comment may hold. A message with a
  line break would send a second command, and `?` asks the CLI for help, so
  `message_problem` refuses them, and the rules raise `UnsupportedInput` before any device
  command.
- `commit replace` asks to proceed: the pages do not show the question. The pattern
  `proceed\?` and the answer `yes` come from scrapli_cfg: not verified.
- `show configuration failed` sample output: "% Failed to commit one or more configuration
  items." and "Please use 'show configuration failed' to view the errors" ([CRS 5.3
  reference][ref-crs]).
- Diff legend of `show commit changes diff`, in the Usage Guidelines of the [CRS 5.3
  reference][ref-crs]: `+` add, `-` delete, `<-` the old value of a modified line, `+>` its
  new value. Its "Modifying a policy-map" example shows indented marked lines, such as
  `   <-  police rate 100 kbps`. The legend of `show configuration commit changes ... diff`
  adds "# indicates a modified line" ([8000 reference][ref-8000]). The legend of
  `show configuration changes diff` was not found. So a change is any line that starts,
  after its indentation, with `+`, `-`, `#` or `<-`: the plan gave only `+` and `-` at the
  start of the line.
- `rollback configuration last 2` sample output, in the [CRS 5.3 reference][ref-crs]:
  `Loading Rollback Changes.`, then `Committing.`, and last "Configuration successfully
  rolled back 2 commits." A rollback succeeds only when the output contains
  `Configuration successfully rolled back`.
- After a successful commit, configuration mode is left with `abort`, not `end`. With no
  uncommitted changes both leave without a question; if a failed commit was not detected,
  `end` would ask whether to commit the changes, and `abort` discards them.
- Lines of the candidate: `end` lines are not sent (above). A line that is not indented
  and whose first word is `commit`, `abort` or `exit` would commit, discard, or leave
  configuration mode with uncommitted changes, so `load` raises before sending any command.

[ref-8000]: https://www.cisco.com/c/en/us/td/docs/iosxr/cisco8000/system-management/b-system-management/m-conf-mgmt-commands.html
[ref-9000]: https://www.cisco.com/c/en/us/td/docs/iosxr/asr9000/general-administration/command/b-general-administration-command-ios-xr-asr9000/m_yr_conf.html
[ref-crs]: https://www.cisco.com/c/en/us/td/docs/routers/crs/software/crs_r5-3/sysman/command/reference/b-sysman-cr53xcrs/b-sysman-cr53xcrs_chapter_0110.html
[ref-37]: https://www.cisco.com/en/US/docs/ios_xr_sw/iosxr_r3.7/system_management/command/reference/yr37conf.html
"""

import re
from typing import List, Literal, Optional, Tuple

from nornir_scrapli.operations._io import LONG_TIMEOUT_NS, EnterMode, Reply, Send, Steps
from nornir_scrapli.operations.platforms.base import DeviceRejected, PendingCommit
from nornir_scrapli.operations.state import Candidate

PRIVILEGED_EXEC = "privileged_exec"
CONFIGURATION = "configuration"
COMMIT_FAILED = "% Failed to commit"
SHOW_FAILED = "show configuration failed"
REPLACE_PROMPT = r"proceed\?"
REPLACE_ANSWER = "yes"
# Characters that a commit comment cannot hold: a line break sends a second command and
# `?` asks the CLI for help.
UNSENDABLE = ("\n", "\r", "?")
MESSAGE_PROBLEM = "an IOS-XR commit comment cannot contain a line break or ?"
CHANGE_MARKS = ("+", "-", "#", "<-")
ROLLBACK_DONE = "Configuration successfully rolled back"
# First words of a top-level line that would commit, discard, or leave configuration mode.
SESSION_COMMANDS = ("commit", "abort", "exit")
NO_REVERT_IN = "IOS-XR has no documented command that reports a commit waiting for confirmation"

# scrapli_cfg platform/core/cisco_iosxr/patterns.py
TIMESTAMP_PATTERN = re.compile(
    r"^(mon|tue|wed|thu|fri|sat|sun)\s+"
    r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\s+"
    r"\d+\s+\d+:\d+:\d+((\.\d+\s\w+)|\s\d+)$",
    flags=re.MULTILINE | re.IGNORECASE,
)
BUILD_CONFIG_PATTERN = re.compile(
    r"(^building configuration\.\.\.$)", flags=re.IGNORECASE | re.MULTILINE
)
CONFIG_VERSION_PATTERN = re.compile(r"(^!! ios xr.*$)", flags=re.IGNORECASE | re.MULTILINE)
CONFIG_CHANGE_PATTERN = re.compile(r"(^!! last config.*$)", flags=re.IGNORECASE | re.MULTILINE)
OUTPUT_HEADER_PATTERN = re.compile(
    pattern=rf"{TIMESTAMP_PATTERN.pattern}|"
    rf"{BUILD_CONFIG_PATTERN.pattern}|"
    rf"{CONFIG_VERSION_PATTERN.pattern}|"
    rf"{CONFIG_CHANGE_PATTERN.pattern}",
    flags=re.IGNORECASE | re.MULTILINE,
)


def _config_lines(config: str) -> List[str]:
    """Return the lines to send in configuration mode.

    Blank lines are left out. `end` lines are left out because they would leave
    configuration mode with uncommitted changes (scrapli_cfg removes a final `end`).

    Args:
        config: Candidate configuration text.

    Returns:
        The lines to send.
    """
    return [line for line in config.splitlines() if line.strip() and line.strip() != "end"]


def _session_command(config: str) -> Optional[str]:
    """Return the first line that is not indented and starts with a session command.

    Args:
        config: Candidate configuration text.

    Returns:
        The line, or `None` when there is none.
    """
    for line in config.splitlines():
        words = line.split()
        if words and not line[0].isspace() and words[0] in SESSION_COMMANDS:
            return line
    return None


def _read(reply: Reply) -> str:
    """Return the output of a command that prints configuration or a diff.

    Only the first line that is not blank is checked, because configuration text can
    contain `%`; the error messages come first.

    Raises:
        DeviceRejected: scrapli flagged the output, or its first line starts with `%`.
    """
    first = next((line for line in reply.text.splitlines() if line.strip()), "")
    if reply.failed or first.lstrip().startswith("%"):
        raise DeviceRejected(reply.text)
    return reply.text


def _message_problem(message: str) -> Optional[str]:
    if any(char in message for char in UNSENDABLE):
        return MESSAGE_PROBLEM
    return None


def _abort() -> Steps[Reply]:
    """Send `abort`, then make scrapli record privileged exec unless the reply failed.

    Yields:
        Commands for the device.

    Returns:
        The reply of `abort`.
    """
    reply = yield Send("abort", CONFIGURATION)
    if not reply.failed:
        yield EnterMode(PRIVILEGED_EXEC)
    return reply


def _commit_command(replace: bool, message: Optional[str]) -> str:
    """Return the `commit` command.

    Raises:
        ValueError: The message cannot be sent on one command line; the rules refuse such a
            message before they call `commit`.
    """
    command = "commit"
    if replace:
        command += " replace"
    if message:
        if _message_problem(message) is not None:
            raise ValueError(f"{MESSAGE_PROBLEM}: {message!r}")
        command += f" comment {message}"
    return command


class CiscoIosxr:
    """Device commands of Cisco IOS-XR for the configuration Operations."""

    name = "cisco_iosxr"
    has_startup = False
    supports_message = True

    def revert_in_problem(self, revert_in: int, replace: bool) -> Optional[str]:
        """Return why `revert_in` cannot be used: the pending commit cannot be read.

        Args:
            revert_in: Seconds after which the device reverts the commit.
            replace: Whether the candidate replaces the configuration.

        Returns:
            The reason.
        """
        return NO_REVERT_IN

    def message_problem(self, message: str) -> Optional[str]:
        """Return why `message` cannot be sent on the command line of `commit`.

        Args:
            message: Comment to store with the commit.

        Returns:
            The reason when the message contains a line break or `?`, else `None`.
        """
        return _message_problem(message)

    def load(self, candidate: Candidate) -> Steps[None]:
        """Enter configuration mode and send each line of the candidate.

        A line that is not indented and starts with `commit`, `abort` or `exit` raises
        before any command is sent. When a line is rejected, `abort` removes the lines sent
        and leaves configuration mode, ignoring its reply, then the error is raised.

        Args:
            candidate: Candidate to load.

        Yields:
            Commands for the device.

        Raises:
            DeviceRejected: The candidate holds a session command, configuration mode is not
                entered, or a line is rejected.
        """
        session_line = _session_command(candidate.config)
        if session_line is not None:
            raise DeviceRejected(
                "the candidate cannot contain a commit, abort or exit line: " + repr(session_line)
            )
        reply = yield Send("configure terminal", PRIVILEGED_EXEC)
        if reply.failed:
            raise DeviceRejected(reply.text)
        try:
            for line in _config_lines(candidate.config):
                reply = yield Send(line, CONFIGURATION)
                if reply.failed:
                    raise DeviceRejected(reply.text)
        except Exception:
            yield from _abort()
            raise

    def diff(self, candidate: Candidate) -> Steps[Tuple[str, bool]]:
        """Return the device diff and whether a line is added, deleted or modified.

        Args:
            candidate: Loaded candidate.

        Yields:
            Commands for the device.

        Returns:
            The device diff and whether it changes the device.
        """
        if candidate.replace:
            command = "show configuration changes diff"
        else:
            command = "show commit changes diff"
        output = _read((yield Send(command, CONFIGURATION)))
        changed = any(line.lstrip().startswith(CHANGE_MARKS) for line in output.splitlines())
        return output, changed

    def discard(self, candidate: Candidate) -> Steps[None]:
        """Remove the uncommitted changes and leave configuration mode with `abort`.

        Args:
            candidate: Loaded candidate.

        Yields:
            Commands for the device.

        Raises:
            DeviceRejected: scrapli flagged the reply.
        """
        reply = yield from _abort()
        if reply.failed:
            raise DeviceRejected(reply.text)

    def commit(
        self,
        candidate: Candidate,
        message: Optional[str],
        revert_in: Optional[int],
        save: bool,
    ) -> Steps[None]:
        """Commit the configuration session, then leave configuration mode with `abort`.

        When the commit fails, the output of `show configuration failed` becomes the device
        output, and `abort` removes the uncommitted changes, ignoring its reply. When the
        connection fails, `abort` runs and the error is raised. A message that
        `message_problem` refuses raises `ValueError` before any command.

        Args:
            candidate: Loaded candidate.
            message: Comment to store with the commit.
            revert_in: Not supported on IOS-XR; the rules reject it before this call.
            save: Ignored: an IOS-XR commit persists.

        Yields:
            Commands for the device.

        Raises:
            DeviceRejected: The device rejected the commit.
        """
        command = _commit_command(candidate.replace, message)
        try:
            if candidate.replace:
                send = Send(
                    command,
                    CONFIGURATION,
                    REPLACE_PROMPT,
                    REPLACE_ANSWER,
                    timeout_ns=LONG_TIMEOUT_NS,
                )
            else:
                send = Send(command, CONFIGURATION, timeout_ns=LONG_TIMEOUT_NS)
            reply = yield send
            if reply.failed or COMMIT_FAILED in reply.text:
                details = yield Send(SHOW_FAILED, CONFIGURATION)
                raise DeviceRejected(details.text if details.text.strip() else reply.text)
        except Exception:
            yield from _abort()
            raise
        yield from _abort()

    def pending_commit(self, candidate: Optional[Candidate]) -> Steps[Optional[PendingCommit]]:
        """Return `None`: commits that wait for confirmation are not supported.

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
        """Roll back the last commit with `rollback configuration last 1`.

        Yields:
            Commands for the device.

        Raises:
            DeviceRejected: scrapli flagged the reply, or the output does not contain
                `Configuration successfully rolled back`.
        """
        command = "rollback configuration last 1"
        reply = yield Send(command, PRIVILEGED_EXEC, timeout_ns=LONG_TIMEOUT_NS)
        if reply.failed or ROLLBACK_DONE not in reply.text:
            raise DeviceRejected(reply.text)

    def save_startup(self) -> Steps[None]:
        """Do nothing: IOS-XR has no startup configuration.

        Yields:
            No command.
        """
        yield from ()

    def read_config(
        self,
        source: Literal["running", "startup", "candidate"],
        candidate: Optional[Candidate],
    ) -> Steps[str]:
        """Return the running configuration or the configuration after the commit.

        Args:
            source: `running` or `candidate`.
            candidate: Loaded candidate, or `None`. While a candidate is loaded, running is
                read from configuration mode.

        Yields:
            Commands for the device.

        Returns:
            The configuration text.

        Raises:
            ValueError: `source` is `startup`, or `candidate` without a loaded candidate.
        """
        if source == "candidate":
            if candidate is None:
                raise ValueError("no candidate is loaded")
            send = Send("show configuration merge", CONFIGURATION)
        elif source == "running":
            mode = PRIVILEGED_EXEC if candidate is None else CONFIGURATION
            send = Send("show running-config", mode)
        else:
            raise ValueError("IOS-XR has no startup configuration")
        return _read((yield send))

    def clean(self, config: str) -> str:
        """Remove the timestamp and header lines and blank lines, as scrapli_cfg does.

        Args:
            config: Configuration text.

        Returns:
            The cleaned configuration.
        """
        config = re.sub(pattern=OUTPUT_HEADER_PATTERN, string=config, repl="")
        return "\n".join(line for line in config.splitlines() if line)
