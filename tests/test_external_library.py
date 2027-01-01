"""An external library next to the main one: one list, everything of a song stays with it, unplugging, moving."""
from __future__ import annotations

import json
import shutil
import time
import uuid
from pathlib import Path

import pytest

from app import library_drive, settings as settings_mod
from app.api_sing import video_id_for


@pytest.fixture()
def drive(tmp_path):
    from app.mvstudio import core
    d = tmp_path / "E"
    d.mkdir()
    yield d
    core.OTHER_ROOTS, core.HAS_EXTERNAL = [], False      # module state the MV studio keeps


def libs(client):
    return client.app.state.ctx.libraries


def connect(client, folder, name="我的歌庫") -> dict:
    r = client.post("/api/library/external", json={"dir": str(folder), "name": name})
    assert r.status_code == 200, r.text
    return next(e for e in r.json()["externals"] if e["id"] == r.json()["added"])


def make_song(client, title="歌"):
    sid = client.post("/api/songs", json={"title": title}).json()["song_id"]
    sdir = client.app.state.ctx.library().song_dir(sid)
    (sdir / "source").mkdir()
    (sdir / "source" / "audio.wav").write_bytes(b"RIFF" + title.encode() * 1000)
    (sdir / "source" / "source.json").write_text(json.dumps({"type": "audio", "audio": "source/audio.wav", "duration": 1}))
    (sdir / "mv").mkdir()       # an empty folder comes along too
    return sid


def add_take(client, sid) -> str:
    rid = str(uuid.uuid4())
    token = client.get("/sr/session").json()["token"]
    meta = {"id": rid, "title": "take", "mime": "audio/wav", "created": time.time() * 1000, "seconds": 1, "bytes": 8,
            "complete": True, "videoId": video_id_for(sid)}
    raw = json.dumps(meta).encode()
    r = client.post(f"/sr/recordings/{rid}", content=len(raw).to_bytes(4, "little") + raw + b"RIFFdata",
                    headers={"X-Karaoke-Token": token})
    assert r.status_code == 200, r.text
    return rid


def takes(client) -> dict:
    r = client.get("/sr/recordings", headers={"X-Karaoke-Token": client.get("/sr/session").json()["token"]})
    assert r.status_code == 200, r.text
    return r.json()


def move(client, ids, to) -> dict:
    r = client.post("/api/library/move", json={"songs": ids, "to": to})
    assert r.status_code == 200, r.text
    client.app.state.ctx.move.join(20)
    return client.get("/api/system/status").json()["library_move"]


def unplug(client, drive):
    away = drive.with_name("unplugged")
    drive.rename(away)
    client.post("/api/library/check")
    return away


def titles(client):
    return {s["title"]: s.get("external", "") for s in client.get("/api/songs").json()["songs"]}


def test_the_user_names_the_folder(client, drive):
    (drive / "my photos").mkdir()
    (drive / "my photos" / "a.jpg").write_bytes(b"x")

    def add(folder, **kw):
        return client.post("/api/library/external", json={"dir": str(folder), **kw})
    r = add(drive)
    assert r.status_code == 409 and (r.json()["error"], r.json()["detail"]) == ("library_name_needed", "")
    for bad in ("", "  ", "a/b", "a\\b", "..", "x.", "a:b", "CON", "nul.txt", "x" * 81, 5):
        assert add(drive, name=bad).json()["error"] == "library_name_invalid", bad
    assert add(drive, name="my photos").json()["error"] == "library_not_empty"
    assert [p.name for p in drive.iterdir()] == ["my photos"]      # nothing was made so far
    ext = add(drive, name=" 我的歌庫 ").json()["externals"][-1]
    assert Path(ext["path"]) == (drive / "我的歌庫").resolve()
    # the library that is there is suggested, and is the same one when chosen
    client.post("/api/library/external/remove", json={"id": ext["id"]})
    assert add(drive).json()["detail"] == "我的歌庫"
    assert add(drive, name="我的歌庫").json()["externals"][-1]["id"] == ext["id"]
    # chosen again while another one is the last of the list: still says which one it is
    other = connect(client, drive, name="第二個")
    assert other["id"] != ext["id"] and connect(client, drive)["id"] == ext["id"]
    # an empty folder needs no name; a drive that is not there cannot be named into being
    (drive / "empty").mkdir()
    assert Path(add(drive / "empty").json()["externals"][-1]["path"]) == (drive / "empty").resolve()


def test_a_renamed_library_is_the_same_one_when_added_again(client, drive):
    sid = make_song(client)
    ext = connect(client, drive / "old name")
    move(client, [sid], ext["id"])
    add_take(client, sid)
    (drive / "old name").rename(drive / "new name")
    assert not client.post("/api/library/check").json()["externals"][0]["connected"]
    again = connect(client, drive / "new name")
    assert again["id"] == ext["id"] and len(libs(client).status()["externals"]) == 1
    assert titles(client) == {"歌": ext["id"]} and len(takes(client)["records"]) == 1


def test_a_drive_gets_its_own_folder_and_both_are_listed(client, drive):
    (drive / "my photos").mkdir()
    here = make_song(client, "內建")
    ext = connect(client, drive)
    assert Path(ext["path"]) == (drive / "我的歌庫").resolve()
    assert sorted(p.name for p in drive.iterdir()) == sorted(["my photos", "我的歌庫"])
    assert connect(client, drive)["id"] == ext["id"] and len(libs(client).status()["externals"]) == 1
    there = make_song(client, "外接")
    assert move(client, [there], ext["id"])["state"] == "done"
    assert titles(client) == {"內建": "", "外接": ext["id"]}
    assert client.get(f"/media/{there}/source/audio.wav").status_code == 200
    assert client.get(f"/api/songs/{here}").status_code == 200


def test_move_takes_everything_and_keeps_the_original(client, drive, root):
    sid = make_song(client)
    ext = connect(client, drive)
    old = add_take(client, sid)
    before = {p.relative_to(root / "library"): p.read_bytes() for p in (root / "library" / "songs").rglob("*") if p.is_file()}
    st = move(client, [sid], ext["id"])
    assert st["state"] == "done" and st["moved"] == 1
    base = Path(ext["path"])
    assert not (root / "library" / "songs" / sid).exists() and (base / "songs" / sid / "mv").is_dir()
    assert all((base / rel).read_bytes() == data for rel, data in before.items())
    kept = next((root / "library" / library_drive.MOVED).iterdir())
    assert all((kept / rel).read_bytes() == data for rel, data in before.items())
    assert (kept / "recordings" / old / "mix.wav").is_file()
    assert not (base / library_drive.MOVING).exists()
    # a new take goes where the song is, and both are listed with the folder they are in
    new = add_take(client, sid)
    assert (base / "recordings" / new / "mix.wav").is_file()
    rows = {r["id"]: r["_archiveRoot"] for r in takes(client)["records"]}
    assert set(rows) == {old, new} and set(rows.values()) == {str((base / "recordings").resolve())}
    tok = {"X-Karaoke-Token": client.get("/sr/session").json()["token"]}
    assert client.get(f"/sr/recordings/{new}/mix", params={"root": rows[new]}, headers=tok).content == b"RIFFdata"
    assert client.app.state.ctx.library().get(sid)["title"] == "歌"
    # the originals are only deleted when asked for
    assert client.get("/api/library/originals").json()["internal"] > 0
    assert client.post("/api/library/originals/delete", json={"library": "internal"}).json()["ok"]
    assert not (root / "library" / library_drive.MOVED).exists() and titles(client) == {"歌": ext["id"]}
    # and back again
    assert move(client, [sid], "internal")["state"] == "done"
    assert titles(client) == {"歌": ""} and len(takes(client)["records"]) == 2


def test_unplugged_main_songs_go_on_and_nothing_is_written_for_the_others(client, drive, root):
    a, b = make_song(client, "內建"), make_song(client, "外接")
    ext = connect(client, drive)
    move(client, [b], ext["id"])
    away = unplug(client, drive)
    st = client.get("/api/system/status").json()["library"]
    assert st["connected"] and not st["externals"][0]["connected"] and st["externals"][0]["reason"] == "missing"
    assert titles(client) == {"內建": ""}
    assert client.get(f"/api/songs/{b}").status_code == 404
    assert client.get(f"/media/{b}/source/audio.wav").status_code == 404
    r = client.post("/api/mv/save_project", json={"project": {"slug": f"{b}_x", "timeline": []}})
    assert r.status_code >= 400
    assert not (root / "library" / "songs" / b).exists() and not drive.exists()
    add_take(client, a)
    late = add_take(client, b)       # recorded while it was unplugged: kept in the main library, not lost
    assert (root / "library" / "recordings" / late).is_dir()
    assert client.post("/api/library/move", json={"songs": [a], "to": ext["id"]}).json()["error"] == "library_offline"
    away.rename(drive)
    client.post("/api/library/check")
    assert titles(client) == {"內建": "", "外接": ext["id"]}
    assert late in {r["id"] for r in takes(client)["records"]}


def test_found_again_under_another_letter_but_not_a_copy(client, drive, tmp_path, monkeypatch):
    (drive / "my photos").mkdir()
    ext = connect(client, drive)
    folder = Path(ext["path"])
    new_letter = tmp_path / "F"
    monkeypatch.setattr(library_drive, "drive_roots", lambda: [tmp_path / "C", new_letter])
    monkeypatch.setattr(library_drive, "drive_of", lambda p: str(drive))
    drive.rename(new_letter)
    # a backup copy with the same id, on another disk, must not take over
    real = library_drive.volume_of
    monkeypatch.setattr(library_drive, "volume_of", lambda p: 12345)
    assert not client.post("/api/library/check").json()["externals"][0]["connected"]
    monkeypatch.setattr(library_drive, "volume_of", real)
    st = client.post("/api/library/check").json()["externals"][0]
    assert st["connected"] and st["id"] == ext["id"] and Path(st["path"]) == new_letter / folder.name
    assert client.get("/api/settings").json()["external_libraries"][0]["path"] == st["path"]


def test_another_disk_with_the_same_letter_is_not_used(client, drive):
    sid = make_song(client)
    ext = connect(client, drive)
    move(client, [sid], ext["id"])
    unplug(client, drive)
    (Path(ext["path"]) / "songs").mkdir(parents=True)
    st = client.post("/api/library/check").json()["externals"][0]
    assert not st["connected"] and st["reason"] == "different"
    assert list((Path(ext["path"]) / "songs").iterdir()) == [] and titles(client) == {}


def test_a_failed_move_changes_nothing(client, drive, root, monkeypatch):
    sid = make_song(client)
    rid = add_take(client, sid)
    ext = connect(client, drive)
    base = Path(ext["path"])

    def intact():
        assert titles(client) == {"歌": ""} and [r["id"] for r in takes(client)["records"]] == [rid]
        assert not (base / "songs" / sid).exists() and not (base / library_drive.MOVING).exists()
        assert not any((root / "library" / library_drive.MOVED).rglob("*.wav"))
    real = library_drive.SongMove._read

    def damaged(src, step, dst=None):
        out = real(src, step, dst)
        if dst and dst.name == "audio.wav":
            dst.write_bytes(b"x" * dst.stat().st_size)
        return out
    monkeypatch.setattr(library_drive.SongMove, "_read", staticmethod(damaged))
    st = move(client, [sid], ext["id"])
    assert st["state"] == "failed" and st["error"] == "library_move_mismatch"
    intact()
    monkeypatch.setattr(library_drive.SongMove, "_read", staticmethod(real))
    # a file of the original is open (Windows refuses to move its folder)
    rep = library_drive.atomic_replace

    def locked(a, b, **kw):
        if library_drive.MOVED in str(b) and "recordings" in str(b):
            raise PermissionError("in use")
        rep(a, b, **kw)
    monkeypatch.setattr(library_drive, "atomic_replace", locked)
    st = move(client, [sid], ext["id"])
    assert st["state"] == "failed" and st["error"] == "library_move_in_use"
    intact()
    monkeypatch.setattr(library_drive, "atomic_replace", rep)
    # cancelled while copying
    mv = client.app.state.ctx.move
    monkeypatch.setattr(library_drive.SongMove, "_copy", lambda self, song, stage, step: (self.cancel(), step(1)))
    assert move(client, [sid], ext["id"])["state"] == "cancelled"
    intact()
    assert not mv.active


def test_nothing_is_written_while_moving_and_no_move_while_working(client, drive):
    sid = make_song(client)
    ext = connect(client, drive)
    ctx = client.app.state.ctx
    ctx.move._state = {"active": True, "state": "copying"}
    r = client.patch(f"/api/songs/{sid}", json={"title": "x"})
    assert r.status_code == 503 and r.json()["error"] == "library_moving"
    r = client.post("/sr/recordings/x")
    assert r.status_code == 503 and "搬移" in r.json()["error"]
    assert client.get("/api/songs").status_code == 200
    assert client.put("/api/settings", json={"library_dir": str(drive / "x")}).status_code == 409
    ctx.move._state = {"active": False, "state": "idle"}
    client.post("/api/jobs", json={"kind": "demo", "lane": "cpu", "seconds": 5})
    assert client.post("/api/library/move", json={"songs": [sid], "to": ext["id"]}).json()["error"] == "library_change_busy"


def test_a_copied_library_is_listed_once_and_removing_keeps_its_files(client, drive, root):
    sid = make_song(client, "兩邊都有")
    shutil.copytree(root / "library", drive / "copy")
    ext = connect(client, drive / "copy")
    assert Path(ext["path"]) == (drive / "copy").resolve() and titles(client) == {"兩邊都有": ""}
    r = client.post("/api/library/move", json={"songs": [sid], "to": ext["id"]})
    assert r.json()["error"] == "library_move_exists"
    client.post("/api/library/external/remove", json={"id": ext["id"]})
    assert (drive / "copy" / "songs" / sid / "song.json").is_file()
    assert client.get("/api/settings").json()["external_libraries"] == []


def test_places_that_cannot_be_a_library(client, drive, root):
    for bad, code in ((root / "library" / "x", "library_inside"), (root / "models", "library_dir_reserved"),
                      ("rel", "library_dir_not_absolute"), ("", "invalid_library_dir")):
        r = client.post("/api/library/external", json={"dir": str(bad)})
        assert r.json().get("error") == code, (bad, r.text)
    ext = connect(client, drive)
    assert client.put("/api/settings", json={"library_dir": ext["path"]}).json()["error"] == "library_inside"
    assert client.put("/api/settings", json={"external_libraries": []}).status_code == 400


def test_main_library_on_a_drive_that_is_gone(client, drive):
    client.put("/api/settings", json={"library_dir": str(drive / "main")})
    sid = make_song(client)
    away = unplug(client, drive)
    r = client.get("/api/songs")
    assert r.status_code == 503 and r.json()["error"] == "library_offline"
    assert client.post("/api/songs", json={"title": "x"}).status_code == 503
    assert client.put("/api/settings", json={"library_dir": str(drive / "main")}).status_code == 503
    assert client.put("/api/settings", json={"language": "en"}).status_code == 200 and not drive.exists()
    away.rename(drive)
    client.post("/api/library/check")
    assert client.get(f"/api/songs/{sid}").status_code == 200


def test_finished_folder_is_in_each_library(client, drive, root):
    a, b = make_song(client, "內建"), make_song(client, "外接")
    lib = client.app.state.ctx.library()
    for sid in (a, b):
        out = lib.song_dir(sid) / "mv" / "p" / "output"
        out.mkdir(parents=True)
        (out / "x_MV.mp4").write_bytes(b"mp4")
        (out.parent / "project.json").write_text('{"title": "x"}')
    ext = connect(client, drive)
    move(client, [b], ext["id"])
    client.app.state.ctx.finished.run_now()
    info = client.get("/api/finished").json()
    assert set(info["songs"]) == {a, b} and info["song_paths"][b].startswith(ext["path"])
    assert settings_mod.load(client.app.state.paths)["external_libraries"][0]["songs"] == 1


def test_an_open_mv_page_still_sends_the_old_place(client, drive):
    from app.mvstudio import core
    sid = make_song(client)
    old = str(client.app.state.ctx.library().song_dir(sid) / "source" / "audio.wav")
    ext = connect(client, drive)
    move(client, [sid], ext["id"])
    client.get("/api/mv/projects")        # tells the MV studio which libraries there are
    assert core._rel_audio(sid, old) == "source/audio.wav"
    assert core._abs_audio(sid, old) == str(Path(ext["path"]) / "songs" / sid / "source" / "audio.wav")
    slug = f"{sid}_p"
    core.save_project_dict({"slug": slug, "title": "x", "timeline": [], "audio_file": old})
    assert (Path(ext["path"]) / "songs" / sid / "mv" / "p" / "project.json").is_file()
    assert slug in core.list_project_slugs()
    menu = client.get("/api/mv/projects").json()
    assert [p["audio_exists"] for p in menu["projects"]] == [True]
    audio = next(a["path"] for a in menu["available_audios"] if a["song_id"] == sid)
    assert client.get("/api/mv/media", params={"path": audio}).status_code == 200
    assert client.get("/api/mv/media", params={"path": str(drive / "other.wav")}).status_code == 403


def test_a_drive_that_answers_with_an_io_error_does_not_stop_the_rest(client, drive, monkeypatch):
    make_song(client, "內建")
    ext = connect(client, drive)
    real_dir, real_file = Path.is_dir, Path.is_file

    def broken(real):
        def check(self, **kw):
            if str(self).startswith(ext["path"]):
                raise OSError(5, "the device is not connected")
            return real(self, **kw)
        return check
    monkeypatch.setattr(Path, "is_dir", broken(real_dir))
    monkeypatch.setattr(Path, "is_file", broken(real_file))
    assert titles(client) == {"內建": ""}
    assert not client.post("/api/library/check").json()["externals"][0]["connected"]
    assert titles(client) == {"內建": ""}
