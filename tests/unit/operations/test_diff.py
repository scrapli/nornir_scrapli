from nornir_scrapli.operations.diff import client_diff


def test_client_diff_lines():
    unified, add, sub = client_diff("a\nb\n", "a\nc\n")
    assert add == ["c"] and sub == ["b"] and unified.startswith("--- running\n+++ candidate")


def test_client_diff_without_change_is_empty():
    assert client_diff("a\nb\n", "a\nb\n") == ("", [], [])


def test_client_diff_unified_format():
    unified, _, _ = client_diff("a\nb\n", "a\nc\n")
    assert unified == "--- running\n+++ candidate\n@@ -1,2 +1,2 @@\n a\n-b\n+c"
