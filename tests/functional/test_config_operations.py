"""Functional tests of the configuration Operations over FakeNOS."""

import pytest

from functional.config_script import script, sent
from functional.constants import expected_default_prompt
from nornir_scrapli.tasks import send_command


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
