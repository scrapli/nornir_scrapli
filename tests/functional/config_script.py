"""Scripted command responses and a log of received commands for FakeNOS hosts.

Findings about FakeNOS 1.2.1 (read from `fakenos/plugins/shell/cmd_shell.py`):

- A callable `_default_` output is never called. `CMDShell.default` reads
  `commands["_default_"]["output"]` and, when the command is not in `commands` and that
  value is callable, replaces it with the text "An error occurred related to the command
  function". Only a string works as `_default_` output.
- A callable output of a command that is in `commands` keeps the current prompt, unless
  it returns a dict with `new_prompt`. A static entry with `new_prompt` changes the prompt.
  Neither applies to `_default_`, whose prompt is never changed.
- The shell copies `commands` into a plain `dict` for each session, so a `dict` subclass
  with `__missing__` cannot serve as a default either.

So the harness replaces the `CMDShell` plugin with `ScriptedShell`, which FakeNOS accepts
as `net.shell_plugins["CMDShell"]`. For each command line it records the line, then answers
from the script of the host (keyed by base prompt), moving to `new_prompt` when the
`ScriptedResponse` has one. A command that is not scripted goes to the standard FakeNOS
handling: the static entries of `commands_for` (mode changes, startup commands) and, for
anything else, the platform's rejection text. Scripted commands take priority over static
entries and ignore the entry's `prompt` condition.

A `ScriptedResponse` with a `question` (for example the `Destination filename [x]?` of an
IOS-XE `copy`) shows the question as the prompt and writes nothing. The next line, an empty
line included, is the answer: it is not recorded, the output is written and the prompt
returns to `new_prompt` or to the prompt shown before the question.

The log holds every command the host received, including the startup commands that scrapli
sends when it opens the connection. The `config_nornir` fixture opens the connection and
then calls `reset`, so tests see only the commands they cause.
"""

import threading
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass

from fakenos.plugins.shell.cmd_shell import CMDShell


@dataclass(frozen=True)
class ScriptedResponse:
    """Output for a command, and the prompt to show afterwards when it changes.

    With `question`, the question is shown first and the output follows the answer.
    """

    output: str
    new_prompt: str | None = None
    question: str | None = None


_lock = threading.Lock()
Response = str | ScriptedResponse
_scripts: dict[str, dict[str, Response | list[Response]]] = {}
_sent: defaultdict[str, list[str]] = defaultdict(list)


def script(host: str, responses: Mapping[str, Response | list[Response]]) -> None:
    """Set the output to return for each command on the host whose base prompt is `host`.

    A list gives the responses in the order the command receives them; the last one
    answers every later time.
    """
    with _lock:
        _scripts.setdefault(host, {}).update(
            {line: list(r) if isinstance(r, list) else r for line, r in responses.items()}
        )


def sent(host: str) -> list[str]:
    """Return every command the host received, in order."""
    with _lock:
        return list(_sent[host])


def reset() -> None:
    """Remove all scripts and all recorded commands."""
    with _lock:
        _scripts.clear()
        _sent.clear()


class ScriptedShell(CMDShell):
    """FakeNOS shell that records each command and answers scripted ones."""

    _answer: tuple[str, str] | None = None

    def _take_answer(self) -> bool:
        """Answer the question shown, if one is; return whether one was shown."""
        if self._answer is None:
            return False
        output, prompt = self._answer
        self._answer = None
        self.prompt = prompt
        self.writeline(output)
        return True

    def emptyline(self) -> bool:
        self._take_answer()
        return False

    def default(self, line: str) -> bool:
        if self._take_answer():
            return False
        with _lock:
            _sent[self.base_prompt].append(line)
            response = _scripts.get(self.base_prompt, {}).get(line)
            if isinstance(response, list):
                response = response.pop(0) if len(response) > 1 else response[0]
        if response is None:
            return super().default(line)
        if isinstance(response, ScriptedResponse):
            output, new_prompt = response.output, response.new_prompt
            if response.question is not None:
                after = (
                    self.prompt
                    if new_prompt is None
                    else new_prompt.format(base_prompt=self.base_prompt)
                )
                self._answer = (output.replace("{base_prompt}", self.base_prompt), after)
                self.prompt = response.question.format(base_prompt=self.base_prompt)
                return False
        else:
            output, new_prompt = response, None
        if new_prompt is not None:
            self.prompt = new_prompt.format(base_prompt=self.base_prompt)
        self.writeline(output.replace("{base_prompt}", self.base_prompt))
        return False
