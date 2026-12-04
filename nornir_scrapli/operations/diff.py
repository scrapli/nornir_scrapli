"""Diff of the running configuration and a replace candidate, computed on the client."""

import difflib
from typing import List, Tuple


def client_diff(running: str, candidate: str) -> Tuple[str, List[str], List[str]]:
    """Compare the running configuration with the candidate that replaces it.

    Args:
        running: Running configuration text.
        candidate: Candidate configuration text.

    Returns:
        The diff in the format of `difflib.unified_diff`, the lines the candidate adds,
        and the lines it removes.
    """
    lines = list(
        difflib.unified_diff(
            running.splitlines(),
            candidate.splitlines(),
            fromfile="running",
            tofile="candidate",
            lineterm="",
        )
    )
    additions = [line[1:] for line in lines if line.startswith("+") and not line.startswith("+++")]
    subtractions = [
        line[1:] for line in lines if line.startswith("-") and not line.startswith("---")
    ]
    return "\n".join(lines), additions, subtractions
