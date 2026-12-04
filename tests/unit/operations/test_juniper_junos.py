import pytest

from nornir_scrapli.operations._io import LONG_TIMEOUT_NS, EnterMode, Reply
from nornir_scrapli.operations.platforms import PLATFORMS
from nornir_scrapli.operations.platforms.base import DeviceRejected, PendingCommit
from nornir_scrapli.operations.platforms.juniper_junos import JuniperJunos
from nornir_scrapli.operations.state import Candidate

from .scripted import drive, drive_until_error

CAND = "/var/tmp/nornir_scrapli_candidate.cfg"
SHELL = "shell"
CONF = "configuration"
EXEC = "exec"
EXIT = "exit configuration-mode"
PRINTF = "printf '%s\\n'"
DELETE = f"file delete {CAND}"
LOADED = "load complete"
COMMITTED = "commit complete"
STATUS = "show system commit"
NO_PENDING = (
    "0   2026-12-04 10:00:00 UTC by admin via cli\n"
    "1   2026-12-03 09:00:00 UTC by admin via cli commit confirmed, rollback in 2mins\n"
)
PENDING = "0   2026-12-04 10:00:00 UTC by admin via cli commit confirmed, rollback in 2mins\n"


@pytest.fixture
def junos():
    return JuniperJunos()


def loaded(replace=False, config="set system host-name r2\n"):
    return Candidate(config=config, replace=replace)


# How `commands` shows an `EnterMode` step, which sends no command of its own.
ENTER = "<enter mode>"


def commands(sent):
    return [(ENTER if isinstance(s, EnterMode) else s.input_, s.mode) for s in sent]


def test_platform_is_registered_with_its_attributes():
    junos = PLATFORMS["juniper_junos"]
    assert isinstance(junos, JuniperJunos)
    assert junos.name == "juniper_junos"
    assert junos.has_startup is False
    assert junos.supports_message is True


# load


def test_load_replace_writes_file_in_shell_and_loads_override(junos):
    config = "system {\n    host-name r2;\n}\n"

    _, sent = drive(
        junos.load(loaded(replace=True, config=config)), {f"load override {CAND}": LOADED}
    )

    assert commands(sent) == [
        (f"rm -f {CAND}", SHELL),
        (f"{PRINTF} 'system {{' >> {CAND}", SHELL),
        (f"{PRINTF} '    host-name r2;' >> {CAND}", SHELL),
        (f"{PRINTF} '}}' >> {CAND}", SHELL),
        (f"load override {CAND}", CONF),
    ]


def test_set_style_config_uses_load_set(junos):
    config = "set system host-name r2\n\n  delete system ntp\nset system ntp server 192.0.2.1\n"

    _, sent = drive(junos.load(loaded(config=config)), {f"load set {CAND}": LOADED})

    assert sent[-1].input_ == f"load set {CAND}"
    assert sent[-1].mode == CONF


def test_curly_config_merge_uses_load_merge(junos):
    config = "set system host-name r2\nsystem {\n    ntp;\n}\n"

    _, sent = drive(junos.load(loaded(config=config)), {f"load merge {CAND}": LOADED})

    assert sent[-1].input_ == f"load merge {CAND}"


def test_replace_of_set_style_config_uses_load_override(junos):
    _, sent = drive(junos.load(loaded(replace=True)), {f"load override {CAND}": LOADED})

    assert sent[-1].input_ == f"load override {CAND}"


def test_shell_line_quoting(junos):
    # Review Focus 1: a single quote ends the quoted word, `\'` adds a literal quote and a
    # new quoted word starts, so the line reaches the file unchanged. Inside single quotes,
    # `$`, `"`, `\`, braces and brackets are not special, and `printf '%s\n'` does not
    # interpret `\n` or `\c` in its argument.
    line = """description "it's $HOME [x] {y} \\z \\n \\c";"""

    _, sent = drive(junos.load(loaded(config=line)), {f"load merge {CAND}": LOADED})

    assert sent[1].input_ == (
        """printf '%s\\n' 'description "it'\\''s $HOME [x] {y} \\z \\n \\c";' >> """ + CAND
    )


def test_shell_output_while_writing_a_line_raises_before_load(junos):
    # csh history expansion of `!` prints `Event not found.` and writes nothing.
    config = "set system host-name r2\nset interfaces ge-0/0/0 description hi!yo\n"
    write = f"{PRINTF} 'set interfaces ge-0/0/0 description hi!yo' >> {CAND}"

    error, sent = drive_until_error(
        junos.load(loaded(config=config)), {write: "yo: Event not found."}
    )

    assert isinstance(error, DeviceRejected)
    assert error.device_output == "yo: Event not found."
    assert sent[-1].input_ == write
    assert not any(s.input_.startswith("load ") for s in sent)


@pytest.mark.parametrize(
    "reply",
    [Reply("rm: /var/tmp/x: Permission denied", False), Reply("", True)],
    ids=["output", "failed"],
)
def test_shell_write_failure_raises_without_loading(junos, reply):
    error, sent = drive_until_error(junos.load(loaded()), {f"rm -f {CAND}": reply})

    assert isinstance(error, DeviceRejected)
    assert error.device_output == reply.text
    assert [s.input_ for s in sent] == [f"rm -f {CAND}"]


@pytest.mark.parametrize(
    "reply",
    [
        Reply("syntax error\nload complete (1 errors)", True),
        Reply("error: could not open configuration file", False),
        Reply("/var/tmp/x:1:(4) missing mandatory statement\nload complete (1 errors)", False),
        Reply("", False),
    ],
    ids=["failed", "error-line", "errors-count", "no-load-complete"],
)
def test_load_failure_rolls_back_exits_and_raises(junos, reply):
    error, sent = drive_until_error(junos.load(loaded()), {f"load set {CAND}": reply})

    assert isinstance(error, DeviceRejected)
    assert error.device_output == reply.text
    assert commands(sent[-4:]) == [
        (f"load set {CAND}", CONF),
        ("rollback 0", CONF),
        (EXIT, CONF),
        (ENTER, EXEC),
    ]


def test_load_cleanup_replies_are_ignored(junos):
    replies = {
        f"load set {CAND}": Reply("syntax error", True),
        "rollback 0": Reply("error: something", True),
        EXIT: Reply("error: something else", True),
    }

    error, _ = drive_until_error(junos.load(loaded()), replies)

    assert error.device_output == "syntax error"


def test_load_transport_error_rolls_back_and_reraises(junos):
    steps = junos.load(loaded())
    next(steps)  # rm -f
    steps.send(Reply("", False))  # printf
    steps.send(Reply("", False))  # load set

    rollback = steps.throw(TimeoutError("timed out"))
    leave = steps.send(Reply("", False))
    enter = steps.send(Reply("", False))

    assert (rollback.input_, leave.input_, enter) == ("rollback 0", EXIT, EnterMode(EXEC))
    with pytest.raises(TimeoutError):
        steps.send(Reply("", False))


# diff


def test_diff_compares_candidate_in_configuration_mode(junos):
    diff = "[edit system]\n-  host-name r1;\n+  host-name r2;\n\n[edit]"

    (device_diff, changed), sent = drive(junos.diff(loaded()), {"show | compare": diff})

    assert commands(sent) == [("show | compare", CONF)]
    assert device_diff == "[edit system]\n-  host-name r1;\n+  host-name r2;"
    assert changed is True


@pytest.mark.parametrize("output", ["", "\n[edit]", "  \n"])
def test_diff_without_change(junos, output):
    (device_diff, changed), _ = drive(junos.diff(loaded()), default=Reply(output, False))

    assert device_diff == ""
    assert changed is False


@pytest.mark.parametrize(
    "reply", [Reply("syntax error", True), Reply("error: configuration database locked", False)]
)
def test_diff_failure_raises(junos, reply):
    with pytest.raises(DeviceRejected):
        drive(junos.diff(loaded()), default=reply)


# discard


def test_discard_rolls_back_exits_and_deletes_file(junos):
    _, sent = drive(junos.discard(loaded()), {"rollback 0": LOADED})

    assert commands(sent) == [("rollback 0", CONF), (EXIT, CONF), (ENTER, EXEC), (DELETE, EXEC)]


def test_discard_rollback_failure_raises_in_configuration_mode(junos):
    error, sent = drive_until_error(
        junos.discard(loaded()), {"rollback 0": "error: rollback failed"}
    )

    assert isinstance(error, DeviceRejected)
    assert [s.input_ for s in sent] == ["rollback 0"]


def test_discard_ignores_exit_and_delete_replies_after_rollback(junos):
    # The database no longer holds the candidate, so the discard must succeed and let the
    # rules clear the candidate from the connection.
    replies = {
        "rollback 0": LOADED,
        EXIT: Reply("error: something", True),
        DELETE: "error: could not delete /var/tmp/x",
    }

    _, sent = drive(junos.discard(loaded()), replies)

    assert [s.input_ for s in sent] == ["rollback 0", EXIT, DELETE]


# commit


def test_commit_commits_exits_and_deletes_file(junos):
    _, sent = drive(junos.commit(loaded(), None, None, True), {"commit": COMMITTED})

    assert commands(sent) == [("commit", CONF), (EXIT, CONF), (ENTER, EXEC), (DELETE, EXEC)]


def test_commit_with_revert_in_and_message(junos):
    command = 'commit confirmed 2 comment "change NTP"'
    output = (
        "commit confirmed will be automatically rolled back in 2 minutes unless confirmed\n"
        "commit complete"
    )

    _, sent = drive(junos.commit(loaded(), "change NTP", 120, False), {command: output})

    assert commands(sent) == [(command, CONF), (EXIT, CONF), (ENTER, EXEC), (DELETE, EXEC)]


@pytest.mark.parametrize(
    "reply",
    [
        Reply("syntax error", True),
        Reply("error: commit failed: (statements constraint check failed)", False),
        Reply("error: configuration check-out failed\ncommit complete", False),
        Reply("", False),
    ],
    ids=["failed", "error", "error-and-complete", "no-commit-complete"],
)
def test_commit_failure_rolls_back_exits_deletes_and_raises(junos, reply):
    error, sent = drive_until_error(junos.commit(loaded(), None, None, False), {"commit": reply})

    assert isinstance(error, DeviceRejected)
    assert error.device_output == reply.text
    assert commands(sent) == [
        ("commit", CONF),
        ("rollback 0", CONF),
        (EXIT, CONF),
        (ENTER, EXEC),
        (DELETE, EXEC),
    ]


@pytest.mark.parametrize("message", ['say "hi"', "back\\slash", "two\nlines", "cr\rreturn"])
def test_message_problem_names_messages_that_cannot_be_quoted(junos, message):
    assert junos.message_problem(message) == (
        'a Junos commit comment cannot contain ", \\ or a line break'
    )


def test_message_problem_accepts_a_quotable_message(junos):
    assert junos.message_problem("change NTP, ticket 'CHG-1'") is None


def test_commit_with_message_that_cannot_be_quoted_sends_nothing(junos):
    # The rules refuse such a message first; the platform still never sends it.
    with pytest.raises(ValueError):
        drive(junos.commit(loaded(), 'say "hi"', None, False))


def test_commit_cleanup_replies_are_ignored(junos):
    replies = {
        "commit": Reply("syntax error", True),
        "rollback 0": Reply("error", True),
        EXIT: Reply("error", True),
        DELETE: Reply("error", True),
    }

    error, _ = drive_until_error(junos.commit(loaded(), None, None, False), replies)

    assert error.device_output == "syntax error"


def test_commit_delete_reply_after_success_is_ignored(junos):
    replies = {"commit": COMMITTED, DELETE: "error: could not delete"}

    _, sent = drive(junos.commit(loaded(), None, None, False), replies)

    assert sent[-1].input_ == DELETE


# pending_commit


def test_pending_commit_reads_system_commit_in_exec(junos):
    pending, sent = drive(junos.pending_commit(None), {STATUS: PENDING})

    assert commands(sent) == [(STATUS, EXEC)]
    assert pending == PendingCommit()


def test_pending_commit_with_candidate_stays_in_configuration_mode(junos):
    pending, sent = drive(
        junos.pending_commit(loaded()), {f"run {STATUS}": NO_PENDING + "\n[edit]"}
    )

    assert commands(sent) == [(f"run {STATUS}", CONF)]
    assert pending is None


def test_pending_commit_reads_only_the_first_entry(junos):
    # The older entry 1 waited for confirmation; entry 0 is the latest commit.
    pending, _ = drive(junos.pending_commit(None), {STATUS: NO_PENDING})

    assert pending is None


def test_pending_commit_with_comment_line(junos):
    output = PENDING + "    change NTP\n1   2026-12-03 09:00:00 UTC by admin via cli\n"

    pending, _ = drive(junos.pending_commit(None), {STATUS: output})

    assert pending == PendingCommit()


@pytest.mark.parametrize(
    "reply",
    [
        Reply("syntax error", True),
        Reply("", False),
        Reply("  \n[edit]\n", False),
        Reply("error: could not read commit history", False),
        Reply("something else", False),
    ],
    ids=["failed", "blank", "edit-only", "error", "unrecognised"],
)
def test_pending_commit_unreadable_output_raises(junos, reply):
    with pytest.raises(DeviceRejected):
        drive(junos.pending_commit(None), default=reply)


# confirm, cancel_pending, rollback


def test_confirm_commits_and_exits(junos):
    _, sent = drive(junos.confirm(PendingCommit()), {"commit": COMMITTED})

    assert commands(sent) == [("commit", CONF), (EXIT, CONF), (ENTER, EXEC)]


@pytest.mark.parametrize(
    "reply", [Reply("syntax error", True), Reply("error: commit failed", False), Reply("", False)]
)
def test_confirm_failure_raises(junos, reply):
    with pytest.raises(DeviceRejected):
        drive(junos.confirm(PendingCommit()), {"commit": reply})


@pytest.mark.parametrize("method", ["cancel_pending", "rollback"])
def test_cancel_and_rollback_load_rollback_1_and_commit(junos, method):
    args = (PendingCommit(),) if method == "cancel_pending" else ()

    _, sent = drive(getattr(junos, method)(*args), {"rollback 1": LOADED, "commit": COMMITTED})

    assert commands(sent) == [
        ("rollback 1", CONF),
        ("commit", CONF),
        (EXIT, CONF),
        (ENTER, EXEC),
    ]


@pytest.mark.parametrize("method", ["cancel_pending", "rollback"])
@pytest.mark.parametrize(
    "replies",
    [
        {"rollback 1": Reply("error: rollback file 1 does not exist", False), "commit": COMMITTED},
        {"rollback 1": LOADED, "commit": Reply("error: commit failed", False)},
        {"rollback 1": LOADED, "commit": Reply("", False)},
    ],
    ids=["rollback-error", "commit-error", "no-commit-complete"],
)
def test_cancel_and_rollback_failure_restores_candidate_and_raises(junos, method, replies):
    args = (PendingCommit(),) if method == "cancel_pending" else ()

    error, sent = drive_until_error(getattr(junos, method)(*args), replies)

    assert isinstance(error, DeviceRejected)
    assert commands(sent[-3:]) == [("rollback 0", CONF), (EXIT, CONF), (ENTER, EXEC)]


def test_save_startup_sends_nothing(junos):
    _, sent = drive(junos.save_startup())

    assert sent == []


# read_config


@pytest.mark.parametrize(
    ("source", "candidate", "command", "mode"),
    [
        ("running", None, "show configuration | no-more", EXEC),
        ("running", loaded(), "run show configuration | no-more", CONF),
        ("candidate", loaded(), "show | no-more", CONF),
    ],
    ids=["running", "running-loaded", "candidate"],
)
def test_read_config(junos, source, candidate, command, mode):
    output = "## Last commit: 2026-12-04 10:00:00 UTC by admin\nversion 23.4R1;\n\n[edit]"

    config, sent = drive(junos.read_config(source, candidate), {command: output})

    assert commands(sent) == [(command, mode)]
    assert config == "## Last commit: 2026-12-04 10:00:00 UTC by admin\nversion 23.4R1;"


def test_reads_stay_in_configuration_mode(junos):
    # Review Focus 2: leaving configuration mode with uncommitted changes asks a question that
    # the scrapli definition does not expect, so no read sends `exit configuration-mode` or
    # asks for another mode while a candidate is loaded.
    candidate = loaded()
    sent = []
    sent += drive(junos.diff(candidate), default=Reply("+ x", False))[1]
    sent += drive(junos.read_config("running", candidate), default=Reply("x", False))[1]
    sent += drive(junos.read_config("candidate", candidate), default=Reply("x", False))[1]
    sent += drive(junos.pending_commit(candidate), default=Reply(PENDING, False))[1]

    assert all(s.mode == CONF for s in sent)
    assert EXIT not in [command for command, _ in commands(sent)]


@pytest.mark.parametrize(
    "reply", [Reply("syntax error", True), Reply("error: permission denied", False)]
)
def test_read_config_failure_raises(junos, reply):
    with pytest.raises(DeviceRejected):
        drive(junos.read_config("running", None), default=reply)


def test_read_candidate_without_candidate_is_an_error(junos):
    with pytest.raises(ValueError):
        drive(junos.read_config("candidate", None))


# revert_in_problem and clean


@pytest.mark.parametrize(
    ("revert_in", "allowed"),
    [
        (60, True),
        (120, True),
        (65535 * 60, True),
        (0, False),
        (59, False),
        (90, False),
        (65536 * 60, False),
    ],
)
def test_revert_in_problem(junos, revert_in, allowed):
    problem = junos.revert_in_problem(revert_in, False)

    if allowed:
        assert problem is None
    else:
        assert problem == "Junos confirms commits in whole minutes from 1 to 65535"


def test_clean_removes_header_edit_lines_and_blank_lines(junos):
    config = (
        "## Last commit: 2026-12-04 10:00:00 UTC by admin\n"
        "version 23.4R1;\n"
        "system {\n"
        "    host-name r1;\n"
        "\n"
        "}\n"
        "[edit]\n"
    )

    assert junos.clean(config) == "system {\n    host-name r1;\n}"


def test_exit_with_a_failed_reply_is_not_followed_by_enter_mode(junos):
    # Entering exec would send `exit configuration-mode` again while the device may still be
    # in configuration mode.
    _, sent = drive(junos.discard(loaded()), {EXIT: Reply("error: something", True)})

    assert commands(sent) == [("rollback 0", CONF), (EXIT, CONF), (DELETE, EXEC)]


def test_commits_use_the_long_timeout(junos):
    _, commit = drive(
        junos.commit(loaded(), "x", 120, False), {'commit confirmed 2 comment "x"': COMMITTED}
    )
    _, confirm = drive(junos.confirm(PendingCommit()), {"commit": COMMITTED})
    _, rollback = drive(junos.rollback(), {"rollback 1": LOADED, "commit": COMMITTED})
    sent = [s for s in (*commit, *confirm, *rollback) if not isinstance(s, EnterMode)]

    long = [s.input_ for s in sent if s.timeout_ns == LONG_TIMEOUT_NS]
    assert long == ['commit confirmed 2 comment "x"', "commit", "commit"]
    assert all(s.timeout_ns is None for s in sent if not s.input_.startswith("commit"))
