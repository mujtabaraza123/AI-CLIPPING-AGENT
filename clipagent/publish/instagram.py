"""Instagram Reels through Meta's free content publishing API.

The video is sent straight to Meta (resumable upload), so no public web hosting is needed.
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path

import requests

from ..config import Settings
from ..errors import ClipAgentError, PermanentError, RetryLater
from .base import NeedsReview, Post, Published, Publisher, SaveState, State

log = logging.getLogger("clipagent.publish.instagram")

UPLOAD_BASE = "https://rupload.facebook.com/ig-api-upload"
POLL_SECONDS = 10
POLL_COUNT = 30
_RATE_CODES = {4, 9, 17, 32, 613}


class InstagramPublisher(Publisher):
    platform = "instagram"

    def __init__(self, settings: Settings, session: requests.Session | None = None):
        self.settings = settings
        self.session = session or requests.Session()

    @property
    def credentials_path(self) -> Path:
        return self.settings.secrets_dir / "instagram.env"

    def _credentials(self) -> tuple[str, str]:
        values = {}
        if self.credentials_path.exists():
            for line in self.credentials_path.read_text(encoding="utf-8").splitlines():
                key, separator, value = line.partition("=")
                if separator and not line.lstrip().startswith("#"):
                    values[key.strip()] = value.strip().strip("\"'")
        return tuple(
            (os.environ.get(k) or values.get(k, "")).strip()
            for k in ("INSTAGRAM_USER_ID", "INSTAGRAM_ACCESS_TOKEN")
        )

    def missing(self) -> str | None:
        user, token = self._credentials()
        if user.isdigit() and token:
            return None
        return (
            f"Instagram is not connected. Put INSTAGRAM_USER_ID and INSTAGRAM_ACCESS_TOKEN in"
            f" {self.credentials_path} (see docs/PUBLISHING.md)"
        )

    @staticmethod
    def caption(post: Post) -> str:
        return f"{post.title}\n\n{post.description}".strip()

    def check(self, post: Post) -> None:
        caption = self.caption(post)
        if len(caption) > 2200:
            raise PermanentError("An Instagram caption can have at most 2200 characters")
        if caption.count("#") > 30:
            raise PermanentError("Instagram allows at most 30 hashtags")
        if not 3 <= post.duration <= 900:
            raise PermanentError("A Reel must last between 3 seconds and 15 minutes")

    def _call(self, method: str, url: str, *, scheme: str = "Bearer", **kwargs) -> dict:
        # The token travels in a header: query strings end up in logs and error messages.
        headers = {"Authorization": f"{scheme} {self._credentials()[1]}"} | kwargs.pop("headers", {})
        try:
            response = self.session.request(
                method, url, headers=headers, timeout=600, allow_redirects=False, **kwargs
            )
        except (requests.ConnectionError, requests.Timeout) as exc:
            raise RetryLater("Instagram is not reachable", 300) from exc
        try:
            data = response.json()
        except ValueError:
            data = {}
        if response.ok and isinstance(data, dict) and "error" not in data:
            return data
        error = data.get("error") if isinstance(data, dict) else None
        error = error if isinstance(error, dict) else {}
        text = f"Instagram answered {response.status_code}: {error.get('message', 'no details')}"
        if error.get("code") == 190:
            raise PermanentError("Instagram no longer accepts the access token. Create a new one.")
        if error.get("code") in _RATE_CODES or response.status_code == 429:
            raise RetryLater(text, 6 * 3600)
        if response.status_code >= 500 or error.get("is_transient"):
            raise ClipAgentError(text)
        raise PermanentError(text)

    def _graph(self, path: str) -> str:
        p = self.settings.publishing
        return f"{p.instagram_api_base.rstrip('/')}/{p.instagram_api_version}/{path}"

    def _status(self, container: str) -> tuple[str, str]:
        data = self._call("GET", self._graph(container), params={"fields": "status_code,status"})
        return data.get("status_code", ""), data.get("status", "")

    def publish(self, post: Post, state: State, save: SaveState) -> Published:
        user = self._credentials()[0]
        status = ""
        if state.get("container"):
            try:
                status, _ = self._status(state["container"])
            except PermanentError as exc:
                if state.get("publish_sent"):
                    raise NeedsReview(f"The last attempt may have succeeded; check Instagram. ({exc})") from exc
                raise
            if status == "PUBLISHED":
                return Published(state["container"], "")
            # EXPIRED and ERROR both mean this container was never published, so starting over is safe.
            if status in ("EXPIRED", "ERROR") or not state.get("uploaded"):
                state = {}
        if not state.get("container"):
            data = self._call(
                "POST",
                self._graph(f"{user}/media"),
                data={
                    "media_type": "REELS",
                    "upload_type": "resumable",
                    "caption": self.caption(post),
                    "share_to_feed": "true",
                },
            )
            state = {"container": str(data["id"])}
            save(state)
            with open(post.video, "rb") as handle:
                self._call(
                    "POST",
                    f"{UPLOAD_BASE}/{self.settings.publishing.instagram_api_version}/{data['id']}",
                    scheme="OAuth",
                    data=handle,
                    headers={"offset": "0", "file_size": str(post.video.stat().st_size)},
                )
            state = state | {"uploaded": True}
            save(state)
        for _ in range(POLL_COUNT):
            status, detail = self._status(state["container"])
            if status in ("ERROR", "EXPIRED"):
                raise PermanentError(f"Instagram could not process the video: {detail or status}")
            if status == "PUBLISHED":
                return Published(state["container"], "")
            if status == "FINISHED":
                break
            time.sleep(POLL_SECONDS)
        else:
            raise RetryLater("Instagram is still processing the video", 120)
        state = state | {"publish_sent": True}
        save(state)
        media_id = str(
            self._call("POST", self._graph(f"{user}/media_publish"), data={"creation_id": state["container"]})[
                "id"
            ]
        )
        try:
            url = self._call("GET", self._graph(media_id), params={"fields": "permalink"}).get("permalink", "")
        except ClipAgentError:  # the post is online; only its link is missing
            url = ""
        return Published(media_id, url)
