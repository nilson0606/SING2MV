"""Original full-audio endpoint for per-segment "use original audio" in Sing & Record."""
from __future__ import annotations

import json

from app.api_sing import cache_key, clip_name, video_id_for


def _make_song_with_refs(client):
    ctx = client.app.state.ctx
    song = ctx.library().create("OrigSegSong")
    sid = song["song_id"]
    d = ctx.library().song_dir(sid)
    (d / "source").mkdir()
    src_bytes = b"ID3-FAKE-ORIGINAL-MP3-BYTES"
    (d / "source" / "audio.mp3").write_bytes(src_bytes)
    song["source"] = {"audio": "source/audio.mp3", "source_hash": "hash123", "duration": 90.0}
    (d / "source" / "source.json").write_text(json.dumps(song["source"]), encoding="utf-8")

    vid = video_id_for(sid)
    full_id = cache_key(vid, 0, "all", "demucs", "rmvpe", "single", 0)
    clip_id = cache_key(vid, 15, "all", "demucs", "rmvpe", "single", 0)
    key_id = cache_key(vid, 0, "all", "demucs", "rmvpe", "single", 2)

    for cid, shift in ((full_id, 0), (clip_id, 0), (key_id, 2)):
        ref = d / "sing" / cid
        ref.mkdir(parents=True)
        (ref / "reference.json").write_text(json.dumps({
            "title": "OrigSegSong", "pitchShift": shift, "duration": 90.0,
            "frames": [None] * 10, "stems": {},
        }), encoding="utf-8")

    c_rel = clip_name(song, 15)
    c_path = d / c_rel
    c_path.parent.mkdir(parents=True, exist_ok=True)
    clip_bytes = b"RIFF-15S-CLIP-BYTES"
    c_path.write_bytes(clip_bytes)
    return vid, full_id, clip_id, key_id, src_bytes, clip_bytes


def test_library_original_asset_endpoint(client):
    vid, full_id, clip_id, key_id, src_bytes, clip_bytes = _make_song_with_refs(client)
    h = {"X-Karaoke-Token": client.get("/sr/session").json()["token"]}

    assert client.get(f"/sr/library/{full_id}/original").status_code == 403

    r_full = client.get(f"/sr/library/{full_id}/original", headers=h)
    assert r_full.status_code == 200 and r_full.content == src_bytes

    r_clip = client.get(f"/sr/library/{clip_id}/original", headers=h)
    assert r_clip.status_code == 200 and r_clip.content == clip_bytes

    r_key = client.get(f"/sr/library/{key_id}/original", headers=h)
    assert r_key.status_code == 404 and "Key" in r_key.json()["error"]


def test_segment_boundaries_are_kept_with_the_song(client):
    vid, full_id, clip_id, key_id, *_ = _make_song_with_refs(client)
    h = {"X-Karaoke-Token": client.get("/sr/session").json()["token"]}
    url = f"/sr/library/{full_id}/segments"
    assert client.get(url).status_code == 403
    assert client.get(url, headers=h).json() == {"draft": None, "siblings": []}
    draft = {"version": 1, "key": full_id, "duration": 90, "parts": [{"id": "a", "name": "副歌", "start": 0, "end": 90}], "savedAt": 5}
    assert client.post(url, headers=h, json=draft).json() == {"saved": True}
    assert client.get(url, headers=h).json() == {"draft": draft}
    # each key has its own; one without gets to know those of the others
    assert client.get(f"/sr/library/{key_id}/segments", headers=h).json() == {"draft": None, "siblings": [draft]}
    assert client.post(url, headers=h, json={**draft, "savedAt": 6}).json() == {"saved": False, "conflict": True}
    assert client.post(url + "?base=5", headers=h, json={**draft, "savedAt": 6}).json() == {"saved": True}
    assert client.post(url, headers=h, json={**draft, "key": key_id}).status_code == 400
    assert client.post(url, headers=h, json={"version": 1, "key": full_id, "parts": []}).status_code == 400
    lib = client.app.state.ctx.library()
    sid = lib.list()[0]["song_id"]
    assert (lib.song_dir(sid) / "sing" / ".segments" / f"{full_id}.json").is_file()              # goes where the song goes
    assert {r["id"] for r in client.get("/sr/library", headers=h).json()["songs"]} == {full_id, clip_id, key_id}
