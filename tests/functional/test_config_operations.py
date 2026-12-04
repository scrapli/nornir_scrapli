"""Functional tests of the configuration Operations over FakeNOS."""

import json
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Optional

import pytest
from nornir_operations.config import (
    CommitConfig,
    CommitConfigInput,
    Configure,
    ConfigureInput,
    ConfirmCommit,
    DiffConfig,
    DiscardConfig,
    GetCommitStatus,
    LoadConfig,
    LoadConfigInput,
    RollbackConfig,
)
from nornir_operations.exceptions import LoadConfigError, UnsupportedInput

from functional.config_script import ScriptedResponse, script, sent
from functional.constants import CONFIG_LINES, expected_default_prompt
from nornir.core.operations import OperationRegistry
from nornir_scrapli.operations import tasks
from nornir_scrapli.operations.platforms import arista_eos
from nornir_scrapli.tasks import send_command, send_configs

OPERATION_NAMES = [
    "load_config",
    "diff_config",
    "discard_config",
    "commit_config",
    "confirm_commit",
    "rollback_config",
    "get_commit_status",
    "configure",
    "get_config",
]


@pytest.mark.parametrize("platform", ["arista_eos"])
def test_scripted_default_handler_records_and_answers(config_nornir, platform):
    host = next(iter(config_nornir.inventory.hosts))
    script(host, {"show foo": "bar"})

    result = config_nornir.run(task=send_command, command="show foo")

    assert not result.failed
    assert result[host][0].result == "bar"
    assert sent(host) == ["show foo"]


# platform, command that enters, prompt after it, command that leaves
MODE_CHANGES = [
    ("arista_eos", "configure terminal", "{}(config)#", "end"),
    ("arista_eos", "configure session nornir_scrapli_test", "{}(config-s-nornir)#", "end"),
    ("cisco_iosxe", "tclsh", "{}(tcl)#", "tclquit"),
    ("cisco_nxos", "tclsh", "{}-tcl#", "tclquit"),
    ("juniper_junos", "start shell", "{}%", "exit"),
    ("juniper_junos", "configure", "{}#", "exit configuration-mode"),
    ("cisco_iosxr", "configure terminal", "{}(config)#", "abort"),
    ("cisco_iosxr", "configure terminal", "{}(config)#", "end"),
]

# platform, scrapli mode, the commands that scrapli itself sends to enter and to leave it
SCRAPLI_MODES = [
    ("arista_eos", "configuration", "configure terminal", "end"),
    ("cisco_iosxe", "tclsh", "tclsh", "tclquit"),
    # The NX-OS tclsh prompt `host-tcl#` also matches the privileged_exec pattern, so scrapli
    # sends `tclsh` but does not recognise that it must send `tclquit` to leave. Tasks that
    # use tclsh on NX-OS send `tclquit` themselves.
    ("cisco_nxos", "tclsh", "tclsh", None),
    ("juniper_junos", "shell", "start shell", "exit"),
    ("juniper_junos", "configuration", "configure", "exit configuration-mode"),
    ("cisco_iosxr", "configuration", "configure terminal", "end"),
]


@pytest.mark.parametrize(
    ("platform", "enter", "prompt", "leave"),
    [pytest.param(*row, id=f"{row[0]}-{row[1]}-{row[3]}") for row in MODE_CHANGES],
)
def test_mode_change_commands_move_between_prompts(config_nornir, platform, enter, prompt, leave):
    host_name = next(iter(config_nornir.inventory.hosts))
    cli = config_nornir.inventory.hosts[host_name].get_connection("scrapli", config_nornir.config)

    cli.send_input(enter)
    assert cli.get_prompt().result == prompt.format(host_name)
    cli.send_input(leave)

    assert cli.get_prompt().result == expected_default_prompt(host_name, platform)
    assert sent(host_name) == [enter, leave]


@pytest.mark.parametrize(
    ("platform", "mode", "enter", "leave"),
    [pytest.param(*row, id=f"{row[0]}-{row[1]}") for row in SCRAPLI_MODES],
)
def test_scrapli_enters_and_leaves_modes_through_the_static_entries(
    config_nornir, platform, mode, enter, leave
):
    host_name = next(iter(config_nornir.inventory.hosts))
    cli = config_nornir.inventory.hosts[host_name].get_connection("scrapli", config_nornir.config)
    default_mode = "exec" if platform == "juniper_junos" else "privileged_exec"

    cli.enter_mode(mode)
    cli.enter_mode(default_mode)

    assert sent(host_name) == ([enter] if leave is None else [enter, leave])


@pytest.mark.parametrize("platform", ["arista_eos"])
def test_empty_mode_requests_the_default_mode_not_the_current_one(config_nornir, platform):
    # scrapli records the mode that a command requests and reads the prompt only when the
    # next command requests another mode. An empty mode requests privileged_exec.
    host_name = next(iter(config_nornir.inventory.hosts))
    cli = config_nornir.inventory.hosts[host_name].get_connection("scrapli", config_nornir.config)
    script(host_name, {"hostname a": "", "hostname b": "", "hostname c": ""})

    # (A) After a command sent in `configuration`, an empty mode leaves configuration first.
    cli.send_input("hostname a", requested_mode="configuration")
    cli.send_input("hostname b", requested_mode="")
    assert sent(host_name) == ["configure terminal", "hostname a", "end", "hostname b"]

    # (B) After `configure session` sent as input in privileged_exec, scrapli still records
    # privileged_exec, so an empty mode sends no `end` and the line reaches the session.
    script(host_name, {f"configure session {EOS_SESSION} abort": ""})
    cli.send_input(f"configure session {EOS_SESSION}", requested_mode="privileged_exec")
    cli.send_input("hostname c", requested_mode="")
    assert cli.get_prompt().result == f"{host_name}(config-s-nornir)#"
    cli.send_input("end", requested_mode="privileged_exec")
    assert sent(host_name)[4:] == [f"configure session {EOS_SESSION}", "hostname c", "end"]


# Journeys of the configuration Operations. Each platform describes its device dialogue in
# a `Dialogue`: the scripted responses, and the commands that each step sends.

CONFIG = "hostname nornir-functional\nntp server 192.0.2.1\n"
CONFIG_LINES_SENT = ["hostname nornir-functional", "ntp server 192.0.2.1"]


@dataclass(frozen=True)
class Dialogue:
    """Scripted responses of one platform and the commands each step sends.

    Attributes:
        responses: Responses for every journey; `no_pending` is answered by default.
        pending: Responses of the status command for a commit that waits: first none, then
            the waiting commit.
        load: Commands of a merge `load_config`, including the command that scrapli sends
            before the next command to leave the mode that the load ends in.
        diff: Commands of `diff_config` for a merge.
        discard: Commands of `discard_config`.
        status: Commands that read whether a commit waits for confirmation.
        commit: Commands of `commit_config` with the default input, after `status`.
        commit_revert_in: Commands of `commit_config(revert_in=revert_in, save=True)`,
            after `status`.
        confirm: Commands of `confirm_commit` after `status`, saving to startup.
        rollback: Commands of `rollback_config` without a pending commit, after `status`.
        diff_output: Device diff that the scripted `diff` returns.
        revert_in: `revert_in` of the journey that commits with a revert timer.
        status_loaded: Commands that read whether a commit waits while a candidate is
            loaded, when they differ from `status`.
        saves: Whether a commit and a confirmation report `saved=True` by default.
    """

    responses: dict
    pending: dict
    load: list
    diff: list
    discard: list
    status: list
    commit: list
    commit_revert_in: list
    confirm: list
    rollback: list
    diff_output: str
    revert_in: int = 90
    status_loaded: Optional[list] = None
    saves: bool = True

    @property
    def loaded_status(self) -> list:
        """Commands that read whether a commit waits while a candidate is loaded."""
        return self.status if self.status_loaded is None else self.status_loaded


EOS_SESSION = "nornir_scrapli_test"
EOS_ROLLBACK = "flash:nornir_scrapli_rollback.cfg"
EOS_STATUS = "show configuration sessions detail | json"
EOS_DIFF = "--- system:/running-config\n+++ session:/nornir_scrapli_test-session-config\n+hostname nornir-functional"
# JSON shape of `show configuration sessions detail` as NAPALM `eos.py`
# `_get_pending_commits` reads it; Arista's documentation could not be read (see the
# docstring of `nornir_scrapli/operations/platforms/arista_eos.py`).
EOS_NO_PENDING = json.dumps(
    {"sessions": {EOS_SESSION: {"state": "pending", "commitBy": 0}}, "maxOpenSessions": 5}
)
EOS_PENDING = json.dumps(
    {"sessions": {EOS_SESSION: {"state": "pendingCommitTimer", "commitBy": 1000.0}}}
)

DIALOGUES = {
    "arista_eos": Dialogue(
        responses={
            **dict.fromkeys(["rollback clean-config", *CONFIG_LINES_SENT], ""),
            f"show session-config named {EOS_SESSION} diffs": EOS_DIFF,
            f"configure session {EOS_SESSION} abort": "",
            f"configure session {EOS_SESSION} commit": "",
            f"configure session {EOS_SESSION} commit timer 00:01:30": "",
            f"copy running-config {EOS_ROLLBACK}": "Copy completed successfully.",
            "copy running-config startup-config": "Copy completed successfully.",
            EOS_STATUS: EOS_NO_PENDING,
            f"dir {EOS_ROLLBACK}": (
                "Directory of flash:/nornir_scrapli_rollback.cfg\n\n"
                "       -rw-        1234           Dec  4 10:00  nornir_scrapli_rollback.cfg"
            ),
            f"configure replace {EOS_ROLLBACK}": "",
        },
        pending={EOS_STATUS: [EOS_NO_PENDING, EOS_PENDING, EOS_NO_PENDING]},
        load=[f"configure session {EOS_SESSION}", *CONFIG_LINES_SENT, "end"],
        diff=[f"show session-config named {EOS_SESSION} diffs"],
        discard=[f"configure session {EOS_SESSION} abort"],
        status=[EOS_STATUS],
        commit=[
            f"copy running-config {EOS_ROLLBACK}",
            f"configure session {EOS_SESSION} commit",
            "copy running-config startup-config",
        ],
        commit_revert_in=[
            f"copy running-config {EOS_ROLLBACK}",
            f"configure session {EOS_SESSION} commit timer 00:01:30",
        ],
        confirm=[f"configure session {EOS_SESSION} commit", "copy running-config startup-config"],
        rollback=[
            f"dir {EOS_ROLLBACK}",
            f"configure replace {EOS_ROLLBACK}",
            "copy running-config startup-config",
        ],
        diff_output=EOS_DIFF,
    ),
}

IOS_CANDIDATE = "flash:nornir_scrapli_candidate.cfg"
IOS_ROLLBACK = "flash:nornir_scrapli_rollback.cfg"
IOS_STATUS = "show archive config rollback timer"
IOS_DIFF = "!List of Commands:\nhostname nornir-functional\nntp server 192.0.2.1\nend"
# The IOS-XE responses below follow NAPALM `ios.py` and scrapli_cfg; Cisco's documentation
# of these commands could not be read (see the docstring of
# `nornir_scrapli/operations/platforms/cisco_iosxe.py`).
IOS_NO_PENDING = "No Rollback Confirmed Change pending"
IOS_PENDING = (
    "Time configured(or reset)  : 10:00:00 UTC Fri Dec 4 2026\n"
    "Timer type: Revert\nTimer value: 2 min\nUser: admin"
)
IOS_LOAD = [
    "tclsh",
    f'set f [open "{IOS_CANDIDATE}" w]',
    *[f'puts $f "{line}"' for line in CONFIG_LINES_SENT],
    "close $f",
    "tclquit",
]


def ios_copy(destination):
    """Answer an IOS-XE `copy` that asks for the destination file name."""
    return ScriptedResponse(
        "1234 bytes copied in 0.123 secs (10032 bytes/sec)",
        question=f"Destination filename [{destination}]? ",
    )


DIALOGUES["cisco_iosxe"] = Dialogue(
    responses={
        f'set f [open "{IOS_CANDIDATE}" w]': "file3",
        **{f'puts $f "{line}"': "" for line in CONFIG_LINES_SENT},
        "close $f": "",
        f"show archive config incremental-diffs {IOS_CANDIDATE} ignorecase": IOS_DIFF,
        f"delete /force {IOS_CANDIDATE}": "",
        f"delete /force {IOS_ROLLBACK}": "",
        f"copy running-config {IOS_ROLLBACK}": ios_copy("nornir_scrapli_rollback.cfg"),
        f"copy {IOS_CANDIDATE} running-config": ios_copy("running-config"),
        "copy running-config startup-config": ios_copy("startup-config"),
        # Enters configuration mode with a revert timer; the static `end` entry leaves it.
        "configure terminal revert timer 2": ScriptedResponse(
            "", new_prompt="{base_prompt}(config)#"
        ),
        "configure confirm": "",
        IOS_STATUS: IOS_NO_PENDING,
        f"dir {IOS_ROLLBACK}": (
            f"Directory of {IOS_ROLLBACK}\n\n"
            "   33  -rw-        5592  Dec 4 2026 10:00:00 +00:00  nornir_scrapli_rollback.cfg"
        ),
        f"configure replace {IOS_ROLLBACK} force": "Total number of passes: 1\nRollback Done",
    },
    pending={IOS_STATUS: [IOS_NO_PENDING, IOS_PENDING, IOS_NO_PENDING]},
    load=IOS_LOAD,
    diff=[f"show archive config incremental-diffs {IOS_CANDIDATE} ignorecase"],
    discard=[f"delete /force {IOS_CANDIDATE}"],
    status=[IOS_STATUS],
    commit=[
        f"delete /force {IOS_ROLLBACK}",
        f"copy running-config {IOS_ROLLBACK}",
        f"copy {IOS_CANDIDATE} running-config",
        f"delete /force {IOS_CANDIDATE}",
        "copy running-config startup-config",
    ],
    commit_revert_in=[
        f"delete /force {IOS_ROLLBACK}",
        f"copy running-config {IOS_ROLLBACK}",
        "configure terminal revert timer 2",
        "end",
        f"copy {IOS_CANDIDATE} running-config",
        f"delete /force {IOS_CANDIDATE}",
    ],
    confirm=["configure confirm", "copy running-config startup-config"],
    rollback=[
        f"dir {IOS_ROLLBACK}",
        f"configure replace {IOS_ROLLBACK} force",
        "copy running-config startup-config",
    ],
    diff_output=IOS_DIFF,
    revert_in=120,
)

NXOS_CANDIDATE = "bootflash:nornir_scrapli_candidate.cfg"
NXOS_ROLLBACK = "bootflash:nornir_scrapli_rollback.cfg"
NXOS_DIFF = "hostname nornir-functional\nntp server 192.0.2.1"
# The NX-OS responses below follow the scrapli_cfg integration sessions recorded on NX-OS
# 9.2(4) (`Exiting Tcl`, `Copy complete.`) and NAPALM `nxos_ssh.py` (`Rollback completed
# successfully`); Cisco documents the commands but not these texts (see the docstring of
# `nornir_scrapli/operations/platforms/cisco_nxos.py`).
NXOS_RUNNING = "!Command: show running-config\n\nversion 9.3(8)\nhostname r1\n"
NXOS_DONT_ASK = "terminal dont-ask"
NXOS_SAVE = "copy running-config startup-config"

DIALOGUES["cisco_nxos"] = Dialogue(
    responses={
        'set f [open "/bootflash/nornir_scrapli_candidate.cfg" w]': "file3",
        **{f'puts $f "{line}"': "" for line in CONFIG_LINES_SENT},
        "close $f": "",
        "tclquit": ScriptedResponse("Exiting Tcl", new_prompt="{base_prompt}#"),
        "show running-config": NXOS_RUNNING,
        NXOS_DONT_ASK: "",
        f"delete {NXOS_CANDIDATE} no-prompt": "",
        f"delete {NXOS_ROLLBACK} no-prompt": "",
        f"checkpoint file {NXOS_ROLLBACK}": ".Done",
        f"copy {NXOS_CANDIDATE} running-config": "Copy complete.",
        NXOS_SAVE: "[########################################] 100%\nCopy complete.",
        f"dir {NXOS_ROLLBACK}": (
            "      15568    Dec 04 10:00:00 2026  nornir_scrapli_rollback.cfg\n\n"
            "Usage for bootflash://sup-local"
        ),
        f"rollback running-config file {NXOS_ROLLBACK}": "Rollback completed successfully.",
    },
    pending={},
    load=[
        "tclsh",
        'set f [open "/bootflash/nornir_scrapli_candidate.cfg" w]',
        *[f'puts $f "{line}"' for line in CONFIG_LINES_SENT],
        "close $f",
        "tclquit",
    ],
    diff=["show running-config"],
    discard=[NXOS_DONT_ASK, f"delete {NXOS_CANDIDATE} no-prompt"],
    # NX-OS has no commit that waits for confirmation, so no command reads it.
    status=[],
    commit=[
        NXOS_DONT_ASK,
        f"delete {NXOS_ROLLBACK} no-prompt",
        f"checkpoint file {NXOS_ROLLBACK}",
        f"copy {NXOS_CANDIDATE} running-config",
        f"delete {NXOS_CANDIDATE} no-prompt",
        NXOS_SAVE,
    ],
    commit_revert_in=[],
    confirm=[],
    rollback=[
        NXOS_DONT_ASK,
        f"dir {NXOS_ROLLBACK}",
        f"rollback running-config file {NXOS_ROLLBACK}",
        NXOS_DONT_ASK,
        NXOS_SAVE,
    ],
    diff_output=NXOS_DIFF,
)

JUNOS_CANDIDATE = "/var/tmp/nornir_scrapli_candidate.cfg"
JUNOS_STATUS = "show system commit"
JUNOS_DIFF = (
    "[edit system]\n+  host-name nornir-functional;\n[edit system ntp]\n+   server 192.0.2.1;"
)
# `show system commit` entries, as NAPALM `junos.py` reads the latest commit; Juniper's page
# of the command has no sample output (see the docstring of
# `nornir_scrapli/operations/platforms/juniper_junos.py`).
JUNOS_NO_PENDING = (
    "0   2026-12-04 10:00:00 UTC by functional via cli\n"
    "1   2026-12-03 09:00:00 UTC by functional via cli"
)
JUNOS_PENDING = (
    "0   2026-12-04 10:02:00 UTC by functional via cli commit confirmed, rollback in 2mins\n"
    "1   2026-12-04 10:00:00 UTC by functional via cli"
)
# `commit complete` is the success text of the Junos commit page (see the docstring of
# `juniper_junos.py`); `load complete` and the `commit confirmed` notice are not verified.
JUNOS_EXIT = "exit configuration-mode"
JUNOS_DELETE = f"file delete {JUNOS_CANDIDATE}"

DIALOGUES["juniper_junos"] = Dialogue(
    responses={
        f"rm -f {JUNOS_CANDIDATE}": "",
        **{f"printf '%s\\n' '{line}' >> {JUNOS_CANDIDATE}": "" for line in CONFIG_LINES_SENT},
        f"load merge {JUNOS_CANDIDATE}": "load complete",
        "show | compare": JUNOS_DIFF,
        "rollback 0": "load complete",
        "rollback 1": "load complete",
        "commit": "commit complete",
        "commit confirmed 2": (
            "commit confirmed will be automatically rolled back in 2 minutes unless confirmed\n"
            "commit complete"
        ),
        JUNOS_STATUS: JUNOS_NO_PENDING,
        f"run {JUNOS_STATUS}": JUNOS_NO_PENDING,
        JUNOS_DELETE: "",
    },
    pending={JUNOS_STATUS: [JUNOS_PENDING, JUNOS_NO_PENDING]},
    # Configuration mode is entered after the shell is left with `exit`.
    load=[
        "start shell",
        f"rm -f {JUNOS_CANDIDATE}",
        *[f"printf '%s\\n' '{line}' >> {JUNOS_CANDIDATE}" for line in CONFIG_LINES_SENT],
        "exit",
        "configure",
        f"load merge {JUNOS_CANDIDATE}",
    ],
    diff=["show | compare"],
    discard=["rollback 0", JUNOS_EXIT, JUNOS_DELETE],
    status=[JUNOS_STATUS],
    # While a candidate is loaded, the status is read without leaving configuration mode.
    status_loaded=[f"run {JUNOS_STATUS}"],
    commit=["commit", JUNOS_EXIT, JUNOS_DELETE],
    commit_revert_in=["commit confirmed 2", JUNOS_EXIT, JUNOS_DELETE],
    confirm=["configure", "commit", JUNOS_EXIT],
    rollback=["configure", "rollback 1", "commit", JUNOS_EXIT],
    diff_output=JUNOS_DIFF,
    revert_in=120,
    # A Junos commit persists; there is no startup configuration to save.
    saves=False,
)

XR_DIFF = (
    "Building configuration...\n!! IOS XR Configuration 7.3.2\n"
    "+hostname nornir-functional\n+ntp server 192.0.2.1\nend"
)
# `configure terminal`, `abort` and `end` are the static entries of `helpers.py`, which move
# between the prompts. `show commit changes diff` is described in the CRS 5.3 command
# reference; its sample output is not documented, so the diff text follows the `+` legend
# of `show configuration commit changes diff` (System Management Command Reference for
# Cisco 8000 Series Routers). The rollback output is the `rollback configuration last 2`
# sample of the CRS 5.3 command reference, adapted to 1 commit; only `Loading Rollback
# Changes.`, `Committing.` and the last line were checked on the page.
XR_ROLLBACK = (
    "Loading Rollback Changes.\n"
    "Loaded Rollback Changes in 1 sec\n"
    "Committing.\n"
    "1 items committed in 1 sec (0)items/sec\n"
    "Updating.\n"
    "Updated Commit database in 1 sec\n"
    "Configuration successfully rolled back 1 commits."
)

DIALOGUES["cisco_iosxr"] = Dialogue(
    responses={
        **dict.fromkeys(CONFIG_LINES_SENT, ""),
        "show commit changes diff": XR_DIFF,
        "commit": "",
        "rollback configuration last 1": XR_ROLLBACK,
    },
    pending={},
    load=["configure terminal", *CONFIG_LINES_SENT],
    diff=["show commit changes diff"],
    discard=["abort"],
    # IOS-XR commits that wait for confirmation are not supported, so no command reads them.
    status=[],
    commit=["commit", "abort"],
    commit_revert_in=[],
    confirm=[],
    rollback=["rollback configuration last 1"],
    diff_output=XR_DIFF,
    # An IOS-XR commit persists; there is no startup configuration to save.
    saves=False,
)

JOURNEY_PLATFORMS = list(DIALOGUES)
# Platforms without a commit that waits for confirmation.
NO_REVERT_IN_PLATFORMS = {
    "cisco_nxos": "NX-OS has no commit that waits for confirmation",
    "cisco_iosxr": "IOS-XR has no documented command that reports a pending commit",
}
P3_PLATFORMS = [
    pytest.param(platform, marks=pytest.mark.skip(reason=NO_REVERT_IN_PLATFORMS[platform]))
    if platform in NO_REVERT_IN_PLATFORMS
    else platform
    for platform in JOURNEY_PLATFORMS
]


@pytest.fixture
def journey(config_nornir, platform, monkeypatch):
    """Register the sync tasks for the platform, script its responses, and give the host."""
    monkeypatch.setattr(arista_eos, "new_session_name", lambda: EOS_SESSION)
    for name in OPERATION_NAMES:
        OperationRegistry.register(
            operation=name,
            platform=platform,
            connection="scrapli",
            task=getattr(tasks, name),
            replace=True,
        )
    host = next(iter(config_nornir.inventory.hosts))
    dialogue = DIALOGUES[platform]
    script(host, dialogue.responses)
    try:
        yield SimpleNamespace(nr=config_nornir, host=host, dialogue=dialogue)
    finally:
        for name in OPERATION_NAMES:
            OperationRegistry.deregister(operation=name, platform=platform, connection="scrapli")


def run(journey, operation, params=None):
    """Run one Operation on the host and return its result, which must not have failed."""
    result = journey.nr.run_operation(operation, params, connection="scrapli").result()
    host_result = result[journey.host][0]
    assert host_result.exception is None, host_result.exception
    return host_result


@pytest.mark.parametrize("platform", JOURNEY_PLATFORMS)
def test_p1_configure_dry_run_then_commit(journey, monkeypatch):
    d = journey.dialogue
    monkeypatch.setattr(journey.nr.data, "dry_run", True)
    dry = run(journey, Configure, ConfigureInput(config=CONFIG))
    monkeypatch.setattr(journey.nr.data, "dry_run", False)
    real = run(journey, Configure, ConfigureInput(config=CONFIG))

    assert dry.result.committed is False
    assert dry.changed is True
    assert dry.diff == d.diff_output
    assert real.result.committed is True
    assert real.result.saved is d.saves
    assert sent(journey.host) == [
        *d.load, *d.diff, *d.discard,
        *d.load, *d.diff, *d.loaded_status, *d.commit,
    ]  # fmt: skip


@pytest.mark.parametrize("platform", JOURNEY_PLATFORMS)
def test_p2_load_diff_commit_separate_runs(journey):
    d = journey.dialogue
    run(journey, LoadConfig, LoadConfigInput(config=CONFIG))
    diff = run(journey, DiffConfig)
    commit = run(journey, CommitConfig)

    assert diff.result.device_diff == d.diff_output
    assert diff.result.changed is True
    assert commit.result.saved is d.saves
    assert sent(journey.host) == [*d.load, *d.diff, *d.loaded_status, *d.commit]


@pytest.mark.parametrize("platform", P3_PLATFORMS)
def test_p3_commit_with_revert_in_then_confirm(journey):
    d = journey.dialogue
    script(journey.host, d.pending)
    run(journey, LoadConfig, LoadConfigInput(config=CONFIG))
    commit = run(journey, CommitConfig, CommitConfigInput(revert_in=d.revert_in))
    confirm = run(journey, ConfirmCommit)
    status = run(journey, GetCommitStatus)

    assert commit.result.pending_confirmation is True
    assert commit.result.saved is False
    assert confirm.result.saved is d.saves
    assert status.result.pending_confirmation is False
    assert sent(journey.host) == [
        *d.load, *d.loaded_status, *d.commit_revert_in,
        *d.status, *d.confirm,
        *d.status,
    ]  # fmt: skip


@pytest.mark.parametrize("platform", list(NO_REVERT_IN_PLATFORMS))
def test_p3_revert_in_unsupported(journey):
    # NX-OS and IOS-XR raise UnsupportedInput for revert_in before any device command; the
    # candidate stays loaded.
    d = journey.dialogue
    run(journey, LoadConfig, LoadConfigInput(config=CONFIG))
    result = journey.nr.run_operation(
        CommitConfig, CommitConfigInput(revert_in=60), connection="scrapli"
    ).result()[journey.host][0]
    journey.nr.data.reset_failed_hosts()
    discard = run(journey, DiscardConfig)

    assert isinstance(result.exception, UnsupportedInput)
    assert discard.result.discarded is True
    assert sent(journey.host) == [*d.load, *d.discard]


@pytest.mark.parametrize("platform", JOURNEY_PLATFORMS)
def test_rollback_without_pending_commit(journey):
    d = journey.dialogue
    rollback = run(journey, RollbackConfig)

    assert rollback.result.cancelled_pending_commit is False
    assert sent(journey.host) == [*d.status, *d.rollback]


@pytest.mark.parametrize("platform", JOURNEY_PLATFORMS)
def test_discard_removes_candidate(journey):
    # SC-003: the candidate session or file is removed from the device.
    d = journey.dialogue
    run(journey, LoadConfig, LoadConfigInput(config=CONFIG))
    discard = run(journey, DiscardConfig)
    again = run(journey, DiscardConfig)

    assert discard.result.discarded is True
    assert again.result.discarded is False
    assert sent(journey.host) == [*d.load, *d.discard]


@pytest.mark.parametrize("platform", ["arista_eos"])
def test_eos_session_failure_sends_no_line(journey):
    # Review Focus 5: when `configure session` fails, no line reaches the device.
    script(journey.host, {f"configure session {EOS_SESSION}": "% Invalid input"})

    result = journey.nr.run_operation(
        LoadConfig, LoadConfigInput(config=CONFIG), connection="scrapli"
    ).result()[journey.host][0]

    assert isinstance(result.exception, LoadConfigError)
    assert sent(journey.host) == [f"configure session {EOS_SESSION}"]


@pytest.mark.parametrize("platform", ["arista_eos"])
def test_eos_line_failure_aborts_inside_the_session_then_removes_it(journey):
    # `abort` leaves the session from inside it; `configure session <name> abort` then runs
    # in privileged exec.
    script(
        journey.host,
        {
            CONFIG_LINES_SENT[1]: "% Invalid input",
            "abort": ScriptedResponse("", new_prompt="{base_prompt}#"),
        },
    )
    cli = journey.nr.inventory.hosts[journey.host].get_connection("scrapli", journey.nr.config)

    result = journey.nr.run_operation(
        LoadConfig, LoadConfigInput(config=CONFIG), connection="scrapli"
    ).result()[journey.host][0]

    assert isinstance(result.exception, LoadConfigError)
    assert sent(journey.host) == [
        f"configure session {EOS_SESSION}",
        *CONFIG_LINES_SENT,
        "abort",
        f"configure session {EOS_SESSION} abort",
    ]
    assert cli.get_prompt().result == f"{journey.host}#"


# The command that scrapli sends to enter configuration mode on each platform.
ENTER_CONFIGURATION = {"juniper_junos": "configure", "cisco_iosxr": "configure terminal"}


@pytest.mark.parametrize("platform", list(ENTER_CONFIGURATION))
@pytest.mark.parametrize("dry_run", [True, False], ids=["discard", "commit"])
def test_send_configs_enters_configuration_again_after_an_operation(
    journey, monkeypatch, platform, dry_run
):
    # `configure` ends with `exit configuration-mode` (Junos) or `abort` (IOS-XR), which
    # scrapli does not see as a mode change. The tasks then make scrapli read the prompt, so
    # a later `send_configs` on the same connection enters configuration mode again instead
    # of sending its lines at the exec prompt.
    d = journey.dialogue
    monkeypatch.setattr(journey.nr.data, "dry_run", dry_run)
    run(journey, Configure, ConfigureInput(config=CONFIG))
    monkeypatch.setattr(journey.nr.data, "dry_run", False)
    operation = sent(journey.host)

    result = journey.nr.run(task=send_configs, configs=list(CONFIG_LINES))

    assert not result.failed, result[journey.host][0].exception
    after = d.discard if dry_run else [*d.loaded_status, *d.commit]
    assert operation == [*d.load, *d.diff, *after]
    assert sent(journey.host)[len(operation) :] == [
        ENTER_CONFIGURATION[platform],
        *CONFIG_LINES,
    ]


@pytest.mark.parametrize("platform", ["juniper_junos"])
def test_send_configs_enters_configuration_again_after_a_junos_rollback(journey):
    # `rollback_config` ends with `exit configuration-mode` and sends nothing after it, so
    # without the tasks making scrapli read the prompt, the `send_configs` lines would be
    # sent at the exec prompt. (`configure` sends `file delete` in exec after the exit,
    # which already makes scrapli read the prompt.)
    d = journey.dialogue
    run(journey, RollbackConfig)
    operation = sent(journey.host)

    result = journey.nr.run(task=send_configs, configs=list(CONFIG_LINES))

    assert not result.failed, result[journey.host][0].exception
    assert operation == [*d.status, *d.rollback]
    assert sent(journey.host)[len(operation) :] == ["configure", *CONFIG_LINES]
