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
from nornir_scrapli.operations._io import Reply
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
]

# (platform, index in CASES) -> field named by UnsupportedInput. Every other pair succeeds,
# except the pairs in EXPECTED_NO_PENDING_COMMIT.
EXPECTED_UNSUPPORTED = {
    **{(p, 1): "message" for p in ("arista_eos", "cisco_iosxe", "cisco_nxos")},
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
CONFIRM_COMMIT = 12
EXPECTED_NO_PENDING_COMMIT = {("cisco_nxos", CONFIRM_COMMIT), ("cisco_iosxr", CONFIRM_COMMIT)}

Script = List[Tuple[Pattern[str], str]]


def _script(*pairs: Tuple[str, str]) -> Script:
    return [(re.compile(pattern), text) for pattern, text in pairs]


# Replies that make each device succeed, as the first matching pattern of the command text.
# The text that a platform requires to read a command as done is named in the comments.
SUCCESS: Mapping[str, Script] = {
    "arista_eos": _script(
        (r"^show configuration sessions detail", '{"sessions": {}}'),  # JSON is required
        (r"^show session-config named \S+ diffs$", "+hostname matrix"),
        (r"^dir flash:", "-rw- 100 flash:nornir_scrapli_rollback.cfg"),
    ),
    "cisco_iosxe": _script(
        (r"^show archive config rollback timer", "No Rollback Confirmed Change pending"),
        (r"^show archive config differences", "+hostname matrix"),
        (r"^show archive config incremental-diffs", "hostname matrix"),
        (r"^dir flash:", "-rw- 100 flash:nornir_scrapli_rollback.cfg"),
    ),
    "cisco_nxos": _script(
        (r"^show diff rollback-patch", "Generating Rollback Patch\nhostname matrix"),
        (r"^rollback running-config file", "Rollback completed successfully"),
        (r"^copy .* running-config$", "Copy complete"),
        (r"^copy running-config startup-config$", "Copy complete"),
        (r"^dir bootflash:", "100 bootflash:nornir_scrapli_rollback.cfg"),
    ),
    "juniper_junos": _script(
        (r"^load ", "load complete"),
        (r"^rollback 1$", "load complete"),
        (r"^commit", "commit complete"),
        (r"show system commit$", "0   2026-12-03 10:00:00 UTC by user via cli"),
        (r"^show \| compare$", "[edit]\n+  host-name matrix;"),
    ),
    "cisco_iosxr": _script(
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


def _run(platform_name: str, case: Case) -> Any:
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
    output, _ = drive(rule(*args), replies)
    return output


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
        assert _run(platform_name, case) is not None


def test_every_expected_pair_names_a_case() -> None:
    for platform_name, index in (*EXPECTED_UNSUPPORTED, *EXPECTED_NO_PENDING_COMMIT):
        assert platform_name in PLATFORMS
        assert 0 <= index < len(CASES)
    assert CASES[CONFIRM_COMMIT][0] == "confirm_commit"
