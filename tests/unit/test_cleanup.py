import asyncio
import time

import pytest
from scrapli import Cli
from scrapli.exceptions import CancelledException, TimeoutException
from scrapli.session import Options as SessionOptions

from nornir_scrapli import cleanup
from nornir_scrapli.cleanup import cleanup_options, finish_cleanup


@pytest.mark.asyncio
async def test_finish_cleanup_returns_result():
    assert await finish_cleanup(asyncio.sleep(0, "done")) == "done"


@pytest.mark.asyncio
async def test_finish_cleanup_raises_cleanup_error():
    async def fail():
        raise OSError("cleanup failed")

    with pytest.raises(OSError, match="cleanup failed"):
        await finish_cleanup(fail())


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", [False, True])
async def test_finish_cleanup_finishes_before_raising_repeated_cancellation(fails):
    finished = []

    async def clean():
        await asyncio.sleep(0.1)
        finished.append(True)
        if fails:
            raise OSError("cleanup failed")

    task = asyncio.ensure_future(finish_cleanup(clean()))
    for _ in range(3):
        await asyncio.sleep(0.01)
        task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert finished == [True]


def make_connection(session_limit):
    return Cli("host", session_options=SessionOptions(operation_timeout_ns=session_limit))


@pytest.mark.parametrize("task_limit,session_limit", [(None, None), (None, 5), (7, None), (7, 0)])
def test_cleanup_options_keep_a_limit_that_is_set(task_limit, session_limit):
    with cleanup_options(make_connection(session_limit), task_limit) as options:
        assert options == {"operation_timeout_ns": task_limit}


@pytest.mark.parametrize("task_limit,session_limit", [(0, None), (0, 5), (None, 0), (0, 0)])
def test_cleanup_options_stop_an_operation_without_limit(monkeypatch, task_limit, session_limit):
    monkeypatch.setattr(cleanup, "CLEANUP_TIMEOUT_S", 0.05)
    with pytest.raises(TimeoutException, match=r"0\.05 seconds"):
        with cleanup_options(make_connection(session_limit), task_limit) as options:
            # a limit passed here would replace the disabled limit of the connection
            assert options["operation_timeout_ns"] == task_limit
            deadline = time.monotonic() + 5
            while not options["cancel"].cancelled:
                assert time.monotonic() < deadline
                time.sleep(0.01)
            raise CancelledException


def test_cleanup_options_stop_the_timer_when_the_operation_ends(monkeypatch):
    monkeypatch.setattr(cleanup, "CLEANUP_TIMEOUT_S", 0.05)
    with cleanup_options(make_connection(None), 0) as options:
        pass
    time.sleep(0.15)
    assert not options["cancel"].cancelled
