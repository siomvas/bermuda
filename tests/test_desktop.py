"""The desktop app (bermuda-app). The tests do not open a window: they do not need pywebview."""

import sys
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from bermuda import desktop
from bermuda.gui import App, _index_html


def test_the_app_server_serves_the_page_and_stops(tmp_path):
    app, server, url = desktop.start_server(port=0, cache_file=tmp_path / "cache.sqlite3")
    assert url.startswith("http://127.0.0.1:")
    with urllib.request.urlopen(url, timeout=5) as response:
        assert response.status == 200
        assert b"Bermuda" in response.read()
    desktop.stop_server(app, server)
    with pytest.raises(urllib.error.URLError):
        urllib.request.urlopen(url, timeout=2)


def test_searching_is_true_only_while_a_search_runs():
    app = App()
    assert not app.searching()
    app.jobs["a"] = SimpleNamespace(state="done")
    assert not app.searching()
    app.jobs["b"] = SimpleNamespace(state="running")
    assert app.searching()


def test_without_pywebview_the_app_tells_how_to_install_it(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "webview", None)  # The import of webview fails.
    assert desktop.main([]) == 1
    assert 'pip install "bermuda[app]"' in capsys.readouterr().err


def test_the_download_links_ask_for_a_download():
    # In the app window, a link without the download attribute shows the JSON file in place of the page.
    page = _index_html().decode()
    assert 'trips.csv" download>' in page
    assert 'trips.json" download>' in page
