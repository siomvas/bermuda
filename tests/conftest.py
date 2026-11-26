from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def no_user_zone_file(monkeypatch):
    """Use only the built-in zones. A zone file in the home directory of the user must not change the tests."""
    monkeypatch.setenv("BERMUDA_ZONES", str(Path(__file__).parent / "data" / "no-user-zones.json"))


@pytest.fixture(autouse=True, scope="session")
def session_cache_dir(tmp_path_factory):
    """Use a cache directory of the tests for all of the session, also between two tests.

    The tests must not use the search lock or the page cache of the user. If they did, a test could stop a
    search of the user (or the reverse), because they use the same lock file. Some tests do not wait for
    the end of their search. Its thread can continue after the test, when the fixture below has ended.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("XDG_CACHE_HOME", str(tmp_path_factory.mktemp("xdg-cache-session")))
        yield


@pytest.fixture(autouse=True)
def private_cache_dir(monkeypatch, tmp_path_factory):
    """Give each test a new cache directory, and thus its own search lock."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path_factory.mktemp("xdg-cache")))
