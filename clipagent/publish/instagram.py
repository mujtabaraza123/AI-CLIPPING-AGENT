"""Instagram Reels through Meta's free content publishing API.

The video is sent straight to Meta (resumable upload), so no public web hosting is needed.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import requests

from ..config import Settings
from ..errors import ClipAgentError, PermanentError, RetryLater
from .base import ConnectionExpired, NeedsReview, Post, Published, Publisher, SaveState, State

log = logging.getLogger("clipagent.publish.instagram")

UPLOAD_BASE = "https://rupload.facebook.com/ig-api-upload"
POLL_SECONDS = 60  # Meta: check about once a minute
MAX_POLLS = 60
MAX_BYTES = 300 * 1024 * 1024
_RATE_CODES = {4, 9, 17, 32, 613}
# From Meta's "Instagram Platform error codes" page: codes that ask for another attempt.
_TRY_AGAIN = {2207001, 2207003, 2207008, 2207020, 2207027, 2207032, 2207053}
_EXPLAIN = {
    2207026: "the video format is not supported",
    2207042: "the daily publishing limit of this account is reached",
    2207050: "the account is restricted. Open the Instagram app and follow its instructions",
    2207051: "Instagram suspects spam and blocked the post. Wait, and post less often",
}


def _is_local(url: str) -> bool:
    return urlsplit(url).hostname in ("127.0.0.1", "localhost")  # test servers


def _code_in(text: str) -> int:
    match = re.search(r"\b22070\d\d\b", text)
    return int(match[0]) if match else 0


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
        if "graph.facebook.com" not in self.settings.publishing.instagram_api_base and not _is_local(
            self.settings.publishing.instagram_api_base
        ):
            return "instagram_api_base must be https://graph.facebook.com: Meta allows direct uploads only there"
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
        if caption.count("@") > 20:
            raise PermanentError("Instagram allows at most 20 mentions (@)")
        if post.video.stat().st_size > MAX_BYTES:
            raise PermanentError("A Reel can be at most 300 MB")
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
        debug = data.get("debug_info") if isinstance(data, dict) else None  # the upload host's error format
        debug = debug if isinstance(debug, dict) else {}
        code, subcode = error.get("code"), error.get("error_subcode")
        detail = _EXPLAIN.get(subcode) or error.get("message") or debug.get("message") or "no details"
        text = f"Instagram answered {response.status_code}: {detail}"
        if code == 190 or response.status_code == 401:
            raise ConnectionExpired("Instagram no longer accepts the access token. Create a new one.")
        if code in (10, 200):
            raise PermanentError("The access token lacks the permission to publish (instagram_content_publish)")
        if subcode in _EXPLAIN and subcode != 2207042:  # spam suspicion shares code 4 with rate limits
            raise PermanentError(text)
        if code in _RATE_CODES or response.status_code == 429:
            raise RetryLater(text, 6 * 3600)
        if response.status_code >= 500 or error.get("is_transient") or debug.get("retriable"):
            raise ClipAgentError(text)
        if subcode in _TRY_AGAIN:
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
        if state.get("container"):
            try:
                status, _ = self._status(state["container"])
            except ConnectionExpired:
                raise  # the saved state stays: the next approval asks again before sending anything
            except PermanentError as exc:
                if state.get("publish_sent"):
                    raise NeedsReview(f"The last attempt may have succeeded; check Instagram. ({exc})") from exc
                status = "ERROR"  # never published and no longer usable
            if status == "PUBLISHED":
                return Published(state["container"], "")
            # Any other status means that nothing is online, so starting over is safe.
            if (
                status in ("EXPIRED", "ERROR")
                or not state.get("uploaded")
                or state.get("post") != post.fingerprint
            ):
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
            state = {"container": str(data["id"]), "post": post.fingerprint}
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
        status, detail = self._status(state["container"])
        if status in ("ERROR", "EXPIRED"):
            save({})
            code = _code_in(detail)
            text = f"Instagram could not process the video: {_EXPLAIN.get(code) or detail or status}"
            raise ClipAgentError(text) if code in _TRY_AGAIN else PermanentError(text)
        if status == "PUBLISHED":
            return Published(state["container"], "")
        if status != "FINISHED":
            # Give the worker back to other jobs instead of waiting here.
            polls = state.get("polls", 0) + 1
            save(state | {"polls": polls})
            if polls > MAX_POLLS:
                save({})
                raise PermanentError("Instagram did not finish processing the video within an hour")
            raise RetryLater("Instagram is still processing the video", POLL_SECONDS)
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
