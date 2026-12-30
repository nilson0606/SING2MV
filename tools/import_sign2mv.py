"""Copy songs of an old SIGN2MV library into a SING2MV library, with their takes.

    runtime\\envs\\server\\Scripts\\python.exe tools\\import_sign2mv.py --from D:\\OneDrive\\SIGN2MV\\library ^
        --to E:\\SING2MV-Library --oldest 20            (shows what would be copied)
    ... --apply                                        (copies)

The old library is only read. Every file is copied and checked (SHA-256) in a side folder first and the song is
put in place when all of it is right, so it can be stopped and run again: songs that are already there are skipped.
SIGN2MV linked takes and prepared songs to a song by another code (a hash of "sign2mv:<song id>"); the copies get
the code SING2MV looks for.

SIGN2MV kept the boundaries of segment recording in the browser. --segments FILE takes them from a JSON file
{"<cacheId>": <draft>, ...} (the values of its localStorage keys karaoke.segment-draft.v1.<cacheId>) and saves them
with the songs. --complete also gives songs that are already there the takes and boundaries they do not have;
nothing that is there is changed.

--scores FILE ([{"title", "score"}, ...], the value of karaoke.scores.v1) and --lyrics FILE ({"<project>": text, ...},
the values of sing2mv.mv.lyricsDraft.<project>) add the singing scores and the unfinished MV lyrics to songs that are in
the target library. Others are left out and counted, so the same files can be used again after more songs are copied.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.api_sing import video_id_for  # noqa: E402
from app.library import Library  # noqa: E402
from app.library_drive import MOVING, SongMove  # noqa: E402
from app.mvstudio.core import LYRICS_DRAFT, SLUG_RE  # noqa: E402
from app.scores import ScoreBook  # noqa: E402
from app.sing_archive import ID  # noqa: E402


def old_video_id(song_id: str) -> str:
    return "local_" + hashlib.sha256(("sign2mv:" + song_id).encode()).hexdigest()


def takes_by_video(root: Path) -> dict[str, list[Path]]:
    out: dict[str, list[Path]] = {}
    folder = root / "recordings"
    if not folder.is_dir():
        return out
    try:
        deleted = set(json.loads((folder / ".deleted.json").read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        deleted = set()
    for d in folder.iterdir():
        if not ID.match(d.name) or d.name in deleted:
            continue
        try:
            rec = json.loads((d / "metadata.json").read_text(encoding="utf-8")).get("recording") or {}
        except (OSError, ValueError, AttributeError):
            continue
        out.setdefault(str(rec.get("videoId")), []).append(d)
    return out


def recode(folder: Path, old: str, new: str) -> int:
    """The old code of the song -> the new one, in the JSON files and in file and folder names. Both have the
    same length. Returns the number of changes."""
    n = 0
    for f in [p for p in folder.rglob("*.json") if p.is_file()]:
        raw = f.read_bytes()
        if old.encode() in raw:
            f.write_bytes(raw.replace(old.encode(), new.encode()))
            n += 1
    for p in sorted(folder.rglob(f"*{old}*"), key=lambda p: len(p.parts), reverse=True):
        p.rename(p.with_name(p.name.replace(old, new)))
        n += 1
    return n


def plan(source: Path, target: Path, oldest: int | None, only: list[str] | None = None) -> list[dict[str, Any]]:
    takes = takes_by_video(source)
    songs = sorted(Library(source).list(), key=lambda s: s.get("created_at", 0))
    if only:
        songs = [s for s in songs if s["song_id"] in only]
    out = []
    for s in songs[:oldest]:
        sid = s["song_id"]
        mine = [d for vid in (old_video_id(sid), video_id_for(sid)) for d in takes.get(vid, [])]
        parts = {f"songs/{sid}": source / "songs" / sid, **{f"recordings/{d.name}": d for d in mine}}
        out.append({"id": sid, "title": s["title"], "created_at": s.get("created_at", 0), "takes": len(mine),
                    "parts": parts, "bytes": sum(size for size, _ in SongMove._files(parts).values()),
                    "there": [rel for rel in parts if (target / rel).exists()]})
    return out


def save_segments(song_id: str, song_dir: Path, target: Path, drafts: dict[str, Any], takes: set[str]) -> int:
    """The boundaries of this song into its folder, where none are saved yet. Chosen takes that are gone are left out."""
    old, new, n = old_video_id(song_id), video_id_for(song_id), 0
    for key, draft in drafts.items():
        if not key.startswith((old + "_", new + "_")):
            continue
        key, draft = key.replace(old, new), json.loads(json.dumps(draft).replace(old, new))
        f = song_dir / "sing" / ".segments" / f"{key}.json"
        if f.exists() or draft.get("key") != key or not draft.get("parts"):
            continue
        for plan in [draft, *(draft.get("undoHistory") or [])]:
            for part in plan.get("parts") or []:
                tid = part.get("takeId")
                if tid and tid != "__original__" and tid not in takes and not (target / "recordings" / tid).is_dir():
                    part["takeId"] = None
        draft["savedAt"] = draft.get("savedAt") or 1
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
        n += 1
    return n


def save_browser_data(target: Path, scores: list[Any], lyrics: dict[str, str]) -> None:
    lib = Library(target)
    rows = [{"id": f"sign2mv-{i}-{r.get('score')}-{r.get('title')}", "at": i + 1, "title": r.get("title"), "score": r.get("score")}
            for i, r in enumerate(scores)]
    placed = ScoreBook(lib, video_id_for).add(rows, loose=False)
    done = there = 0
    for slug, text in lyrics.items():
        sid, _, name = slug.partition("_")
        d = target / "songs" / sid / "mv" / name
        if not text.strip() or not name or not SLUG_RE.match(slug) or not (d / "project.json").is_file():
            continue
        if (d / LYRICS_DRAFT).exists():
            there += 1
            continue
        (d / LYRICS_DRAFT).write_bytes(text.encode("utf-8"))
        done += 1
    print(f"scores: {placed} of {len(scores)} belong to songs here; unfinished lyrics: {done} of {len(lyrics)} added, {there} already there")


def copy(song: dict[str, Any], target: Path, drafts: dict[str, Any] | None = None) -> int:
    stage = target / MOVING / song["id"]
    if stage.exists():
        shutil.rmtree(stage)
    try:
        SongMove(None, list)._copy(song, stage, lambda n: None)
        changes = recode(stage, old_video_id(song["id"]), video_id_for(song["id"]))
        if f"songs/{song['id']}" in song["parts"]:
            save_segments(song["id"], stage / "songs" / song["id"], target, drafts or {},
                          {rel.split("/")[1] for rel in song["parts"] if rel.startswith("recordings/")})
        # the song's folder last: only then does SING2MV show the song
        for rel in sorted(song["parts"], key=lambda r: r.startswith("songs/")):
            (target / rel).parent.mkdir(parents=True, exist_ok=True)
            if (target / rel).exists():       # a take put in place by a run that was stopped right here
                shutil.rmtree(target / rel)
            (stage / rel).rename(target / rel)
        return changes
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        if (target / MOVING).is_dir() and not any((target / MOVING).iterdir()):
            (target / MOVING).rmdir()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="source", type=Path, required=True)
    ap.add_argument("--to", dest="target", type=Path, required=True)
    ap.add_argument("--oldest", type=int, help="only the N songs that were added first")
    ap.add_argument("--song", action="append", help="only this song id (can be repeated)")
    ap.add_argument("--segments", type=Path, help="JSON file with the boundaries SIGN2MV kept in the browser")
    ap.add_argument("--scores", type=Path, help="JSON file with the scores SIGN2MV kept in the browser")
    ap.add_argument("--lyrics", type=Path, help="JSON file with the unfinished MV lyrics SIGN2MV kept in the browser")
    ap.add_argument("--complete", action="store_true", help="also add missing takes and boundaries to songs already there")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not (a.source / "songs").is_dir() or not (a.target / "songs").is_dir():
        print("--from and --to must be library folders (with a songs folder in them)")
        return 2
    songs = plan(a.source, a.target, a.oldest, a.song)
    todo = [s for s in songs if f"songs/{s['id']}" not in s["there"]]
    drafts = json.loads(a.segments.read_text(encoding="utf-8")) if a.segments else {}
    if a.complete:
        gone = set()
        try:
            gone = set(json.loads((a.target / "recordings" / ".deleted.json").read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            pass
        for s in songs:
            if s not in todo:         # never the song's own folder, and no take that was deleted there
                s["parts"] = {rel: d for rel, d in s["parts"].items()
                              if rel.startswith("recordings/") and rel not in s["there"] and d.name not in gone}
                s["takes"], s["bytes"] = len(s["parts"]), sum(n for n, _ in SongMove._files(s["parts"]).values())
                todo.append(s)
    need, free = sum(s["bytes"] for s in todo), shutil.disk_usage(a.target).free
    for s in songs:
        print(f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(s['created_at']))}  {s['id']}  {s['bytes'] / 1e9:6.2f} GB"
              f"  {s['takes']:4d} takes  {'(already there) ' if s not in todo else ''}{s['title']}")
    print(f"{len(todo)} songs to copy, {need / 1e9:.1f} GB; free in the target: {free / 1e9:.1f} GB")
    if not a.apply:
        return 0
    if free < need + 1_000_000_000:
        print("not enough free space")
        return 1
    failed = 0
    for i, s in enumerate(todo, 1):
        t = time.monotonic()
        try:
            changes = copy(s, a.target, drafts)
            save_segments(s["id"], a.target / "songs" / s["id"], a.target, drafts, set())
            print(f"[{i}/{len(todo)}] ok {s['title']}: {s['takes']} takes, {changes} codes changed, {time.monotonic() - t:.0f} s",
                  flush=True)
        except Exception as exc:  # noqa: BLE001 - go on with the other songs
            failed += 1
            print(f"[{i}/{len(todo)}] FAILED {s['title']}: {exc}", flush=True)
    if a.scores or a.lyrics:
        save_browser_data(a.target, *(json.loads(f.read_text(encoding="utf-8")) if f else empty
                                      for f, empty in ((a.scores, []), (a.lyrics, {}))))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
