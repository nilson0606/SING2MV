"""tools/import_sign2mv.py: songs of an old SIGN2MV library, with their takes, into a SING2MV library."""
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.api_sing import video_id_for  # noqa: E402
from app.library import Library  # noqa: E402
from test_external_library import connect, drive, takes, titles  # noqa: E402,F401
from tools import import_sign2mv as tool  # noqa: E402


def old_song(lib: Library, title: str, created: float) -> tuple[str, str]:
    sid = lib.create(title)["song_id"]
    f = lib.song_dir(sid) / "song.json"
    f.write_text(json.dumps({**json.loads(f.read_text("utf-8")), "created_at": created}), "utf-8")
    (lib.song_dir(sid) / "source").mkdir()
    (lib.song_dir(sid) / "source" / "audio.wav").write_bytes(title.encode() * 500)
    (lib.song_dir(sid) / "source" / "source.json").write_text(json.dumps({"type": "audio", "audio": "source/audio.wav", "duration": 1}))
    vid = tool.old_video_id(sid)
    ref = lib.song_dir(sid) / "sing" / f"{vid}_0_v1"
    ref.mkdir(parents=True)
    (ref / "reference.json").write_text(json.dumps({"cacheId": ref.name, "title": title, "stems": {}}))
    rid = str(uuid.uuid4())
    d = lib.root / "recordings" / rid
    d.mkdir(parents=True)
    (d / "mix.wav").write_bytes(b"RIFFdata")
    (d / "metadata.json").write_text(json.dumps({"format": "karaoke-recording-v1", "recording": {
        "id": rid, "title": title, "mime": "audio/wav", "created": created * 1000, "seconds": 1, "bytes": 8, "complete": True,
        "videoId": vid, "post": {"reference": {"cacheId": ref.name}}}}))
    return sid, rid


def test_the_oldest_songs_come_with_their_takes(client, drive, tmp_path, capsys):  # noqa: F811
    old = Library(tmp_path / "old")
    b, rb = old_song(old, "第二", 200)
    c, rc = old_song(old, "第三", 300)
    a, ra = old_song(old, "第一", 100)
    before = {p: p.read_bytes() for p in old.root.rglob("*") if p.is_file()}
    ext = connect(client, drive)
    args = ["--from", str(old.root), "--to", ext["path"], "--oldest", "2"]
    assert tool.main(args) == 0 and titles(client) == {}         # only shown
    assert tool.main([*args, "--apply"]) == 0, capsys.readouterr().out
    assert titles(client) == {"第一": ext["id"], "第二": ext["id"]}
    rows = {r["id"]: r for r in takes(client)["records"]}
    assert set(rows) == {ra, rb} and rows[ra]["videoId"] == video_id_for(a)
    assert rows[ra]["post"]["reference"]["cacheId"] == f"{video_id_for(a)}_0_v1"
    stages = {s["song_id"]: s["stages"]["sing"] for s in client.get("/api/songs").json()["songs"]}
    assert stages == {a: True, b: True}
    tok = {"X-Karaoke-Token": client.get("/sr/session").json()["token"]}
    left = Path(ext["path"]) / "songs" / a / "sing" / f"{tool.old_video_id(a)}_0_v1"      # one copied by hand is not listed
    left.mkdir()
    (left / "reference.json").write_text(json.dumps({"title": "x", "stems": {}}))
    lib = client.get("/sr/library", headers=tok).json()["songs"]
    assert {r["id"] for r in lib} == {f"{video_id_for(s)}_0_v1" for s in (a, b)}
    assert {p: p.read_bytes() for p in old.root.rglob("*") if p.is_file()} == before
    (left / "reference.json").unlink()
    left.rmdir()
    assert tool.main([*args, "--apply"]) == 0 and "0 songs to copy" in capsys.readouterr().out
    # a song that is there gets the takes and boundaries it lacks, and keeps what it has
    old_key, key = f"{tool.old_video_id(a)}_0_v1", f"{video_id_for(a)}_0_v1"
    draft = {"version": 1, "key": old_key, "duration": 1, "savedAt": 7,
             "parts": [{"id": "p", "name": "x", "start": 0, "end": .5, "takeId": ra}, {"id": "q", "name": "y", "start": .5, "end": 1, "takeId": "gone"}]}
    (tmp_path / "plans.json").write_text(json.dumps({old_key: draft, "local_other_0": {}}))
    later = old.root / "recordings" / str(uuid.uuid4())
    later.mkdir()
    for f in (old.root / "recordings" / ra).iterdir():
        (later / f.name).write_bytes(f.read_bytes().replace(ra.encode(), later.name.encode()))
    song = Path(ext["path"]) / "songs" / a
    was = {p: p.read_bytes() for p in Path(ext["path"]).rglob("*") if p.is_file()}
    more = [*args, "--complete", "--segments", str(tmp_path / "plans.json"), "--apply"]
    assert tool.main(more) == 0, capsys.readouterr().out
    assert {r["id"] for r in takes(client)["records"]} == {ra, rb, later.name}
    got = client.get(f"/sr/library/{key}/segments", headers=tok).json()["draft"]
    assert got["key"] == key and [p["takeId"] for p in got["parts"]] == [ra, None]
    assert all(p.read_bytes() == data for p, data in was.items()) and song.is_dir()
    # scores and unfinished lyrics of the old browser: only those of songs that are here, and only once
    (song / "mv" / "p1").mkdir(parents=True)
    (song / "mv" / "p1" / "project.json").write_text("{}")
    (tmp_path / "scores.json").write_text(json.dumps([{"title": "第一 · 降 2 Key", "score": 81}, {"title": "別的歌", "score": 50}]))
    (tmp_path / "lyrics.json").write_text(json.dumps({f"{a}_p1": "詞\n二", "other_p1": "x"}))
    for _ in range(2):
        assert tool.main([*args, "--apply", "--scores", str(tmp_path / "scores.json"), "--lyrics", str(tmp_path / "lyrics.json")]) == 0
    assert "scores: 1 of 2" in capsys.readouterr().out
    assert [(s["songId"], s["score"]) for s in client.get("/sr/scores", headers=tok).json()["scores"]] == [(a, 81)]
    assert client.get(f"/api/mv/project/{a}_p1/lyrics_draft").json()["text"] == "詞\n二"
    assert tool.main(more) == 0 and "0 songs to copy" not in capsys.readouterr().out
    assert not list(Path(ext["path"]).rglob(f"*{tool.old_video_id(a)}*"))
