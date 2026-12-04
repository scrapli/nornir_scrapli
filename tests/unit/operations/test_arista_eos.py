import json

import pytest

from nornir_scrapli.operations._io import LONG_TIMEOUT_NS, Reply
from nornir_scrapli.operations.platforms import PLATFORMS, arista_eos
from nornir_scrapli.operations.platforms.arista_eos import AristaEos, new_session_name
from nornir_scrapli.operations.platforms.base import (
    DeviceRejected,
    PendingCommit,
    RollbackUnavailable,
)
from nornir_scrapli.operations.state import Candidate

from .scripted import drive, drive_until_error

SESSION = "nornir_scrapli_0123abcd"
ROLLBACK = "flash:nornir_scrapli_rollback.cfg"
PRIV = "privileged_exec"


@pytest.fixture
def eos():
    return AristaEos()


@pytest.fixture
def fixed_session(monkeypatch):
    monkeypatch.setattr(arista_eos, "new_session_name", lambda: SESSION)


def loaded(replace=False, config="hostname r2\n"):
    return Candidate(config=config, replace=replace, session=SESSION)


def commands(sent):
    return [(s.input_, s.mode) for s in sent]


def test_platform_is_registered_with_its_attributes():
    eos = PLATFORMS["arista_eos"]
    assert isinstance(eos, AristaEos)
    assert eos.name == "arista_eos"
    assert eos.has_startup is True
    assert eos.supports_message is False


def test_new_session_name_is_prefixed_and_unique():
    first, second = new_session_name(), new_session_name()
    assert first.startswith("nornir_scrapli_")
    assert len(first) == len("nornir_scrapli_") + 8
    assert first != second


def test_load_merge_opens_session_sends_lines_and_ends(eos, fixed_session):
    candidate = Candidate(
        config="hostname r2\n\ninterface Ethernet1\n   description x\n", replace=False
    )

    _, sent = drive(eos.load(candidate))

    assert commands(sent) == [
        (f"configure session {SESSION}", PRIV),
        ("hostname r2", PRIV),
        ("interface Ethernet1", PRIV),
        ("   description x", PRIV),
        ("end", PRIV),
    ]
    assert candidate.session == SESSION


def test_load_replace_starts_from_clean_config(eos, fixed_session):
    candidate = Candidate(config="hostname r2", replace=True)

    _, sent = drive(eos.load(candidate))

    assert commands(sent) == [
        (f"configure session {SESSION}", PRIV),
        ("rollback clean-config", PRIV),
        ("hostname r2", PRIV),
        ("end", PRIV),
    ]


def test_load_does_not_send_end_lines_of_the_configuration(eos, fixed_session):
    candidate = Candidate(config="hostname r2\nend\n", replace=True)

    _, sent = drive(eos.load(candidate))

    assert [s.input_ for s in sent] == [
        f"configure session {SESSION}",
        "rollback clean-config",
        "hostname r2",
        "end",
    ]


def test_session_failure_sends_no_line(eos, fixed_session):
    # Review Focus 5: a line sent after a failed `configure session` would reach the
    # running configuration, so nothing else may be sent.
    candidate = Candidate(config="hostname r2", replace=True)
    replies = {f"configure session {SESSION}": Reply("% Invalid input", True)}

    error, sent = drive_until_error(eos.load(candidate), replies)

    assert isinstance(error, DeviceRejected)
    assert error.device_output == "% Invalid input"
    assert [s.input_ for s in sent] == [f"configure session {SESSION}"]
    assert candidate.session is None


def test_session_error_text_without_failure_flag_sends_no_line(eos, fixed_session):
    candidate = Candidate(config="hostname r2", replace=False)
    message = "% Maximum number of pending sessions has been reached"

    error, sent = drive_until_error(eos.load(candidate), {f"configure session {SESSION}": message})

    assert isinstance(error, DeviceRejected)
    assert error.device_output == message
    assert [s.input_ for s in sent] == [f"configure session {SESSION}"]


def test_load_line_failure_aborts_session(eos, fixed_session):
    candidate = Candidate(config="hostname r2\nbad line\nhostname r3", replace=False)
    replies = {"bad line": Reply("% Invalid input (at token 0: 'bad')", True)}

    error, sent = drive_until_error(eos.load(candidate), replies)

    assert isinstance(error, DeviceRejected)
    assert error.device_output == "% Invalid input (at token 0: 'bad')"
    assert commands(sent) == [
        (f"configure session {SESSION}", PRIV),
        ("hostname r2", PRIV),
        ("bad line", PRIV),
        # `abort` leaves the session from inside it; the exec command then removes the
        # session in case `abort` was not read inside the session.
        ("abort", PRIV),
        (f"configure session {SESSION} abort", PRIV),
    ]
    assert candidate.session is None


def test_load_clean_config_failure_aborts_session(eos, fixed_session):
    candidate = Candidate(config="hostname r2", replace=True)
    replies = {"rollback clean-config": Reply("% Error", True)}

    error, sent = drive_until_error(eos.load(candidate), replies)

    assert isinstance(error, DeviceRejected)
    assert [s.input_ for s in sent] == [
        f"configure session {SESSION}",
        "rollback clean-config",
        "abort",
        f"configure session {SESSION} abort",
    ]


def test_load_transport_error_aborts_session_and_reraises(eos, fixed_session):
    candidate = Candidate(config="hostname r2", replace=False)
    steps = eos.load(candidate)
    next(steps)
    steps.send(Reply("", False))  # session entered; "hostname r2" is now waiting

    cleanup = steps.throw(TimeoutError("timed out"))

    assert (cleanup.input_, cleanup.mode) == ("abort", PRIV)
    cleanup = steps.send(Reply("", False))
    assert (cleanup.input_, cleanup.mode) == (f"configure session {SESSION} abort", PRIV)
    with pytest.raises(TimeoutError):
        steps.send(Reply("", False))


def test_load_cleanup_replies_are_ignored(eos, fixed_session):
    candidate = Candidate(config="bad line", replace=False)
    replies = {
        "bad line": Reply("% Invalid input", True),
        "abort": Reply("% Error", True),
        f"configure session {SESSION} abort": Reply("% Error", True),
    }

    error, _ = drive_until_error(eos.load(candidate), replies)

    assert error.device_output == "% Invalid input"


def test_diff_shows_named_session_diffs(eos):
    diff = "--- system:/running-config\n+++ session:/x\n+hostname r2"

    (device_diff, changed), sent = drive(
        eos.diff(loaded()), {f"show session-config named {SESSION} diffs": diff}
    )

    assert commands(sent) == [(f"show session-config named {SESSION} diffs", PRIV)]
    assert device_diff == diff
    assert changed is True


def test_diff_blank_output_is_no_change(eos):
    (_, changed), _ = drive(eos.diff(loaded()), default=Reply("\n", False))

    assert changed is False


def test_diff_failure_raises(eos):
    with pytest.raises(DeviceRejected):
        drive(eos.diff(loaded()), default=Reply("% Error", True))


def test_discard_aborts_session(eos):
    _, sent = drive(eos.discard(loaded()))

    assert commands(sent) == [(f"configure session {SESSION} abort", PRIV)]


def test_discard_failure_raises(eos):
    with pytest.raises(DeviceRejected):
        drive(eos.discard(loaded()), default=Reply("% Error", True))


def test_commit_saves_rollback_file_commits_and_saves_startup(eos):
    _, sent = drive(eos.commit(loaded(), None, None, True))

    assert commands(sent) == [
        (f"copy running-config {ROLLBACK}", PRIV),
        (f"configure session {SESSION} commit", PRIV),
        ("copy running-config startup-config", PRIV),
    ]


def test_commit_without_save(eos):
    _, sent = drive(eos.commit(loaded(), None, None, False))

    assert [s.input_ for s in sent] == [
        f"copy running-config {ROLLBACK}",
        f"configure session {SESSION} commit",
    ]


@pytest.mark.parametrize(
    ("revert_in", "timer"), [(90, "00:01:30"), (3600, "01:00:00"), (86399, "23:59:59")]
)
def test_commit_with_revert_in_sets_commit_timer(eos, revert_in, timer):
    _, sent = drive(eos.commit(loaded(), None, revert_in, False))

    assert commands(sent) == [
        (f"copy running-config {ROLLBACK}", PRIV),
        (f"configure session {SESSION} commit timer {timer}", PRIV),
    ]


def test_commit_failure_aborts_session_and_raises(eos):
    replies = {f"configure session {SESSION} commit": Reply("% Cannot commit", True)}

    error, sent = drive_until_error(eos.commit(loaded(), None, None, True), replies)

    assert isinstance(error, DeviceRejected)
    assert error.device_output == "% Cannot commit"
    assert [s.input_ for s in sent] == [
        f"copy running-config {ROLLBACK}",
        f"configure session {SESSION} commit",
        f"configure session {SESSION} abort",
    ]


def test_commit_rollback_file_failure_aborts_session_and_raises(eos):
    replies = {f"copy running-config {ROLLBACK}": Reply("% Error copying", True)}

    error, sent = drive_until_error(eos.commit(loaded(), None, None, True), replies)

    assert isinstance(error, DeviceRejected)
    assert [s.input_ for s in sent] == [
        f"copy running-config {ROLLBACK}",
        f"configure session {SESSION} abort",
    ]


def test_commit_save_failure_raises(eos):
    with pytest.raises(DeviceRejected):
        drive(
            eos.commit(loaded(), None, None, True),
            {"copy running-config startup-config": Reply("% Error", True)},
        )


def sessions_json(**sessions):
    return json.dumps({"sessions": sessions, "maxSavedSessions": 1, "maxOpenSessions": 5})


def test_pending_commit_finds_session_with_commit_timer(eos):
    output = sessions_json(
        other={"state": "pending", "commitBy": 0},
        waiting={"state": "pendingCommitTimer", "commitBy": 1234.5},
    )

    pending, sent = drive(
        eos.pending_commit(None), {"show configuration sessions detail | json": output}
    )

    assert commands(sent) == [("show configuration sessions detail | json", PRIV)]
    assert pending == PendingCommit(session="waiting")


def test_pending_commit_reads_eos_4_32_commit_timer_session_name(eos):
    output = json.dumps({"sessions": {}, "commitTimerSessionName": "waiting"})

    pending, _ = drive(eos.pending_commit(None), default=Reply(output, False))

    assert pending == PendingCommit(session="waiting")


@pytest.mark.parametrize(
    "output",
    [
        sessions_json(),
        sessions_json(done={"state": "completed"}, open={"state": "pending"}),
        json.dumps({"sessions": {}, "commitTimerSessionName": ""}),
    ],
)
def test_pending_commit_none(eos, output):
    pending, _ = drive(eos.pending_commit(loaded()), default=Reply(output, False))

    assert pending is None


@pytest.mark.parametrize(
    "reply",
    [
        Reply("% Error", True),
        Reply("not json", False),
        Reply("", False),
        Reply("  \n", False),
        Reply('{"sessions": {"s1": {"state": null}}}', False),
        Reply('{"sessions": []}', False),
    ],
    ids=["failed", "not-json", "blank", "whitespace", "state-null", "sessions-list"],
)
def test_pending_commit_unreadable_output_raises(eos, reply):
    with pytest.raises(DeviceRejected):
        drive(eos.pending_commit(None), default=reply)


def test_confirm_commits_waiting_session(eos):
    _, sent = drive(eos.confirm(PendingCommit(session="waiting")))

    assert commands(sent) == [("configure session waiting commit", PRIV)]


def test_cancel_pending_aborts_waiting_session(eos):
    _, sent = drive(eos.cancel_pending(PendingCommit(session="waiting")))

    assert commands(sent) == [("configure session waiting abort", PRIV)]


@pytest.mark.parametrize("method", ["confirm", "cancel_pending"])
def test_confirm_and_cancel_failure_raises(eos, method):
    with pytest.raises(DeviceRejected):
        drive(getattr(eos, method)(PendingCommit(session="waiting")), default=Reply("% E", True))


def test_rollback_replaces_with_rollback_file(eos):
    _, sent = drive(eos.rollback())

    assert commands(sent) == [
        (f"dir {ROLLBACK}", PRIV),
        (f"configure replace {ROLLBACK}", PRIV),
    ]


def test_rollback_without_file_is_unavailable(eos):
    output = (
        "% Error listing directory flash:/nornir_scrapli_rollback.cfg (No such file or directory)"
    )

    error, sent = drive_until_error(eos.rollback(), {f"dir {ROLLBACK}": Reply(output, True)})

    assert isinstance(error, RollbackUnavailable)
    assert str(error) == output
    assert [s.input_ for s in sent] == [f"dir {ROLLBACK}"]


@pytest.mark.parametrize("command", [f"dir {ROLLBACK}", f"configure replace {ROLLBACK}"])
def test_rollback_failure_raises(eos, command):
    with pytest.raises(DeviceRejected):
        drive(eos.rollback(), {command: Reply("% Error", True)})


def test_save_startup(eos):
    _, sent = drive(eos.save_startup())

    assert commands(sent) == [("copy running-config startup-config", PRIV)]


@pytest.mark.parametrize(
    ("source", "candidate", "command"),
    [
        ("running", None, "show running-config"),
        ("startup", None, "show startup-config"),
        ("running", loaded(), "show running-config"),
        ("candidate", loaded(), f"show session-config named {SESSION}"),
    ],
)
def test_read_config(eos, source, candidate, command):
    config, sent = drive(eos.read_config(source, candidate), {command: "hostname r1"})

    assert commands(sent) == [(command, PRIV)]
    assert config == "hostname r1"


def test_read_config_failure_raises(eos):
    with pytest.raises(DeviceRejected):
        drive(eos.read_config("running", None), default=Reply("% Error", True))


@pytest.mark.parametrize(("revert_in", "allowed"), [(1, True), (86399, True), (86400, False)])
def test_revert_in_problem(eos, revert_in, allowed):
    problem = eos.revert_in_problem(revert_in, False)

    if allowed:
        assert problem is None
    else:
        assert problem == "EOS commit timers are set as hh:mm:ss, below 24 hours"


def test_clean_removes_global_comments_and_blank_lines(eos):
    config = (
        "! Command: show running-config\n"
        "! device: r1 (vEOS, EOS-4.30)\n"
        "!\n"
        "hostname r1\n"
        "\n"
        "interface Ethernet1\n"
        "   ! interface comment\n"
        "   description x\n"
        "!\n"
        "end\n"
    )

    assert eos.clean(config) == (
        "!\nhostname r1\ninterface Ethernet1\n   ! interface comment\n   description x\n!\nend"
    )


def test_message_problem_is_none_because_the_rules_refuse_every_message():
    assert PLATFORMS["arista_eos"].message_problem("CHG-1") is None


def test_long_commands_use_the_long_timeout(eos):
    _, commit = drive(eos.commit(loaded(), None, None, True))
    _, timer = drive(eos.commit(loaded(), None, 90, False))
    _, confirm = drive(eos.confirm(PendingCommit(session=SESSION)))
    _, rollback = drive(eos.rollback())
    sent = [*commit, *timer, *confirm, *rollback]

    long = {s.input_ for s in sent if s.timeout_ns == LONG_TIMEOUT_NS}
    assert long == {
        f"configure session {SESSION} commit",
        f"configure session {SESSION} commit timer 00:01:30",
        "copy running-config startup-config",
        f"configure replace {ROLLBACK}",
    }
    assert all(s.timeout_ns is None for s in sent if s.input_ not in long)
