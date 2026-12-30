"""What every platform publisher has in common."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..errors import PermanentError

State = dict
SaveState = Callable[[State], None]


class NeedsReview(PermanentError):
    """The post may or may not be online. A person must look before anything is sent again."""


class ConnectionExpired(PermanentError):
    """The platform no longer accepts the saved connection. Saved upload state stays valid."""


@dataclass(frozen=True)
class Post:
    video: Path
    title: str
    description: str  # with credit and hashtags
    tags: list[str] = field(default_factory=list)
    category: str = "general"
    privacy: str = "private"
    duration: float = 0.0
    language: str = ""

    @property
    def fingerprint(self) -> str:
        """Changes when anything that would be posted changes, so that old upload state is not reused."""
        content = [self.title, self.description, self.tags, self.category, self.privacy, self.language]
        content.append(self.video.stat().st_size)
        return hashlib.sha256(json.dumps(content).encode()).hexdigest()[:16]


@dataclass(frozen=True)
class Published:
    remote_id: str
    url: str


class Publisher:
    platform: str

    def missing(self) -> str | None:
        """Why this platform cannot be used yet, or None when it is connected."""
        raise NotImplementedError

    def check(self, post: Post) -> None:
        """Raise PermanentError when the platform would refuse this post."""
        raise NotImplementedError

    def publish(self, post: Post, state: State, save: SaveState) -> Published:
        """Send the post. `state` is what an interrupted attempt saved; `save` must be called before every
        step that could make the post public, so that a repeated attempt never posts twice."""
        raise NotImplementedError


def write_secret(path: Path, text: str) -> None:
    """Write a file only the current user can read."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    part = path.with_name(path.name + ".tmp")
    part.unlink(missing_ok=True)
    with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as handle:
        handle.write(text)
    part.replace(path)
