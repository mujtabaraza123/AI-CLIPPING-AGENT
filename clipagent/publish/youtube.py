"""YouTube Shorts through the free YouTube Data API v3 (resumable upload)."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import requests

from ..config import Settings
from ..errors import ClipAgentError, PermanentError, RetryLater
from .base import ConnectionExpired, NeedsReview, Post, Published, Publisher, SaveState, State, write_secret

log = logging.getLogger("clipagent.publish.youtube")

UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]  # upload only: cannot read or delete anything
CHUNK = 8 * 1024 * 1024  # must be a multiple of 256 KiB
_RECONNECT = "YouTube no longer accepts the saved connection. Run: clipagent connect youtube"
# Reasons from https://developers.google.com/youtube/v3/docs/errors, with what they mean for the operator.
_WAIT = {
    "uploadLimitExceeded": ("the channel reached its daily upload limit", 12 * 3600),
    "quotaExceeded": ("today's free API quota is used up; it is renewed at midnight Pacific time", 6 * 3600),
    "rateLimitExceeded": ("too many requests in a short time", 300),
    "userRateLimitExceeded": ("too many requests in a short time", 300),
}
_EXPLAIN = {
    "youtubeSignupRequired": "this Google account has no YouTube channel yet. Create one on youtube.com",
    "forbidden": "the channel may not upload right now. Look for messages in YouTube Studio",
    "accessNotConfigured": "YouTube Data API v3 is not enabled in your Google Cloud project",
    "insufficientPermissions": "upload permission was not granted. Run: clipagent connect youtube",
    "invalidTitle": "the title is empty or not allowed",
    "invalidDescription": "the description is not allowed",
    "invalidTags": "the hashtags are not allowed",
    "forbiddenPrivacySetting": "this privacy setting is not allowed for the channel",
}
CATEGORY_IDS = {"education": "27", "technology": "28", "comedy": "23", "sports": "17", "entertainment": "24"}


CONNECT_MINUTES = 5
_LOOKS_LIKE_CLIENT = re.compile(
    r"(?i)^(client_secret.*|you[ _\-]?tube[ _\-]*(client|secret|credentials).*|(oauth|google)?[ _\-]*client.*|"
    r"credentials)\.json(\.json|\.txt)?$|^youtube_client(\.txt)?$"
)


def _files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.is_file()) if folder.is_dir() else []


def _client_kind(path: Path) -> str | None:
    """'installed' or 'web' for a client file from Google, otherwise None."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    for kind in ("installed", "web"):
        part = data.get(kind) if isinstance(data, dict) else None
        if isinstance(part, dict) and part.get("client_id") and part.get("client_secret"):
            return kind
    return None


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

    def misnamed_client(self) -> Path | None:
        """Google's client file saved under another name or in the program folder. Its content is never shown."""
        if self.client_path.exists():
            return None
        folder = self.client_path.parent
        candidates = [p for p in (*_files(folder), *_files(folder.parent)) if _LOOKS_LIKE_CLIENT.search(p.name)]
        return next((p for p in candidates if _client_kind(p)), None)

    def adopt_client(self, path: Path) -> None:
        """Give the file the name this program expects."""
        if self.client_path.exists():
            raise PermanentError(f"{self.client_path.name} exists already")
        write_secret(self.client_path, path.read_text(encoding="utf-8-sig"))
        path.unlink()

    def connect(self) -> None:
        """Google's own consent page in the operator's browser. No password passes through this program."""
        if not self.client_path.exists():
            found = self.misnamed_client()
            raise PermanentError(
                f"The file {found.name} must be named {self.client_path.name} and be in the folder"
                f" {self.client_path.parent}"
                if found
                else f"Save your Google OAuth client file as {self.client_path} first (see docs/PUBLISHING.md)"
            )
        kind = _client_kind(self.client_path)
        if kind != "installed":
            raise PermanentError(
                "The client file is for a website. In the Google Cloud console create a client of the type"
                " 'Desktop app' and save its file instead"
                if kind == "web"
                else f"{self.client_path.name} is not the client file from Google. Download the JSON file of your"
                " 'Desktop app' client again"
            )
        from google_auth_oauthlib.flow import InstalledAppFlow

        flow = InstalledAppFlow.from_client_secrets_file(str(self.client_path), SCOPES)
        try:
            credentials = flow.run_local_server(port=0, timeout_seconds=CONNECT_MINUTES * 60)
        except AttributeError as exc:  # what the library raises when nobody finished the page in time
            raise PermanentError(
                f"Google's page was not finished within {CONNECT_MINUTES} minutes. Try again when you are ready"
            ) from exc
        except Exception as exc:  # the person pressed Cancel, or Google refused
            raise PermanentError(f"Google did not allow the connection ({type(exc).__name__}). Try again") from exc
        write_secret(self.token_path, credentials.to_json())

    def connection(self) -> str:
        """Ask Google whether the saved connection still works: 'ok', 'expired', or 'unknown' when offline."""
        from google.auth.exceptions import GoogleAuthError, RefreshError
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials

        try:
            credentials = Credentials.from_authorized_user_file(str(self.token_path), SCOPES)
            credentials.refresh(Request())
        except RefreshError as exc:
            return "unknown" if getattr(exc, "retryable", False) else "expired"
        except ValueError:
            return "expired"  # incomplete file
        except (GoogleAuthError, OSError):
            return "unknown"
        return "ok"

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
        if len(post.description) > 5000:
            raise PermanentError("A YouTube description can have at most 5000 characters")
        if post.duration > 180:
            raise PermanentError("A YouTube Short can be at most 3 minutes long")

    def _request(self, method: str, url: str, **kwargs) -> requests.Response:
        from google.auth.exceptions import RefreshError, TransportError

        try:
            return self._http().request(method, url, timeout=300, allow_redirects=False, **kwargs)
        except RefreshError as exc:
            raise ConnectionExpired(_RECONNECT) from exc
        except (requests.ConnectionError, requests.Timeout, TransportError) as exc:
            raise RetryLater("YouTube is not reachable", 300) from exc

    @staticmethod
    def _raise_for(response: requests.Response) -> None:
        reasons, message = [], ""
        try:
            error = response.json()["error"]
            message = str(error.get("message", ""))
            reasons = [str(e.get("reason", "")) for e in error.get("errors", [])]
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
        wait = response.headers.get("Retry-After", "")
        for reason in reasons:
            if reason in _WAIT:
                text, delay = _WAIT[reason]
                raise RetryLater(f"YouTube: {text}", delay)
        detail = next((_EXPLAIN[r] for r in reasons if r in _EXPLAIN), message or "no details")
        text = f"YouTube answered {response.status_code}: {detail}"
        if response.status_code == 429 or (response.status_code == 503 and wait.isdigit()):
            raise RetryLater(text, min(max(int(wait), 30), 86_400) if wait.isdigit() else 900)
        if response.status_code >= 500:
            raise ClipAgentError(text)
        if response.status_code == 401:
            raise ConnectionExpired(_RECONNECT)
        raise PermanentError(text)

    @staticmethod
    def _tags(tags: list[str]) -> list[str]:
        """YouTube counts at most 500 characters: separators, and two quotation marks for tags with spaces."""
        kept, total = [], 0
        for tag in tags:
            total += len(tag) + 1 + (2 if " " in tag else 0)
            if total > 500:
                break
            kept.append(tag)
        return kept

    def _start(self, post: Post, size: int) -> str:
        body: dict[str, dict] = {
            "snippet": {
                "title": post.title,
                "description": post.description,
                "tags": self._tags(post.tags),
                "categoryId": CATEGORY_IDS.get(post.category, "22"),
            },
            # Always sent: YouTube makes a video public when the privacy status is left out.
            "status": {
                "privacyStatus": post.privacy,
                "selfDeclaredMadeForKids": self.settings.publishing.youtube_made_for_kids,
            },
        }
        if post.language:
            body["snippet"] |= {"defaultLanguage": post.language, "defaultAudioLanguage": post.language}
        if self.settings.publishing.youtube_altered_content:
            body["status"]["containsSyntheticMedia"] = True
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
            if response.status_code == 308:
                # Not complete, so nothing is online. Continue, unless the post was changed in the meantime.
                if state.get("post") == post.fingerprint:
                    offset = self._offset(response)
                else:
                    state = {}
            elif response.status_code not in (404, 410):
                self._raise_for(response)
            elif state.get("final_sent"):
                raise NeedsReview("The last upload attempt may have succeeded. Check YouTube Studio.")
            else:
                state = {}
        if not state.get("session"):
            state = {"session": self._start(post, size), "size": size, "post": post.fingerprint}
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
                if response.status_code in (404, 410):
                    save({})  # the session ended before the upload was complete: start a new one
                    raise ClipAgentError("The upload session expired; the upload will start again")
                if response.status_code != 308:
                    self._raise_for(response)
                wait = response.headers.get("Retry-After", "")
                if wait.isdigit() and int(wait) > 0:
                    raise RetryLater("YouTube asked for a pause; the upload will continue", int(wait))
                received = self._offset(response)
                if received <= offset:
                    raise ClipAgentError("YouTube did not accept the data; the upload will be resumed")
                offset = received
                log.info("Uploaded %d%%", 100 * offset // size)
