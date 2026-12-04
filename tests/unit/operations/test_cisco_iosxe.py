import pytest

from nornir_scrapli.operations._io import LONG_TIMEOUT_NS, Reply
from nornir_scrapli.operations.platforms import PLATFORMS
from nornir_scrapli.operations.platforms._tcl import write_file_steps
from nornir_scrapli.operations.platforms.base import (
    DeviceRejected,
    PendingCommit,
    RollbackUnavailable,
)
from nornir_scrapli.operations.platforms.cisco_iosxe import CiscoIosxe
from nornir_scrapli.operations.state import Candidate

from .scripted import drive, drive_until_error

CAND = "flash:nornir_scrapli_candidate.cfg"
ROLLBACK = "flash:nornir_scrapli_rollback.cfg"
PRIV = "privileged_exec"
TCL = "tclsh"
OPEN = f'set f [open "{CAND}" w]'
DELETE_ROLLBACK = f"delete /force {ROLLBACK}"
COPY_ROLLBACK = f"copy running-config {ROLLBACK}"
COPY_MERGE = f"copy {CAND} running-config"
REPLACE = f"configure replace {CAND} force"
DELETE = f"delete /force {CAND}"
SAVE = "copy running-config startup-config"
STATUS = "show archive config rollback timer"
NO_PENDING = "No Rollback Confirmed Change pending"
PENDING = (
    "Time configured(or reset)  : 10:00:00 UTC Fri Dec 4 2026\n"
    "Timer type: Revert\n"
    "Timer value: 2 min\n"
    "User: admin"
)


@pytest.fixture
def ios():
    return CiscoIosxe()


def loaded(replace=False, config="hostname r2\n"):
    return Candidate(config=config, replace=replace)


def commands(sent):
    return [(s.input_, s.mode) for s in sent]


def test_platform_is_registered_with_its_attributes():
    ios = PLATFORMS["cisco_iosxe"]
    assert isinstance(ios, CiscoIosxe)
    assert ios.name == "cisco_iosxe"
    assert ios.has_startup is True
    assert ios.supports_message is False


# _tcl.write_file_steps


def test_write_file_opens_puts_each_line_and_closes():
    _, sent = drive(write_file_steps("flash:x.cfg", "hostname r2\n\ninterface Gi1\n"))

    assert commands(sent) == [
        ('set f [open "flash:x.cfg" w]', TCL),
        ('puts $f "hostname r2"', TCL),
        ('puts $f ""', TCL),
        ('puts $f "interface Gi1"', TCL),
        ("close $f", TCL),
    ]


def test_tcl_line_escaping():
    # Review Focus 1: braces, brackets, `$`, `"` and `\` reach the file unchanged.
    _, sent = drive(write_file_steps("flash:x.cfg", 'banner motd {x} $y [z] "q" \\e'))

    assert sent[1].input_ == 'puts $f "banner motd \\{x\\} \\$y \\[z\\] \\"q\\" \\\\e"'


@pytest.mark.parametrize(
    "reply",
    [
        Reply("% Invalid input detected", True),
        Reply('couldn\'t open "flash:x.cfg": no such', False),
    ],
    ids=["failed", "tcl-error"],
)
def test_write_file_open_failure_raises_and_sends_nothing_else(reply):
    error, sent = drive_until_error(
        write_file_steps("flash:x.cfg", "hostname r2"), {'set f [open "flash:x.cfg" w]': reply}
    )

    assert isinstance(error, DeviceRejected)
    assert error.device_output == reply.text
    assert len(sent) == 1


@pytest.mark.parametrize(
    "reply",
    [Reply("% Invalid input detected", True), Reply('can not find channel named "f"', False)],
    ids=["failed", "unexpected-output"],
)
def test_write_file_line_failure_closes_file_and_raises(reply):
    error, sent = drive_until_error(
        write_file_steps("flash:x.cfg", "hostname r2\nhostname r3"),
        {'puts $f "hostname r2"': reply},
    )

    assert isinstance(error, DeviceRejected)
    assert error.device_output == reply.text
    assert [s.input_ for s in sent] == [
        'set f [open "flash:x.cfg" w]',
        'puts $f "hostname r2"',
        "close $f",
    ]


def test_write_file_close_failure_raises():
    with pytest.raises(DeviceRejected):
        drive(write_file_steps("flash:x.cfg", "hostname r2"), {"close $f": "error closing"})


# CiscoIosxe


def test_load_writes_candidate_file_through_tcl(ios):
    _, sent = drive(ios.load(loaded(config="hostname r2\ninterface Gi1\n")))

    assert commands(sent) == [
        (OPEN, TCL),
        ('puts $f "hostname r2"', TCL),
        ('puts $f "interface Gi1"', TCL),
        ("close $f", TCL),
    ]


def test_load_failure_deletes_candidate_and_raises(ios):
    replies = {'puts $f "hostname r2"': Reply("% Invalid input detected", True)}

    error, sent = drive_until_error(ios.load(loaded()), replies)

    assert isinstance(error, DeviceRejected)
    assert commands(sent) == [
        (OPEN, TCL),
        ('puts $f "hostname r2"', TCL),
        ("close $f", TCL),
        (DELETE, PRIV),
    ]


def test_load_transport_error_deletes_candidate_and_reraises(ios):
    steps = ios.load(loaded())
    next(steps)
    steps.send(Reply("file3", False))  # opened; the first puts is waiting

    close = steps.throw(TimeoutError("timed out"))
    delete = steps.send(Reply("", False))

    assert (close.input_, delete.input_, delete.mode) == ("close $f", DELETE, PRIV)
    with pytest.raises(TimeoutError):
        steps.send(Reply("", False))


def test_diff_replace_compares_running_with_candidate(ios):
    command = f"show archive config differences system:running-config {CAND}"
    diff = "!Contextual Config Diffs:\n+hostname r2\n-hostname r1"

    (device_diff, changed), sent = drive(ios.diff(loaded(replace=True)), {command: diff})

    assert commands(sent) == [(command, PRIV)]
    assert device_diff == diff
    assert changed is True


def test_diff_replace_without_changes(ios):
    output = "!Contextual Config Diffs:\n!No changes were found"

    (_, changed), _ = drive(ios.diff(loaded(replace=True)), default=Reply(output, False))

    assert changed is False


def test_diff_merge_uses_incremental_diffs(ios):
    command = f"show archive config incremental-diffs {CAND} ignorecase"
    output = "!List of Commands:\nhostname r2\nend"

    (device_diff, changed), sent = drive(ios.diff(loaded()), {command: output})

    assert commands(sent) == [(command, PRIV)]
    assert device_diff == output
    assert changed is True


@pytest.mark.parametrize("output", ["", "!List of Commands:\n\nend\n", "! comment\n  \n"])
def test_diff_merge_without_command_lines_is_no_change(ios, output):
    (_, changed), _ = drive(ios.diff(loaded()), default=Reply(output, False))

    assert changed is False


@pytest.mark.parametrize("replace", [True, False])
@pytest.mark.parametrize(
    "reply",
    [
        Reply("% Invalid input detected", True),
        Reply("%Error opening flash:x (No such file)", False),
    ],
    ids=["failed", "percent-error"],
)
def test_diff_failure_raises(ios, replace, reply):
    with pytest.raises(DeviceRejected):
        drive(ios.diff(loaded(replace=replace)), default=reply)


def test_discard_deletes_candidate_file(ios):
    _, sent = drive(ios.discard(loaded()))

    assert commands(sent) == [(DELETE, PRIV)]


def test_discard_failure_raises(ios):
    with pytest.raises(DeviceRejected):
        drive(ios.discard(loaded()), default=Reply("%Error deleting", False))


def test_copy_commands_answer_the_destination_filename_prompt(ios):
    _, sent = drive(ios.commit(loaded(), None, None, True))

    copies = [s for s in sent if s.input_.startswith("copy ")]
    assert [s.input_ for s in copies] == [COPY_ROLLBACK, COPY_MERGE, SAVE]
    assert all((s.prompt_pattern, s.response) == (r"Destination filename", "") for s in copies)


def test_commit_replace_saves_rollback_replaces_deletes_and_saves(ios):
    _, sent = drive(ios.commit(loaded(replace=True), None, None, True))

    assert commands(sent) == [
        (DELETE_ROLLBACK, PRIV),
        (COPY_ROLLBACK, PRIV),
        (REPLACE, PRIV),
        (DELETE, PRIV),
        (SAVE, PRIV),
    ]


def test_commit_replace_with_revert_in_sets_revert_timer(ios):
    _, sent = drive(ios.commit(loaded(replace=True), None, 120, False))

    assert commands(sent) == [
        (DELETE_ROLLBACK, PRIV),
        (COPY_ROLLBACK, PRIV),
        (f"{REPLACE} revert timer 2", PRIV),
        (DELETE, PRIV),
    ]


def test_commit_merge_copies_candidate_to_running(ios):
    _, sent = drive(ios.commit(loaded(), None, None, False))

    assert commands(sent) == [
        (DELETE_ROLLBACK, PRIV),
        (COPY_ROLLBACK, PRIV),
        (COPY_MERGE, PRIV),
        (DELETE, PRIV),
    ]


def test_merge_revert_in_uses_terminal_revert_timer(ios):
    _, sent = drive(ios.commit(loaded(), None, 300, False))

    assert commands(sent) == [
        (DELETE_ROLLBACK, PRIV),
        (COPY_ROLLBACK, PRIV),
        ("configure terminal revert timer 5", PRIV),
        # scrapli recorded privileged_exec for the timer command, so no mode change is sent.
        ("end", PRIV),
        (COPY_MERGE, PRIV),
        (DELETE, PRIV),
    ]


def test_merge_revert_timer_failure_deletes_candidate_and_raises(ios):
    message = "%Rollback Confirmed Change: Please turn config archive on"
    replies = {"configure terminal revert timer 5": message}

    error, sent = drive_until_error(ios.commit(loaded(), None, 300, False), replies)

    assert isinstance(error, DeviceRejected)
    assert error.device_output == message
    assert [s.input_ for s in sent] == [
        DELETE_ROLLBACK,
        COPY_ROLLBACK,
        "configure terminal revert timer 5",
        "end",
        DELETE,
    ]


def test_commit_rollback_copy_failure_deletes_candidate_and_raises(ios):
    replies = {COPY_ROLLBACK: Reply("%Error opening flash:x (Permission denied)", False)}

    error, sent = drive_until_error(ios.commit(loaded(), None, None, True), replies)

    assert isinstance(error, DeviceRejected)
    assert [s.input_ for s in sent] == [DELETE_ROLLBACK, COPY_ROLLBACK, DELETE]


@pytest.mark.parametrize(
    ("replace", "command", "reply"),
    [
        (False, COPY_MERGE, Reply("% Invalid input detected at '^' marker.", True)),
        (False, COPY_MERGE, Reply("%Invalid IPv4 address", False)),
        (True, REPLACE, Reply("Rollback aborted: original configuration has been successfully restored", False)),
        (True, REPLACE, Reply("%Please turn config archive on", False)),
        (True, REPLACE, Reply("The file is not a valid config file", False)),
    ],
    ids=["merge-failed", "merge-percent", "replace-restored", "replace-archive", "replace-invalid"],
)  # fmt: skip
def test_commit_failure_restores_rollback_file_deletes_candidate_and_raises(
    ios, replace, command, reply
):
    error, sent = drive_until_error(ios.commit(loaded(replace), None, None, True), {command: reply})

    assert isinstance(error, DeviceRejected)
    assert error.device_output == reply.text
    assert commands(sent) == [
        (DELETE_ROLLBACK, PRIV),
        (COPY_ROLLBACK, PRIV),
        (command, PRIV),
        (f"configure replace {ROLLBACK} force", PRIV),
        (DELETE, PRIV),
    ]


def test_commit_rollback_file_delete_reply_is_ignored(ios):
    # A first commit finds no rollback file, so the delete fails and the commit goes on.
    replies = {DELETE_ROLLBACK: "%Error deleting flash:x (No such file or directory)"}

    _, sent = drive(ios.commit(loaded(), None, None, False), replies)

    assert [s.input_ for s in sent] == [DELETE_ROLLBACK, COPY_ROLLBACK, COPY_MERGE, DELETE]


def test_commit_cleanup_replies_are_ignored(ios):
    replies = {
        COPY_MERGE: Reply("% Invalid input detected", True),
        f"configure replace {ROLLBACK} force": Reply("% Error", True),
        DELETE: Reply("%Error deleting", False),
    }

    error, _ = drive_until_error(ios.commit(loaded(), None, None, True), replies)

    assert error.device_output == "% Invalid input detected"


def test_commit_delete_reply_after_success_is_ignored(ios):
    _, sent = drive(ios.commit(loaded(), None, None, True), {DELETE: "%Error deleting"})

    assert sent[-1].input_ == SAVE


def test_commit_save_failure_raises(ios):
    with pytest.raises(DeviceRejected):
        drive(ios.commit(loaded(), None, None, True), {SAVE: Reply("% Error", True)})


def test_pending_commit_reads_rollback_timer(ios):
    pending, sent = drive(ios.pending_commit(None), {STATUS: PENDING})

    assert commands(sent) == [(STATUS, PRIV)]
    assert pending == PendingCommit()


def test_pending_commit_none(ios):
    pending, _ = drive(ios.pending_commit(loaded()), default=Reply(NO_PENDING, False))

    assert pending is None


@pytest.mark.parametrize(
    "reply",
    [
        Reply("% Invalid input detected", True),
        Reply("", False),
        Reply("  \n", False),
        Reply("%Archive feature not enabled", False),
        Reply("something else", False),
    ],
    ids=["failed", "blank", "whitespace", "percent", "unrecognised"],
)
def test_pending_commit_unreadable_output_raises(ios, reply):
    with pytest.raises(DeviceRejected):
        drive(ios.pending_commit(None), default=reply)


@pytest.mark.parametrize(
    ("method", "command"),
    [("confirm", "configure confirm"), ("cancel_pending", "configure revert now")],
)
def test_confirm_and_cancel(ios, method, command):
    _, sent = drive(getattr(ios, method)(PendingCommit()))

    assert commands(sent) == [(command, PRIV)]


@pytest.mark.parametrize("method", ["confirm", "cancel_pending"])
@pytest.mark.parametrize(
    "reply", [Reply("% Invalid input", True), Reply("%No Rollback Confirmed Change pending", False)]
)
def test_confirm_and_cancel_failure_raises(ios, method, reply):
    with pytest.raises(DeviceRejected):
        drive(getattr(ios, method)(PendingCommit()), default=reply)


def test_rollback_replaces_with_rollback_file(ios):
    listing = f"Directory of {ROLLBACK}\n\n  33  -rw-  5592  Dec 4 2026 10:00:00  nornir_scrapli_rollback.cfg"

    _, sent = drive(ios.rollback(), {f"dir {ROLLBACK}": listing})

    assert commands(sent) == [
        (f"dir {ROLLBACK}", PRIV),
        (f"configure replace {ROLLBACK} force", PRIV),
    ]


@pytest.mark.parametrize(
    "output",
    [
        "%Error opening flash:/nornir_scrapli_rollback.cfg (No such file or directory)",
        "No such file or directory",
    ],
)
def test_rollback_without_file_is_unavailable(ios, output):
    error, sent = drive_until_error(ios.rollback(), {f"dir {ROLLBACK}": output})

    assert isinstance(error, RollbackUnavailable)
    assert str(error) == output
    assert len(sent) == 1


@pytest.mark.parametrize(
    "replies",
    [
        {f"dir {ROLLBACK}": Reply("% Invalid input detected", True)},
        {f"configure replace {ROLLBACK} force": Reply("% Invalid input detected", True)},
        {f"configure replace {ROLLBACK} force": "Rollback failed"},
    ],
)
def test_rollback_failure_raises(ios, replies):
    with pytest.raises(DeviceRejected):
        drive(ios.rollback(), replies)


def test_save_startup(ios):
    _, sent = drive(ios.save_startup())

    assert commands(sent) == [(SAVE, PRIV)]
    assert sent[0].prompt_pattern == r"Destination filename"


@pytest.mark.parametrize(
    ("source", "candidate", "command"),
    [
        ("running", None, "show running-config"),
        ("startup", None, "show startup-config"),
        ("candidate", loaded(), f"more {CAND}"),
    ],
)
def test_read_config(ios, source, candidate, command):
    config, sent = drive(ios.read_config(source, candidate), {command: "hostname r1"})

    assert commands(sent) == [(command, PRIV)]
    assert config == "hostname r1"


@pytest.mark.parametrize(
    "reply",
    [Reply("% Invalid input", True), Reply("%Error opening flash:x (No such file)", False)],
)
def test_read_config_failure_raises(ios, reply):
    with pytest.raises(DeviceRejected):
        drive(ios.read_config("candidate", loaded()), default=reply)


@pytest.mark.parametrize(
    ("revert_in", "allowed"),
    [(60, True), (300, True), (7200, True), (59, False), (90, False), (7260, False), (0, False)],
)
def test_revert_in_problem(ios, revert_in, allowed):
    problem = ios.revert_in_problem(revert_in, True)

    if allowed:
        assert problem is None
    else:
        assert problem == "IOS-XE revert timers are whole minutes from 1 to 120"


def test_clean_removes_header_and_blank_lines(ios):
    config = (
        "Building configuration...\n"
        "\n"
        "Current configuration : 1234 bytes\n"
        "!\n"
        "! Last configuration change at 10:00:00 UTC Fri Dec 4 2026\n"
        "!\n"
        "version 17.9\n"
        "hostname r1\n"
        "\n"
        "end\n"
    )

    assert ios.clean(config) == "version 17.9\nhostname r1\nend"


def test_message_problem_is_none_because_the_rules_refuse_every_message():
    assert PLATFORMS["cisco_iosxe"].message_problem("CHG-1") is None


def test_long_commands_use_the_long_timeout(ios):
    _, replace = drive(ios.commit(loaded(replace=True), None, None, True), {REPLACE: "Done"})
    _, merge = drive(ios.commit(loaded(), None, None, False))
    _, restore = drive_until_error(
        ios.commit(loaded(), None, None, False), {COPY_MERGE: Reply("% Error", True)}
    )
    _, rollback = drive(ios.rollback(), {f"configure replace {ROLLBACK} force": "Done"})
    sent = [*replace, *merge, *restore, *rollback]

    long = {s.input_ for s in sent if s.timeout_ns == LONG_TIMEOUT_NS}
    assert long == {REPLACE, COPY_MERGE, SAVE, f"configure replace {ROLLBACK} force"}
    assert all(s.timeout_ns is None for s in sent if s.input_ not in long)
