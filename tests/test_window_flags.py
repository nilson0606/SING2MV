"""Temporary diagnosis switch file for the app window (app/browser.py, backlog #22)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

from app import browser
from app.paths import get_paths


def test_edge_download_destination_survives_restart(root, monkeypatch):
    paths = get_paths()
    prefs = paths.browser_profile / "Default" / "Preferences"
    downloads = root / "使用者下載"
    downloads.mkdir()
    monkeypatch.setattr(browser, "_windows_downloads", lambda: downloads)
    browser._configure_downloads(paths.browser_profile)
    data = json.loads(prefs.read_bytes())
    assert data["download"]["default_directory"] == str(downloads)
    data["other"] = {"keep": True}
    data["download"]["prompt_for_download"] = True
    prefs.write_text(json.dumps(data), encoding="utf-8")
    moved = root / "redirected"
    moved.mkdir()
    monkeypatch.setattr(browser, "_windows_downloads", lambda: moved)
    browser._configure_downloads(paths.browser_profile)
    data["download"]["default_directory"] = str(moved)
    assert json.loads(prefs.read_bytes()) == data
    stamp = prefs.stat().st_mtime_ns
    browser._configure_downloads(paths.browser_profile)
    assert prefs.stat().st_mtime_ns == stamp
    assert not list(downloads.iterdir()) and not list(moved.iterdir())


def test_bad_edge_preferences_are_never_replaced(root, monkeypatch):
    profile = get_paths().browser_profile
    prefs = profile / "Default" / "Preferences"
    prefs.parent.mkdir(parents=True)
    prefs.write_bytes(b'{"broken":')
    monkeypatch.setattr(browser, "_windows_downloads", lambda: root)
    browser._configure_downloads(profile)
    assert prefs.read_bytes() == b'{"broken":'


def test_edge_profile_supports_windows_known_folders(root):
    paths = get_paths()
    env = browser._edge_env(paths)
    home = Path(env["USERPROFILE"])
    assert home.is_relative_to(root)
    for key, subdir in (("LOCALAPPDATA", "Local"), ("APPDATA", "Roaming")):
        assert Path(env[key]) == home / "AppData" / subdir
        assert Path(env[key]).is_dir()

    if os.name == "nt":
        # Use a fresh process: Windows caches the paths on first lookup.
        probe = """
import ctypes, os
from pathlib import Path
for csidl, key in ((28, "LOCALAPPDATA"), (26, "APPDATA")):
    buf = ctypes.create_unicode_buffer(260)
    hr = ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf)
    assert hr == 0, (key, hr)
    assert Path(buf.value) == Path(os.environ[key]), (key, buf.value)
"""
        subprocess.run([sys.executable, "-I", "-B", "-c", probe], env=env, check=True, timeout=15)


def test_only_listed_switches_are_taken(root, monkeypatch):
    paths = get_paths()
    assert browser.window_flags(paths) == []                       # no file
    paths.config.mkdir(parents=True, exist_ok=True)
    f = paths.config / "window_flags.txt"
    f.write_text("", encoding="utf-8")
    assert browser.window_flags(paths) == []                       # empty file
    f.write_text("\ufeff  --disable-direct-composition-video-overlays  \n# a note\n--remote-debugging-port=9222\n"
                 "--user-data-dir=C:\\x\n--disable-accelerated-video-decode --disable-gpu\n", encoding="utf-8")
    assert browser.window_flags(paths) == ["--disable-direct-composition-video-overlays"]
    f.write_text("--disable-gpu\r\n--disable-accelerated-video-decode\r\n", encoding="utf-8")
    assert browser.window_flags(paths) == ["--disable-accelerated-video-decode", "--disable-gpu"]


def test_switches_reach_the_window_command(root, monkeypatch):
    paths = get_paths()
    paths.config.mkdir(parents=True, exist_ok=True)
    (paths.config / "window_flags.txt").write_text("--disable-direct-composition-video-overlays\n", encoding="utf-8")
    seen = []
    monkeypatch.delenv("SING2MV_NO_BROWSER", raising=False)
    monkeypatch.setattr(browser.os, "name", "nt")
    monkeypatch.setattr(browser, "find_edge", lambda: "msedge.exe")
    monkeypatch.setattr(browser.subprocess, "Popen", lambda args, **kw: seen.append(args))
    browser.open_app_window(paths, "http://127.0.0.1:9700/")
    assert seen and seen[0][-1] == "--disable-direct-composition-video-overlays" and seen[0][1] == "--app=http://127.0.0.1:9700/"
    (paths.config / "window_flags.txt").write_text("", encoding="utf-8")
    browser.open_app_window(paths, "http://127.0.0.1:9700/")
    assert not any(a.startswith("--disable-direct") for a in seen[1])
