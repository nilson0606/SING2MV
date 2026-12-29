"""The install folder must hold no links or junctions, so it can live in OneDrive (which cannot sync them)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "installer"))
import install  # noqa: E402

from app.paths import Paths  # noqa: E402


def test_system_free_space_uses_current_launch_or_fresh_measurement(monkeypatch):
    monkeypatch.setattr(install, "system_drive_free", lambda: 2345)
    for supplied, expected in (("123456789012", 123456789012), ("", 2345), ("invalid", 2345)):
        monkeypatch.setenv("SING2MV_SYSTEM_FREE_BEFORE", supplied)
        assert install.system_drive_free_before() == expected


@pytest.mark.skipif(sys.platform != "win32", reason="Windows launcher")
def test_batch_measures_windows_volume(tmp_path):
    bat = (REPO / "install.bat").read_text(encoding="utf-8")
    snippet = bat[bat.index('set "SING2MV_SYSTEM_FREE_BEFORE="'):bat.index('if exist "%RT%\\uv\\uv.exe"')]
    assert "SystemRoot" in snippet and "WINDIR" in snippet
    harness = tmp_path / "measure.bat"
    harness.write_text("@echo off\n" + snippet + "echo %SING2MV_SYSTEM_FREE_BEFORE%\n", encoding="ascii")
    result = subprocess.run(["cmd.exe", "/d", "/c", str(harness)], capture_output=True, text=True,
                            check=True, timeout=30, env=dict(os.environ, SING2MV_SYSTEM_FREE_BEFORE="stale"))
    assert int(result.stdout.strip()) > 0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell bootstrap")
def test_uv_bootstrap_reentry_and_invalid_download(tmp_path):
    # Exercise Windows PowerShell 5.1 without network access or executing the fixture.
    runtime = tmp_path / "runtime"
    archive = tmp_path / "fixture.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("uv.exe", b"verified fixture")
    script = tmp_path / "bootstrap_uv.ps1"
    script.write_bytes((REPO / "installer" / script.name).read_bytes())
    driver = tmp_path / "driver.ps1"
    driver.write_text(
        "$ErrorActionPreference = 'Stop'\n"
        "function Invoke-WebRequest { param([switch]$UseBasicParsing, $Uri, $OutFile)\n"
        "  [IO.File]::Copy($Uri, $OutFile) }\n"
        "& (Join-Path $PSScriptRoot 'bootstrap_uv.ps1') -Runtime (Join-Path $PSScriptRoot 'runtime')\n",
        encoding="ascii")

    def bootstrap(digest):
        (tmp_path / "manifest.json").write_text(json.dumps({"uv": {"url": str(archive), "sha256": digest}}))
        return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
                               "Bypass", "-File", str(driver)], capture_output=True, timeout=30)

    dest = runtime / "uv" / "uv.exe"
    for attempt in range(2):
        if attempt:
            dest.write_bytes(b"previous executable")
        result = bootstrap(install.sha256_of(archive))
        assert result.returncode == 0, result.stderr
        assert dest.read_bytes() == b"verified fixture"
    assert bootstrap("0" * 64).returncode != 0
    assert dest.read_bytes() == b"verified fixture"
    assert not list((runtime / "tmp").iterdir())
    assert list(dest.parent.iterdir()) == [dest]


def test_python_version_is_pinned_to_a_patch_release():
    manifest = json.loads((REPO / "installer" / "manifest.json").read_text(encoding="utf-8"))
    assert re.fullmatch(r"\d+\.\d+\.\d+", manifest["python"])
    bat = (REPO / "install.bat").read_text(encoding="utf-8")
    assert f'set "PYVER={manifest["python"]}"' in bat
    assert "--python 3.12 " not in bat
    start = (REPO / "start.bat").read_text(encoding="utf-8")
    assert f'set "PYVER={manifest["python"]}"' in start
    assert all("venv_home.py" in text for text in (start, bat))


def test_moved_environment_does_not_reuse_old_python(tmp_path):
    from venv_home import rebind

    rt = tmp_path / "搬移 測試" / "runtime"
    exe = rt / "python" / "cpython-local" / "python.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    configs = [rt / "envs" / env / "pyvenv.cfg" for env in ("server", "engine", "applio")]
    for cfg in configs:
        cfg.parent.mkdir(parents=True)
        cfg.write_text(f"home = {tmp_path / 'old'}\nuv = 0.13.6\n", encoding="utf-8")
    rebind(rt, exe)
    for cfg in configs:
        assert cfg.read_text(encoding="utf-8") == f"home = {exe.parent}\nuv = 0.13.6\n"
    times = [cfg.stat().st_mtime_ns for cfg in configs]
    rebind(rt, exe)
    assert [cfg.stat().st_mtime_ns for cfg in configs] == times
    with pytest.raises(ValueError):
        rebind(rt, tmp_path / "unrelated" / "python.exe")


@pytest.fixture()
def fake(tmp_path, monkeypatch):
    paths = Paths(tmp_path)
    monkeypatch.setattr(install, "PATHS", paths)
    monkeypatch.setattr(install, "RT", paths.runtime)
    monkeypatch.setattr(install, "LOG_FILE", tmp_path / "install.log")
    real = paths.runtime / "python" / "cpython-3.12.16-linux-x86_64-gnu"
    (real / "bin").mkdir(parents=True)
    link = paths.runtime / "python" / "cpython-3.12-linux-x86_64-gnu"
    link.symlink_to(real, target_is_directory=True)
    return paths, real, link


def _cfg(paths: Paths, name: str, home: Path) -> Path:
    cfg = paths.envs / name / "pyvenv.cfg"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(f"home = {home}\nimplementation = CPython\nversion_info = 3.12.16\n", encoding="utf-8")
    return cfg


def test_envs_repointed_and_link_removed(fake):
    paths, real, link = fake
    old = _cfg(paths, "server", link / "bin")
    new = _cfg(paths, "engine", real / "bin")
    install.detach_python_links()
    assert not link.exists() and not link.is_symlink()
    assert real.is_dir()
    assert f"home = {real / 'bin'}\n" in old.read_text(encoding="utf-8")
    assert "version_info = 3.12.16" in old.read_text(encoding="utf-8")
    assert f"home = {real / 'bin'}\n" in new.read_text(encoding="utf-8")
    assert install.find_links(paths.root) == []


def test_link_kept_when_an_env_cannot_be_repointed(fake):
    paths, real, link = fake
    _cfg(paths, "server", link / "bin")
    real.rename(real.with_name("gone"))          # the link is broken: nothing to point at
    install.detach_python_links()
    assert link.is_symlink()


def test_find_links_reports_links_anywhere(fake):
    paths, real, link = fake
    (paths.root / "models").mkdir()
    (paths.root / "models" / "f.bin").symlink_to(real / "bin", target_is_directory=True)
    found = install.find_links(paths.root)
    assert sorted(found) == sorted([str(Path("models") / "f.bin"), str(link.relative_to(paths.root))])


def _card_sana():
    sys.path.insert(0, str(REPO / "workers"))
    out = sys.stdout
    try:
        import card_sana                       # sets sys.stdout = sys.stderr for the worker
    finally:
        sys.stdout = out
    return card_sana


def test_downloaded_model_links_become_real_files(tmp_path):
    cs = _card_sana()
    blobs = tmp_path / "hub" / "models--x--y" / "blobs"
    snap = tmp_path / "hub" / "models--x--y" / "snapshots" / "abc"
    (snap / "unet").mkdir(parents=True)
    blobs.mkdir()
    (blobs / "b1").write_bytes(b"one" * 1000)
    (blobs / "b2").write_bytes(b"two")
    (snap / "unet" / "model.safetensors").symlink_to(blobs / "b1")
    (snap / "config.json").symlink_to(blobs / "b2")
    (snap / "copy.json").symlink_to(blobs / "b2")      # two links share one blob
    (snap / "plain.txt").write_text("x")
    assert cs.real_files(snap) == 3
    for f, data in (("unet/model.safetensors", b"one" * 1000), ("config.json", b"two"), ("copy.json", b"two")):
        assert not (snap / f).is_symlink() and (snap / f).read_bytes() == data
    assert (snap / "plain.txt").read_text() == "x"
    assert not list(snap.rglob("*.part"))
    assert install.find_links(tmp_path) == []
    assert cs.real_files(snap) == 0
