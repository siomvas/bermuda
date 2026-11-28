"""Bermuda as a desktop app: the GUI in its own window, not in a browser tab.

The window shows the same page as ``bermuda-gui``. The page comes from a local server, as in ``bermuda-gui``, but the
app starts and stops the server. A link that opens a new tab (an airline website or Google Flights) opens in your
default browser. The CSV and JSON downloads open a save dialog.

To stop the app, close the window or push ⌘Q. If a search runs, the app asks first. Then it stops the search.

While the app is open, it checks the watched searches of the Recent list (see the module watch), and it shows a
macOS notification when a price is at the target or below it.

The window needs pywebview (``pip install "bermuda[app]"``). On macOS, ``scripts/build_mac_app.py`` makes
``Bermuda.app``, which you can open with a double-click.
"""

from __future__ import annotations

import argparse
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

from .gui import App, make_server
from .searchlock import set_program
from .watch import Watcher, system_notifier

# The app has a port that is different from the bermuda-gui port (8765). Thus the app and bermuda-gui can run at the
# same time. The page keeps your settings for each port, thus a fixed port keeps them from one start to the next.
APP_PORT = 8764

TITLE = "Bermuda"
CLOSE_TEXTS = {
    "global.quitConfirmation": "A search runs. Do you want to stop the search and close Bermuda?",
    "global.quit": "Stop and close",
    "global.cancel": "Cancel",
}


def start_server(
    port: int = APP_PORT, cache_file: Path | None = None, costs_file: Path | None = None
) -> tuple[App, ThreadingHTTPServer, str]:
    """Start the GUI server in a background thread. Return the app, the server and the URL of the page.

    If the port is in use, the server uses a free port.
    """
    app = App(cache_file=cache_file, costs_file=costs_file)
    server = make_server(app, port)
    threading.Thread(target=server.serve_forever, name="bermuda-server", daemon=True).start()
    return app, server, f"http://127.0.0.1:{server.server_address[1]}/"


def stop_server(app: App, server: ThreadingHTTPServer) -> None:
    """Stop the searches, the price watch and the server."""
    app.cancel_all()
    server.shutdown()
    server.server_close()


def start_watch(app: App, notify=None) -> Watcher:
    """Start the price watch of the app. ``notify``: the notification function (default: the one of the system)."""
    return Watcher(app, notify=notify or system_notifier(), host="app").start()


def run_window(app: App, url: str) -> None:
    """Show the page in the app window until the user closes it. This needs pywebview."""
    import webview

    webview.settings["ALLOW_DOWNLOADS"] = True  # The CSV and JSON downloads.
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True  # The airline websites and Google Flights.
    window = webview.create_window(
        TITLE,
        url,
        width=1280,
        height=860,
        min_size=(760, 560),
        text_select=True,
        zoomable=True,
        localization=CLOSE_TEXTS,
    )

    def closing() -> None:
        # pywebview reads confirm_close after this event. Thus the app asks only if a search runs.
        window.confirm_close = app.searching()

    window.events.closing += closing
    webview.start(private_mode=False)  # Not private: the page keeps your settings from one start to the next.


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bermuda-app", description="Open the Bermuda GUI in its own window.")
    parser.add_argument(
        "--port",
        type=int,
        default=APP_PORT,
        help=f"the local port (default: {APP_PORT}). If this port is in use, the app uses a free port",
    )
    parser.add_argument("--cache-file", type=Path, help="the location of the page cache (default: ~/.cache/bermuda)")
    parser.add_argument(
        "--costs",
        type=Path,
        metavar="FILE",
        help="the cost file for the estimated total cost (default: ~/.config/bermuda/costs.json)",
    )
    args = parser.parse_args(argv)

    try:
        import webview  # noqa: F401
    except ImportError:
        print(
            'The Bermuda app needs pywebview. Install it with: pip install "bermuda[app]". '
            "Or use bermuda-gui, which opens the GUI in your browser.",
            file=sys.stderr,
        )
        return 1

    set_program("bermuda-app")
    app, server, url = start_server(args.port, args.cache_file, args.costs)
    start_watch(app)
    try:
        run_window(app, url)
    finally:
        stop_server(app, server)
    return 0


if __name__ == "__main__":
    sys.exit(main())
