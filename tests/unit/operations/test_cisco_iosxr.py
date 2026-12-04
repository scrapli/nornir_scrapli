import pytest

from nornir_scrapli.operations._io import LONG_TIMEOUT_NS, EnterMode, Reply
from nornir_scrapli.operations.platforms import PLATFORMS
from nornir_scrapli.operations.platforms.base import DeviceRejected, PendingCommit
from nornir_scrapli.operations.platforms.cisco_iosxr import CiscoIosxr
from nornir_scrapli.operations.state import Candidate

from .scripted import drive, drive_until_error

CONF = "configuration"
PRIV = "privileged_exec"
ENTER = "configure terminal"
FAILED_TEXT = (
    "% Failed to commit one or more configuration items during a pseudo-atomic operation. "
    "All changes made have been reverted. "
    "Please issue 'show configuration failed [inheritance]' from this session to view the "
    "errors"
)
SHOW_FAILED = "show configuration failed"
# `rollback configuration last 2` sample output of the CRS 5.3 command reference, for 1 commit.
# `Loading Rollback Changes.`, `Committing.` and the last line were checked on the page; the
# other lines are not verified.
ROLLBACK_DONE = (
    "Loading Rollback Changes.\n"
    "Loaded Rollback Changes in 1 sec\n"
    "Committing.\n"
    "1 items committed in 1 sec (0)items/sec\n"
    "Updating.\n"
    "Updated Commit database in 1 sec\n"
    "Configuration successfully rolled back 1 commits."
)
# Marked lines as in the "Modifying a policy-map" example of `show commit changes diff`
# (CRS 5.3 command reference); the other lines are not quoted from it.
POLICY_MAP_DIFF = (
    "Building configuration...\n"
    "    policy-map pshow\n"
    "-     class c1\n"
    "-       police rate 100 kbps\n"
    "       !\n"
    "      class c2\n"
    "   <-  police rate 100 kbps\n"
    "   +>  police rate 200 kbps\n"
    "    +  set precedence 1\n"
    "       !\n"
    "end"
)
MODIFIED_ONLY_DIFF = (
    "Building configuration...\n"
    "    policy-map pshow\n"
    "      class c2\n"
    "   <-  police rate 100 kbps\n"
    "   +>  police rate 200 kbps\n"
    "end"
)
FAILED_DETAIL = (
    "!! SEMANTIC ERRORS: This configuration was rejected by\n!! the system due to semantic errors."
)


@pytest.fixture
def xr():
    return CiscoIosxr()


def loaded(replace=False, config="hostname r2\n"):
    return Candidate(config=config, replace=replace)


# How `commands` shows an `EnterMode` step, which sends no command of its own.
ENTER_MODE = "<enter mode>"


def commands(sent):
    return [(ENTER_MODE if isinstance(s, EnterMode) else s.input_, s.mode) for s in sent]


def test_platform_is_registered_with_its_attributes():
    xr = PLATFORMS["cisco_iosxr"]
    assert isinstance(xr, CiscoIosxr)
    assert xr.name == "cisco_iosxr"
    assert xr.has_startup is False
    assert xr.supports_message is True


# load


def test_load_enters_configuration_and_sends_each_line(xr):
    config = "hostname r2\n\ninterface Loopback0\n description test\n!\nend\n"

    _, sent = drive(xr.load(loaded(config=config)))

    assert commands(sent) == [
        (ENTER, PRIV),
        ("hostname r2", CONF),
        ("interface Loopback0", CONF),
        (" description test", CONF),
        ("!", CONF),
    ]


@pytest.mark.parametrize("line", ["commit", "commit replace", "abort", "exit", "commit comment x"])
def test_load_rejects_session_commands_before_any_command(xr, line):
    config = f"hostname r2\n{line}\nntp server 192.0.2.1\n"

    error, sent = drive_until_error(xr.load(loaded(config=config)))

    assert isinstance(error, DeviceRejected)
    assert repr(line) in error.device_output
    assert sent == []


def test_load_sends_indented_exit_lines(xr):
    config = "router static\n address-family ipv4 unicast\n  exit\n exit\n"

    _, sent = drive(xr.load(loaded(config=config)))

    assert [s.input_ for s in sent][-2:] == ["  exit", " exit"]


def test_load_failure_aborts_and_raises(xr):
    config = "hostname r2\nbad line\nntp server 192.0.2.1\n"
    reply = Reply("% Invalid input detected at '^' marker.", True)

    error, sent = drive_until_error(xr.load(loaded(config=config)), {"bad line": reply})

    assert isinstance(error, DeviceRejected)
    assert error.device_output == reply.text
    assert commands(sent) == [
        (ENTER, PRIV),
        ("hostname r2", CONF),
        ("bad line", CONF),
        ("abort", CONF),
        (ENTER_MODE, PRIV),
    ]


def test_load_configure_terminal_failure_raises_without_lines(xr):
    reply = Reply("% Invalid input detected", True)

    error, sent = drive_until_error(xr.load(loaded()), {ENTER: reply})

    assert isinstance(error, DeviceRejected)
    assert [s.input_ for s in sent] == [ENTER]


def test_load_abort_reply_is_ignored(xr):
    replies = {"hostname r2": Reply("% Invalid input", True), "abort": Reply("% x", True)}

    error, _ = drive_until_error(xr.load(loaded()), replies)

    assert error.device_output == "% Invalid input"


def test_load_transport_error_aborts_and_reraises(xr):
    steps = xr.load(loaded())
    next(steps)  # configure terminal
    steps.send(Reply("", False))  # hostname r2

    abort = steps.throw(TimeoutError("timed out"))
    enter = steps.send(Reply("", False))

    assert (abort.input_, abort.mode, enter) == ("abort", CONF, EnterMode(PRIV))
    with pytest.raises(TimeoutError):
        steps.send(Reply("", False))


# diff


@pytest.mark.parametrize(
    ("replace", "command"),
    [(True, "show configuration changes diff"), (False, "show commit changes diff")],
    ids=["replace", "merge"],
)
def test_diff_command_runs_in_configuration_mode(xr, replace, command):
    output = (
        "Building configuration...\n!! IOS XR Configuration 7.3.2\n-hostname r1\n+hostname r2\nend"
    )

    (device_diff, changed), sent = drive(xr.diff(loaded(replace=replace)), {command: output})

    assert commands(sent) == [(command, CONF)]
    assert device_diff == output
    assert changed is True


@pytest.mark.parametrize(
    ("output", "changed"),
    [
        ("Building configuration...\n!! IOS XR Configuration 7.3.2\nend", False),
        ("", False),
        ("+ interface Loopback1000", True),
        ("- ntp server 192.0.2.1", True),
        ("interface Loopback0\n#  description changed\n!", True),
        ("!! Last configuration change at Fri Dec  4 10:00:00 2026 by admin\nend", False),
        (POLICY_MAP_DIFF, True),
        (MODIFIED_ONLY_DIFF, True),
        ("    + match dscp 1 2 3", True),
        ("   <-  police rate 100 kbps", True),
    ],
    ids=[
        "header-only",
        "blank",
        "added",
        "deleted",
        "modified",
        "comment-only",
        "policy-map-example",
        "modified-only",
        "indented-added",
        "indented-old-value",
    ],
)
def test_diff_changed_rule(xr, output, changed):
    (_, result), _ = drive(xr.diff(loaded()), default=Reply(output, False))

    assert result is changed


@pytest.mark.parametrize(
    "reply", [Reply("% Invalid input detected", True), Reply("% Permission denied", False)]
)
def test_diff_failure_raises(xr, reply):
    with pytest.raises(DeviceRejected):
        drive(xr.diff(loaded()), default=reply)


# discard


def test_discard_aborts_in_configuration_mode(xr):
    _, sent = drive(xr.discard(loaded()))

    assert commands(sent) == [("abort", CONF), (ENTER_MODE, PRIV)]


def test_discard_failure_raises(xr):
    with pytest.raises(DeviceRejected):
        drive(xr.discard(loaded()), default=Reply("% Invalid input", True))


# commit


def test_commit_merge_commits_then_ends(xr):
    _, sent = drive(xr.commit(loaded(), None, None, True))

    assert commands(sent) == [("commit", CONF), ("abort", CONF), (ENTER_MODE, PRIV)]
    assert sent[0].prompt_pattern is None


def test_replace_commit_answers_proceed_prompt(xr):
    _, sent = drive(xr.commit(loaded(replace=True), None, None, False))

    assert commands(sent) == [("commit replace", CONF), ("abort", CONF), (ENTER_MODE, PRIV)]
    assert sent[0].prompt_pattern == r"proceed\?"
    assert sent[0].response == "yes"


def test_commit_with_message(xr):
    _, sent = drive(xr.commit(loaded(replace=True), "change NTP", None, False))

    assert sent[0].input_ == "commit replace comment change NTP"
    assert sent[0].mode == CONF


@pytest.mark.parametrize(
    "reply",
    [Reply("% Invalid input detected", True), Reply(FAILED_TEXT, False)],
    ids=["failed", "failed-to-commit-text"],
)
def test_commit_failure_shows_failed_aborts_and_raises(xr, reply):
    replies = {"commit": reply, SHOW_FAILED: FAILED_DETAIL}

    error, sent = drive_until_error(xr.commit(loaded(), None, None, False), replies)

    assert isinstance(error, DeviceRejected)
    assert error.device_output == FAILED_DETAIL
    assert commands(sent) == [
        ("commit", CONF),
        (SHOW_FAILED, CONF),
        ("abort", CONF),
        (ENTER_MODE, PRIV),
    ]


def test_commit_failure_text_raises(xr):
    # Review Focus 4: the scrapli `cisco_iosxr` failure indicators do not include
    # `% Failed to commit`, so scrapli reports the reply as not failed.
    replies = {"commit": Reply(FAILED_TEXT, False), SHOW_FAILED: FAILED_DETAIL}

    error, sent = drive_until_error(xr.commit(loaded(), None, None, False), replies)

    assert isinstance(error, DeviceRejected)
    assert commands(sent) == [
        ("commit", CONF),
        (SHOW_FAILED, CONF),
        ("abort", CONF),
        (ENTER_MODE, PRIV),
    ]


def test_commit_failure_with_blank_failed_output_keeps_commit_text(xr):
    replies = {"commit": Reply(FAILED_TEXT, False), SHOW_FAILED: "  \n"}

    error, _ = drive_until_error(xr.commit(loaded(), None, None, False), replies)

    assert error.device_output == FAILED_TEXT


@pytest.mark.parametrize("message", ["two\nlines", "carriage\rreturn", "what?"])
def test_message_problem_names_messages_the_cli_cannot_take(xr, message):
    assert xr.message_problem(message) == (
        "an IOS-XR commit comment cannot contain a line break or ?"
    )


def test_message_problem_accepts_a_one_line_message(xr):
    assert xr.message_problem('change "NTP" for CHG-1') is None


def test_commit_with_message_the_cli_cannot_take_sends_nothing(xr):
    # The rules refuse such a message first; the platform still never sends it.
    with pytest.raises(ValueError):
        drive(xr.commit(loaded(), "what?", None, False))


def test_commit_transport_error_aborts_and_reraises(xr):
    steps = xr.commit(loaded(), None, None, False)
    next(steps)  # commit

    abort = steps.throw(TimeoutError("timed out"))
    enter = steps.send(Reply("", False))

    assert (abort.input_, abort.mode, enter) == ("abort", CONF, EnterMode(PRIV))
    with pytest.raises(TimeoutError):
        steps.send(Reply("", False))


def test_commit_abort_reply_after_success_is_ignored(xr):
    _, sent = drive(xr.commit(loaded(), None, None, False), {"abort": Reply("% x", True)})

    # A failed `abort` may leave uncommitted changes, so privileged exec is not entered.
    assert sent[-1].input_ == "abort"


# pending commit


@pytest.mark.parametrize("candidate", [None, loaded()])
def test_pending_commit_is_always_none_without_a_command(xr, candidate):
    pending, sent = drive(xr.pending_commit(candidate))

    assert pending is None
    assert sent == []


@pytest.mark.parametrize("method", ["confirm", "cancel_pending"])
def test_confirm_and_cancel_are_never_reached(xr, method):
    with pytest.raises(NotImplementedError):
        drive(getattr(xr, method)(PendingCommit()))


# rollback and save_startup


def test_rollback_rolls_back_last_commit_in_privileged_exec(xr):
    _, sent = drive(xr.rollback(), {"rollback configuration last 1": ROLLBACK_DONE})

    assert commands(sent) == [("rollback configuration last 1", PRIV)]


@pytest.mark.parametrize(
    "reply",
    [
        Reply("% Invalid input detected", True),
        Reply("% Failed to commit", False),
        Reply(
            "Loading Rollback Changes.\nLoaded Rollback Changes in 1 sec\nCommitting.\n"
            "% Failed to commit one or more configuration items. "
            "Please use 'show configuration failed' to view the errors",
            False,
        ),
        Reply("", False),
        Reply(ROLLBACK_DONE, True),
    ],
    ids=["failed", "error-line", "failed-after-loading", "blank", "flagged-success"],
)
def test_rollback_without_success_text_raises(xr, reply):
    error, _ = drive_until_error(xr.rollback(), default=reply)

    assert isinstance(error, DeviceRejected)
    assert error.device_output == reply.text


def test_save_startup_sends_nothing(xr):
    _, sent = drive(xr.save_startup())

    assert sent == []


# read_config


@pytest.mark.parametrize(
    ("source", "candidate", "command", "mode"),
    [
        ("running", None, "show running-config", PRIV),
        ("running", loaded(), "show running-config", CONF),
        ("candidate", loaded(), "show configuration merge", CONF),
    ],
    ids=["running", "running-loaded", "candidate"],
)
def test_read_config(xr, source, candidate, command, mode):
    output = "Building configuration...\n!! IOS XR Configuration 7.3.2\nhostname r1\nend"

    config, sent = drive(xr.read_config(source, candidate), {command: output})

    assert commands(sent) == [(command, mode)]
    assert config == output


def test_reads_stay_in_configuration_mode(xr):
    # Review Focus 2: leaving configuration mode with uncommitted changes asks
    # "Uncommitted changes found, commit them before exiting(yes/no/cancel)?", which the
    # scrapli definition does not expect. While a candidate is loaded, no read asks for
    # another mode (scrapli would send `end`) or sends `end` or `abort`.
    candidate = loaded()
    sent = []
    sent += drive(xr.diff(candidate), default=Reply("+hostname r2", False))[1]
    sent += drive(xr.read_config("running", candidate), default=Reply("x", False))[1]
    sent += drive(xr.read_config("candidate", candidate), default=Reply("x", False))[1]
    sent += drive(xr.pending_commit(candidate))[1]

    assert all(s.mode == CONF for s in sent)
    assert not {"end", "abort"} & {command for command, _ in commands(sent)}


@pytest.mark.parametrize(
    "reply", [Reply("% Invalid input detected", True), Reply("% Permission denied", False)]
)
def test_read_config_failure_raises(xr, reply):
    with pytest.raises(DeviceRejected):
        drive(xr.read_config("running", None), default=reply)


@pytest.mark.parametrize(("source", "candidate"), [("candidate", None), ("startup", None)])
def test_read_config_invalid_source_is_an_error(xr, source, candidate):
    with pytest.raises(ValueError):
        drive(xr.read_config(source, candidate))


# revert_in_problem and clean


@pytest.mark.parametrize("replace", [False, True])
@pytest.mark.parametrize("revert_in", [30, 120, 300])
def test_revert_in_problem_always_returns_the_reason(xr, revert_in, replace):
    assert xr.revert_in_problem(revert_in, replace) == (
        "IOS-XR has no documented command that reports a commit waiting for confirmation"
    )


def test_clean_removes_header_lines_and_blank_lines(xr):
    config = (
        "Fri Dec  4 10:00:00.000 UTC\n"
        "Building configuration...\n"
        "!! IOS XR Configuration 7.3.2\n"
        "!! Last configuration change at Fri Dec  4 09:00:00 2026 by admin\n"
        "!\n"
        "hostname r1\n"
        "\n"
        "end\n"
    )

    assert xr.clean(config) == "!\nhostname r1\nend"


def test_discard_with_a_failed_abort_does_not_enter_privileged_exec(xr):
    with pytest.raises(DeviceRejected):
        drive(xr.discard(loaded()), {"abort": Reply("% x", True)})


def test_commits_and_rollback_use_the_long_timeout(xr):
    _, merge = drive(xr.commit(loaded(), "x", None, False))
    _, replace = drive(xr.commit(loaded(replace=True), None, None, False))
    _, rollback = drive(xr.rollback(), {"rollback configuration last 1": ROLLBACK_DONE})
    sent = [s for s in (*merge, *replace, *rollback) if not isinstance(s, EnterMode)]

    long = [s.input_ for s in sent if s.timeout_ns == LONG_TIMEOUT_NS]
    assert long == ["commit comment x", "commit replace", "rollback configuration last 1"]
    assert all(s.timeout_ns is None for s in sent if s.input_ not in long)
