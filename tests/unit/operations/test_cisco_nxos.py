import pytest

from nornir_scrapli.operations._io import LONG_TIMEOUT_NS, Reply
from nornir_scrapli.operations.platforms import PLATFORMS
from nornir_scrapli.operations.platforms.base import DeviceRejected, RollbackUnavailable
from nornir_scrapli.operations.platforms.cisco_nxos import CiscoNxos
from nornir_scrapli.operations.state import Candidate

from .scripted import drive, drive_until_error

CAND = "bootflash:nornir_scrapli_candidate.cfg"
TCL_CAND = "/bootflash/nornir_scrapli_candidate.cfg"
ROLLBACK = "bootflash:nornir_scrapli_rollback.cfg"
PRIV = "privileged_exec"
TCL = "tclsh"
OPEN = f'set f [open "{TCL_CAND}" w]'
DONT_ASK = "terminal dont-ask"
DELETE = f"delete {CAND} no-prompt"
DELETE_ROLLBACK = f"delete {ROLLBACK} no-prompt"
CHECKPOINT = f"checkpoint file {ROLLBACK}"
REPLACE = f"rollback running-config file {CAND}"
RESTORE = f"rollback running-config file {ROLLBACK}"
MERGE = f"copy {CAND} running-config"
SAVE = "copy running-config startup-config"
DIFF = f"show diff rollback-patch running-config file {CAND}"
ROLLBACK_DONE = "Rollback completed successfully."
COPY_DONE = "Copy complete, now saving to disk (please wait)...\nCopy complete."
# scrapli_cfg integration session recorded on NX-OS 9.2(4)
NOT_A_CHECKPOINT = (
    "ERROR: Rollback patch computation failed due to the following reason(s)\n"
    "The checkpoint file was not created using checkpoint CLI"
)
REPLIES = {
    CHECKPOINT: ".Done",
    REPLACE: ROLLBACK_DONE,
    RESTORE: ROLLBACK_DONE,
    MERGE: "Copy complete.",
    SAVE: COPY_DONE,
}


@pytest.fixture
def nxos():
    return CiscoNxos()


def loaded(replace=False, config="hostname r2\n"):
    return Candidate(config=config, replace=replace)


def commands(sent):
    return [(s.input_, s.mode) for s in sent]


def test_platform_is_registered_with_its_attributes():
    nxos = PLATFORMS["cisco_nxos"]
    assert isinstance(nxos, CiscoNxos)
    assert nxos.name == "cisco_nxos"
    assert nxos.has_startup is True
    assert nxos.supports_message is False


@pytest.mark.parametrize("replace", [True, False])
def test_revert_in_problem_always_returns_the_reason(nxos, replace):
    assert nxos.revert_in_problem(60, replace) == "NX-OS has no commit that waits for confirmation"


# load


def test_load_writes_candidate_file_through_tcl_then_sends_tclquit(nxos):
    _, sent = drive(nxos.load(loaded(config="hostname r2\ninterface Ethernet1/1\n")))

    assert commands(sent) == [
        (OPEN, TCL),
        ('puts $f "hostname r2"', TCL),
        ('puts $f "interface Ethernet1/1"', TCL),
        ("close $f", TCL),
        # scrapli matches `host-tcl#` as privileged_exec, so it never sends `tclquit` itself.
        ("tclquit", ""),
    ]


@pytest.mark.parametrize("output", ["", "Exiting Tcl", "\nExiting Tcl\n"])
def test_load_accepts_the_tclquit_reply_of_the_exec_prompt(nxos, output):
    _, sent = drive(nxos.load(loaded()), {"tclquit": output})

    assert sent[-1].input_ == "tclquit"


@pytest.mark.parametrize(
    "reply",
    [
        Reply("% Invalid command at '^' marker.", True),
        Reply('invalid command name "tclquit"', False),
    ],
    ids=["failed", "unexpected-output"],
)
def test_load_tclquit_failure_deletes_candidate_and_raises(nxos, reply):
    error, sent = drive_until_error(nxos.load(loaded()), {"tclquit": reply})

    assert isinstance(error, DeviceRejected)
    assert error.device_output == reply.text
    assert commands(sent)[-3:] == [("tclquit", ""), (DONT_ASK, PRIV), (DELETE, PRIV)]


def test_load_failure_leaves_tcl_deletes_candidate_and_raises(nxos):
    replies = {'puts $f "hostname r2"': Reply("% Invalid command at '^' marker.", True)}

    error, sent = drive_until_error(nxos.load(loaded()), replies)

    assert isinstance(error, DeviceRejected)
    assert error.device_output == "% Invalid command at '^' marker."
    assert commands(sent) == [
        (OPEN, TCL),
        ('puts $f "hostname r2"', TCL),
        ("close $f", TCL),
        ("tclquit", ""),
        (DONT_ASK, PRIV),
        (DELETE, PRIV),
    ]


def test_load_cleanup_replies_are_ignored(nxos):
    replies = {
        OPEN: Reply("couldn't open", False),
        "tclquit": Reply("% Invalid command", True),
        DONT_ASK: Reply("% Invalid command", True),
        DELETE: Reply("% Invalid command", True),
    }

    error, _ = drive_until_error(nxos.load(loaded()), replies)

    assert error.device_output == "couldn't open"


def test_load_transport_error_leaves_tcl_deletes_candidate_and_reraises(nxos):
    steps = nxos.load(loaded())
    next(steps)
    steps.send(Reply("file3", False))  # opened; the first puts is waiting

    close = steps.throw(TimeoutError("timed out"))
    tclquit = steps.send(Reply("", False))
    dont_ask = steps.send(Reply("", False))
    delete = steps.send(Reply("", False))

    assert [s.input_ for s in (close, tclquit, dont_ask, delete)] == [
        "close $f",
        "tclquit",
        DONT_ASK,
        DELETE,
    ]
    with pytest.raises(TimeoutError):
        steps.send(Reply("", False))


# diff


def test_diff_replace_shows_rollback_patch(nxos):
    output = (
        "Collecting Running-Config\n#Generating Rollback Patch\n!!\n"
        "interface Ethernet1/1\n  no description old\nexit"
    )

    (device_diff, changed), sent = drive(nxos.diff(loaded(replace=True)), {DIFF: output})

    assert commands(sent) == [(DIFF, PRIV)]
    assert device_diff == output
    assert changed is True


@pytest.mark.parametrize(
    "output",
    [
        "",
        "#Generating Rollback Patch\n!!\n\n",
        "Collecting Running-Config\n#Generating Rollback Patch\nRollback Patch is Empty",
    ],
    ids=["blank", "comments", "empty-patch"],
)
def test_diff_replace_without_command_lines_is_no_change(nxos, output):
    (_, changed), _ = drive(nxos.diff(loaded(replace=True)), {DIFF: output})

    assert changed is False


@pytest.mark.parametrize(
    "reply",
    [
        Reply("% Invalid command at '^' marker.", True),
        Reply(NOT_A_CHECKPOINT, False),
        Reply("% Permission denied", False),
    ],
    ids=["failed", "error", "percent"],
)
def test_diff_replace_failure_raises(nxos, reply):
    with pytest.raises(DeviceRejected):
        drive(nxos.diff(loaded(replace=True)), {DIFF: reply})


def test_merge_diff_lists_lines_missing_from_running(nxos):
    running = (
        "!Command: show running-config\n!Time: Fri Dec  4 10:00:00 2026\n\n"
        "version 9.3(8)\nhostname r1\ninterface Ethernet1/1\n  description uplink\n"
    )
    config = (
        "!#checkpoint line\nhostname r2\n! comment\n\ninterface Ethernet1/1\n"
        "  description uplink\n  mtu 9216\n"
    )

    (device_diff, changed), sent = drive(
        nxos.diff(loaded(config=config)), {"show running-config": running}
    )

    assert commands(sent) == [("show running-config", PRIV)]
    assert device_diff == "hostname r2\nmtu 9216"
    assert changed is True


def test_merge_diff_compares_each_line_with_its_parent_lines(nxos):
    # `mtu 9216` is in running under another interface only, so it is missing under
    # `interface Ethernet1/5`.
    running = "interface Ethernet1/1\n  mtu 9216\ninterface Ethernet1/5\n  description edge\n"
    config = "interface Ethernet1/5\n  mtu 9216\n"

    (device_diff, changed), _ = drive(
        nxos.diff(loaded(config=config)), {"show running-config": running}
    )

    assert device_diff == "mtu 9216"
    assert changed is True


def test_merge_diff_without_missing_lines_is_no_change(nxos):
    running = "hostname r1\ninterface Ethernet1/1\n  mtu 9216\n"

    (device_diff, changed), _ = drive(
        nxos.diff(loaded(config="interface Ethernet1/1\n mtu 9216\n")),
        {"show running-config": running},
    )

    assert (device_diff, changed) == ("", False)


def test_merge_diff_running_read_failure_raises(nxos):
    with pytest.raises(DeviceRejected):
        drive(nxos.diff(loaded()), {"show running-config": Reply("% Permission denied", False)})


# discard


def test_discard_deletes_candidate_file(nxos):
    _, sent = drive(nxos.discard(loaded()))

    assert commands(sent) == [(DONT_ASK, PRIV), (DELETE, PRIV)]


@pytest.mark.parametrize(
    "replies",
    [
        {DELETE: Reply("% Invalid command", True)},
        {DELETE: "% No such file or directory"},
        {DONT_ASK: Reply("% Invalid command", True)},
    ],
    ids=["delete-failed", "delete-percent", "dont-ask-failed"],
)
def test_discard_failure_raises(nxos, replies):
    with pytest.raises(DeviceRejected):
        drive(nxos.discard(loaded()), replies)


# commit


def test_commit_replace_saves_checkpoint_replaces_deletes_and_saves(nxos):
    _, sent = drive(nxos.commit(loaded(replace=True), None, None, True), REPLIES)

    assert commands(sent) == [
        (DONT_ASK, PRIV),
        (DELETE_ROLLBACK, PRIV),
        (CHECKPOINT, PRIV),
        (REPLACE, PRIV),
        (DELETE, PRIV),
        (SAVE, PRIV),
    ]


def test_commit_merge_copies_candidate_to_running(nxos):
    _, sent = drive(nxos.commit(loaded(), None, None, False), REPLIES)

    assert commands(sent) == [
        (DONT_ASK, PRIV),
        (DELETE_ROLLBACK, PRIV),
        (CHECKPOINT, PRIV),
        (MERGE, PRIV),
        (DELETE, PRIV),
    ]


def test_commit_rollback_file_delete_reply_is_ignored(nxos):
    # A first commit finds no rollback file, so the delete fails and the commit goes on.
    replies = {**REPLIES, DELETE_ROLLBACK: "% No such file or directory"}

    _, sent = drive(nxos.commit(loaded(), None, None, False), replies)

    assert [s.input_ for s in sent] == [DONT_ASK, DELETE_ROLLBACK, CHECKPOINT, MERGE, DELETE]


@pytest.mark.parametrize(
    "replies",
    [
        {DONT_ASK: Reply("% Invalid command", True)},
        {CHECKPOINT: Reply("% Invalid command", True)},
        {CHECKPOINT: "ERROR: checkpoint failed"},
    ],
    ids=["dont-ask", "checkpoint-failed", "checkpoint-error"],
)
def test_commit_failure_before_applying_deletes_candidate_only(nxos, replies):
    error, sent = drive_until_error(nxos.commit(loaded(), None, None, True), {**REPLIES, **replies})

    assert isinstance(error, DeviceRejected)
    assert RESTORE not in [s.input_ for s in sent]
    assert sent[-1].input_ == DELETE


@pytest.mark.parametrize(
    ("replace", "command", "reply"),
    [
        (False, MERGE, Reply("% Invalid command at '^' marker.", True)),
        (False, MERGE, Reply("ERROR: Unable to apply line", False)),
        (False, MERGE, Reply("", False)),
        (False, MERGE, Reply("Syntax error while parsing 'foo'", False)),
        (True, REPLACE, Reply(NOT_A_CHECKPOINT, False)),
        (True, REPLACE, Reply("Rollback failed.", False)),
        (True, REPLACE, Reply("", False)),
    ],
    ids=["merge-failed", "merge-error", "merge-silent", "merge-unflagged", "replace-error", "replace-failed", "replace-silent"],
)  # fmt: skip
def test_commit_failure_restores_checkpoint_deletes_candidate_and_raises(
    nxos, replace, command, reply
):
    replies = {**REPLIES, command: reply}

    error, sent = drive_until_error(nxos.commit(loaded(replace), None, None, True), replies)

    assert isinstance(error, DeviceRejected)
    assert error.device_output == reply.text
    assert commands(sent) == [
        (DONT_ASK, PRIV),
        (DELETE_ROLLBACK, PRIV),
        (CHECKPOINT, PRIV),
        (command, PRIV),
        (RESTORE, PRIV),
        (DELETE, PRIV),
    ]


def test_commit_cleanup_replies_are_ignored(nxos):
    replies = {
        **REPLIES,
        MERGE: Reply("% Invalid command", True),
        RESTORE: Reply("% Error", True),
        DELETE: Reply("% Error", True),
    }

    error, _ = drive_until_error(nxos.commit(loaded(), None, None, True), replies)

    assert error.device_output == "% Invalid command"


def test_commit_delete_reply_after_success_is_ignored(nxos):
    _, sent = drive(nxos.commit(loaded(), None, None, True), {**REPLIES, DELETE: "% Error"})

    assert sent[-1].input_ == SAVE


@pytest.mark.parametrize("reply", [Reply("% Error", True), Reply("", False)])
def test_commit_save_failure_raises(nxos, reply):
    with pytest.raises(DeviceRejected):
        drive(nxos.commit(loaded(), None, None, True), {**REPLIES, SAVE: reply})


# pending commit


@pytest.mark.parametrize("candidate", [None, loaded()])
def test_pending_commit_is_always_none_without_a_command(nxos, candidate):
    pending, sent = drive(nxos.pending_commit(candidate))

    assert pending is None
    assert sent == []


# rollback


def test_rollback_replaces_running_with_checkpoint(nxos):
    listing = "      15568    Dec 04 10:00:00 2026  nornir_scrapli_rollback.cfg"

    _, sent = drive(nxos.rollback(), {**REPLIES, f"dir {ROLLBACK}": listing})

    assert commands(sent) == [(DONT_ASK, PRIV), (f"dir {ROLLBACK}", PRIV), (RESTORE, PRIV)]


def test_rollback_without_file_is_unavailable(nxos):
    output = "No such file or directory"

    error, sent = drive_until_error(nxos.rollback(), {f"dir {ROLLBACK}": output})

    assert isinstance(error, RollbackUnavailable)
    assert str(error) == output
    assert [s.input_ for s in sent] == [DONT_ASK, f"dir {ROLLBACK}"]


@pytest.mark.parametrize(
    "replies",
    [
        {f"dir {ROLLBACK}": Reply("% Invalid command", True)},
        {RESTORE: Reply("% Invalid command", True)},
        {RESTORE: "Rollback failed."},
        {RESTORE: NOT_A_CHECKPOINT},
    ],
    ids=["dir", "restore-failed", "restore-text", "restore-error"],
)
def test_rollback_failure_raises(nxos, replies):
    with pytest.raises(DeviceRejected):
        drive(nxos.rollback(), {**REPLIES, **replies})


# save_startup


def test_save_startup(nxos):
    _, sent = drive(nxos.save_startup(), REPLIES)

    assert commands(sent) == [(DONT_ASK, PRIV), (SAVE, PRIV)]


# read_config


@pytest.mark.parametrize(
    ("source", "candidate", "command"),
    [
        ("running", None, "show running-config"),
        ("startup", None, "show startup-config"),
        ("candidate", loaded(), f"show file {CAND}"),
    ],
)
def test_read_config(nxos, source, candidate, command):
    config, sent = drive(nxos.read_config(source, candidate), {command: "hostname r1"})

    assert commands(sent) == [(command, PRIV)]
    assert config == "hostname r1"


@pytest.mark.parametrize(
    "reply",
    [
        Reply("% Invalid command", True),
        Reply("% Permission denied", False),
        Reply("/bootflash/nornir_scrapli_candidate.cfg: No such file or directory", False),
    ],
    ids=["failed", "percent", "missing"],
)
def test_read_config_failure_raises(nxos, reply):
    with pytest.raises(DeviceRejected):
        drive(nxos.read_config("candidate", loaded()), default=reply)


def test_read_config_without_candidate_raises(nxos):
    with pytest.raises(ValueError):
        drive(nxos.read_config("candidate", None))


# clean


def test_clean_removes_header_checkpoint_and_blank_lines(nxos):
    # scrapli_cfg tests/unit/platform/core/cisco_nxos: test_clean_config
    config = (
        "!Command: show running-config\n"
        "!Running configuration last done at: Sat Mar  6 15:58:28 2021\n"
        "!Time: Sat Mar  6 22:27:03 2021\n"
        "!#feature ssh\n"
        "!#ssh key rsa 1024\n"
        "version 9.2(4) Bios:version"
    )

    assert nxos.clean(config) == "version 9.2(4) Bios:version"


def test_message_problem_is_none_because_the_rules_refuse_every_message():
    assert PLATFORMS["cisco_nxos"].message_problem("CHG-1") is None


def test_long_commands_use_the_long_timeout(nxos):
    _, replace = drive(nxos.commit(loaded(replace=True), None, None, True), REPLIES)
    _, merge = drive(nxos.commit(loaded(), None, None, False), REPLIES)
    _, restore = drive_until_error(
        nxos.commit(loaded(), None, None, False), {**REPLIES, MERGE: Reply("% Error", True)}
    )
    _, rollback = drive(nxos.rollback(), REPLIES)
    _, save = drive(nxos.save_startup(), REPLIES)
    sent = [*replace, *merge, *restore, *rollback, *save]

    long = {s.input_ for s in sent if s.timeout_ns == LONG_TIMEOUT_NS}
    assert long == {CHECKPOINT, REPLACE, MERGE, RESTORE, SAVE}
    assert all(s.timeout_ns is None for s in sent if s.input_ not in long)
