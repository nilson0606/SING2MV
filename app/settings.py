"""User settings stored in config/settings.json (never committed to git)."""
from __future__ import annotations

import json
import os
import secrets
import shutil
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any, Callable, Union

from .paths import Paths
from .winlang import default_language

SCHEMA_VERSION = 1
LANGUAGES = ("zh-TW", "en")
LIBRARY_MARKER = ".sing2mv-library.json"     # in a library folder that was chosen in the settings: its id

_lock = threading.Lock()


def _defaults(paths: Paths) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        # None = not chosen yet; the page then follows the Windows UI language.
        "language": None,
        "library_dir": str(paths.default_library),
        # of a library chosen elsewhere: the id in its LIBRARY_MARKER file and the disk it was on, to find it
        # again under another drive letter (library_drive.py). None for the bundled library.
        "library_id": None,
        "library_volume": None,
        # libraries on other drives, shown together with this one: [{"id", "path", "volume", "songs"}]
        "external_libraries": [],
        "cover_singer_name": "",
        "studio_name": "",
    }


def atomic_replace(
    src: Union[str, os.PathLike],
    dst: Union[str, os.PathLike],
    *,
    retries: int = 10,
    allow_copy_fallback: bool = True,
) -> None:
    """Replace dst with src, tolerating transient Windows/OneDrive file locks (WinError 5/32/33).

    allow_copy_fallback: when dst stays locked, write into it instead. For pictures and media only: a reader (or
    a crash) in the middle of the copy sees half a file, which for a JSON file means losing it. JSON files use
    replace_json."""
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            if attempt < retries - 1:
                time.sleep(min(0.4, 0.02 * (2 ** attempt)))
                continue
            if allow_copy_fallback and os.path.isfile(src):
                with open(src, "rb") as sf, open(dst, "wb") as df:
                    shutil.copyfileobj(sf, df, 1024 * 1024)
                for u in range(3):
                    try:
                        os.unlink(src)
                        break
                    except OSError:
                        if u < 2:
                            time.sleep(0.05)
                return
            raise


def replace_json(src: Union[str, os.PathLike], dst: Union[str, os.PathLike]) -> None:
    """atomic_replace for a file that must never be half written: waits about six seconds, then raises."""
    atomic_replace(src, dst, retries=20, allow_copy_fallback=False)


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        replace_json(tmp, path)
    except BaseException:
        with suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise


_last_good: dict[str, dict[str, Any]] = {}      # settings file -> what was read last


def _stored(paths: Paths) -> dict[str, Any] | None:
    """What the settings file holds; None when there is none. A locked or half written file (OneDrive, antivirus)
    is tried again for a moment; then OSError (still locked) or ValueError (damaged) is raised."""
    for attempt in range(6):
        try:
            with open(paths.settings_file, encoding="utf-8") as fh:
                stored = json.load(fh)
            if not isinstance(stored, dict):
                raise ValueError("settings.json is not an object")
            _last_good[str(paths.settings_file)] = stored
            return stored
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            if attempt == 5:
                raise
            time.sleep(0.02 * (2 ** attempt))
    return None


def load(paths: Paths) -> dict[str, Any]:
    data = _defaults(paths)
    try:
        stored = _stored(paths)
    except (OSError, ValueError):
        # A damaged settings file must not stop the app from starting; a file that is only locked now must not
        # send the app to an empty default library either.
        stored = _last_good.get(str(paths.settings_file))
    if stored:
        data.update({k: v for k, v in stored.items() if k in data})
    data["schema_version"] = SCHEMA_VERSION
    data["external_libraries"] = _external_rows(data["external_libraries"])
    return data


class SettingsError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def check_library_path(paths: Paths, value: Any, *, allow_root: bool = False) -> Path:
    """Same rules as sign_record's library location: a full local path, not a drive root, not one
    of SING2MV's own folders. Creates nothing."""
    if not isinstance(value, str) or not value.strip():
        raise SettingsError("invalid_library_dir")
    requested = Path(value.strip()).expanduser()
    if not requested.is_absolute():
        raise SettingsError("library_dir_not_absolute")
    requested = Path(os.path.abspath(requested))
    if requested == Path(requested.anchor) and not allow_root:
        raise SettingsError("library_dir_root")
    reserved_dirs = [
        paths.runtime, paths.root / "runtime",
        paths.models, paths.root / "models", paths.voices,
        paths.root / "app", paths.root / "workers",
        paths.root / "web", paths.root / "installer",
    ]
    if paths.is_split and paths.local_root is not None:
        reserved_dirs.append(paths.local_root)
    for reserved in reserved_dirs:
        inside = requested == reserved or reserved in requested.parents
        if inside:
            raise SettingsError("library_dir_reserved")
    return requested


def check_library_dir(paths: Paths, value: Any) -> str:
    """check_library_path, and the folder is created if missing and must be writable."""
    import uuid
    requested = check_library_path(paths, value)
    try:
        requested.mkdir(parents=True, exist_ok=True)
        probe = requested / f".sing2mv-write-test-{uuid.uuid4().hex}"
        probe.write_bytes(b"")
        probe.unlink()
    except OSError:
        raise SettingsError("library_dir_not_writable")
    return str(requested.resolve())


def library_id_of(folder: Path) -> str | None:
    try:
        data = json.loads((folder / LIBRARY_MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    value = data.get("library_id") if isinstance(data, dict) else None
    return value if isinstance(value, str) and value else None


def mark_library(folder: Path) -> str:
    """Give the library a (new) id."""
    lib_id = secrets.token_hex(16)
    try:
        atomic_write_json(folder / LIBRARY_MARKER, {"schema_version": 1, "library_id": lib_id})
    except OSError:
        raise SettingsError("library_dir_not_writable")
    return lib_id


def adopt_library(paths: Paths, folder: Path) -> dict[str, Any]:
    """The main library is here from now on."""
    return update(paths, {"library_dir": str(folder)})


def set_external(paths: Paths, lib_id: str, folder: Path | None = None, volume: int | None = None, *,
                 songs: int | None = None, add: bool = False, remove: bool = False) -> dict[str, Any]:
    def change(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        row = next((r for r in rows if r["id"] == lib_id), None)
        if remove:
            return [r for r in rows if r is not row]
        if row is None:
            if not add:
                return rows
            row = {"id": lib_id}
            rows = [*rows, row]
        if folder is not None:
            row.update(path=str(folder), volume=volume)
        if songs is not None:
            row["songs"] = songs
        return [r for r in rows if r is row or r.get("path") != row["path"]]
    return update(paths, {}, externals=change)


def _external_rows(value: Any) -> list[dict[str, Any]]:
    return [dict(r) for r in value if isinstance(r, dict) and isinstance(r.get("id"), str)
            and isinstance(r.get("path"), str)] if isinstance(value, list) else []


def update(paths: Paths, changes: dict[str, Any], *,
           externals: Callable[[list[dict[str, Any]]], list[dict[str, Any]]] | None = None) -> dict[str, Any]:
    with _lock:
        # Saving writes the whole file: with nothing read, every other setting would go back to its default.
        try:
            _stored(paths)
        except OSError:
            raise SettingsError("settings_locked")
        except ValueError:
            if str(paths.settings_file) not in _last_good:
                with suppress(OSError):
                    shutil.copyfile(paths.settings_file, paths.settings_file.with_suffix(".damaged.json"))
        data = load(paths)
        for key, value in changes.items():
            if key == "language":
                if value is not None and value not in LANGUAGES:
                    raise SettingsError("invalid_language")
            elif key == "library_dir":
                value = check_library_dir(paths, value)
                new = Path(value).resolve()
                for row in data["external_libraries"]:
                    other = Path(row["path"]).resolve()
                    if new == other or new in other.parents or other in new.parents:
                        raise SettingsError("library_inside")
            elif key in ("cover_singer_name", "studio_name"):
                if not isinstance(value, str) or len(value) > 80:
                    raise SettingsError("invalid_name")
                value = value.strip()
            else:
                raise SettingsError("unknown_setting")
            data[key] = value
        if externals is not None:
            data["external_libraries"] = externals(data["external_libraries"])
        # Resolve the bundled library from the current root on every launch.
        # Only an explicitly selected non-default location needs persistence.
        stored = dict(data)
        library = Path(data["library_dir"])
        # A disconnected external library must not block unrelated settings changes.
        with suppress(OSError, ValueError, RuntimeError):
            if library == paths.default_library or library.resolve() == paths.default_library.resolve():
                stored.pop("library_dir")
        if "library_dir" not in stored:
            for key in ("library_id", "library_volume"):
                stored.pop(key, None)
                data[key] = None
        elif "library_dir" in changes:
            lib_id = library_id_of(library) or mark_library(library)
            volume = library.stat().st_dev or None
            stored.update(library_id=lib_id, library_volume=volume)
            data.update(library_id=lib_id, library_volume=volume)
        atomic_write_json(paths.settings_file, stored)
        _last_good[str(paths.settings_file)] = stored
        return data


def effective_language(settings: dict[str, Any]) -> str:
    return settings.get("language") or default_language()
