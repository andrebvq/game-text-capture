"""Game profiles: one small TOML file per game."""
from __future__ import annotations

import sys
from dataclasses import dataclass, field, fields
from pathlib import Path

from .boxtrigger import BoxParams
from .trigger import TriggerParams

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib


@dataclass(frozen=True)
class CaptureConfig:
    fps: float = 10.0
    region: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
    sound: str | None = None
    image_format: str = "jpg"      # jpg | png
    jpeg_quality: int = 92
    blank_brightness: float = 8.0  # mean brightness below this = black/loading screen, skipped
    trigger: TriggerParams = field(default_factory=TriggerParams)   # [capture.trigger]: --stability only
    box: BoxParams = field(default_factory=BoxParams)               # [capture.box]: the text-box trigger

    def __post_init__(self) -> None:
        left, top, right, bottom = self.region
        if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
            raise ValueError(f"region must be fractions with left<right, top<bottom: {self.region}")
        if self.fps <= 0:
            raise ValueError("fps must be > 0")
        if self.image_format not in ("jpg", "png"):
            raise ValueError("image_format must be jpg or png")


@dataclass(frozen=True)
class GameProfile:
    name: str
    window_title: str
    capture: CaptureConfig = field(default_factory=CaptureConfig)
    title: str = ""        # human-readable game title, given to the extractor as context
    language: str = "Japanese"


def _pick(cls, raw: dict) -> dict:
    names = {f.name for f in fields(cls)}
    unknown = set(raw) - names
    if unknown:
        raise ValueError(f"Unknown {cls.__name__} settings: {sorted(unknown)}")
    return {k: tuple(v) if isinstance(v, list) else v for k, v in raw.items()}


def load_profile(path: str | Path) -> GameProfile:
    path = Path(path)
    with path.open("rb") as f:
        raw = tomllib.load(f)
    return GameProfile(
        name=raw.get("name", path.stem),
        window_title=raw["window_title"],
        title=raw.get("title", raw["window_title"].strip()),
        language=raw.get("language", "Japanese"),
        capture=_capture(raw.get("capture", {})),
    )


def _capture(raw: dict) -> CaptureConfig:
    cap = dict(raw)
    trig = TriggerParams(**_pick(TriggerParams, cap.pop("trigger", {})))
    box = BoxParams(**_pick(BoxParams, cap.pop("box", {})))
    return CaptureConfig(**_pick(CaptureConfig, cap), trigger=trig, box=box)


def profile_from_dict(d: dict) -> GameProfile:
    """Inverse of dataclasses.asdict(GameProfile) (as stored in session.json)."""
    return GameProfile(name=d["name"], window_title=d["window_title"], title=d.get("title", ""),
                       language=d.get("language", "Japanese"), capture=_capture(d.get("capture", {})))


def find_profile(name_or_path: str, games_dir: Path | None = None) -> Path:
    """Accept either a path to a .toml file or a profile name under games/."""
    candidate = Path(name_or_path)
    if candidate.suffix == ".toml" and candidate.exists():
        return candidate
    games_dir = games_dir or Path(__file__).resolve().parent.parent / "games"
    candidate = games_dir / f"{name_or_path}.toml"
    if candidate.exists():
        return candidate
    available = sorted(p.stem for p in games_dir.glob("*.toml"))
    raise FileNotFoundError(f"No game profile '{name_or_path}'. Available: {available}")
