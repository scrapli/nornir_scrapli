r"""Configuration Operations on Juniper Junos (`juniper_junos`).

The candidate is the file `/var/tmp/nornir_scrapli_candidate.cfg`, written from the shell of
the login user (scrapli mode `shell`, entered with `start shell`; no root password is
needed). Each line is written with `printf '%s\n' '<line>' >> <file>`, where a single quote
in the line is written as `'\''`. `load` then loads the file into the shared configuration
database (scrapli mode `configuration`, entered with `configure`): `load override` for a
replace, `load set` when every line that is not blank starts with `set ` or `delete `, and
`load merge` otherwise. `commit_config` commits the database, `discard_config` runs
`rollback 0`, and `rollback_config` loads `rollback 1` and commits it. A commit that waits
for confirmation uses `commit confirmed <minutes>`; `confirm_commit` confirms it with
`commit`, and `rollback_config` cancels it with `rollback 1` and `commit`. Junos has no
startup configuration: a commit persists, so `save` is ignored.

Mode handling:

- Leaving configuration mode while the database has uncommitted changes makes Junos ask
  whether to exit with uncommitted changes. The scrapli definition does not expect that
  question, so the run would wait until its timeout. While a candidate is loaded, every
  command is sent in mode `configuration`, and operational commands get the prefix `run `.
  `exit configuration-mode` is sent only after `rollback 0` or a commit.
- scrapli checks the prompt only when the requested mode differs from the mode it last
  recorded (checked on FakeNOS). `exit configuration-mode` is sent with mode
  `configuration`, so scrapli still records `configuration` after it. Each
  `exit configuration-mode` whose reply is not flagged as failed is therefore followed by
  an `EnterMode` of `exec`: scrapli reads the exec prompt and records `exec`, so a later
  command of mode `configuration` on the same connection, such as the `send_configs`
  task, makes scrapli send `configure` again.

Error text: Junos prints errors that the scrapli failure indicators do not include, for
example `error: commit failed: ...` and `load complete (1 errors)`. Where the result of a
command matters, output that contains `error` fails, and `load` and `commit` also need
`load complete` and `commit complete`. A read fails when its first line starts with
`error`. In configuration mode the prompt follows an `[edit]` line, which scrapli leaves in
the output; it is removed from the end of the diff and of the configuration text.

`pending_commit` reads the first entry of `show system commit` (the latest commit). It
waits for confirmation when that entry contains `commit confirmed, rollback in`, the text
that NAPALM `junos.py` (`_get_pending_commits`) reads from the same data through the XML
API. Output with no entry raises, so that a commit or a rollback never runs while a commit
may wait for confirmation.

Shell quoting: inside single quotes, `$`, `"`, `\`, braces and brackets are written
unchanged, by `sh` and by `csh`. `printf '%s\n'` writes its argument as it is, so `\n` or
`\c` in a line is not interpreted, as some `echo` commands do. Junos starts `csh` or `sh`
(`start shell` page below). In `csh`, a `!` is a history substitution even inside single
quotes, so a line that contains `!` followed by a word may not reach the file unchanged (not
verified on a device). The shell commands print nothing on success, so any output, such as
the `csh` message `Event not found.`, makes `load` raise before the `load` command.

Vendor documentation of each command, checked on 2026-12-04. juniper.net pages redirect to
networkingdocs.hpe.com; the links below are the pages that were read.

| Command | Documentation |
|---|---|
| `start shell` | [start shell, 13.2][shell] |
| `rm -f <file>`, `printf '%s\n' '<line>' >> <file>` | not verified (shell commands) |
| `configure`, `exit configuration-mode` | not verified (scrapli definition) |
| `load override`, `load merge`, `load set <file>` | [Loading Configuration Files][load] |
| `show \| compare` | not verified (scrapli_cfg) |
| `rollback 0`, `rollback 1` | [rollback][rollback] (operational-mode page) |
| `commit`, `commit confirmed <minutes>` | [commit][commit], [commit, 13.2][commit-13] |
| `commit comment "<text>"` | [commit][commit], [commit, 13.2][commit-13] |
| `show system commit` | [show system commit][commit-show] |
| `run <command>` | not verified (scrapli_cfg) |
| `file delete <file>` | [file delete][delete] |
| `show configuration \| no-more`, `show \| no-more` | not verified (scrapli_cfg, NAPALM) |

Output texts not verified: `load complete` after `load` and `rollback` (no sample output in
the pages read); `commit confirmed, rollback in` in `show system commit` (the page lists a
"Rollback pending" field but showed no sample output; the text comes from NAPALM). The
`rollback` page read is the operational-mode page; the configuration-mode use of `rollback
0` and `rollback 1` is described in the CLI guide, which was not read.

What the pages say about the commit:

- `confirmed <minutes>`: "The allowed range is 1 through 65,535 minutes" ([commit][commit]).
  `revert_in_problem` follows this range.
- `comment`: "Enclose comment-string in quotation marks", "as long as 512 bytes and must be
  typed on a single line" ([commit][commit]). No page found says how to write a `"` inside
  the comment, so `message_problem` refuses a message that contains `"`, `\` or a line
  break, and the rules raise `UnsupportedInput` before any device command.
- The 13.2 syntax lists `comment` and `confirmed <minutes>` as options of one `commit`
  command ([commit, 13.2][commit-13]). An example that combines both with minutes, as in
  `commit confirmed 2 comment "x"`, was not found: not verified.
- "Starting in Junos OS Release 24.2R1, Junos OS enforces you to issue a comment for each
  commit request" when `force-commit-log` is configured under `[edit system commit]`
  ([Commit the Configuration][commit-guide]). On such a device a commit without `message`
  fails and raises.
- `commit complete` is printed after a successful commit ([Commit the
  Configuration][commit-guide]).

[shell]: https://networkingdocs.hpe.com/documentation/en_US/junos13.2/topics/reference/command-summary/start-shell.html
[load]: https://networkingdocs.hpe.com/documentation/us/en/software/junos/cli/topics/topic-map/junos-config-files-loading.html
[rollback]: https://www.juniper.net/documentation/us/en/software/junos/cli-reference/topics/ref/command/rollback.html
[commit]: https://networkingdocs.hpe.com/documentation/us/en/software/junos/cli-reference/topics/ref/command/commit.html
[commit-13]: https://networkingdocs.hpe.com/documentation/en_US/junos13.2/topics/reference/command-summary/commit.html
[commit-guide]: https://networkingdocs.hpe.com/documentation/us/en/software/junos/cli/topics/topic-map/junos-configuration-commit.html
[commit-show]: https://networkingdocs.hpe.com/documentation/us/en/software/junos/cli-reference/topics/ref/command/show-system-commit.html
[delete]: https://www.juniper.net/documentation/us/en/software/junos/cli-reference/topics/ref/command/file-delete.html
"""

import re
from typing import Literal, Optional, Tuple

from nornir_scrapli.operations._io import LONG_TIMEOUT_NS, EnterMode, Reply, Send, Steps
from nornir_scrapli.operations.platforms.base import DeviceRejected, PendingCommit
from nornir_scrapli.operations.state import Candidate

EXEC = "exec"
CONFIGURATION = "configuration"
SHELL = "shell"
CANDIDATE_FILE = "/var/tmp/nornir_scrapli_candidate.cfg"
EXIT_CONFIGURATION = "exit configuration-mode"
LOAD_DONE = "load complete"
COMMIT_DONE = "commit complete"
PENDING_TEXT = "commit confirmed, rollback in"
SET_PREFIXES = ("set ", "delete ")
# Characters that a quoted Junos comment cannot hold as they are.
UNQUOTABLE = ('"', "\\", "\n", "\r")
MESSAGE_PROBLEM = 'a Junos commit comment cannot contain ", \\ or a line break'
TIMER_MAX_MINUTES = 65535
REVERT_IN_PROBLEM = "Junos confirms commits in whole minutes from 1 to 65535"

# An entry of `show system commit`: its number, then the date.
COMMIT_ENTRY = re.compile(r"^\s*\d+\s+\d{4}-\d{2}-\d{2}\s")
EDIT_LINE = "[edit]"

# scrapli_cfg platform/core/juniper_junos/patterns.py
OUTPUT_HEADER_PATTERN = re.compile(
    pattern=r"^## last commit.*$\nversion.*$", flags=re.MULTILINE | re.IGNORECASE
)
EDIT_PATTERN = re.compile(pattern=r"^\[edit\]$", flags=re.MULTILINE)


def _without_edit_line(text: str) -> str:
    """Remove the blank and `[edit]` lines at the end of configuration-mode output.

    Args:
        text: Command output.

    Returns:
        The output without those lines.
    """
    lines = text.splitlines()
    while lines and lines[-1].strip() in ("", EDIT_LINE):
        lines.pop()
    return "\n".join(lines)


def _done(reply: Reply, done: str) -> None:
    """Check the output of a command that changes the configuration database.

    Raises:
        DeviceRejected: scrapli flagged the output, it contains `error`, or it does not
            contain `done`.
    """
    text = reply.text.lower()
    if reply.failed or "error" in text or done not in text:
        raise DeviceRejected(reply.text)


def _status(reply: Reply) -> None:
    """Check the output of a command that prints a message only on failure.

    Raises:
        DeviceRejected: scrapli flagged the output, or it contains `error`.
    """
    if reply.failed or "error" in reply.text.lower():
        raise DeviceRejected(reply.text)


def _read(reply: Reply) -> str:
    """Return the output of a command that prints configuration or commit history.

    Only the first line that is not blank is checked, because configuration text (a
    description, for example) can contain `error`; the error messages come first.

    Raises:
        DeviceRejected: scrapli flagged the output, or its first line starts with `error`.
    """
    first = next((line for line in reply.text.splitlines() if line.strip()), "")
    if reply.failed or first.lstrip().lower().startswith("error"):
        raise DeviceRejected(reply.text)
    return _without_edit_line(reply.text)


def _shell_quote(line: str) -> str:
    """Return the line as one single-quoted shell word."""
    return "'" + line.replace("'", "'\\''") + "'"


def _load_command(candidate: Candidate) -> str:
    if candidate.replace:
        return f"load override {CANDIDATE_FILE}"
    lines = [line.lstrip() for line in candidate.config.splitlines() if line.strip()]
    if all(line.startswith(SET_PREFIXES) for line in lines):
        return f"load set {CANDIDATE_FILE}"
    return f"load merge {CANDIDATE_FILE}"


def _message_problem(message: str) -> Optional[str]:
    if any(char in message for char in UNQUOTABLE):
        return MESSAGE_PROBLEM
    return None


def _commit(command: str) -> Send:
    return Send(command, CONFIGURATION, timeout_ns=LONG_TIMEOUT_NS)


def _leave_configuration() -> Steps[None]:
    """Leave configuration mode and make scrapli record the exec mode.

    When the reply of `exit configuration-mode` is flagged as failed, the device may still
    be in configuration mode, so no `EnterMode` follows: entering exec would send
    `exit configuration-mode` again.

    Yields:
        Commands for the device; the reply of `exit configuration-mode` is not checked.
    """
    reply = yield Send(EXIT_CONFIGURATION, CONFIGURATION)
    if not reply.failed:
        yield EnterMode(EXEC)


def _commit_command(message: Optional[str], revert_in: Optional[int]) -> str:
    """Return the `commit` command.

    Raises:
        ValueError: The message cannot be written inside quotation marks; the rules refuse
            such a message before they call `commit`.
    """
    command = "commit"
    if revert_in is not None:
        command += f" confirmed {revert_in // 60}"
    if message:
        if _message_problem(message) is not None:
            raise ValueError(f"{MESSAGE_PROBLEM}: {message!r}")
        command += f' comment "{message}"'
    return command


class JuniperJunos:
    """Device commands of Juniper Junos for the configuration Operations."""

    name = "juniper_junos"
    has_startup = False
    supports_message = True

    def revert_in_problem(self, revert_in: int, replace: bool) -> Optional[str]:
        """Return why `revert_in` cannot be used with `commit confirmed`.

        Args:
            revert_in: Seconds after which the device reverts the commit.
            replace: Whether the candidate replaces the configuration.

        Returns:
            The reason, or `None` when the timer can be set exactly.
        """
        if revert_in % 60 or not 1 <= revert_in // 60 <= TIMER_MAX_MINUTES:
            return REVERT_IN_PROBLEM
        return None

    def message_problem(self, message: str) -> Optional[str]:
        """Return why `message` cannot be written inside the quotation marks of a comment.

        Args:
            message: Comment to store with the commit.

        Returns:
            The reason when the message contains `"`, a backslash or a line break, else `None`.
        """
        return _message_problem(message)

    def load(self, candidate: Candidate) -> Steps[None]:
        """Write the candidate file from the shell, then load it into the database.

        When the load fails, `rollback 0` removes what was loaded and configuration mode is
        left, ignoring both replies, then the error is raised.

        Args:
            candidate: Candidate to load.

        Raises `DeviceRejected` when the shell prints output while the file is written, or
        when the device rejects the load.

        Yields:
            Commands for the device.
        """
        self._shell((yield Send(f"rm -f {CANDIDATE_FILE}", SHELL)))
        for line in candidate.config.splitlines():
            write = f"printf '%s\\n' {_shell_quote(line)} >> {CANDIDATE_FILE}"
            self._shell((yield Send(write, SHELL)))
        try:
            _done((yield Send(_load_command(candidate), CONFIGURATION)), LOAD_DONE)
        except Exception:
            yield Send("rollback 0", CONFIGURATION)
            yield from _leave_configuration()
            raise

    def diff(self, candidate: Candidate) -> Steps[Tuple[str, bool]]:
        """Return `show | compare` and whether it is not blank.

        Args:
            candidate: Loaded candidate.

        Yields:
            Commands for the device.

        Returns:
            The device diff and whether it changes the device.
        """
        output = _read((yield Send("show | compare", CONFIGURATION)))
        return output, bool(output.strip())

    def discard(self, candidate: Candidate) -> Steps[None]:
        """Remove the loaded changes, leave configuration mode and delete the file.

        When `rollback 0` fails, configuration mode is not left, because leaving it with
        uncommitted changes asks a question. Once `rollback 0` succeeds, the candidate is
        gone from the database, so the replies of `exit configuration-mode` and
        `file delete` are ignored: the next load overwrites the file anyway.

        Args:
            candidate: Loaded candidate.

        Yields:
            Commands for the device.
        """
        _status((yield Send("rollback 0", CONFIGURATION)))
        yield from _leave_configuration()
        yield self._delete_candidate()

    def commit(
        self,
        candidate: Candidate,
        message: Optional[str],
        revert_in: Optional[int],
        save: bool,
    ) -> Steps[None]:
        """Commit the database, leave configuration mode and delete the candidate file.

        When the commit fails, `rollback 0` runs first. The replies of `rollback 0`,
        `exit configuration-mode` and `file delete` are ignored, and the error of the
        commit is raised last.

        Args:
            candidate: Loaded candidate.
            message: Comment to store with the commit.
            revert_in: Seconds after which the device reverts the commit unless confirmed.
            save: Ignored: a Junos commit persists.

        Raises `DeviceRejected` when the device rejects the commit, and `ValueError` before
        any command when `message_problem` refuses the message.

        Yields:
            Commands for the device.
        """
        command = _commit_command(message, revert_in)
        try:
            _done((yield _commit(command)), COMMIT_DONE)
        except Exception:
            yield Send("rollback 0", CONFIGURATION)
            yield from _leave_configuration()
            yield self._delete_candidate()
            raise
        yield from _leave_configuration()
        yield self._delete_candidate()

    def pending_commit(self, candidate: Optional[Candidate]) -> Steps[Optional[PendingCommit]]:
        """Return the commit that waits for confirmation, read from the device.

        Args:
            candidate: Loaded candidate, or `None`. While a candidate is loaded, the command
                runs from configuration mode with `run `.

        Yields:
            Commands for the device.

        Returns:
            The commit that waits for confirmation, or `None`.

        Raises:
            DeviceRejected: The output is failed, or has no commit entry.
        """
        if candidate is None:
            reply = yield Send("show system commit", EXEC)
        else:
            reply = yield Send("run show system commit", CONFIGURATION)
        output = _read(reply)
        entry = next((line for line in output.splitlines() if COMMIT_ENTRY.match(line)), None)
        if entry is None:
            raise DeviceRejected(reply.text)
        return PendingCommit() if PENDING_TEXT in entry else None

    def confirm(self, pending: PendingCommit) -> Steps[None]:
        """Confirm the commit with `commit`, then leave configuration mode.

        Args:
            pending: The commit that waits.

        Yields:
            Commands for the device.
        """
        _done((yield _commit("commit")), COMMIT_DONE)
        yield from _leave_configuration()

    def cancel_pending(self, pending: PendingCommit) -> Steps[None]:
        """Cancel the commit by loading and committing the configuration before it.

        Args:
            pending: The commit that waits.

        Yields:
            Commands for the device.
        """
        yield from self.rollback()

    def rollback(self) -> Steps[None]:
        """Load `rollback 1`, commit it and leave configuration mode.

        When a step fails, `rollback 0` removes what was loaded and configuration mode is
        left, ignoring both replies, then the error is raised.

        Raises `DeviceRejected` when the device rejects the rollback or the commit.

        Yields:
            Commands for the device.
        """
        try:
            _done((yield Send("rollback 1", CONFIGURATION)), LOAD_DONE)
            _done((yield _commit("commit")), COMMIT_DONE)
        except Exception:
            yield Send("rollback 0", CONFIGURATION)
            yield from _leave_configuration()
            raise
        yield from _leave_configuration()

    def save_startup(self) -> Steps[None]:
        """Do nothing: Junos has no startup configuration.

        Yields:
            No command.
        """
        yield from ()

    def read_config(
        self,
        source: Literal["running", "startup", "candidate"],
        candidate: Optional[Candidate],
    ) -> Steps[str]:
        """Return the running configuration or the configuration database.

        Args:
            source: `running` or `candidate`.
            candidate: Loaded candidate, or `None`. While a candidate is loaded, running is
                read from configuration mode with `run `.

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
            send = Send("show | no-more", CONFIGURATION)
        elif source == "running":
            if candidate is None:
                send = Send("show configuration | no-more", EXEC)
            else:
                send = Send("run show configuration | no-more", CONFIGURATION)
        else:
            raise ValueError("Junos has no startup configuration")
        return _read((yield send))

    def clean(self, config: str) -> str:
        """Remove the last-commit header, `[edit]` lines and blank lines, as scrapli_cfg does.

        Args:
            config: Configuration text.

        Returns:
            The cleaned configuration.
        """
        config = re.sub(pattern=OUTPUT_HEADER_PATTERN, string=config, repl="")
        config = re.sub(pattern=EDIT_PATTERN, string=config, repl="")
        return "\n".join(line for line in config.splitlines() if line)

    @staticmethod
    def _shell(reply: Reply) -> None:
        """Check the reply of a shell command that prints nothing on success.

        Raises:
            DeviceRejected: scrapli flagged the output, or the shell printed something.
        """
        if reply.failed or reply.text.strip():
            raise DeviceRejected(reply.text)

    @staticmethod
    def _delete_candidate() -> Send:
        return Send(f"file delete {CANDIDATE_FILE}", EXEC)
