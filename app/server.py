"""HTTP API and static web page."""
from __future__ import annotations


import json
import os
import sys
import threading
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import winaudio
from .build import build_info
from . import API_LEVEL, APP_NAME, VERSION, settings as settings_mod
from .context import Context
from .finished import FinishedSync
from .jobs import JobQueue
from .paths import Paths
from .util import body_json, err
from .library import Library, LibraryError
from .library_drive import MoveError, needs_library

CONTROL_HEADER = "x-sing2mv"
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
SR_TEXT = {"library_offline": "歌曲庫所在的硬碟未連接，接上後會自動恢復。", "library_moving": "正在搬移歌曲庫，完成後再試。"}
_EXTRA_ROUTERS: list[Callable[[Context], Any]] = []


def register_router(factory: Callable[[Context], Any]) -> None:
    _EXTRA_ROUTERS.append(factory)


def _read_json(path: Path) -> Any:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def create_app(paths: Paths, *, port: int, request_shutdown: Callable[[], None] | None = None,
               queue: JobQueue | None = None) -> FastAPI:
    app = FastAPI(title=APP_NAME, docs_url=None, redoc_url=None, openapi_url=None)
    jobs = queue or JobQueue()
    if jobs.event_log is None:
        paths.logs.mkdir(parents=True, exist_ok=True)
        jobs.event_log = paths.logs / "jobs.log"
    # keep Applio and the separation programs in the file cache (a cold load took up to 165 s)
    from .warmup import Warmup
    warmup = Warmup(paths, lambda: any(j["lane"] == "gpu" and j["status"] == "running" for j in jobs.list()),
                    jobs.event_log)
    warmup.start()
    ctx = Context(paths, jobs)
    try:   # a re-import interrupted at the wrong moment (power cut, killed) left the old audio aside
        if ctx.libraries.status()["connected"]:
            for root in ctx.libraries.roots():
                Library(root).recover_interrupted_imports()
    except Exception:  # noqa: BLE001 - never stops the start
        pass
    ctx.finished = FinishedSync(ctx)
    ctx.move.done = ctx.finished.request

    def library_back(root: Path) -> None:
        if not jobs.active():     # what was being imported when the drive was pulled out
            Library(root).recover_interrupted_imports()
        ctx.finished.request()
    ctx.libraries.on_connect = library_back
    jobs.finished_listeners.append(ctx.finished.request)
    state = {"shutting_down": False}
    app.state.jobs = jobs
    app.state.ctx = ctx
    app.state.warmup = warmup
    app.state.paths = paths

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # Only answer requests addressed to this machine (blocks DNS rebinding).
        host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]").lower()
        if host not in ALLOWED_HOSTS:
            return err("forbidden_host", 403)
        # Any request that changes something must carry our custom header.
        # A web page from another site cannot add it without a CORS preflight,
        # which this server never approves.
        # /sr/* (sing & record) uses its own custom token headers, which need
        # the same preflight, so the same protection applies there.
        sr = request.url.path.startswith("/sr/")
        if request.method not in ("GET", "HEAD") and not sr and request.headers.get(CONTROL_HEADER) != "1":
            return err("missing_control_header", 403)
        if needs_library(request.url.path):
            code = ""
            if ctx.move.active and request.method not in ("GET", "HEAD", "OPTIONS"):
                code = "library_moving"
            elif not (await run_in_threadpool(ctx.libraries.status))["connected"]:
                # nothing may be read as an empty library, or written to whatever has that drive letter now
                code = "library_offline"
            if code:     # the sing & record page shows the text of "error" as it is
                return err(SR_TEXT[code], 503, reason=code) if sr else err(code, 503)
        response = await call_next(request)
        # something may have been added, renamed or deleted. Not on the sing & record requests made
        # while recording (microphone, traces, jobs): only a saved version there is a finished file.
        if request.method not in ("GET", "HEAD", "OPTIONS") and (not sr or request.url.path == "/sr/renders"):
            ctx.finished.request()
        if not request.url.path.startswith("/media/") and "cache-control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        return response

    # ---------------- system ----------------
    mono_at_start = winaudio.mono_audio()   # to remind on shutdown if it was switched for singing

    @app.get("/api/system/update-check")
    async def update_check() -> dict[str, Any]:
        from starlette.concurrency import run_in_threadpool

        from .build import check_update
        return await run_in_threadpool(check_update)

    @app.get("/api/system/status")
    def status() -> dict[str, Any]:
        cfg = settings_mod.load(paths)
        report = _read_json(paths.install_report) or {}
        return {
            "app": APP_NAME,
            "version": VERSION,
            "build": build_info(),
            "api_level": API_LEVEL,
            "port": port,
            "root": str(paths.root),
            "language": settings_mod.effective_language(cfg),
            "language_chosen": cfg.get("language") is not None,
            "install": {
                "completed": bool(report.get("completed")),
                "device": report.get("device"),
                "gpu_name": report.get("gpu_name"),
                "checks": report.get("checks", {}),
                "c_drive_delta_bytes": report.get("c_drive_delta_bytes"),
                "finished_at": report.get("finished_at"),
                "sucial": report.get("sucial", False),
            },
            "lanes": jobs.lanes,
            "library": ctx.libraries.status(),
            "library_move": ctx.move.state(),
            "shutting_down": state["shutting_down"],
            "windows_mono": {"now": winaudio.mono_audio(), "at_start": mono_at_start},
        }

    @app.post("/api/system/shutdown")
    async def shutdown(request: Request):
        body = await body_json(request)
        active = jobs.active()
        other: list[str] = []
        for hook in getattr(ctx, "busy_hooks", []):
            try:
                other += list(hook() or [])
            except Exception:  # noqa: BLE001
                pass
        if ctx.move.active:
            other.append("library_move")
        if (active or other) and not body.get("force"):
            return err("jobs_running", 409, jobs=active, busy=other)
        state["shutting_down"] = True

        def later() -> None:
            ctx.move.cancel()      # the song being copied stays where it was
            ctx.move.join(5.0)
            warmup.stop()
            jobs.stop(wait_s=5.0)
            if request_shutdown:
                request_shutdown()

        threading.Timer(0.3, later).start()
        return {"ok": True, "cancelled": len(active)}

    # ---------------- settings ----------------
    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        cfg = settings_mod.load(paths)
        cfg["effective_language"] = settings_mod.effective_language(cfg)
        return cfg

    # ---------------- the library's drive, moving the library ----------------
    def library_call(fn: Callable[..., Any], *args: Any):
        try:
            return fn(*args)
        except (MoveError, settings_mod.SettingsError) as exc:
            return err(exc.code, 409, detail=getattr(exc, "detail", ""))
        except LibraryError as exc:
            return err(exc.code, exc.status)
        except OSError as exc:
            return err("library_unavailable", 500, detail=str(exc)[:300])

    @app.post("/api/library/check")
    def library_check():
        """Look for the drives now (also under other letters)."""
        return ctx.libraries.status(fresh=True)

    @app.post("/api/library/external")
    async def library_add(request: Request):
        body = await body_json(request)
        if ctx.move.active:
            return err("library_moving", 409)
        res = await run_in_threadpool(library_call, ctx.libraries.add_external, body.get("dir"),
                                      body.get("name"))
        ctx.finished.request()
        return res

    @app.post("/api/library/external/remove")
    async def library_remove(request: Request):
        """Stop using an external library. Its files stay as they are."""
        body = await body_json(request)
        if ctx.move.active:
            return err("library_moving", 409)
        if ctx.work_in_progress():
            return err("library_change_busy", 409)
        library_call(ctx.libraries.remove_external, str(body.get("id") or ""))
        return ctx.libraries.status(fresh=True)

    @app.post("/api/library/move")
    async def library_move(request: Request):
        body = await body_json(request)
        return await run_in_threadpool(library_call, ctx.move.start, body.get("songs"), body.get("to"))

    @app.post("/api/library/move/cancel")
    def library_move_cancel():
        ctx.move.cancel()
        return {"ok": True}

    @app.get("/api/library/originals")
    def library_originals():
        return library_call(ctx.move.originals)

    @app.post("/api/library/originals/delete")
    async def library_originals_delete(request: Request):
        body = await body_json(request)
        res = await run_in_threadpool(library_call, ctx.move.delete_originals, str(body.get("library") or ""))
        return res if res is not None else {"ok": True}

    picker: dict[str, Any] = {"proc": None, "open": False}

    @app.post("/api/settings/pick-library")
    async def pick_library():
        """Windows folder dialog for the library location (sign_record's 「選擇資料夾」)."""
        import subprocess
        from starlette.concurrency import run_in_threadpool
        if os.name != "nt":
            return err("folder_picker_windows_only")
        if picker["open"]:   # set here, not when PowerShell is up: two quick clicks opened two dialogs
            return err("folder_picker_open", 409)
        script = Path(__file__).with_name("select_folder.ps1")
        current = settings_mod.load(paths).get("library_dir") or ""

        def run() -> dict[str, Any]:
            proc = subprocess.Popen(["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File",
                                     str(script), "-InitialPath", current], stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL)
            picker["proc"] = proc
            try:
                out, _ = proc.communicate(timeout=300)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
                return {"cancelled": True}
            finally:
                picker["proc"] = None
            try:
                return json.loads(out.decode("utf-8", "replace").lstrip("\ufeff").strip().splitlines()[-1])
            except (ValueError, IndexError):
                return {"cancelled": True}
        picker["open"] = True
        try:
            return await run_in_threadpool(run)
        except OSError:   # PowerShell could not start
            return err("folder_picker_failed", 500)
        finally:
            picker["open"] = False

    @app.post("/api/settings/pick-library/cancel")
    def cancel_pick():
        proc = picker["proc"]
        if proc is not None:
            proc.kill()
        return {"cancelled": True}

    @app.put("/api/settings")
    async def put_settings(request: Request):
        body = await body_json(request)
        if "library_dir" in body:
            if ctx.move.active:
                return err("library_moving", 409)
            now = ctx.libraries.status()
            if body["library_dir"] != now["path"]:
                if ctx.work_in_progress():   # sign_record refused too: songs, audio or MV work in progress
                    return err("library_change_busy", 409)
            elif not now["connected"] and now["reason"] == "missing":
                return err("library_offline", 503)   # saving the same place again must not start an empty library
        try:
            cfg = settings_mod.update(paths, body)
        except settings_mod.SettingsError as exc:
            return err(exc.code)
        ctx.libraries.forget()
        ctx.finished.request()
        cfg["effective_language"] = settings_mod.effective_language(cfg)
        return cfg

    # ---------------- jobs ----------------
    @app.get("/api/jobs")
    def list_jobs():
        return {"jobs": jobs.list()}

    @app.get("/api/jobs/{job_id}/log")
    def job_log(job_id: str, after: int = 0):
        data = jobs.log(job_id, max(0, int(after)))
        if data is None:
            return err("job_not_found", 404)
        return data

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str):
        job = jobs.get(job_id)
        return job if job else err("job_not_found", 404)

    @app.post("/api/jobs")
    async def create_demo_job(request: Request):
        """Demo jobs only (to try the queue). Real jobs are started by their own APIs."""
        if state["shutting_down"]:
            return err("shutting_down", 409)
        body = await body_json(request)
        if body.get("kind") != "demo":
            return err("unknown_job_kind")
        lane = body.get("lane", "gpu")
        if lane not in jobs.lanes:
            return err("unknown_lane")
        try:
            seconds = float(body.get("seconds", 10))
            timeout_s = float(body.get("timeout_s", 600))
        except (TypeError, ValueError):
            return err("invalid_number")
        return ctx.submit(kind="demo", lane=lane, script="demo_job.py",
                          input={"seconds": seconds, "fail": bool(body.get("fail"))},
                          title=str(body.get("title") or "demo")[:80],
                          timeout_s=max(1.0, min(timeout_s, 3600.0)),
                          args=[sys.executable, "-u", str(paths.workers / "demo_job.py")])

    @app.post("/api/jobs/clear-finished")
    def clear_finished_jobs():
        return {"cleared": jobs.clear_finished()}

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str):
        if jobs.get(job_id) is None:
            return err("job_not_found", 404)
        return {"ok": jobs.cancel(job_id)}

    # ---------------- feature routers ----------------
    from . import api_songs
    from .mvstudio.core import PhotoListUnreadable, StoryboardConflict

    @app.exception_handler(StoryboardConflict)
    async def board_changed(_request: Request, exc: StoryboardConflict) -> JSONResponse:
        """A save that came from a page showing another storyboard: say so (it was a bare 500)."""
        return JSONResponse(status_code=409, content={"status": "error", "detail": str(exc)})

    @app.exception_handler(LibraryError)
    async def song_gone(_request: Request, exc: LibraryError) -> JSONResponse:
        return err(exc.code, exc.status)      # e.g. the drive with this song was just unplugged

    @app.exception_handler(PhotoListUnreadable)
    async def photos_locked(_request: Request, exc: PhotoListUnreadable) -> JSONResponse:
        return JSONResponse(status_code=503, content={"status": "error", "detail": str(exc)})

    app.include_router(api_songs.router(ctx))
    for factory in _load_feature_routers():
        app.include_router(factory(ctx))

    # ---------------- finished-outputs folder (<library>/Finished) ----------------
    @app.get("/api/finished")
    def finished_status():
        cfg = settings_mod.load(paths)
        from .finished import MANIFEST, ROOT_NAMES, lang_key
        places, songs = [], {}
        for lib in ctx.libraries.roots():
            man = _read_json(lib / MANIFEST) or {}
            name = man.get("root") or ROOT_NAMES[lang_key(settings_mod.effective_language(cfg))]
            places.append(lib / name)
            for k, v in (man.get("songs") or {}).items():
                songs.setdefault(k, (lib / name, v.get("folder")))
        return {"path": str(places[0]), "songs": {k: f for k, (_, f) in songs.items()},
                "song_paths": {k: str(p / f) for k, (p, f) in songs.items() if f}, "last": ctx.finished.last}

    @app.post("/api/finished/open")
    async def finished_open(request: Request):
        """Bring the folder up to date, then show it (or one song's folder) in Explorer."""
        import subprocess
        from starlette.concurrency import run_in_threadpool
        body = await body_json(request)
        await run_in_threadpool(ctx.finished.run_now)
        info = finished_status()
        target = Path(info["path"])
        folder = info["song_paths"].get(str(body.get("song_id") or ""))
        if folder and Path(folder).is_dir():
            target = Path(folder)
        if not target.is_dir():
            return err("file_not_found", 404)
        if os.name != "nt":
            return err("open_folder_windows_only")
        subprocess.Popen(["explorer", str(target)])
        return {"ok": True, "path": str(target)}

    ctx.finished.request()   # bring the folder up to date at start

    # ---------------- web page ----------------
    @app.get("/")
    def index():
        return FileResponse(paths.web / "index.html")

    @app.get("/favicon.ico")
    def favicon():
        return Response(status_code=204)

    app.mount("/", StaticFiles(directory=str(paths.web)), name="web")
    return app


def _load_feature_routers() -> list[Callable[[Context], Any]]:
    """Workspace routers (sing & record, MV, cover). Missing ones are skipped."""
    import importlib
    factories = list(_EXTRA_ROUTERS)
    for name in ("api_sing", "api_mv", "api_cover", "api_quickmv", "api_lyricvideo"):
        try:
            mod = importlib.import_module(f"app.{name}")
        except ModuleNotFoundError as exc:
            if exc.name == f"app.{name}":
                continue
            raise
        factories.append(mod.router)
    return factories
