"""Open the web page as an app window.

Microsoft Edge ships with Windows 10/11, so it is used in "--app" mode with
its own profile folder inside runtime/ (so browser caches do not go to C:).
If Edge cannot be found, the default browser is used instead.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
import uuid
import webbrowser
from pathlib import Path
from urllib.parse import quote

from .paths import Paths
from .childenv import child_env


def find_edge() -> str | None:
    candidates = []
    for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(var)
        if base:
            candidates.append(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe")
    for path in candidates:
        if path.is_file():
            return str(path)
    return shutil.which("msedge")


# TEMPORARY (11-14), backlog #22: the window stops drawing for 1-3 s while a video plays (page code keeps
# running; the window draws with the NVIDIA card). To tell which part of Edge's video path it is, extra
# switches for the app window can be listed in config/window_flags.txt, one per line. Only the switches
# below are accepted; an empty or missing file means none. They apply to this window's own profile only
# and are not stored by Edge: remove the line, start again, and the window is as before.
WINDOW_FLAGS = (
    "--disable-direct-composition-video-overlays",   # video drawn with the page instead of in its own overlay
    "--disable-accelerated-video-decode",            # video decoded by the CPU instead of the graphics card
    "--disable-gpu-compositing",                     # page put together by the CPU
    "--disable-gpu",                                 # no graphics card at all for the window
)


def window_flags(paths: Paths) -> list[str]:
    try:
        text = (paths.config / "window_flags.txt").read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        return []
    lines = [ln.strip() for ln in text.splitlines()]
    return [f for f in WINDOW_FLAGS if f in lines]


def _edge_env(paths: Paths) -> dict[str, str]:
    # Edge also looks up Windows known folders during shell integration.
    # Under a redirected USERPROFILE those resolve to AppData/Local and
    # AppData/Roaming, and the lookup fails if the directories don't exist.
    env = child_env(paths)
    appdata = Path(env["USERPROFILE"]) / "AppData"
    for key, subdir in (("LOCALAPPDATA", "Local"), ("APPDATA", "Roaming")):
        folder = appdata / subdir
        folder.mkdir(parents=True, exist_ok=True)
        env[key] = str(folder)
    return env


def _windows_downloads() -> Path | None:
    """Resolve FOLDERID_Downloads in the launcher, before Edge gets its private home."""
    import ctypes

    if not hasattr(ctypes, "windll"):
        return None
    folder = uuid.UUID("374DE290-123F-4565-9164-39C4925E467B").bytes_le
    result = ctypes.c_wchar_p()
    try:
        hr = ctypes.windll.shell32.SHGetKnownFolderPath(folder, 0, None, ctypes.byref(result))
        return Path(result.value) if hr == 0 and result.value else None
    finally:
        if result:
            ctypes.windll.ole32.CoTaskMemFree(result)


def _configure_downloads(profile: Path) -> None:
    """Set only the private Edge profile's download target, before first use."""
    import ctypes

    if hasattr(ctypes, "windll") and ctypes.windll.user32.FindWindowW("Chrome_MessageWindow", str(profile)):
        return  # A running Edge owns Preferences, including when start.bat opens a second window.
    temp = None
    try:
        target = _windows_downloads()
        if not target:
            logging.getLogger("sing2mv").warning("Windows Downloads folder is unavailable")
            return
        prefs = profile / "Default" / "Preferences"
        data = json.loads(prefs.read_text(encoding="utf-8-sig")) if prefs.exists() else {}
        download = data.setdefault("download", {})
        if download.get("default_directory") == str(target):
            return
        download["default_directory"] = str(target)
        prefs.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=prefs.parent, delete=False) as f:
            temp = Path(f.name)
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        temp.replace(prefs)
    except (OSError, ValueError, TypeError, AttributeError):
        logging.getLogger("sing2mv").warning("Could not configure Edge downloads", exc_info=True)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def open_app_window(paths: Paths, url: str) -> None:
    if os.environ.get("SING2MV_NO_BROWSER"):
        return
    edge = find_edge() if os.name == "nt" else None
    if edge:
        profile = paths.browser_profile
        profile.mkdir(parents=True, exist_ok=True)
        _configure_downloads(profile)
        args = [edge, f"--app={url}", f"--user-data-dir={profile}", "--no-first-run",
                "--no-default-browser-check", "--disable-features=Translate",
                "--autoplay-policy=no-user-gesture-required", "--window-size=1480,940"]
        extra = window_flags(paths)
        if extra:
            logging.getLogger("sing2mv").info("app window opened with extra switches: %s", " ".join(extra))
        args += extra
        try:
            subprocess.Popen(args, env=_edge_env(paths), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            return
        except OSError:
            pass
    webbrowser.open(url)


def open_mic_permissions(paths: Paths, origin: str) -> bool:
    """Open Edge's official site-permissions UI for `origin` using SING2MV's isolated browser profile."""
    if os.name != "nt" or os.environ.get("SING2MV_NO_BROWSER"):
        return False
    edge = find_edge()
    if not edge:
        return False
    profile = paths.browser_profile
    profile.mkdir(parents=True, exist_ok=True)
    _configure_downloads(profile)
    target = f"edge://settings/content/siteDetails?site={quote(origin, safe='')}"
    args = [edge, f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check", target,
            *window_flags(paths)]
    try:
        subprocess.Popen(args, env=_edge_env(paths), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False
