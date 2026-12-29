"""Environment for every child process SING2MV starts.

Tools such as pip, uv, Hugging Face, torch.hub and Whisper cache large files
in the user profile on C: by default. These variables redirect all of them
into the application folder. They are applied only to processes started by
SING2MV; the Windows-wide environment is never changed, so the old systems
on this computer are not affected.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Mapping

from .paths import Paths


def cache_vars(paths: Paths) -> dict[str, str]:
    cache = paths.cache
    profile = cache / "profile"
    return {
        "SING2MV_ROOT": str(paths.root),
        "SING2MV_LOCAL_DIR": str(paths.local_root),
        "SING2MV_RUNTIME_DIR": str(paths.runtime),
        "SING2MV_MODELS_DIR": str(paths.models),
        "UV_NO_CONFIG": "1",
        "UV_LINK_MODE": "copy",
        "UV_TOOL_BIN_DIR": str(paths.runtime / "uv-tools" / "bin"),
        "PYTHONNOUSERSITE": "1",
        "PYTHONUSERBASE": str(profile / "python"),
        "TMPDIR": str(paths.tmp),
        "CUDA_CACHE_PATH": str(cache / "cuda"),
        "TRITON_CACHE_DIR": str(cache / "triton"),
        "TORCHINDUCTOR_CACHE_DIR": str(cache / "inductor"),
        "HF_HUB_CACHE": str(cache / "huggingface" / "hub"),
        "HF_XET_CACHE": str(cache / "huggingface" / "xet"),
        "DENO_DIR": str(cache / "deno"),
        "PIP_CACHE_DIR": str(cache / "pip"),
        "UV_CACHE_DIR": str(cache / "uv"),
        "UV_PYTHON_INSTALL_DIR": str(paths.runtime / "python"),
        "UV_PYTHON_BIN_DIR": str(paths.runtime / "python" / "bin"),
        "UV_TOOL_DIR": str(paths.runtime / "uv-tools"),
        "HF_HOME": str(cache / "huggingface"),
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "TORCH_HOME": str(paths.models / "torch"),
        "XDG_CACHE_HOME": str(cache),
        "MPLCONFIGDIR": str(cache / "matplotlib"),
        "NUMBA_CACHE_DIR": str(cache / "numba"),
        "AUDIO_SEPARATOR_MODEL_DIR": str(paths.models / "separation"),
        # Applio would otherwise read/write %APPDATA%\Applio (shared with the
        # old Applio desktop app on this computer). Keep ours separate.
        "APPLIO_ROOT": str(paths.applio),
        "APPLIO_CONFIG_DIR": str(paths.runtime / "applio-config"),
        "APPLIO_LOGS_DIR": str(paths.runtime / "applio-logs"),   # training scratch (cleaned after training)
        "TEMP": str(paths.tmp),
        "TMP": str(paths.tmp),
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        # No PYTHONDONTWRITEBYTECODE: without saved bytecode every job recompiled torch, transformers,
        # librosa... from source (Applio took 90-100 s to start instead of ~6 s; the old programs kept it).
        "PYTHONDONTWRITEBYTECODE": "",
    }


def child_env(paths: Paths, extra: Mapping[str, str] | None = None,
              base: Mapping[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if base is None else base)
    env.update(cache_vars(paths))
    # Redirect libraries that ignore their dedicated cache switches. Keep the
    # server's desktop shell paths available for the native file picker.
    home = paths.cache / "profile"
    env.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(home / "Roaming"),
               LOCALAPPDATA=str(home / "Local"), DOTNET_CLI_HOME=str(home))
    if home.drive:
        env.update(HOMEDRIVE=home.drive, HOMEPATH=str(home)[len(home.drive):])
    tool_dirs = [str(paths.ffmpeg_bin), str(paths.deno_dir), str(paths.runtime / "uv")]
    env["PATH"] = os.pathsep.join(tool_dirs + [env.get("PATH", "")])
    if extra:
        if "HF_HOME" in extra:
            # The optional card model uses its own model store.
            env["HF_HUB_CACHE"] = str(Path(extra["HF_HOME"]) / "hub")
            env["HF_XET_CACHE"] = str(Path(extra["HF_HOME"]) / "xet")
        env.update(extra)
    return env


def ensure_dirs(paths: Paths) -> None:
    for subdir in ("Local", "Roaming"):
        (paths.cache / "profile" / subdir).mkdir(parents=True, exist_ok=True)
    for key in ("HF_HOME", "TORCH_HOME", "PIP_CACHE_DIR", "UV_CACHE_DIR", "MPLCONFIGDIR", "TEMP",
                "APPLIO_CONFIG_DIR", "APPLIO_LOGS_DIR", "AUDIO_SEPARATOR_MODEL_DIR"):
        os.makedirs(cache_vars(paths)[key], exist_ok=True)
