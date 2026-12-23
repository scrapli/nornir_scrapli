"""The registration example of the configuration Operations page runs as written."""

import re
from pathlib import Path

import pytest

from nornir.core.operations import OperationRegistry
from nornir_scrapli.operations import tasks

PAGE = Path(__file__).parents[3] / "docs" / "user_guide" / "config_operations.md"


@pytest.fixture
def deregister_after():
    yield
    OperationRegistry.deregister(operation="configure", platform="arista_eos", connection="scrapli")


def test_docs_registration_example_runs(deregister_after):
    blocks = re.findall(r"```python\n(.*?)```", PAGE.read_text(encoding="utf-8"), re.DOTALL)
    assert blocks, "the page has no python code block"
    exec(compile(blocks[0], str(PAGE), "exec"), {})

    registered = OperationRegistry.get("configure", "arista_eos", "scrapli")
    assert registered.task is tasks.configure
