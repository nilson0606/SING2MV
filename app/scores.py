"""The singing scores, kept with the songs: <song>/sing/.scores.json, a list of {id, title, score, at}.

They go where the song goes (another computer, an external drive). Scores of a song that is not in the library, such
as old ones of a deleted song, are in <main library>/scores.json.
"""
from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path
from typing import Any

from .settings import replace_json

LOOSE = "scores.json"
MAX_PER_SONG = 1000
_lock = threading.Lock()


def _read(f: Path) -> list[dict[str, Any]]:
    try:
        rows = json.loads(f.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except ValueError:
        return []
    return [r for r in rows if isinstance(r, dict) and r.get("id")] if isinstance(rows, list) else []


def _write(f: Path, rows: list[dict[str, Any]]) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        tmp.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        replace_json(tmp, f)
    finally:
        tmp.unlink(missing_ok=True)


def song_of_title(title: str, songs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The song an old score belongs to; it only has a title such as "<song> · 重評 100 ms"."""
    known = sorted((s for s in songs if s.get("title")), key=lambda s: len(s["title"]), reverse=True)
    return next((s for s in known if title == s["title"] or title.startswith(s["title"] + " ")), None) \
        or next((s for s in known if len(s["title"]) > 1 and s["title"] in title), None)


def clean(row: Any) -> dict[str, Any]:
    """One score as it is saved; ValueError when it is not one."""
    if not isinstance(row, dict):
        raise ValueError("score")
    title, score, at, rid = row.get("title"), row.get("score"), row.get("at") or 0, row.get("id")
    if not isinstance(title, str) or not title.strip() or len(title) > 300 or not isinstance(rid, str) or not 0 < len(rid) <= 400:
        raise ValueError("score")
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 100 or not isinstance(at, (int, float)):
        raise ValueError("score")
    return {"id": rid, "title": title.strip(), "score": round(score), "at": int(at)}


class ScoreBook:
    def __init__(self, library, video_id_for):
        self.library, self.video_id_for = library, video_id_for

    def file(self, song_id: str | None) -> Path:
        return self.library.song_dir(song_id) / "sing" / ".scores.json" if song_id else self.library.root / LOOSE

    def all(self) -> list[dict[str, Any]]:
        rows = []
        for sid in [None, *(s["song_id"] for s in self.library.list())]:
            try:
                rows += [{**r, "songId": sid} for r in _read(self.file(sid))]
            except OSError:            # its drive was just pulled out
                continue
        return sorted(rows, key=lambda r: r.get("at") or 0)

    def add(self, rows: list[Any], loose: bool = True) -> int:
        """Save scores; one that is there already (same id) is not saved again. With loose=False scores of songs
        that are not in the library are left out. Returns how many were given a place."""
        songs = self.library.list()
        by_video = {self.video_id_for(s["song_id"]): s for s in songs}
        groups: dict[str | None, list[dict[str, Any]]] = {}
        for row in rows:
            entry = clean(row)
            song = by_video.get(row.get("videoId")) or song_of_title(entry["title"], songs)
            if song or loose:
                groups.setdefault(song["song_id"] if song else None, []).append(entry)
        with _lock:
            for sid, new in groups.items():
                f = self.file(sid)
                have = _read(f)
                ids = {r["id"] for r in have}
                more = [r for r in new if r["id"] not in ids]
                if more:
                    _write(f, sorted(have + more, key=lambda r: r.get("at") or 0)[-MAX_PER_SONG:])
        return sum(len(v) for v in groups.values())

    def delete(self, ids: set[str]) -> int:
        n = 0
        with _lock:
            for sid in [None, *(s["song_id"] for s in self.library.list())]:
                have = _read(self.file(sid))
                keep = [r for r in have if r["id"] not in ids]
                if len(keep) != len(have):
                    _write(self.file(sid), keep)
                    n += len(have) - len(keep)
        return n
