"""Make the Claude Desktop bundle (.mcpb) for the Bermuda MCP server.

The bundle uses the server type "uv" (MCPB manifest 0.4). Claude Desktop reads the
``pyproject.toml`` of the bundle, and it installs Python and the dependencies with uv. Thus one
bundle works on macOS, Windows and Linux, and the user does not use a terminal.

The bundle contains:

* ``manifest.json``: the name, the description, the tools and the settings (``user_config``).
* ``pyproject.toml`` and ``uv.lock``: the dependency on ``bermuda[mcp]``, with the tested versions.
* ``.python-version``: the Python version that uv installs. Without it, uv can select a new Python
  version that the CI does not test.
* ``wheels/bermuda-<version>-py3-none-any.whl``: Bermuda. Thus the bundle does not need the repository.
* ``server/main.py``: it starts ``bermuda.mcp_server``.
* ``icon.png``, ``README.md`` and ``LICENSE``.

Usage, in a clone of the repository:

    uv run --frozen python scripts/build_mcpb.py            # Writes dist/bermuda-<version>.mcpb
    uv run --frozen python scripts/build_mcpb.py --no-lock  # Without uv.lock (no network)

To examine the manifest, use the MCPB command-line tool:

    npx -y @anthropic-ai/mcpb@2.1.2 validate build/mcpb/manifest.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import struct
import subprocess
import sys
import zipfile
import zlib
from pathlib import Path

from bermuda import __version__
from bermuda.mcp_server import DEFAULT_MAX_REQUESTS, HIGHEST_MAX_REQUESTS, LOWEST_MAX_REQUESTS, build_server

ROOT = Path(__file__).resolve().parent.parent
BUNDLE_PYTHON = "3.13"  # The CI tests this version. Most compiled dependencies have wheels for it.
REPO = "https://github.com/siomvas/bermuda"

LONG_DESCRIPTION = """\
Bermuda finds the lowest price for a trip from A to B through a hub airport, for example
London → Vienna → Thessaloniki. The prices come from the public pages of Google Flights.

Ask Claude, for example: *Find me a low-cost return trip from London to Thessaloniki.
Out 15–22 Dec, back 7–15 Jan.*

- Bermuda finds two separate tickets with a stop at a hub, and one-ticket connections.
- A search takes some minutes. Claude tells you the progress.
- **2 tickets is a self-transfer.** If the first flight is late and you miss the second flight,
  the airline does not help you.
- The prices can change. Before you book, make sure that the price is correct on the website of the airline.

Bermuda is not a Google product. Google can block your IP address for some time if you send too
many requests. Thus Bermuda does only one search at a time, with a limit of requests.
"""

SERVER_MAIN = '''\
"""Start the Bermuda MCP server. Claude Desktop runs this file with uv (see manifest.json)."""

from bermuda.mcp_server import main

raise SystemExit(main())
'''

BUNDLE_README = f"""\
# Bermuda for Claude Desktop

This file is a Claude Desktop extension. To install it, double-click the `.mcpb` file, or drag it
into the Claude Desktop window. For the full instructions, see {REPO}/blob/main/docs/agents.md.

Bermuda is free software under the GNU General Public License v3.0 or later (see LICENSE).
"""


def tool_list() -> list[dict[str, str]]:
    """Return the name and the first line of the description of each tool, from the server."""
    tools = asyncio.run(build_server().list_tools())
    return [{"name": t.name, "description": (t.description or "").strip().splitlines()[0]} for t in tools]


def manifest(wheel: str) -> dict:
    return {
        "manifest_version": "0.4",
        "name": "bermuda",
        "display_name": "Bermuda flight search",
        "version": __version__,
        "description": "Find low-cost return flights from A to B through a hub airport, with prices from Google Flights.",
        "long_description": LONG_DESCRIPTION,
        "author": {"name": "Vasilis Siomos", "url": "https://github.com/siomvas"},
        "repository": {"type": "git", "url": f"{REPO}.git"},
        "homepage": REPO,
        "documentation": f"{REPO}/blob/main/docs/agents.md",
        "support": f"{REPO}/issues",
        "icon": "icon.png",
        "server": {
            "type": "uv",
            "entry_point": "server/main.py",
            "mcp_config": {
                "command": "uv",
                "args": ["run", "--directory", "${__dirname}", "server/main.py"],
                "env": {
                    "BERMUDA_CURRENCY": "${user_config.currency}",
                    "BERMUDA_MAX_REQUESTS": "${user_config.max_requests}",
                },
            },
        },
        "tools": tool_list(),
        "keywords": ["flights", "travel", "google flights", "low cost", "schengen"],
        "license": "GPL-3.0-or-later",
        # Bermuda sends the airports and the dates of each search to Google.
        "privacy_policies": ["https://policies.google.com/privacy"],
        "compatibility": {"platforms": ["darwin", "win32", "linux"], "runtimes": {"python": ">=3.10"}},
        "user_config": {
            "currency": {
                "type": "string",
                "title": "Currency",
                "description": "The currency of the prices: a 3-letter code, for example GBP, EUR or USD.",
                "default": "GBP",
                "required": False,
            },
            "max_requests": {
                "type": "number",
                "title": "Maximum requests for each search",
                "description": "Bermuda stops a search after this number of requests to Google. A higher number "
                "allows longer date ranges, but Google can block your IP address for some time.",
                "default": DEFAULT_MAX_REQUESTS,
                "min": LOWEST_MAX_REQUESTS,
                "max": HIGHEST_MAX_REQUESTS,
                "required": False,
            },
        },
    }


def bundle_pyproject(wheel: str) -> str:
    # No [build-system]: uv installs only the dependencies, and not this directory as a package.
    return f"""\
[project]
name = "bermuda-mcp-bundle"
version = "{__version__}"
description = "The Bermuda MCP server for Claude Desktop."
requires-python = ">=3.10"
dependencies = ["bermuda[mcp]"]

[tool.uv.sources]
bermuda = {{ path = "wheels/{wheel}" }}
"""


def icon_png(size: int = 512) -> bytes:
    """Return a simple icon: a white triangle on a blue square with round corners."""
    blue, white = (11, 95, 165), (255, 255, 255)
    corner = size * 0.18
    top, left, right = (size * 0.5, size * 0.2), (size * 0.18, size * 0.76), (size * 0.82, size * 0.76)

    def inside_square(x: float, y: float) -> bool:
        cx = min(max(x, corner), size - corner)
        cy = min(max(y, corner), size - corner)
        return (x - cx) ** 2 + (y - cy) ** 2 <= corner**2

    def inside_triangle(x: float, y: float) -> bool:
        def side(a: tuple[float, float], b: tuple[float, float]) -> float:
            return (b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0])

        s1, s2, s3 = side(top, left), side(left, right), side(right, top)
        return (s1 >= 0 and s2 >= 0 and s3 >= 0) or (s1 <= 0 and s2 <= 0 and s3 <= 0)

    rows = bytearray()
    samples = ((0.25, 0.25), (0.75, 0.25), (0.25, 0.75), (0.75, 0.75))
    for py in range(size):
        rows.append(0)  # PNG filter type: none.
        for px in range(size):
            r = g = b = 0.0
            covered = 0
            for dx, dy in samples:
                x, y = px + dx, py + dy
                if inside_square(x, y):
                    color = white if inside_triangle(x, y) else blue
                    r, g, b, covered = r + color[0], g + color[1], b + color[2], covered + 1
            k = covered or 1
            rows += bytes((round(r / k), round(g / k), round(b / k), round(255 * covered / len(samples))))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)  # 8 bits, RGBA.
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(bytes(rows), 9))
        + chunk(b"IEND", b"")
    )


def run(*command: str, cwd: Path = ROOT) -> None:
    print("+", " ".join(command), file=sys.stderr)
    subprocess.run(command, cwd=cwd, check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Make the Claude Desktop bundle (.mcpb) for the Bermuda MCP server.")
    parser.add_argument(
        "--out", type=Path, default=ROOT / "dist", help="the directory for the .mcpb file (default: dist)"
    )
    parser.add_argument(
        "--stage", type=Path, default=ROOT / "build" / "mcpb", help="the work directory (default: build/mcpb)"
    )
    parser.add_argument("--no-lock", action="store_true", help="do not write uv.lock (this step needs the network)")
    args = parser.parse_args()

    stage: Path = args.stage
    if stage.exists():
        shutil.rmtree(stage)
    (stage / "wheels").mkdir(parents=True)
    (stage / "server").mkdir()
    run("uv", "build", "--wheel", "--out-dir", str(stage / "wheels"))
    wheels = sorted((stage / "wheels").glob(f"bermuda-{__version__}-*.whl"))
    if len(wheels) != 1:
        raise SystemExit(f"expected one wheel for version {__version__}, found {[w.name for w in wheels]}")
    wheel = wheels[0].name
    for extra in (stage / "wheels").iterdir():
        if extra.name != wheel:
            extra.unlink()  # uv build can also leave a .gitignore file.

    (stage / "manifest.json").write_text(
        json.dumps(manifest(wheel), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (stage / "pyproject.toml").write_text(bundle_pyproject(wheel), encoding="utf-8")
    (stage / ".python-version").write_text(BUNDLE_PYTHON + "\n", encoding="utf-8")
    (stage / "server" / "main.py").write_text(SERVER_MAIN, encoding="utf-8")
    (stage / "README.md").write_text(BUNDLE_README, encoding="utf-8")
    (stage / "icon.png").write_bytes(icon_png())
    shutil.copy(ROOT / "LICENSE", stage / "LICENSE")
    if not args.no_lock:
        run("uv", "lock", "--directory", str(stage))

    args.out.mkdir(parents=True, exist_ok=True)
    target = args.out / f"bermuda-{__version__}.mcpb"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as bundle:
        for path in sorted(p for p in stage.rglob("*") if p.is_file()):
            bundle.write(path, path.relative_to(stage).as_posix())
    print(f"{target} ({target.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
