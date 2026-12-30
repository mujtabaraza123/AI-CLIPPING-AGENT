"""Settings. Everything has a safe default; config.toml overrides it.

Credentials are deliberately not settings: they are read from the environment or from the
git-ignored secrets directory, so that a config file can be shared without leaking them.
"""

from __future__ import annotations

import dataclasses
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .errors import PermanentError

LAYOUTS = ("auto", "blur", "crop")
TRANSCRIBERS = ("auto", "whisper", "pocketsphinx")
PUBLISH_MODES = ("off", "dry_run", "live")
PRIVACY = ("private", "unlisted", "public")


@dataclass
class IngestSettings:
    max_duration_minutes: int = 240
    max_height: int = 1080
    discover_max_new: int = 3
    discover_every_hours: float = 6.0


@dataclass
class TranscribeSettings:
    backend: str = "auto"
    whisper_model: str = "base"  # a model name, or a path to a downloaded model directory
    urdu_model: str = "large-v3-turbo"  # used when Urdu is heard; empty: always whisper_model
    language: str = ""  # empty: detect
    hindi_as_urdu: bool = True


@dataclass
class HighlightSettings:
    clips_per_source: int = 5
    min_seconds: float = 15.0
    max_seconds: float = 58.0
    min_score: float = 0.35
    ollama_url: str = ""  # for example http://localhost:11434 (free, runs locally)
    ollama_model: str = "llama3.2:3b"


@dataclass
class RenderSettings:
    layout: str = "auto"
    width: int = 1080
    height: int = 1920
    fps: int = 30
    crf: int = 20
    preset: str = "veryfast"
    captions: bool = True
    hook_title: bool = True
    urdu_script: str = "urdu"
    font: str = "Arial"
    font_size: int = 84
    highlight_color: str = "#FFE600"


@dataclass
class PublishSettings:
    mode: str = "dry_run"
    youtube_privacy: str = "private"
    youtube_made_for_kids: bool = False
    youtube_altered_content: bool = False
    max_per_day: int = 3
    min_gap_minutes: int = 60
    instagram_api_base: str = "https://graph.facebook.com"
    instagram_api_version: str = "v24.0"


@dataclass
class Settings:
    home: Path = Path("data")
    ingest: IngestSettings = field(default_factory=IngestSettings)
    transcribe: TranscribeSettings = field(default_factory=TranscribeSettings)
    highlights: HighlightSettings = field(default_factory=HighlightSettings)
    render: RenderSettings = field(default_factory=RenderSettings)
    publishing: PublishSettings = field(default_factory=PublishSettings)

    @property
    def db_path(self) -> Path:
        return self.home / "clipagent.db"

    @property
    def sources_dir(self) -> Path:
        return self.home / "sources"

    @property
    def clips_dir(self) -> Path:
        return self.home / "clips"

    @property
    def work_dir(self) -> Path:
        return self.home / "work"

    @property
    def logs_dir(self) -> Path:
        return self.home / "logs"

    @property
    def secrets_dir(self) -> Path:
        return Path(os.environ.get("CLIPAGENT_SECRETS", "secrets"))

    def ensure_dirs(self) -> None:
        for path in (self.sources_dir, self.clips_dir, self.work_dir, self.logs_dir):
            path.mkdir(parents=True, exist_ok=True)

    def validate(self) -> None:
        def choice(name: str, value: str, allowed: tuple[str, ...]) -> None:
            if value not in allowed:
                raise PermanentError(f"{name} must be one of {', '.join(allowed)}; got {value!r}")

        choice("transcribe.backend", self.transcribe.backend, TRANSCRIBERS)
        choice("render.layout", self.render.layout, LAYOUTS)
        choice("render.urdu_script", self.render.urdu_script, ("urdu", "roman"))
        choice("publishing.mode", self.publishing.mode, PUBLISH_MODES)
        choice("publishing.youtube_privacy", self.publishing.youtube_privacy, PRIVACY)
        h = self.highlights
        if not 3 <= h.min_seconds < h.max_seconds <= 180:
            raise PermanentError("highlights needs 3 <= min_seconds < max_seconds <= 180")
        if self.render.width % 2 or self.render.height % 2:
            raise PermanentError("render.width and render.height must be even")


def _apply(target, values: dict, prefix: str = "") -> None:
    fields = {f.name for f in dataclasses.fields(target)}
    for key, value in values.items():
        name = f"{prefix}{key}"
        if key not in fields:
            raise PermanentError(f"Unknown setting {name!r}")
        current = getattr(target, key)
        if dataclasses.is_dataclass(current):
            if not isinstance(value, dict):
                raise PermanentError(f"{name} must be a section")
            _apply(current, value, f"{name}.")
        elif isinstance(current, Path):
            setattr(target, key, Path(value))
        elif isinstance(current, float) and type(value) in (int, float):
            setattr(target, key, float(value))
        elif type(value) is type(current):
            setattr(target, key, value)
        else:
            raise PermanentError(f"{name} must be a {type(current).__name__}")


def load_settings(path: str | Path | None = None) -> Settings:
    """Load settings from `path`, $CLIPAGENT_CONFIG or ./config.toml, in that order."""
    settings = Settings()
    explicit = path or os.environ.get("CLIPAGENT_CONFIG")
    config = Path(explicit or "config.toml")
    if config.exists():
        try:
            _apply(settings, tomllib.loads(config.read_text(encoding="utf-8")))
        except tomllib.TOMLDecodeError as exc:
            raise PermanentError(f"{config} is not valid TOML: {exc}") from exc
    elif explicit:
        raise PermanentError(f"Config file not found: {config}")
    if os.environ.get("CLIPAGENT_HOME"):
        settings.home = Path(os.environ["CLIPAGENT_HOME"])
    settings.home = settings.home.expanduser().resolve()
    settings.validate()
    return settings
