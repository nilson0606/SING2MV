"""Copy songs of an old SIGN2MV library into a SING2MV library, with their takes.

    runtime\\envs\\server\\Scripts\\python.exe tools\\import_sign2mv.py --from D:\\OneDrive\\SIGN2MV\\library ^
        --to E:\\SING2MV-Library --oldest 20            (shows what would be copied)
    ... --apply                                        (copies)

The old library is only read. Every file is copied and checked (SHA-256) in a side folder first and the song is
put in place when all of it is right, so it can be stopped and run again: songs that are already there are skipped.
SIGN2MV linked takes and prepared songs to a song by another code (a hash of "sign2mv:<song id>"); the copies get
the code SING2MV looks for.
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


def copy(song: dict[str, Any], target: Path) -> int:
    stage = target / MOVING / song["id"]
    if stage.exists():
        shutil.rmtree(stage)
    try:
        SongMove(None, list)._copy(song, stage, lambda n: None)
        changes = recode(stage, old_video_id(song["id"]), video_id_for(song["id"]))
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
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not (a.source / "songs").is_dir() or not (a.target / "songs").is_dir():
        print("--from and --to must be library folders (with a songs folder in them)")
        return 2
    songs = plan(a.source, a.target, a.oldest, a.song)
    todo = [s for s in songs if f"songs/{s['id']}" not in s["there"]]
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
            changes = copy(s, a.target)
            print(f"[{i}/{len(todo)}] ok {s['title']}: {s['takes']} takes, {changes} codes changed, {time.monotonic() - t:.0f} s",
                  flush=True)
        except Exception as exc:  # noqa: BLE001 - go on with the other songs
            failed += 1
            print(f"[{i}/{len(todo)}] FAILED {s['title']}: {exc}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
