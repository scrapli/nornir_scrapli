import importlib.metadata
import subprocess
import sys


def test_core_import_does_not_load_operations():
    code = (
        "import sys, nornir_scrapli, nornir_scrapli.tasks; "
        "assert 'nornir_operations' not in sys.modules; assert 'pydantic' not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_operations_package_imports_catalog():
    import nornir_scrapli.operations  # noqa: F401

    assert "nornir_operations" in sys.modules


def test_no_operation_task_entry_points():
    eps = importlib.metadata.entry_points(group="nornir.plugins.operation_tasks")
    assert [ep for ep in eps if ep.value.startswith("nornir_scrapli")] == []
