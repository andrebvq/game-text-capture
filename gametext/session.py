"""session.json: what produced a session (profile, every capture/trigger setting, code version).

Written by `capture` when a session starts, so a session can always be replayed with the settings
that captured it and `extract` knows which profile it belongs to.
"""
from __future__ import annotations

import json
import platform
import subprocess
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from .config import GameProfile, find_profile, load_profile, profile_from_dict

FILE = "session.json"
FORMAT = 1


def _git(*args: str) -> str | None:
    try:
        out = subprocess.run(["git", *args], cwd=Path(__file__).resolve().parent, capture_output=True,
                             text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def code_version() -> dict:
    commit = _git("rev-parse", "HEAD")
    status = _git("status", "--porcelain", "--untracked-files=no") if commit else None
    return {"commit": commit, "dirty": bool(status) if status is not None else None}


def write_session_info(session_dir: Path, profile: GameProfile, profile_path: Path | None = None,
                       **extra) -> dict:
    info = {
        "format": FORMAT,
        "game": profile.name,
        "profile_path": str(profile_path) if profile_path else None,
        "profile": asdict(profile),
        "code": code_version(),
        "python": platform.python_version(),
        "started_at": datetime.now().isoformat(timespec="seconds"),
        **extra,
    }
    _write(session_dir, info)
    return info


def update_session_info(session_dir: Path, **fields) -> None:
    info = read_session_info(session_dir) or {}
    info.update(fields)
    _write(session_dir, info)


def _write(session_dir: Path, info: dict) -> None:
    tmp = Path(session_dir) / (FILE + ".tmp")
    tmp.write_text(json.dumps(info, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(Path(session_dir) / FILE)


def read_session_info(session_dir: Path) -> dict | None:
    path = Path(session_dir) / FILE
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def session_profile(session_dir: Path) -> GameProfile:
    """The profile a session was captured with: from session.json, or (sessions recorded before
    session.json existed) the profile named like the session's parent folder."""
    session_dir = Path(session_dir)
    info = read_session_info(session_dir)
    if info and "profile" in info:
        return profile_from_dict(info["profile"])
    name = session_dir.resolve().parent.name
    try:
        return load_profile(find_profile(name))
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"{session_dir} has no {FILE} and its folder name '{name}' is not a "
                                f"profile ({exc})") from None
