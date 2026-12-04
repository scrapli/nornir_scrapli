from nornir_scrapli.operations.diff import client_diff


def test_client_diff_lines():
    unified, add, sub = client_diff("a\nb\n", "a\nc\n")
    assert add == ["c"] and sub == ["b"] and unified.startswith("--- running\n+++ candidate")


def test_client_diff_without_change_is_empty():
    assert client_diff("a\nb\n", "a\nb\n") == ("", [], [])


def test_client_diff_unified_format():
    unified, _, _ = client_diff("a\nb\n", "a\nc\n")
    assert unified == "--- running\n+++ candidate\n@@ -1,2 +1,2 @@\n a\n-b\n+c"


def test_client_diff_keeps_lines_that_start_with_markers():
    unified, add, sub = client_diff("-- x\nkeep\n", "++ y\nkeep\n")
    assert add == ["++ y"] and sub == ["-- x"]
    assert unified.splitlines()[:2] == ["--- running", "+++ candidate"]
    assert "+++ y" in unified.splitlines() and "--- x" in unified.splitlines()
