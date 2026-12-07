r"""Write a text file on the device through its Tcl shell (`tclsh`), on IOS-XE and NX-OS.

Each configuration line is written with one `puts` command inside double quotes. In a
double-quoted Tcl word, `\`, `"`, `$`, `[` and `]` are special, and `{` and `}` are escaped
too so that the line cannot open a braced word. Tcl replaces a backslash followed by any of
these characters with the character itself, so the line reaches the file unchanged.

scrapli_cfg writes the whole file with one `puts [open ...] {...}` command instead, which
breaks on configuration text with unbalanced braces.
"""

import re

from nornir_scrapli.operations._io import Reply, Send, Steps
from nornir_scrapli.operations.platforms.base import DeviceRejected

TCLSH = "tclsh"

# Backslash first, so that the backslashes added for the other characters are kept.
_SPECIAL = ("\\", '"', "$", "[", "]", "{", "}")

# Start of the Tcl error messages that `open` can print instead of a channel name.
_TCL_ERROR = re.compile(
    r"^\s*(%|couldn't |can't |can not |invalid command name|wrong # args|missing "
    r"|extra characters|error )",
    flags=re.MULTILINE,
)


def escape(line: str) -> str:
    """Return the line escaped for a double-quoted Tcl word.

    Args:
        line: One line of text.

    Returns:
        The line with a backslash before each character that is special to Tcl.
    """
    for char in _SPECIAL:
        line = line.replace(char, "\\" + char)
    return line


def _opened(reply: Reply) -> bool:
    return not reply.failed and _TCL_ERROR.search(reply.text) is None


def _silent(reply: Reply) -> bool:
    """Return whether a command that prints nothing on success printed nothing.

    `puts` to a file and `close` return an empty string, so tclsh prints nothing. Any
    output is an error, whether or not scrapli flags it.
    """
    return not reply.failed and not reply.text.strip()


def write_file_steps(path: str, config: str) -> Steps[None]:
    """Write `config` to the file `path` on the device, replacing its content.

    Args:
        path: File on the device, for example `flash:nornir_scrapli_candidate.cfg`.
        config: Text to write; each line of `config.splitlines()` becomes one line.

    Yields:
        Commands for the device, all in the `tclsh` mode.

    Raises:
        DeviceRejected: The device did not open the file, or rejected a line or the close.
            When the file was opened, it is closed (ignoring the reply) before raising.
    """
    reply = yield Send(f'set f [open "{escape(path)}" w]', TCLSH)
    if not _opened(reply):
        raise DeviceRejected(reply.text)
    try:
        for line in config.splitlines():
            reply = yield Send(f'puts $f "{escape(line)}"', TCLSH)
            if not _silent(reply):
                raise DeviceRejected(reply.text)
    except Exception:
        yield Send("close $f", TCLSH)
        raise
    reply = yield Send("close $f", TCLSH)
    if not _silent(reply):
        raise DeviceRejected(reply.text)
