"""Every input of every platform is either honored or refused, never silently ignored.

Each case is run on each platform with scripted replies that make the device succeed. A
case is expected to return its output model, to raise `UnsupportedInput` for one field, or
(for `confirm_commit` on platforms that cannot report a pending commit) to raise
`NoPendingCommit`.
"""

import re
from typing import Any, Callable, List, Mapping, Optional, Pattern, Tuple, Union

import pytest
from nornir_operations.config import (
    CommitConfigInput,
    ConfigureInput,
    ConfirmCommitInput,
    DiffConfigInput,
    DiscardConfigInput,
    GetCommitStatusInput,
    LoadConfigInput,
    RollbackConfigInput,
)
from nornir_operations.exceptions import NoPendingCommit, UnsupportedInput
from nornir_operations.getters import GetConfigInput

from nornir_scrapli.operations import rules
from nornir_scrapli.operations._io import Reply, Send
from nornir_scrapli.operations.platforms import PLATFORMS
from nornir_scrapli.operations.state import OperationState
from tests.unit.operations.scripted import drive

CANDIDATE = "hostname matrix"

# (rule, input, needs a candidate loaded first, a commit waits for confirmation)
Case = Tuple[str, Any, bool, bool]
CASES: List[Case] = [
    ("load_config", LoadConfigInput(config="x", replace=True), False, False),
    ("commit_config", CommitConfigInput(message="CHG-1"), True, False),
    ("commit_config", CommitConfigInput(revert_in=60), True, False),
    ("commit_config", CommitConfigInput(revert_in=90), True, False),
    ("commit_config", CommitConfigInput(save=False), True, False),
    ("get_config", GetConfigInput(source="startup"), False, False),
    ("get_config", GetConfigInput(source="candidate"), True, False),
    ("get_config", GetConfigInput(sanitized=True), False, False),
    ("get_config", GetConfigInput(clean=True), False, False),
    ("get_config", GetConfigInput(), False, False),
    ("diff_config", DiffConfigInput(), True, False),
    ("discard_config", DiscardConfigInput(), True, False),
    ("confirm_commit", ConfirmCommitInput(), False, True),
    ("rollback_config", RollbackConfigInput(), False, False),
    ("get_commit_status", GetCommitStatusInput(), False, False),
    ("configure", ConfigureInput(config=CANDIDATE), False, False),
    # Contrast for `save=False`: the default commit saves where there is a startup configuration.
    ("commit_config", CommitConfigInput(), True, False),
    # Messages that one of the two platforms with commit comments cannot send.
    ("commit_config", CommitConfigInput(message='say "hi"'), True, False),
    ("commit_config", CommitConfigInput(message="what?"), True, False),
]

# (platform, index in CASES) -> field named by UnsupportedInput. Every other pair succeeds,
# except the pairs in EXPECTED_NO_PENDING_COMMIT.
EXPECTED_UNSUPPORTED = {
    **{
        (p, index): "message"
        for p in ("arista_eos", "cisco_iosxe", "cisco_nxos")
        for index in (1, 17, 18)
    },
    ("juniper_junos", 17): "message",
    ("cisco_iosxr", 18): "message",
    ("cisco_nxos", 2): "revert_in",
    ("cisco_iosxr", 2): "revert_in",
    **{(p, 3): "revert_in" for p in ("cisco_iosxe", "cisco_nxos", "juniper_junos", "cisco_iosxr")},
    **{(p, 5): "source" for p in ("juniper_junos", "cisco_iosxr")},
    **{
        (p, 7): "sanitized"
        for p in ("arista_eos", "cisco_iosxe", "cisco_nxos", "juniper_junos", "cisco_iosxr")
    },
}
# Platforms whose `pending_commit` always returns `None` have no commit to confirm.
CONFIRM_COMMAND_INDEX = 12
EXPECTED_NO_PENDING_COMMIT = {
    ("cisco_nxos", CONFIRM_COMMAND_INDEX),
    ("cisco_iosxr", CONFIRM_COMMAND_INDEX),
}

Script = List[Tuple[Pattern[str], str]]

# Text of every configuration read. Its first line is a header that `clean` removes, so a
# read with `clean=True` differs from one without.
HEADER = {
    "arista_eos": "! Command: show running-config",
    "cisco_iosxe": "Building configuration...\n\nversion 17.3",
    "cisco_nxos": "!Command: show running-config",
    "juniper_junos": "## Last commit: 2026-12-03 10:00:00 UTC by user\nversion 21.4R1;",
    "cisco_iosxr": "!! Last configuration change at Thu Dec  3 10:00:00 2026 by user",
}
BODY = {
    "arista_eos": "hostname matrix",
    "cisco_iosxe": "hostname matrix",
    "cisco_nxos": "hostname device",
    "juniper_junos": "host-name matrix;",
    "cisco_iosxr": "hostname matrix",
}
RAW = {name: f"{HEADER[name]}\n{BODY[name]}" for name in HEADER}
# What `clean` removes from the header.
REMOVED_BY_CLEAN = {
    "arista_eos": "Command",
    "cisco_iosxe": "Building configuration",
    "cisco_nxos": "Command",
    "juniper_junos": "Last commit",
    "cisco_iosxr": "Last configuration change",
}


def _script(*pairs: Tuple[str, str]) -> Script:
    return [(re.compile(pattern), text) for pattern, text in pairs]


# Replies that make each device succeed, as the first matching pattern of the command text.
# The text that a platform requires to read a command as done is named in the comments.
SUCCESS: Mapping[str, Script] = {
    "arista_eos": _script(
        (r"^show configuration sessions detail", '{"sessions": {}}'),  # JSON is required
        (r"^show (running|startup)-config$|^show session-config named \S+$", RAW["arista_eos"]),
        (r"^show session-config named \S+ diffs$", "+hostname matrix"),
        (r"^dir flash:", "-rw- 100 flash:nornir_scrapli_rollback.cfg"),
    ),
    "cisco_iosxe": _script(
        (r"^show archive config rollback timer", "No Rollback Confirmed Change pending"),
        (r"^show (running|startup)-config$|^more flash:", RAW["cisco_iosxe"]),
        (r"^show archive config differences", "+hostname matrix"),
        (r"^show archive config incremental-diffs", "hostname matrix"),
        (r"^dir flash:", "-rw- 100 flash:nornir_scrapli_rollback.cfg"),
    ),
    "cisco_nxos": _script(
        (r"^show diff rollback-patch", "Generating Rollback Patch\nhostname matrix"),
        (r"^show (running|startup)-config$|^show file ", RAW["cisco_nxos"]),
        (r"^rollback running-config file", "Rollback completed successfully"),
        (r"^copy .* running-config$", "Copy complete"),
        (r"^copy running-config startup-config$", "Copy complete"),
        (r"^dir bootflash:", "100 bootflash:nornir_scrapli_rollback.cfg"),
    ),
    "juniper_junos": _script(
        (r"^show configuration \| no-more$|^show \| no-more$", RAW["juniper_junos"]),
        (r"^load ", "load complete"),
        (r"^rollback 1$", "load complete"),
        (r"^commit", "commit complete"),
        (r"show system commit$", "0   2026-12-03 10:00:00 UTC by user via cli"),
        (r"^show \| compare$", "[edit]\n+  host-name matrix;"),
    ),
    "cisco_iosxr": _script(
        (r"^show (running-config|configuration merge)$", RAW["cisco_iosxr"]),
        (r"^rollback configuration last 1$", "Configuration successfully rolled back"),
        (r"^show (commit changes|configuration changes) diff$", "+ hostname matrix"),
    ),
}

# Replies that show a commit waiting for confirmation, tried before `SUCCESS`.
PENDING: Mapping[str, Script] = {
    "arista_eos": _script(
        (
            r"^show configuration sessions detail",
            '{"sessions": {"waiting": {"state": "pendingCommitTimer"}}}',
        ),
    ),
    "cisco_iosxe": _script(
        (r"^show archive config rollback timer", "Time configured: 10:00\nTimer value: 5"),
    ),
    "cisco_nxos": [],
    "juniper_junos": _script(
        (
            r"show system commit$",
            "0   2026-12-03 10:00:00 UTC by user via cli commit confirmed, rollback in 5mins",
        ),
    ),
    "cisco_iosxr": [],
}


def _commands(sent: List[Any]) -> List[str]:
    """Return the text of the commands sent; an `EnterMode` step sends none of its own."""
    return [step.input_ for step in sent if isinstance(step, Send)]


class ScriptedReplies:
    """Mapping for `drive` that answers a command with the first pattern that matches it."""

    def __init__(self, *scripts: Script) -> None:
        """Keep the scripts in the order of their priority."""
        self._scripts = scripts

    def get(self, command: str, default: Reply) -> Union[Reply, str]:
        """Return the scripted reply for `command`, or `default`."""
        for script in self._scripts:
            for pattern, text in script:
                if pattern.search(command):
                    return text
        return default


def _run(platform_name: str, case: Case) -> Tuple[Any, List[str]]:
    rule_name, params, needs_candidate, pending = case
    platform = PLATFORMS[platform_name]
    scripts = [PENDING[platform_name]] if pending else []
    replies: Any = ScriptedReplies(*scripts, SUCCESS[platform_name])
    state = OperationState()
    if needs_candidate:
        load = LoadConfigInput(config=CANDIDATE)
        drive(rules.load_config(state, platform, load), replies)
        assert state.candidate is not None
    rule: Callable[..., Any] = getattr(rules, rule_name)
    args = (state, platform, params) + ((False,) if rule_name == "configure" else ())
    output, sent = drive(rule(*args), replies)
    return output, _commands(sent)


STARTUP_COPY = "copy running-config startup-config"
HAS_STARTUP = ("arista_eos", "cisco_iosxe", "cisco_nxos")

# Command that applies the candidate, by platform.
COMMIT_COMMAND = {
    "arista_eos": r"^configure session \S+ commit",
    "cisco_iosxe": r"^copy flash:nornir_scrapli_candidate\.cfg running-config$",
    "cisco_nxos": r"^copy bootflash:nornir_scrapli_candidate\.cfg running-config$",
    "juniper_junos": r"^commit",
    "cisco_iosxr": r"^commit",
}
# Command that removes the candidate, by platform.
DISCARD_COMMAND = {
    "arista_eos": r"^configure session \S+ abort$",
    "cisco_iosxe": r"^delete /force flash:nornir_scrapli_candidate\.cfg$",
    "cisco_nxos": r"^delete bootflash:nornir_scrapli_candidate\.cfg no-prompt$",
    "juniper_junos": r"^rollback 0$",
    "cisco_iosxr": r"^abort$",
}
# Command that confirms a commit that waits, on the platforms that have one.
CONFIRM_COMMAND = {
    "arista_eos": r"^configure session waiting commit$",
    "cisco_iosxe": r"^configure confirm$",
    "juniper_junos": r"^commit$",
}
# Command that restores the configuration from before the last commit, by platform.
ROLLBACK_COMMAND = {
    "arista_eos": r"^configure replace flash:nornir_scrapli_rollback\.cfg$",
    "cisco_iosxe": r"^configure replace flash:nornir_scrapli_rollback\.cfg force$",
    "cisco_nxos": r"^rollback running-config file bootflash:nornir_scrapli_rollback\.cfg$",
    "juniper_junos": r"^rollback 1$",
    "cisco_iosxr": r"^rollback configuration last 1$",
}
# Text of the commit command that carries the timer, by (platform, index in CASES).
TIMER_TEXT = {
    ("arista_eos", 2): "commit timer 00:01:00",
    ("arista_eos", 3): "commit timer 00:01:30",
    ("cisco_iosxe", 2): "revert timer 1",
    ("juniper_junos", 2): "commit confirmed 1",
}
# `replace=True` has a form of the load itself on EOS and Junos. On the other platforms the
# load only writes the file (IOS-XE, NX-OS) or enters the lines (IOS-XR), and the replace
# shows in the form of the diff.
REPLACE_LOAD = {"arista_eos": r"^rollback clean-config$", "juniper_junos": r"^load override "}
REPLACE_DIFF = {
    "cisco_iosxe": r"^show archive config differences ",
    "cisco_nxos": r"^show diff rollback-patch ",
    "cisco_iosxr": r"^show configuration changes diff$",
}
CANDIDATE_READ = {
    "arista_eos": r"^show session-config named \S+$",
    "cisco_iosxe": r"^more flash:nornir_scrapli_candidate\.cfg$",
    "cisco_nxos": r"^show file bootflash:nornir_scrapli_candidate\.cfg$",
    "juniper_junos": r"^show \| no-more$",
    "cisco_iosxr": r"^show configuration merge$",
}


def _sent(sent: List[str], pattern: str) -> bool:
    return any(re.search(pattern, command) for command in sent)


def _check_commit(platform_name: str, index: int, output: Any, sent: List[str]) -> None:
    """Check a commit that succeeded: it was sent, and the output reports what was sent."""
    assert _sent(sent, COMMIT_COMMAND[platform_name])
    timer = TIMER_TEXT.get((platform_name, index))
    assert output.pending_confirmation is (timer is not None)
    if timer is not None:
        assert any(timer in command for command in sent)
    saves = platform_name in HAS_STARTUP and timer is None and index != 4
    assert output.saved is saves
    assert (STARTUP_COPY in sent) is saves


Check = Callable[[str, Any, List[str]], None]


def _check_load_replace(name: str, output: Any, sent: List[str]) -> None:
    assert output.replace is True
    if name in REPLACE_LOAD:
        assert _sent(sent, REPLACE_LOAD[name])
    else:
        _, diff_sent = _load_then_diff(name, LoadConfigInput(config="x", replace=True))
        assert _sent(diff_sent, REPLACE_DIFF[name])


def _check_message(name: str, output: Any, sent: List[str]) -> None:
    _check_commit(name, 1, output, sent)
    assert any("CHG-1" in command for command in sent)


def _check_message_text(index: int, text: str) -> Check:
    def check(name: str, output: Any, sent: List[str]) -> None:
        _check_commit(name, index, output, sent)
        assert any(text in command for command in sent)

    return check


def _check_read(source: str, command: Mapping[str, str]) -> Check:
    def check(name: str, output: Any, sent: List[str]) -> None:
        assert _sent(sent, command[name])
        assert output.source == source and output.config == RAW[name]

    return check


def _check_clean(name: str, output: Any, sent: List[str]) -> None:
    assert BODY[name] in output.config
    assert REMOVED_BY_CLEAN[name] not in output.config


def _check_diff(name: str, output: Any, sent: List[str]) -> None:
    assert output.changed is True


def _check_discard(name: str, output: Any, sent: List[str]) -> None:
    assert output.discarded is True
    assert _sent(sent, DISCARD_COMMAND[name])


def _check_confirm(name: str, output: Any, sent: List[str]) -> None:
    assert _sent(sent, CONFIRM_COMMAND[name])
    assert output.saved is (name in HAS_STARTUP)
    assert (STARTUP_COPY in sent) is (name in HAS_STARTUP)


def _check_rollback(name: str, output: Any, sent: List[str]) -> None:
    assert output.cancelled_pending_commit is False
    assert _sent(sent, ROLLBACK_COMMAND[name])
    assert (STARTUP_COPY in sent) is (name in HAS_STARTUP)


def _check_status(name: str, output: Any, sent: List[str]) -> None:
    assert output.pending_confirmation is False and output.revert_in is None


def _check_configure(name: str, output: Any, sent: List[str]) -> None:
    assert output.committed is True
    assert output.pending_confirmation is False
    assert output.saved is (name in HAS_STARTUP)
    assert _sent(sent, COMMIT_COMMAND[name])


def _commit_check(index: int) -> Check:
    return lambda name, output, sent: _check_commit(name, index, output, sent)


# Check of the effect of the input of each case, by index in CASES.
EFFECTS: Mapping[int, Check] = {
    0: _check_load_replace,
    1: _check_message,
    2: _commit_check(2),
    3: _commit_check(3),
    4: _commit_check(4),
    5: _check_read("startup", {name: r"^show startup-config$" for name in PLATFORMS}),
    6: _check_read("candidate", CANDIDATE_READ),
    8: _check_clean,
    9: lambda name, output, sent: _check_equal(output.config, RAW[name]),
    10: _check_diff,
    11: _check_discard,
    CONFIRM_COMMAND_INDEX: _check_confirm,
    13: _check_rollback,
    14: _check_status,
    15: _check_configure,
    16: _commit_check(16),
    17: _check_message_text(17, 'say "hi"'),
    18: _check_message_text(18, "what?"),
}


def _check_equal(actual: object, expected: object) -> None:
    assert actual == expected


def _check_effect(platform_name: str, index: int, output: Any, sent: List[str]) -> None:
    """Check that the input of a case that succeeded changed what the platform did."""
    assert index in EFFECTS, f"case {index} has no expected effect"
    EFFECTS[index](platform_name, output, sent)


def _load_then_diff(platform_name: str, load: LoadConfigInput) -> Tuple[Any, List[str]]:
    """Load a candidate, then diff it; return the diff output and the commands of the diff."""
    platform = PLATFORMS[platform_name]
    replies: Any = ScriptedReplies(SUCCESS[platform_name])
    state = OperationState()
    drive(rules.load_config(state, platform, load), replies)
    output, sent = drive(rules.diff_config(state, platform, DiffConfigInput()), replies)
    return output, _commands(sent)


@pytest.mark.parametrize("platform_name", sorted(PLATFORMS))
@pytest.mark.parametrize("index", range(len(CASES)))
def test_input_is_honored_or_refused(platform_name: str, index: int) -> None:
    case = CASES[index]
    key = (platform_name, index)
    expected_field: Optional[str] = EXPECTED_UNSUPPORTED.get(key)
    if expected_field is not None:
        with pytest.raises(UnsupportedInput) as excinfo:
            _run(platform_name, case)
        assert excinfo.value.field == expected_field
    elif key in EXPECTED_NO_PENDING_COMMIT:
        with pytest.raises(NoPendingCommit):
            _run(platform_name, case)
    else:
        output, sent = _run(platform_name, case)
        _check_effect(platform_name, index, output, sent)


def test_every_expected_pair_names_a_case() -> None:
    for platform_name, index in (*EXPECTED_UNSUPPORTED, *EXPECTED_NO_PENDING_COMMIT):
        assert platform_name in PLATFORMS
        assert 0 <= index < len(CASES)
    assert CASES[CONFIRM_COMMAND_INDEX][0] == "confirm_commit"
