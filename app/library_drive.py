"""Song libraries on drives that come and go (an external disk).

SING2MV works with the library of the settings (usually <root>/library, on the built-in disk) and any number of
external ones; the songs of all of them are shown in one list, and everything of a song (its folder and its takes)
stays in the library the song is in. A library outside the program folder gets a small id file. With it SING2MV knows
  * whether the folder is really there, or the drive is unplugged (then nothing is written), or another disk
    got the same drive letter;
  * where the library went when Windows gave the drive another letter.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterable

from . import settings as settings_mod
from .library import SONG_ID_RE, Library, LibraryError, MultiLibrary
from .paths import Paths
from .settings import SettingsError, atomic_replace

MARKER = settings_mod.LIBRARY_MARKER
MOVING = ".sing2mv-moving"           # copies that are not finished
MOVED = "moved-originals"            # the originals of moved songs, until the user deletes them
_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_DEVICE_NAMES = {"CON", "PRN", "AUX", "NUL", *(f"{d}{i}" for d in ("COM", "LPT") for i in range(1, 10))}
CHECK_EVERY_S = 2.0
CHUNK = 4 * 1024 * 1024


def drive_roots() -> list[Path]:
    """The roots of the drives present now (Windows); elsewhere there are no drive letters."""
    if os.name != "nt":
        return []
    import ctypes
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    return [Path(f"{chr(65 + i)}:\\") for i in range(26) if mask >> i & 1]


def is_folder(path: Path) -> bool:
    """is_dir raises for some errors of a drive that was just pulled out (not only "not found")."""
    try:
        return path.is_dir()
    except OSError:
        return False


def folder_name(value: Any) -> str:
    """One folder name that Windows accepts as it is written."""
    name = value.strip() if isinstance(value, str) else ""
    if (not name or len(name) > 80 or _BAD_NAME.search(name) or name.endswith(".")
            or name.split(".")[0].strip().upper() in _DEVICE_NAMES):
        raise MoveError("library_name_invalid")
    return name


def drive_of(path: Path) -> str:
    return path.anchor


def volume_of(path: Path) -> int | None:
    """Tells one disk from a copy of it (on Windows: the volume serial number)."""
    try:
        return os.stat(path).st_dev or None
    except OSError:
        return None


class Libraries:
    def __init__(self, paths: Paths):
        self.paths = paths
        self.on_connect: Callable[[Path], None] = lambda root: None   # an external library came back
        self._lock = threading.Lock()
        self._last: tuple[float, Any, dict[str, Any]] | None = None
        self._seen: dict[str, bool] = {}

    def forget(self) -> None:
        self._last = None

    # ---------- what is there ----------
    def status(self, fresh: bool = False) -> dict[str, Any]:
        """{"connected", "path", "reason", "externals": [{"id", "path", "connected", "reason", "songs"}]}
        reason: "missing" (no such folder now) or "different" (a folder is there, but it is not the library
        that was chosen). Looked at again at most every two seconds."""
        back = []
        with self._lock:
            cfg = settings_mod.load(self.paths)
            key = (cfg["library_dir"], str(cfg["external_libraries"]))
            if not fresh and self._last and self._last[1] == key and time.monotonic() - self._last[0] < CHECK_EVERY_S:
                return self._last[2]
            main = self._check_main(cfg)
            externals = []
            for lib in cfg["external_libraries"]:
                row = self._check(Path(lib["path"]), lib["id"], lib.get("volume"),
                                  lambda p, i=lib["id"]: settings_mod.set_external(self.paths, i, p, volume_of(p)))
                externals.append({"id": lib["id"], "songs": lib.get("songs"), **row})
                if row["connected"] and self._seen.get(lib["id"]) is False:
                    back.append(Path(row["path"]))
                self._seen[lib["id"]] = row["connected"]
            result = {**main, "externals": externals}
            cfg = settings_mod.load(self.paths)      # a drive found under another letter was written there
            self._last = (time.monotonic(), (cfg["library_dir"], str(cfg["external_libraries"])), result)
        for root in back:
            threading.Thread(target=self.on_connect, args=(root,), name="library-back", daemon=True).start()
        return result

    def _check_main(self, cfg: dict[str, Any]) -> dict[str, Any]:
        path, lib_id = Path(cfg["library_dir"]), cfg.get("library_id")
        ok = {"connected": True, "path": str(path), "reason": ""}
        if path == self.paths.default_library:       # always where the program is
            return ok
        if not lib_id:                                # chosen before libraries had an id
            if not is_folder(path):
                return {"connected": False, "path": str(path), "reason": "missing"}
            try:
                settings_mod.adopt_library(self.paths, path)
            except (OSError, SettingsError):
                pass
            return ok
        return self._check(path, lib_id, cfg.get("library_volume"),
                           lambda p: settings_mod.adopt_library(self.paths, p))

    def _check(self, path: Path, lib_id: str, volume: int | None, moved_to: Callable[[Path], Any]) -> dict[str, Any]:
        there = is_folder(path)
        if there and settings_mod.library_id_of(path) == lib_id:
            return {"connected": True, "path": str(path), "reason": ""}
        found = self._find(path, lib_id, volume)
        if found is not None:
            try:
                moved_to(found)
                return {"connected": True, "path": str(found), "reason": ""}
            except (OSError, SettingsError):
                pass                  # settings.json is locked: tried again at the next check
        return {"connected": False, "path": str(path), "reason": "different" if there else "missing"}

    @staticmethod
    def _find(path: Path, lib_id: str, volume: int | None) -> Path | None:
        """The same folder under another drive letter. The disk must be the same one too: a backup copy
        of the library carries the same id, and must not quietly take over."""
        if volume is None or not drive_of(path):
            return None
        relative = path.relative_to(drive_of(path))
        for root in drive_roots():
            candidate = root / relative
            if candidate != path and settings_mod.library_id_of(candidate) == lib_id and volume_of(candidate) == volume:
                return candidate
        return None

    def roots(self) -> list[Path]:
        """The libraries that can be used now, the main one first."""
        st = self.status()
        return [Path(st["path"])] + [Path(e["path"]) for e in st["externals"] if e["connected"]]

    def library(self) -> Library:
        st = self.status()
        if not st["externals"]:
            return Library(Path(st["path"]))
        return MultiLibrary(self.roots(), {e["path"]: e["id"] for e in st["externals"]})

    def root_for(self, where: str) -> Path:
        """"internal" or the id of an external library -> its folder, when it is connected."""
        st = self.status(fresh=True)
        if where == "internal":
            if st["connected"]:
                return Path(st["path"])
        for e in st["externals"]:
            if e["id"] == where and e["connected"]:
                return Path(e["path"])
        raise MoveError("library_offline")

    def remember_counts(self) -> None:
        """How many songs each external library has, to say so while it is unplugged."""
        for e in self.status()["externals"]:
            if e["connected"]:
                n = len(song_ids(Path(e["path"])))
                if n != e["songs"]:
                    settings_mod.set_external(self.paths, e["id"], songs=n)

    # ---------- adding one ----------
    def add_external(self, value: Any, name: Any = None) -> dict[str, Any]:
        """Use the library in this folder too. A new or empty folder becomes a library; in a drive or a folder
        with other things in it, the library is the folder `name` there. The user gives that name: without one
        nothing is made and library_name_needed is raised (detail: the name of a library already there).
        Nothing that exists is changed."""
        picked = settings_mod.check_library_path(self.paths, value, allow_root=True)
        if picked == Path(picked.anchor) or not self._can_be_library(picked):
            if not is_folder(picked):
                raise SettingsError("library_dir_not_writable")      # no such drive
            if name is None:
                raise MoveError("library_name_needed", self._library_in(picked))
            picked = picked / folder_name(name)
        if not self._can_be_library(picked):
            raise MoveError("library_not_empty", str(picked))
        settings_mod.check_library_path(self.paths, str(picked))
        st = self.status(fresh=True)
        new = picked.resolve()
        known = {e["id"]: e for e in st["externals"]}
        for other in [st["path"], *(e["path"] for e in st["externals"])]:
            root = Path(other).resolve()
            if other in [e["path"] for e in st["externals"]] and root == new:
                continue                      # chosen again: fine
            if root == new or root in new.parents or new in root.parents:
                raise MoveError("library_inside")
        folder = Path(settings_mod.check_library_dir(self.paths, str(picked)))
        lib_id = settings_mod.library_id_of(folder)
        same = known.get(lib_id or "")
        taken = lib_id == settings_mod.load(self.paths).get("library_id") or (
            same and same["connected"] and Path(same["path"]).resolve() != new)
        if lib_id is None or taken:           # new, or a copy of a library that is in use
            lib_id = settings_mod.mark_library(folder)
        (folder / "songs").mkdir(exist_ok=True)
        settings_mod.set_external(self.paths, lib_id, folder, volume_of(folder), songs=len(song_ids(folder)), add=True)
        self.forget()
        return {**self.status(fresh=True), "added": lib_id}

    @staticmethod
    def _library_in(folder: Path) -> str:
        """The name of a library directly in this folder, or ""."""
        try:
            return next((p.name for p in sorted(folder.iterdir()) if settings_mod.library_id_of(p)), "")
        except OSError:
            return ""

    @staticmethod
    def _can_be_library(folder: Path) -> bool:
        if not folder.exists():
            return True
        return folder.is_dir() and ((folder / "songs").is_dir() or (folder / MARKER).is_file()
                                    or not any(folder.iterdir()))

    def remove_external(self, lib_id: str) -> None:
        settings_mod.set_external(self.paths, lib_id, remove=True)
        self._seen.pop(lib_id, None)
        self.forget()


def song_ids(root: Path) -> set[str]:
    try:
        return {d.name for d in (root / "songs").iterdir() if SONG_ID_RE.match(d.name) and (d / "song.json").is_file()}
    except OSError:
        return set()


class MoveError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code, self.detail = code, detail


def _is_link(p: Path) -> bool:
    return p.is_symlink() or getattr(p, "is_junction", lambda: False)()


def _scan(root: Path) -> dict[str, tuple[int, int]]:
    """relative path -> (size, mtime_ns) of every file in a folder."""
    def stop(exc: OSError) -> None:
        raise exc
    out = {}
    for folder, dirs, files in os.walk(root, onerror=stop):
        here = Path(folder)
        for name in dirs:
            if _is_link(here / name):     # os.walk would leave its files out without a word
                raise MoveError("library_move_link", str(here / name))
        for name in files:
            st = (here / name).stat()
            out[(here / name).relative_to(root).as_posix()] = (st.st_size, st.st_mtime_ns)
    return out


class SongMove:
    """Move songs (with their takes) to another library: copy, check every file, then switch. The original
    folders are put aside in <old library>/moved-originals, and only deleted when the user says so."""

    def __init__(self, libs: Libraries, busy: Callable[[], Iterable[Any]], done: Callable[[], None] = lambda: None):
        self.libs, self.busy, self.done = libs, busy, done
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._state: dict[str, Any] = {"active": False, "state": "idle"}

    @property
    def active(self) -> bool:
        return bool(self._state["active"])

    def state(self) -> dict[str, Any]:
        return dict(self._state)

    def cancel(self) -> None:
        self._cancel.set()

    def join(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    def _set(self, **values: Any) -> None:
        self._state = {**self._state, **values}

    def start(self, ids: Any, to: Any) -> dict[str, Any]:
        with self._lock:
            if self.active:
                raise MoveError("library_moving")
            # from here on the server refuses everything that writes; only then look for work in progress
            self._state = {"active": True, "state": "copying", "percent": 0.0, "title": "", "index": 0, "total": 0,
                           "moved": 0}
            try:
                if list(self.busy()):
                    raise MoveError("library_change_busy")
                target = self.libs.root_for(str(to or ""))
                songs = self._songs(ids, target)
                need = sum(size for s in songs for size, _ in s["files"].values())
                if shutil.disk_usage(target).free < need + max(200_000_000, need // 100):
                    raise MoveError("library_move_no_space")
            except BaseException:
                self._state = {"active": False, "state": "idle"}
                raise
            self._cancel.clear()
            self._set(total=len(songs), bytes=need, to=str(to))
            self._thread = threading.Thread(target=self._run, args=(songs, target, need), name="song-move", daemon=True)
            self._thread.start()
            return self.state()

    def _songs(self, ids: Any, target: Path) -> list[dict[str, Any]]:
        from .api_songs import song_recording_dirs
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
            raise MoveError("library_move_nothing")
        lib = self.libs.library()
        out = []
        for sid in dict.fromkeys(ids):
            song = lib.get(sid)
            root = lib.root_of(sid)
            if root.resolve() == target.resolve():
                continue
            parts = {f"songs/{sid}": root / "songs" / sid}
            parts.update({f"recordings/{d.name}": d for d in song_recording_dirs(root, sid)})
            for rel, src in parts.items():
                if _is_link(src):
                    raise MoveError("library_move_link", str(src))
                if (target / rel).exists():
                    raise MoveError("library_move_exists", song["title"])
            out.append({"id": sid, "title": song["title"], "root": root, "parts": parts, "files": self._files(parts)})
        if not out:
            raise MoveError("library_move_nothing")
        return out

    @staticmethod
    def _files(parts: dict[str, Path]) -> dict[str, tuple[int, int]]:
        return {f"{rel}/{name}": st for rel, src in parts.items() for name, st in _scan(src).items()}

    def _run(self, songs: list[dict[str, Any]], target: Path, need: int) -> None:
        from .renders import invalidate_takes_cache
        stamp = time.strftime("%Y%m%d-%H%M%S")
        total, done = max(1, 2 * need), 0

        def step(n: int) -> None:
            nonlocal done
            if self._cancel.is_set():
                raise MoveError("cancelled")
            done += n
            self._set(percent=min(99.9, 100.0 * done / total))

        stage = target
        try:
            for i, song in enumerate(songs):
                self._set(index=i + 1, title=song["title"])
                stage = target / MOVING / song["id"]
                if stage.exists():              # left by a move that was interrupted
                    shutil.rmtree(stage)
                self._copy(song, stage, step)
                self._set(state="switching")
                self._switch(song, stage, target, song["root"] / MOVED / stamp)
                self._set(moved=i + 1)
            self._finish(state="done", percent=100.0)
        except MoveError as exc:
            self._finish(state="cancelled" if exc.code == "cancelled" else "failed", error=exc.code, detail=exc.detail)
        except Exception as exc:  # noqa: BLE001 - a drive pulled out, a full disk, a locked file
            self._finish(state="failed", error="library_move_failed", detail=str(exc)[:300])
        finally:
            if stage != target:
                shutil.rmtree(stage, ignore_errors=True)
                try:
                    stage.parent.rmdir()
                except OSError:
                    pass
            invalidate_takes_cache()
            self.done()

    def _finish(self, **values: Any) -> None:
        self.libs.forget()
        self._set(active=False, **values)

    def _copy(self, song: dict[str, Any], stage: Path, step: Callable[[int], None]) -> None:
        parts, same = song["parts"], {}      # same: what is known to be equal in both places
        for _ in range(4):                   # again for files that something else changed meanwhile
            files = self._files(parts)
            todo = {rel: st for rel, st in files.items() if same.get(rel) != st}
            for rel in [r for r in same if r not in files]:
                (stage / rel).unlink(missing_ok=True)
                same.pop(rel)
            for rel, src in parts.items():
                for folder, _dirs, _files in os.walk(src):
                    (stage / rel / Path(folder).relative_to(src)).mkdir(parents=True, exist_ok=True)
            if not todo:
                return

            def source(rel: str) -> Path:
                top, name, rest = rel.split("/", 2)
                return parts[f"{top}/{name}"] / rest

            self._set(state="copying")
            sums = {rel: self._read(source(rel), step, stage / rel) for rel in todo}
            # checked after all were copied, so that they are mostly read from the disk, not the cache
            self._set(state="checking")
            for rel, digest in sums.items():
                if self._read(stage / rel, step) != digest:
                    raise MoveError("library_move_mismatch", rel)
            same.update(todo)
        raise MoveError("library_move_changed", song["title"])

    @staticmethod
    def _switch(song: dict[str, Any], stage: Path, target: Path, aside: Path) -> None:
        """Copies into place first, then the originals out of the way: a power cut in between leaves the song
        twice (the main library's is shown), never missing. An error puts everything back."""
        from .sing_archive import _bump_rev
        done: list[tuple[Path, Path]] = []
        moves = [(stage / rel, target / rel) for rel in song["parts"]]
        moves += [(src, aside / rel) for rel, src in song["parts"].items()]
        try:
            for a, b in moves:
                b.parent.mkdir(parents=True, exist_ok=True)
                atomic_replace(a, b, allow_copy_fallback=False)
                done.append((a, b))
        except OSError as exc:
            for a, b in reversed(done):
                atomic_replace(b, a, allow_copy_fallback=False)
            raise MoveError("library_move_in_use", str(exc)[:300])
        for root in (target, song["root"]):
            _bump_rev(root / "recordings")

    @staticmethod
    def _read(src: Path, step: Callable[[int], None], dst: Path | None = None) -> str:
        """SHA-256 of a file; with dst, also copy it there."""
        digest = hashlib.sha256()
        step(0)
        with open(src, "rb") as fh:
            out = open(dst, "wb") if dst else None
            try:
                while block := fh.read(CHUNK):
                    digest.update(block)
                    if out:
                        out.write(block)
                    step(len(block))
                if out:
                    out.flush()
                    os.fsync(out.fileno())
            finally:
                if out:
                    out.close()
        if dst:
            shutil.copystat(src, dst)
        return digest.hexdigest()

    # ---------- the originals ----------
    def originals(self) -> dict[str, int]:
        """library ("internal" or an id) -> bytes in its moved-originals folder."""
        from .stems import dir_bytes
        st = self.libs.status()
        places = [("internal", st), *((e["id"], e) for e in st["externals"])]
        return {k: dir_bytes(Path(p["path"]) / MOVED) for k, p in places
                if p["connected"] and is_folder(Path(p["path"]) / MOVED)}

    def delete_originals(self, where: str) -> None:
        """Only ever called after the user confirmed it."""
        if self.active:
            raise MoveError("library_moving")
        folder = self.libs.root_for(where) / MOVED
        if folder.is_dir() and not _is_link(folder):
            shutil.rmtree(folder)


# ---------------------------------------------------------------- which requests need the library
# These work without it: status, settings, the queue, the microphone's own controls.
_FREE = ("/api/system/", "/api/settings", "/api/library/", "/api/jobs", "/api/mv/progress", "/api/mv/busy",
         "/api/mv/cancel_task", "/sr/session", "/sr/health", "/sr/busy", "/sr/diagnostics", "/sr/playback-trace",
         "/sr/library/location", "/sr/live-pitch", "/sr/microphone/devices", "/sr/microphone/outputs",
         "/sr/microphone/log", "/sr/microphone/monitor", "/sr/microphone/permissions")


def needs_library(path: str) -> bool:
    return path.startswith(("/api/", "/sr/", "/media/")) and not path.startswith(_FREE)
