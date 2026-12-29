"""Rebind uv's Windows launchers after moving a complete installation."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile


def rebind(runtime: Path, executable: Path) -> None:
    runtime = runtime.resolve()
    home = executable.resolve().parent
    if home.parent != runtime / "python" or not (home / "python.exe").is_file():
        raise ValueError("Expected the bundled Python interpreter")
    for name in ("server", "engine", "applio"):
        cfg = runtime / "envs" / name / "pyvenv.cfg"
        if not cfg.is_file():
            continue
        if cfg.resolve() != cfg:
            raise ValueError(f"Unexpected environment link: {name}")
        original = cfg.read_bytes()
        lines = original.decode("utf-8-sig").splitlines(keepends=True)
        for pos, line in enumerate(lines):
            key, sep, value = line.partition("=")
            if not sep or key.strip() != "home":
                continue
            if Path(value.strip()) == home:
                break
            lines[pos] = f"home = {home}\n"
            with tempfile.NamedTemporaryFile(dir=cfg.parent, delete=False) as stream:
                temp = Path(stream.name)
            try:
                temp.write_bytes("".join(lines).encode("utf-8"))
                if cfg.read_bytes() == original:
                    os.replace(temp, cfg)
                elif cfg.read_bytes() != temp.read_bytes():
                    raise RuntimeError(f"Environment changed during startup: {name}")
            finally:
                temp.unlink(missing_ok=True)
            break
        else:
            raise ValueError(f"Missing Python home: {name}")


if __name__ == "__main__":
    rebind(Path(sys.argv[1]), Path(sys.executable))
