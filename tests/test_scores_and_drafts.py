"""Singing scores and unfinished MV lyrics are kept with the song, not in the browser."""
import shutil
import subprocess
from pathlib import Path

import pytest

from app.api_sing import video_id_for
from test_external_library import connect, drive, make_song, move, unplug  # noqa: F401

SING = Path(__file__).resolve().parents[1] / "web" / "sing"


def test_scores_go_with_their_song(client, drive):  # noqa: F811
    h = {"X-Karaoke-Token": client.get("/sr/session").json()["token"]}
    a, b = make_song(client, "泡沫"), make_song(client, "泡沫之夏")
    rows = [{"id": "1", "title": "x", "score": 90.4, "at": 3, "videoId": video_id_for(a)},      # by its song
            {"id": "2", "title": "泡沫之夏 · 重評 100 ms", "score": 80, "at": 1},                  # old ones: by the title
            {"id": "3", "title": "刪掉的歌", "score": 70, "at": 2}]
    assert client.get("/sr/scores").status_code == client.post("/sr/scores", json={"scores": rows}).status_code == 403
    for _ in range(2):          # sent again after a lost answer: not saved twice
        assert client.post("/sr/scores", headers=h, json={"scores": rows}).json() == {"saved": 3}
    got = client.get("/sr/scores", headers=h).json()["scores"]
    assert [(r["id"], r["songId"], r["score"]) for r in got] == [("2", b, 80), ("3", None, 70), ("1", a, 90)]
    ext = connect(client, drive)
    assert move(client, [a], ext["id"])["state"] == "done"
    assert (Path(ext["path"]) / "songs" / a / "sing" / ".scores.json").is_file()
    unplug(client, drive)
    assert [r["id"] for r in client.get("/sr/scores", headers=h).json()["scores"]] == ["2", "3"]
    assert client.post("/sr/scores/delete", headers=h, json={"ids": ["2", "3"]}).json() == {"deleted": 2}
    assert client.get("/sr/scores", headers=h).json() == {"scores": []}
    for bad in ({"id": "9", "title": "", "score": 1}, {"id": "9", "title": "x", "score": 101}, {"title": "x", "score": 1}, 5):
        assert client.post("/sr/scores", headers=h, json={"scores": [bad]}).status_code == 400


def test_unfinished_lyrics_are_in_the_project_folder(client):
    sid = make_song(client)
    d = client.app.state.ctx.library().song_dir(sid) / "mv" / "p1"
    url = f"/api/mv/project/{sid}_p1/lyrics_draft"
    assert client.get(url).status_code == client.post(url, json={"text": "x"}).status_code == 404 and not d.exists()
    d.mkdir()
    (d / "project.json").write_text("{}")
    assert client.get(url).json()["text"] == ""
    assert client.post(url, json={"text": "一\n二"}).status_code == 200
    assert client.get(url).json()["text"] == "一\n二" and (d / "lyrics-draft.txt").read_bytes() == "一\n二".encode()
    assert client.post(url, json={"text": " "}).status_code == 200 and not (d / "lyrics-draft.txt").exists()


@pytest.mark.skipif(not shutil.which("node"), reason="node not available")
def test_score_history_in_the_page():
    script = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
const { ScoreHistory, LEGACY_SCORES } = await import(pathToFileURL(path.join(process.argv[1], 'score-history.mjs')).href);
let saved = [], down = false; const local = new Map([[LEGACY_SCORES, JSON.stringify([{ title: 'a', score: 5 }, { bad: 1 }, { title: 'b', score: 6 }])]]);
const storage = { getItem: (k) => local.get(k) ?? null, removeItem: (k) => local.delete(k) };
const request = async (route, { body } = {}) => {
  if (down) throw Error('offline');
  const v = body && JSON.parse(body);
  if (route === '/scores/delete') saved = saved.filter((x) => !v.ids.includes(x.id));
  else if (v) for (const x of v.scores) if (!saved.some((y) => y.id === x.id)) saved.push(x);
  return { scores: [...saved] };
};
const h = new ScoreHistory({ request, storage, retryMs: 20 });
down = true; await assert.rejects(h.load()); assert.ok(local.size, 'kept until it is saved');
down = false; await h.load();
assert.deepEqual(h.list().map((x) => x.title), ['a', 'b']); assert.equal(local.size, 0);
assert.equal(await h.add('c', 7, 'v'), true);
down = true; assert.equal(await h.add('d', 8, 'v'), false); assert.equal(h.list().length, 4);
down = false; await new Promise((r) => setTimeout(r, 60));
assert.deepEqual(saved.map((x) => x.title), ['a', 'b', 'c', 'd']); assert.equal(h.pending.length, 0);
await h.remove([saved[0].id]); assert.deepEqual(h.list().map((x) => x.title), ['b', 'c', 'd']);
"""
    r = subprocess.run(["node", "--input-type=module", "-e", script, str(SING)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
