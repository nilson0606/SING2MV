"""Exercise secondary controls on disposable projects; never record the user or launch Explorer."""
import json
import math
import shutil
import statistics
import subprocess
import sys
from array import array
from pathlib import Path
from unittest.mock import Mock

import pytest

from app.childenv import cache_vars, child_env
from app.paths import Paths
from conftest import engine_available
from test_mv_photos import project, png


def test_default_library_follows_root_but_custom_library_stays(root, tmp_path):
    from app import settings
    before = Paths(root, root)
    after = Paths(tmp_path / "移動 後", tmp_path / "移動 後")
    settings.update(before, {"library_dir": str(before.default_library), "language": "zh-TW"})
    assert "library_dir" not in json.loads(before.settings_file.read_bytes())
    after.config.mkdir(parents=True)
    shutil.copyfile(before.settings_file, after.settings_file)
    assert settings.load(after)["library_dir"] == str(after.default_library)
    external = tmp_path / "external"
    settings.update(before, {"library_dir": str(external)})
    shutil.copyfile(before.settings_file, after.settings_file)
    assert Path(settings.load(after)["library_dir"]) == external.resolve()


def test_default_library_alias_is_not_persisted(root, tmp_path):
    from app import settings
    paths = Paths(root, root)
    real = tmp_path / "actual-library"
    real.mkdir()
    paths.default_library.symlink_to(real, target_is_directory=True)
    requested = root / "sub" / ".." / "library"
    if sys.platform == "win32":
        requested = requested.with_name("LiBrArY")
    settings.update(paths, {"library_dir": str(requested)})
    assert "library_dir" not in json.loads(paths.settings_file.read_bytes())
    assert Path(settings.load(paths)["library_dir"]) == paths.default_library


def test_portable_director_normalizes_assets_and_keeps_external_paths(root, monkeypatch):
    from app.mvstudio import core
    monkeypatch.setattr(core, "LIBRARY_ROOT", root / "library")
    sid = "s0123456789"
    song = core.song_dir(sid)
    scenes = song / "scenes"
    scenes.mkdir(parents=True)
    (scenes / "one.png").touch()
    alias = root / "alias"
    alias.symlink_to(song, target_is_directory=True)
    outside = song / "external"
    (root / "imports").mkdir()
    outside.symlink_to(root / "imports", target_is_directory=True)
    external = [str(outside / "two.png"), str(song / ".." / "other" / "three.png")]
    value = str(alias / "scenes" / ".." / "scenes" / "one.png")
    if sys.platform == "win32":
        value = str(root / "ALIAS" / "scenes" / ".." / "scenes" / "one.png")
    plan = {"audio": str(alias / "audio.wav"), "resolved_source_dir": str(alias / "scenes"),
            "shots": [{"photo": name} for name in [value, *external]]}
    data = {"director_plan": plan, "storyboard_other": {"director_plan": plan}}
    core._director_paths(data, sid, storing=True)
    for board in (data, data["storyboard_other"]):
        stored = board["director_plan"]
        assert stored["audio"] == "./audio.wav"
        assert stored["resolved_source_dir"] == "./scenes"
        assert [s["photo"] for s in stored["shots"]] == ["./scenes/one.png", *external]
    assert plan["shots"][0]["photo"] == value


def test_moving_whisper_audio_and_cache_together(tmp_path):
    from app.mvstudio.align import is_whisper_cache_valid, WHISPER_PIPELINE
    song = tmp_path / "song"
    audio = song / "source/audio.wav"
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b"placeholder")
    cache = song / "mv/board/whisper.json"
    cache.parent.mkdir(parents=True)
    data = dict(pipeline=WHISPER_PIPELINE, segments=[{}], audio_mtime=int(audio.stat().st_mtime))
    for source in (str(audio), "../../source/audio.wav"):
        cache.write_text(json.dumps(dict(data, audio_file=source)), encoding="utf-8")
        assert is_whisper_cache_valid(str(cache), str(audio))
    moved = tmp_path / "不同 位置"
    shutil.copytree(song, moved)
    cache = moved / cache.relative_to(song)
    assert is_whisper_cache_valid(str(cache), str(moved / audio.relative_to(song)))
    assert not is_whisper_cache_valid(str(cache), str(audio))


def test_portable_director_assets_and_alternate_board(root, monkeypatch):
    from app.mvstudio import core
    monkeypatch.setattr(core, "LIBRARY_ROOT", root / "before")
    sid = "s0123456789"
    song = core.song_dir(sid)
    scene = song / "mv/show/scenes"
    external = str(root / "external.wav")
    plan = {"audio": external, "resolved_source_dir": str(scene), "shots": [{"photo": str(scene / "1.png")}]}
    original = {"director_plan": plan, "storyboard_other": {"director_plan": plan}}
    data = dict(original)
    core._director_paths(data, sid, storing=True)
    assert str(scene) == plan["resolved_source_dir"]
    assert data["director_plan"]["shots"][0]["photo"] == "./mv/show/scenes/1.png"
    monkeypatch.setattr(core, "LIBRARY_ROOT", root / "after")
    core._director_paths(data, sid, storing=False)
    for board in [data, data["storyboard_other"]]:
        assert Path(board["director_plan"]["shots"][0]["photo"]) == core.song_dir(sid) / "mv/show/scenes/1.png"
        assert board["director_plan"]["audio"] == external


def test_portable_project_import_uses_library_not_working_directory(client, root):
    sid = client.post("/api/songs", json={"title": "portable"}).json()["song_id"]
    source = root / "library" / "songs" / sid / "source" / "audio.wav"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"placeholder")
    proj = {"name": "portable", "title": "portable", "relative_assets": ["audio_file"],
            "audio_file": f"{sid}/source/audio.wav"}
    res = client.post("/api/mv/project/import", json={"song_id": sid, "project": proj})
    assert res.status_code == 200, res.text
    assert Path(res.json()["project"]["audio_file"]) == source.resolve()
    for bad in ("../other.wav", f"{sid}/../../other.wav", str(source)):
        proj["audio_file"] = bad
        assert client.post("/api/mv/project/import", json={"song_id": sid, "project": proj}).status_code == 400


def test_isolated_worker_paths(root):
    paths = Paths(root)
    base = {k: "foreign" for k in cache_vars(paths)}
    for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        base[key] = "foreign"
    env = child_env(paths, base=base)
    for key in base:
        assert env[key] != "foreign"
    for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMPDIR", "CUDA_CACHE_PATH",
                "UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR", "HF_HOME", "HF_XET_CACHE", "TRITON_CACHE_DIR"):
        assert Path(env[key]).is_relative_to(root)
    card = root / "models" / "sana"
    env = child_env(paths, {"HF_HOME": str(card)})
    assert Path(env["HF_HUB_CACHE"]) == card / "hub"
    assert Path(env["HF_XET_CACHE"]) == card / "xet"


def test_status_and_cancel_controls(client, root):
    for path in ("/sr/busy", "/api/mv/busy"):
        assert not client.get(path).json()["busy"]
    assert client.get("/api/mv/progress").status_code == 200
    assert client.post("/api/mv/cancel_task").json()["status"] == "ok"
    assert client.post("/api/mv/reset_clean").status_code == 410
    assert client.get("/api/mv/cinema/status").status_code == 200
    assert client.get("/favicon.ico").status_code in (200, 204)
    assert client.post("/api/settings/pick-library/cancel").json()["cancelled"]
    assert Path(client.get("/sr/library/location").json()["path"]).is_relative_to(root)
    for suffix in ("", "/pick", "/cancel"):
        assert client.post("/sr/library/location" + suffix).status_code == 400
    assert client.post("/sr/microphone/stream", json={}).status_code == 403
    token = client.get("/sr/session").json()["token"]
    res = client.post("/sr/microphone/log", headers={"X-Karaoke-Token": token},
                      json={"captureId": "test", "detail": {"why": "test"}})
    assert res.json()["ok"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows shell")
def test_shell_targets_and_picker_cancel(client, root, monkeypatch):
    popen = subprocess.Popen
    opened = []
    def launch(args, *a, **kw):
        if args[0] == "explorer":
            opened.append(Path(args[1]))
            return Mock()
        if args[0] == "powershell.exe" and "-InitialPath" in args:
            assert Path(args[-1]) == root
            proc = Mock()
            proc.communicate.return_value = (b'{"cancelled":true}', None)
            return proc
        return popen(args, *a, **kw)
    monkeypatch.setattr(subprocess, "Popen", launch)
    assert client.post("/api/mv/director/pick_folder", json={"initial_dir": str(root)}).json()["cancelled"]
    assert client.post("/api/songs", json={"title": "demo"}).is_success
    res = client.post("/api/finished/open", json={})
    assert res.json()["ok"] and opened == [Path(res.json()["path"])]
    assert opened[0].is_relative_to(root)


def test_train_cleanup_and_soundfont_import(client, root, tmp_path, monkeypatch):
    for d in ("applio-logs", "tmp/train-uploads"):
        scratch = root / "runtime" / d
        scratch.mkdir(exist_ok=True, parents=True)
        (scratch / "temp.wav").write_bytes(b"123")
    assert client.post("/api/cover/train/cleanup").status_code == 200
    assert not (scratch / "temp.wav").exists()
    fonts = tmp_path / "imported"
    monkeypatch.setattr(Paths, "soundfonts", property(lambda self: fonts))
    source = tmp_path / "dizi"
    source.mkdir()
    (source / "A4.ogg").write_bytes(b"OggS-test")
    assert client.post("/api/cover/soundfonts/import", json={"path": str(source)}).status_code == 200
    assert (fonts / "dizi/A4.ogg").read_bytes() == b"OggS-test"


def test_edit_scenes_interlude_and_director(client, root):
    sid, slug, folder = project(client, root, secs=8)
    def post(action, **payload):
        res = client.post("/api/mv/" + action, json={"slug": slug, **payload})
        assert res.status_code == 200, res.text[:250]
        return res.json()
    data = client.get("/api/mv/project/" + slug).json()["project"]
    data["timeline"] = [{"start": 0.5, "end": 2, "text": "A", "scene": 1},
                        {"start": 5, "end": 7, "text": "B", "scene": 2}]
    assert post("project/save", **data)["status"] == "ok"
    assert post("add_scene_slot", current_count=3)["status"] == "ok"
    assert post("apply_early_lead", shift_sec=-0.3)["status"] == "ok"
    assert post("interlude/add", start=2.5, end=4.5)["status"] == "ok"
    for action, fields in (("upload_scene", {"scene_id": "1"}), ("instrumental/upload_photo", {"key": "intro"})):
        result = client.post("/api/mv/" + action, data={"slug": slug, **fields},
                             files={"file": ("test.png", png("blue", (320, 180)), "image/png")})
        assert result.json()["status"] == "ok"
    assert post("instrumental/delete_photo", key="intro")["status"] == "ok"
    assert post("scenes/delete", scene_ids=[1])["deleted_count"] == 1
    assert post("scenes/delete_shift", scene_ids=[2])["status"] == "ok"
    assert "director_plan" not in post("director/clear")["project"]
    assert client.post("/api/mv/verify", json={"slug": "missing"}).status_code == 404


@pytest.mark.skipif(not engine_available(), reason="real pitch engine")
def test_live_pitch_pcm(client):
    h = {"X-Karaoke-Token": client.get("/sr/session").json()["token"]}
    assert client.post("/sr/live-pitch/warm", headers=h).status_code == 200
    pcm = array("h", (int(16000 * math.sin(2 * math.pi * 330 * t / 16000)) for t in range(16000)))
    response = client.post("/sr/live-pitch?rate=16000", headers=h, content=pcm.tobytes())
    assert response.status_code == 200, response.text[:200]
    f0 = response.json()["f0"]
    assert abs(statistics.median(f0) - 330) < 5


@pytest.mark.skipif(not engine_available(), reason="real whisper engine")
def test_whisper_analyze_and_cache(client, root):
    _, slug, _ = project(client, root, secs=4)
    for force in (True, False):
        r = client.post("/api/mv/whisper_analyze", json={"slug": slug, "force_rerun": force})
        assert r.status_code == 200, r.text[:250]
        assert isinstance(r.json()["segments"], list)
    assert r.json()["source"] == "cache"


def test_cancel_demo_job(client):
    from conftest import wait_job
    job = client.post("/api/jobs", json={"kind": "demo", "lane": "cpu", "seconds": 30}).json()
    assert client.post("/api/jobs/" + job["id"] + "/cancel").json()["ok"]
    assert wait_job(client, job["id"], 25)["status"] == "cancelled"
