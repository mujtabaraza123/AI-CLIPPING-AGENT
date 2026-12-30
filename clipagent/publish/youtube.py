"""YouTube Shorts through the free YouTube Data API v3 (resumable upload)."""

from __future__ import annotations

import logging
from pathlib import Path

import requests

from ..config import Settings
from ..errors import ClipAgentError, PermanentError, RetryLater
from .base import NeedsReview, Post, Published, Publisher, SaveState, State, write_secret

log = logging.getLogger("clipagent.publish.youtube")

UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]  # upload only: cannot read or delete anything
CHUNK = 8 * 1024 * 1024  # must be a multiple of 256 KiB
CATEGORY_IDS = {"education": "27", "technology": "28", "comedy": "23", "sports": "17", "entertainment": "24"}


class YouTubePublisher(Publisher):
    platform = "youtube"

    def __init__(self, settings: Settings, session: requests.Session | None = None):
        self.settings = settings
        self._session = session

    @property
    def token_path(self) -> Path:
        return self.settings.secrets_dir / "youtube_token.json"

    @property
    def client_path(self) -> Path:
        return self.settings.secrets_dir / "youtube_client.json"

    def missing(self) -> str | None:
        if self._session or self.token_path.exists():
            return None
        return "YouTube is not connected. Run: clipagent connect youtube"

    def connect(self) -> None:
        """Google's own consent page in the operator's browser. No password passes through this program."""
        if not self.client_path.exists():
            raise PermanentError(
                f"Save your Google OAuth client file as {self.client_path} first" " (see docs/PUBLISHING.md)"
            )
        from google_auth_oauthlib.flow import InstalledAppFlow

        flow = InstalledAppFlow.from_client_secrets_file(str(self.client_path), SCOPES)
        write_secret(self.token_path, flow.run_local_server(port=0).to_json())

    def _http(self) -> requests.Session:
        if self._session is None:
            from google.auth.transport.requests import AuthorizedSession
            from google.oauth2.credentials import Credentials

            try:
                credentials = Credentials.from_authorized_user_file(str(self.token_path), SCOPES)
            except (OSError, ValueError) as exc:
                raise PermanentError("The saved YouTube connection is unreadable. Connect again.") from exc
            self._session = AuthorizedSession(credentials)
        return self._session

    def check(self, post: Post) -> None:
        if not post.title or len(post.title) > 100:
            raise PermanentError("A YouTube title needs 1 to 100 characters")
        if "<" in post.title + post.description or ">" in post.title + post.description:
            raise PermanentError("YouTube does not allow < or > in titles and descriptions")
        if len(post.description.encode()) > 5000:
            raise PermanentError("A YouTube description can have at most 5000 bytes")
        if post.duration > 180:
            raise PermanentError("A YouTube Short can be at most 3 minutes long")

    def _request(self, method: str, url: str, **kwargs) -> requests.Response:
        from google.auth.exceptions import RefreshError, TransportError

        try:
            return self._http().request(method, url, timeout=300, allow_redirects=False, **kwargs)
        except RefreshError as exc:
            raise PermanentError(
                "YouTube no longer accepts the saved connection. Run: clipagent connect youtube"
            ) from exc
        except (requests.ConnectionError, requests.Timeout, TransportError) as exc:
            raise RetryLater("YouTube is not reachable", 300) from exc

    @staticmethod
    def _raise_for(response: requests.Response) -> None:
        reasons = ""
        try:
            error = response.json()["error"]
            reasons = (
                " ".join(e.get("reason", "") for e in error.get("errors", [])) + f" {error.get('message', '')}"
            )
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
        text = f"YouTube answered {response.status_code}: {reasons.strip() or 'no details'}"
        if "uploadLimitExceeded" in reasons or "quotaExceeded" in reasons or response.status_code == 429:
            raise RetryLater(text, 6 * 3600)
        if response.status_code >= 500:
            raise ClipAgentError(text)
        raise PermanentError(text)

    def _start(self, post: Post, size: int) -> str:
        body = {
            "snippet": {
                "title": post.title,
                "description": post.description,
                "tags": post.tags[:15],
                "categoryId": CATEGORY_IDS.get(post.category, "22"),
            },
            # Always sent: YouTube makes a video public when the privacy status is left out.
            "status": {
                "privacyStatus": post.privacy,
                "selfDeclaredMadeForKids": self.settings.publishing.youtube_made_for_kids,
            },
        }
        response = self._request(
            "POST",
            UPLOAD_URL,
            params={"uploadType": "resumable", "part": "snippet,status"},
            json=body,
            headers={"X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)},
        )
        if response.status_code != 200 or "Location" not in response.headers:
            self._raise_for(response)
        return response.headers["Location"]

    @staticmethod
    def _offset(response: requests.Response) -> int:
        received = response.headers.get("Range", "")
        return int(received.rsplit("-", 1)[1]) + 1 if "-" in received else 0

    @staticmethod
    def _done(response: requests.Response) -> Published:
        try:
            video_id = response.json()["id"]
        except (ValueError, KeyError) as exc:
            raise NeedsReview("YouTube accepted the upload but sent no video ID. Check YouTube Studio.") from exc
        return Published(video_id, f"https://www.youtube.com/shorts/{video_id}")

    def publish(self, post: Post, state: State, save: SaveState) -> Published:
        size = post.video.stat().st_size
        offset = 0
        if state.get("session"):
            # Ask how far the earlier attempt got; it may even have been completed.
            response = self._request(
                "PUT",
                state["session"],
                headers={"Content-Range": f"bytes */{state['size']}", "Content-Length": "0"},
            )
            if response.status_code in (200, 201):
                return self._done(response)
            if response.status_code == 308 and state["size"] == size:
                offset = self._offset(response)
            elif response.status_code >= 500:
                self._raise_for(response)
            elif state.get("final_sent"):
                raise NeedsReview("The last upload attempt may have succeeded. Check YouTube Studio.")
            else:
                state = {}
        if not state.get("session"):
            state = {"session": self._start(post, size), "size": size}
            save(state)
        with open(post.video, "rb") as handle:
            while True:
                handle.seek(offset)
                chunk = handle.read(CHUNK)
                last = offset + len(chunk) >= size
                if last and not state.get("final_sent"):
                    state = state | {"final_sent": True}
                    save(state)
                response = self._request(
                    "PUT",
                    state["session"],
                    data=chunk,
                    headers={"Content-Range": f"bytes {offset}-{offset + len(chunk) - 1}/{size}"},
                )
                if response.status_code in (200, 201):
                    return self._done(response)
                if response.status_code != 308:
                    self._raise_for(response)
                received = self._offset(response)
                if received <= offset:
                    raise ClipAgentError("YouTube did not accept the data; the upload will be resumed")
                offset = received
                log.info("Uploaded %d%%", 100 * offset // size)
