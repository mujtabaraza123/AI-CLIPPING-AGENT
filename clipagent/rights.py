"""The rights gate: nothing is downloaded, clipped or published without an active authorization.

An authorization is a statement by the operator that they may reuse some material, together with the
evidence for it. The code checks what can be checked (channel and video identity, YouTube's own
licence field); it cannot confirm that the statement is true. That stays the operator's duty.
"""

from __future__ import annotations

import re
import time
from sqlite3 import Row

from .db import Database
from .errors import PermanentError, RightsError

KINDS = {
    "own_channel": "My own YouTube channel",
    "permission": "Written permission from the rights holder",
    "creative_commons": "Creative Commons (CC BY) video on YouTube",
    "public_domain": "Public domain video",
    "own_file": "My own recording, or a file I hold the rights to",
}
_CHANNEL = re.compile(r"UC[\w-]{22}")
_VIDEO = re.compile(r"[\w-]{11}")


def add_authorization(
    db: Database,
    kind: str,
    holder: str,
    evidence: str,
    *,
    channel_id: str = "",
    video_id: str = "",
    channel_name: str = "",
    attribution: str = "",
    watch: bool = False,
) -> int:
    holder, evidence, attribution = holder.strip(), evidence.strip(), attribution.strip()
    channel_id, video_id = channel_id.strip(), video_id.strip()
    if kind not in KINDS:
        raise PermanentError(f"Unknown authorization kind {kind!r}")
    if not holder:
        raise PermanentError("Name the rights holder")
    if len(evidence) < 10:
        raise PermanentError("Describe the evidence, for example where the written permission is kept")
    if channel_id and not _CHANNEL.fullmatch(channel_id):
        raise PermanentError("A channel ID starts with UC and has 24 characters (not the @handle)")
    if video_id and not _VIDEO.fullmatch(video_id):
        raise PermanentError("A video ID has 11 characters")
    if kind == "own_channel" and not channel_id:
        raise PermanentError("An own_channel authorization needs the channel ID")
    if kind in ("permission", "creative_commons") and not (channel_id or video_id):
        raise PermanentError(f"A {kind} authorization needs a channel ID or a video ID")
    if kind == "public_domain" and not video_id:
        raise PermanentError("A public_domain authorization covers one video: give its video ID")
    if kind == "own_file" and (channel_id or video_id):
        raise PermanentError("An own_file authorization is for local files, not YouTube videos")
    if watch and not (channel_id and kind in ("own_channel", "permission", "creative_commons")):
        raise PermanentError("Only an authorized channel can be watched for new videos")
    with db.tx() as con:
        return con.execute(
            "INSERT INTO authorizations (kind, channel_id, video_id, holder, evidence, attribution, watch,"
            " created_at, channel_name) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                kind,
                channel_id or None,
                video_id or None,
                holder,
                evidence,
                attribution,
                int(watch),
                time.time(),
                channel_name.strip()[:200] or None,
            ),
        ).lastrowid


def revoke(db: Database, authorization_id: int) -> bool:
    """Withdraw an authorization. Its clips can no longer be rendered or published."""
    return (
        db.run(
            "UPDATE authorizations SET revoked_at=?, watch=0 WHERE id=? AND revoked_at IS NULL",
            time.time(),
            authorization_id,
        )
        == 1
    )


def get_active(db: Database, authorization_id: int) -> Row:
    row = db.one("SELECT * FROM authorizations WHERE id=?", authorization_id)
    if row is None:
        raise RightsError(f"Authorization {authorization_id} does not exist")
    if row["revoked_at"] is not None:
        raise RightsError(f"Authorization {authorization_id} was revoked")
    return row


def check_source(db: Database, source_id: int) -> Row:
    source = db.one("SELECT authorization_id FROM sources WHERE id=?", source_id)
    if source is None:
        raise PermanentError(f"Source {source_id} does not exist")
    return get_active(db, source["authorization_id"])


def check_file(auth: Row) -> None:
    if auth["kind"] != "own_file":
        raise RightsError("A local file needs an own_file authorization")


def check_youtube(
    auth: Row, *, video_id: str, channel_id: str | None, license_name: str | None, channel_name: str | None = ""
) -> None:
    """Compare what YouTube reports about a video with what the authorization covers."""
    if auth["kind"] == "own_file":
        raise RightsError("An own_file authorization does not cover YouTube videos")
    if auth["video_id"] and auth["video_id"] != video_id:
        raise RightsError(
            f"Permission #{auth['id']} is only for one other video ({auth['video_id']}),"
            f" not for this one ({video_id})"
        )
    if auth["channel_id"] and auth["channel_id"] != channel_id:
        mine, other = auth["channel_name"] or auth["channel_id"], channel_name or channel_id
        raise RightsError(
            f"This video is from the channel \u201c{other}\u201d, but permission #{auth['id']} is only for the"
            f" channel \u201c{mine}\u201d. Choose the permission that belongs to this video. If you have the right"
            f" to use videos of \u201c{other}\u201d, record it first."
            if other
            else f"YouTube did not say which channel this video belongs to, so permission #{auth['id']}"
            f" (\u201c{mine}\u201d) cannot be confirmed"
        )
    if auth["kind"] == "creative_commons" and "creative commons" not in (license_name or "").lower():
        raise RightsError("YouTube does not mark this video as Creative Commons")


def credit_line(auth: Row, source: Row) -> str:
    """Credit appended to every post. It is not part of the editable description, so it cannot get lost."""
    if auth["attribution"]:
        return auth["attribution"]
    if auth["kind"] == "creative_commons":
        return (
            f'Original: "{source["title"]}" by {source["channel_name"] or auth["holder"]}, {source["url"]}.'
            " Used under the Creative Commons Attribution licence; shortened and reformatted."
        )
    if auth["kind"] == "permission":
        return f"Used with permission of {auth['holder']}."
    return ""
