from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def no_user_zone_file(monkeypatch):
    """Use only the built-in zones. A zone file in the home directory of the user must not change the tests."""
    monkeypatch.setenv("BERMUDA_ZONES", str(Path(__file__).parent / "data" / "no-user-zones.json"))
