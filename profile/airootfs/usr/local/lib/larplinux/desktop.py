"""Per-user desktop integration. Always run these actions without privileges."""
from pathlib import Path
import re
import subprocess
import time

from catalog import SYSTEM

SETTINGS = Path.home() / ".config/larplinux"


def _xf(*args):
    return subprocess.run(["/usr/bin/xfconf-query", "-c", "xfce4-desktop", *args],
                          timeout=5, capture_output=True, check=True, text=True).stdout


def set_wallpaper(path=None):
    """Apply a solid backdrop or a user-supplied local file to existing monitors."""
    monitors = set()
    for _ in range(8):
        settings = _xf("-l")
        monitors = set(re.findall(r"^(/backdrop/screen\d+/monitor[^/\n]+)/workspace\d+/", settings, re.M))
        if monitors:
            break
        time.sleep(0.35)
    if not monitors:
        # Keep the display names returned by XRandR as a single argument each.
        output = subprocess.run(["/usr/bin/xrandr", "--query"], timeout=4, check=True,
                                capture_output=True, text=True).stdout
        monitors = {f"/backdrop/screen0/monitor{m}" for m in
                    re.findall(r"^([A-Za-z0-9._-]+) connected", output, re.M)}
    if not monitors:
        raise OSError("Монитор не найден")
    for monitor in monitors:
        prefix = monitor + "/workspace0/"
        _xf("-p", prefix + "color-style", "-n", "-t", "int", "-s", "0")
        _xf("-p", prefix + "rgba1", "-n", "-a",
            "-t", "double", "-s", "0.063", "-t", "double", "-s", "0.075",
            "-t", "double", "-s", "0.086", "-t", "double", "-s", "1.0")
        if path:
            _xf("-p", prefix + "last-image", "-n", "-t", "string", "-s", str(path.absolute()))
        _xf("-p", prefix + "image-style", "-n", "-t", "int", "-s", "5" if path else "0")


def configure_session():
    SETTINGS.mkdir(parents=True, exist_ok=True)
    marker = SETTINGS / "desktop-v1"
    if not marker.exists():
        supplied = next((p for p in (SYSTEM / "wallpaper.jpg", SYSTEM / "wallpaper.png")
                         if p.is_file()), None)
        set_wallpaper(supplied)
        marker.touch()
