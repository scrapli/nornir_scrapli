"""Stateless command handlers shared by the static NOS definitions."""

import time

from functional.constants import (
    CONFIG_LINES,
    FIRST_SECRET,
    INTERACTIVE_COMMAND,
    INTERACTIVE_CONFIRMATION,
    INTERACTIVE_RESPONSE,
    MULTISTEP_COMMAND,
    PASSWORD,
    PASSWORD_PROMPT,
    SECOND_COMMAND,
    SECOND_SECRET,
    SHOW_VERSION_COMMAND,
    SLOW_RESPONSE_DELAY,
    TIMEOUT_FAILURE_HOST,
    expected_clock_output,
    expected_config_prompt,
    expected_default_prompt,
    expected_version_output,
)


class Device:
    def __init__(self, configuration_file=None):
        self.configuration_file = configuration_file


def version(_device, *, base_prompt, current_prompt, command):
    if base_prompt == TIMEOUT_FAILURE_HOST:
        time.sleep(SLOW_RESPONSE_DELAY)
    return expected_version_output(base_prompt)


def clock(_device, *, base_prompt, current_prompt, command):
    return expected_clock_output(base_prompt)


def _leave_shell(_device, *, base_prompt, current_prompt, command):
    if current_prompt == f"{base_prompt}%":
        return {"output": "", "new_prompt": f"{base_prompt}>"}
    return True


def commands_for(platform):
    low = "{base_prompt}>"
    privileged = "{base_prompt}#"
    default = expected_default_prompt("{base_prompt}", platform)
    config = expected_config_prompt("{base_prompt}", platform)
    rejection = {
        "cisco_iosxe": "% Invalid input detected",
        "cisco_nxos": "% Invalid command at '^' marker.",
        "cisco_iosxr": "% Invalid input detected",
        "arista_eos": "% Invalid input",
        "juniper_junos": "syntax error: unknown command",
    }[platform]
    commands = {
        "_default_": {"output": rejection},
        "exit": {"output": True},
        SHOW_VERSION_COMMAND: {"output": version, "prompt": default},
        SECOND_COMMAND: {"output": clock, "prompt": default},
        INTERACTIVE_COMMAND: {
            "output": INTERACTIVE_CONFIRMATION.removesuffix(" [confirm]"),
            "prompt": default,
            "new_prompt": "[confirm]",
        },
        INTERACTIVE_RESPONSE: {
            "output": "Logging cleared for {base_prompt}",
            "prompt": "[confirm]",
            "new_prompt": default,
        },
        MULTISTEP_COMMAND: {
            "output": "First password",
            "prompt": default,
            "new_prompt": PASSWORD_PROMPT,
        },
        FIRST_SECRET: {
            "output": "Second password",
            "prompt": PASSWORD_PROMPT,
            "new_prompt": PASSWORD_PROMPT,
        },
        SECOND_SECRET: {
            "output": "Transfer complete for {base_prompt}",
            "prompt": PASSWORD_PROMPT,
            "new_prompt": default,
        },
    }
    commands.update({line: {"output": "", "prompt": config} for line in CONFIG_LINES})
    # Mode changes of the platform definitions in scrapli, used by the configuration
    # Operations. ScriptedShell records these commands like any other.
    if platform == "juniper_junos":
        shell = "{base_prompt}%"
        commands.update(
            {
                "configure": {"output": "", "prompt": low, "new_prompt": config},
                "exit configuration-mode": {"output": "", "prompt": config, "new_prompt": low},
                "start shell": {"output": "", "prompt": low, "new_prompt": shell},
                # "exit" in the shell returns to exec mode; anywhere else it closes the session.
                "exit": {"output": _leave_shell, "prompt": [low, privileged, config, shell]},
            }
        )
        startup = (
            "set cli screen-length 0",
            "set cli screen-width 511",
            "set cli complete-on-space off",
        )
    else:
        commands.update(
            {
                "configure terminal": {"output": "", "prompt": privileged, "new_prompt": config},
                "end": {"output": "", "prompt": config, "new_prompt": privileged},
            }
        )
        if platform == "arista_eos":
            session = "{base_prompt}(config-s-nornir)#"
            commands.update(
                {
                    "configure session nornir_scrapli_test": {
                        "output": "",
                        "prompt": privileged,
                        "new_prompt": session,
                    },
                    "end": {"output": "", "prompt": [config, session], "new_prompt": privileged},
                }
            )
        if platform in ("cisco_iosxe", "cisco_nxos"):
            tcl = "{base_prompt}(tcl)#" if platform == "cisco_iosxe" else "{base_prompt}-tcl#"
            commands.update(
                {
                    "tclsh": {"output": "", "prompt": privileged, "new_prompt": tcl},
                    "tclquit": {"output": "", "prompt": tcl, "new_prompt": privileged},
                }
            )
        if platform == "cisco_iosxr":
            commands["abort"] = {"output": "", "prompt": config, "new_prompt": privileged}
        if platform != "cisco_iosxr":
            commands.update(
                {
                    "enable": {"output": "", "prompt": low, "new_prompt": "Password:"},
                    PASSWORD: {"output": "", "prompt": "Password:", "new_prompt": privileged},
                    "disable": {"output": "", "prompt": privileged, "new_prompt": low},
                }
            )
        width = {"cisco_iosxe": 512, "cisco_nxos": 511, "cisco_iosxr": 512, "arista_eos": 32767}
        startup = ("term len 0", f"term width {width[platform]}")
    commands.update({command: {"output": "", "prompt": default} for command in startup})
    return commands
