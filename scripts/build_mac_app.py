"""Make Bermuda.app for macOS, which you can open with a double-click.

Usage::

    uv run --extra app --group mac-app python scripts/build_mac_app.py

The script makes the icon, then PyInstaller puts Python, Bermuda and pywebview in ``dist/Bermuda.app``. The app
does not need uv, Python or this folder. Drag it to your Applications folder.

The app has an ad-hoc signature, not a Developer ID. On the Mac that made it, it opens with a double-click. If you
copy it to a different Mac, macOS blocks it the first time. Then open System Settings > Privacy & Security, and push
Open Anyway.

The app is for the processor of the Mac that made it (Apple silicon or Intel).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "packaging" / "macos" / "Bermuda.spec"
WORK = ROOT / "build" / "mac-app"
DIST = ROOT / "dist"

# The colours of the GUI: signal yellow and ink.
SIGNAL = (0xFF, 0xCC, 0x00, 0xFF)
INK = (0x16, 0x18, 0x1D, 0xFF)


def draw_icon(size: int = 1024):
    """Return the icon: a yellow sign with a triangle of three airports. You fly home → hub → destination; the
    dashed line is the direct flight that Bermuda does not use."""
    from PIL import Image, ImageDraw, ImageFilter

    scale = 4  # Draw at 4 times the size, then reduce the size. This makes smooth edges.
    s = size * scale

    def px(v: float) -> int:
        return round(v * s / 1024)

    # The shape of a macOS icon: a rounded square of 824 in 1024, with a soft shadow.
    shadow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((px(100), px(112), px(924), px(936)), radius=px(185), fill=(0, 0, 0, 90))
    image = shadow.filter(ImageFilter.GaussianBlur(px(14)))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((px(100), px(100), px(924), px(924)), radius=px(185), fill=SIGNAL)

    home, hub, dest = (312, 626), (512, 280), (712, 626)

    # The dashed direct flight.
    dashes = 9
    for i in range(dashes):
        if i % 2 == 0:
            x0 = home[0] + (dest[0] - home[0]) * i / dashes
            x1 = home[0] + (dest[0] - home[0]) * (i + 1) / dashes
            draw.line((px(x0), px(home[1]), px(x1), px(home[1])), fill=INK, width=px(22))
    # The two flights through the hub.
    for a, b in ((home, hub), (hub, dest)):
        draw.line((px(a[0]), px(a[1]), px(b[0]), px(b[1])), fill=INK, width=px(42))

    def circle(centre: tuple[int, int], radius: float, fill) -> None:
        x, y = centre
        draw.ellipse((px(x - radius), px(y - radius), px(x + radius), px(y + radius)), fill=fill)

    for airport in (home, dest):  # Home and destination: rings.
        circle(airport, 60, INK)
        circle(airport, 30, SIGNAL)
    circle(hub, 64, INK)  # The hub: a full circle.

    return image.resize((size, size), Image.Resampling.LANCZOS)


def make_icns(path: Path) -> None:
    """Write the icon as an .icns file, with all the sizes of a macOS iconset."""
    from PIL import Image

    big = draw_icon(1024)
    iconset = path.with_suffix(".iconset")
    shutil.rmtree(iconset, ignore_errors=True)
    iconset.mkdir(parents=True)
    for points in (16, 32, 128, 256, 512):
        for factor in (1, 2):
            pixels = points * factor
            name = f"icon_{points}x{points}{'@2x' if factor == 2 else ''}.png"
            big.resize((pixels, pixels), Image.Resampling.LANCZOS).save(iconset / name)
    subprocess.run(["iconutil", "--convert", "icns", "--output", str(path), str(iconset)], check=True)
    shutil.rmtree(iconset)


def main() -> int:
    if sys.platform != "darwin":
        print("Bermuda.app is for macOS. Make it on a Mac.", file=sys.stderr)
        return 1
    try:
        import PyInstaller.__main__
        import webview  # noqa: F401

        from bermuda import __version__ as version
    except ImportError:
        print("Use: uv run --extra app --group mac-app python scripts/build_mac_app.py", file=sys.stderr)
        return 1

    WORK.mkdir(parents=True, exist_ok=True)
    icon = WORK / "Bermuda.icns"
    make_icns(icon)
    os.environ["BERMUDA_VERSION"] = version
    os.environ["BERMUDA_ICON"] = str(icon)
    PyInstaller.__main__.run(
        [str(SPEC), "--noconfirm", "--clean", "--distpath", str(DIST), "--workpath", str(WORK / "pyinstaller")]
    )

    app = DIST / "Bermuda.app"
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
    shutil.rmtree(DIST / "Bermuda", ignore_errors=True)  # The folder that PyInstaller puts in the app.
    size = sum(f.stat().st_size for f in app.rglob("*") if f.is_file() and not f.is_symlink())
    print(f"\nBermuda {version}: {app} ({size / 1e6:.0f} MB). Drag it to your Applications folder.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
