import threading
from pathlib import Path

import pytest

from bermuda.gui import SEARCH_THREAD_PREFIX

SEARCH_STOP_SECONDS = 15


@pytest.fixture(autouse=True)
def no_user_zone_file(monkeypatch):
    """Use only the built-in zones. A zone file in the home directory of the user must not change the tests."""
    monkeypatch.setenv("BERMUDA_ZONES", str(Path(__file__).parent / "data" / "no-user-zones.json"))


@pytest.fixture(autouse=True, scope="session")
def session_cache_dir(tmp_path_factory):
    """Use a cache directory of the tests for all of the session, also between two tests.

    The tests must not use the search lock or the page cache of the user. If they did, a test could stop a
    search of the user (or the reverse), because they use the same lock file. This directory is for the
    code that runs between two tests, when the fixture below has ended.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("XDG_CACHE_HOME", str(tmp_path_factory.mktemp("xdg-cache-session")))
        yield


@pytest.fixture(autouse=True)
def private_cache_dir(monkeypatch, tmp_path_factory):
    """Give each test a new cache directory, and thus its own search lock."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path_factory.mktemp("xdg-cache")))


@pytest.fixture(autouse=True)
def searches_stop_with_the_test(private_cache_dir):
    """Wait for the search threads of the test to stop before the next test starts.

    A search thread that continues into the next test can change that test, for example its search lock.
    If a search does not stop, the test fails.
    """
    yield
    left = [t for t in threading.enumerate() if t.name.startswith(SEARCH_THREAD_PREFIX)]
    for thread in left:
        thread.join(SEARCH_STOP_SECONDS)
    if still := [t.name for t in left if t.is_alive()]:
        pytest.fail(f"These searches did not stop at the end of the test: {', '.join(still)}")
