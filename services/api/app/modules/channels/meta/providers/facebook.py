"""Facebook Pages adapter (Facebook Login for Business).

Dialog is built from the dashboard configuration id (no `scope` param).
Business system-user token -> /me/accounts -> tenant selects Page(s) ->
per-Page tokens persisted on the asset rows.
"""
import logging
from urllib.parse import urlencode

import httpx

from .....config import settings
from .base import DiscoveredAsset, MetaAPIError, MetaProviderAdapter, graph_base

logger = logging.getLogger(__name__)

FB_DIALOG_URL = "https://www.facebook.com/v26.0/dialog/oauth"


class FacebookAdapter(MetaProviderAdapter):
    provider = "facebook"

    def build_auth_entry(self, state: str) -> dict:
        if not settings.META_APP_ID or not settings.META_FACEBOOK_CONFIG_ID:
            raise MetaAPIError(
                "Facebook Login not configured. Set META_APP_ID / "
                "META_FACEBOOK_CONFIG_ID in .env",
                503,
            )
        params = {
            "client_id": settings.META_APP_ID,
            "redirect_uri": settings.META_OAUTH_REDIRECT_URI,
            "config_id": settings.META_FACEBOOK_CONFIG_ID,
            "response_type": "code",
            "override_default_response_type": "true",
            "state": state,
        }
        return {"auth_url": f"{FB_DIALOG_URL}?{urlencode(params)}", "state": state}

    async def exchange_code(self, code: str, redirect_uri: str | None = None) -> dict:
        if not settings.META_APP_ID or not settings.META_APP_SECRET:
            raise MetaAPIError("Meta app not configured (META_APP_ID/SECRET)", 503)
        resp = await self._http.get(
            f"{graph_base()}/oauth/access_token",
            params={
                "client_id": settings.META_APP_ID,
                "client_secret": settings.META_APP_SECRET,
                "redirect_uri": redirect_uri or settings.META_OAUTH_REDIRECT_URI,
                "code": code,
            },
        )
        if resp.status_code != 200:
            raise MetaAPIError(
                f"Facebook code exchange failed ({resp.status_code}): "
                f"{resp.text[:300]}",
                401,
                public="Facebook rejected the sign-in. Try connecting again.",
            )
        return resp.json()

    async def discover_assets(self, credentials: dict) -> list[DiscoveredAsset]:
        token = credentials.get("access_token", "")
        # access_token + tasks are required: the page token powers all
        # page-level API calls, tasks tells what it may do. Never log it.
        resp = await self._graph(
            "GET", "/me/accounts", token,
            params={"fields": "id,name,link,access_token,tasks"},
        )
        try:
            data = resp.json().get("data", [])
        except Exception:
            data = []
        logger.info(
            "Facebook /me/accounts: status=%s pages=%d token_present=%s",
            resp.status_code, len(data), bool(token),
        )
        out = [
            DiscoveredAsset(
                asset_type="page",
                external_asset_id=p.get("id", ""),
                name=p.get("name"),
                extra={
                    "link": p.get("link"),
                    # Page-scoped token for page-level API calls.
                    "page_access_token": p.get("access_token", ""),
                },
            )
            for p in data
            if p.get("id")
        ]
        logger.info("Facebook asset discovery: %d pages", len(out))
        return out

    async def subscribe_page(self, page_id: str, page_token: str, fields: list[str] | None = None) -> None:
        await self._graph(
            "POST",
            f"/{page_id}/subscribed_apps",
            page_token,
            json={"subscribed_fields": fields or ["feed"]},
        )

    async def validate_connection(self, connection, credentials: dict) -> tuple[bool, str]:
        token = credentials.get("access_token", "")
        if not token:
            return False, "missing token"
        try:
            resp = await self._graph("GET", "/me", token, params={"fields": "id,name"})
            data = resp.json()
            return (True, f"ok ({data.get('name', data.get('id', ''))})") if data.get("id") else (False, "invalid token")
        except MetaAPIError as e:
            logger.warning("Facebook validate failed: graph error %s", e.status_code)
            return False, f"graph error {e.status_code}"

    # ------------------------------------------------------------------
    # Page hub reads + writes. All calls take the PAGE token from the
    # asset row. Reads pass params=; writes pass data= â€” Graph's canonical
    # encoding for bracket keys like attached_media[0][media_fbid] is
    # form data, and JSON bodies with bracket keys are unreliable.
    # MetaAPIError propagates from every method: a failed write must
    # surface, never silently vanish.

    async def get_page_profile(self, page_id: str, token: str) -> dict:
        resp = await self._graph(
            "GET", f"/{page_id}", token,
            params={"fields": "name,fan_count,followers_count,link,picture.type(large)"},
        )
        return resp.json()

    async def get_page_feed(self, page_id: str, token: str, limit: int = 25) -> list[dict]:
        resp = await self._graph(
            "GET", f"/{page_id}/feed", token,
            params={
                "fields": (
                    "id,message,created_time,permalink_url,full_picture,"
                    "from{id,name},"
                    "likes.summary(true).limit(0),comments.summary(true).limit(0),"
                    "attachments{title,unshimmed_url,media_type,media,subattachments{media_type,media}}"
                ),
                "limit": limit,
            },
        )
        return resp.json().get("data", [])

    async def get_scheduled_posts(self, page_id: str, token: str) -> list[dict]:
        resp = await self._graph(
            "GET", f"/{page_id}/scheduled_posts", token,
            params={"fields": "id,scheduled_publish_time"},
        )
        return resp.json().get("data", [])

    async def get_recent_comments(
        self, page_id: str, token: str, *,
        limit_posts: int = 10, comment_limit: int = 50,
    ) -> list[dict]:
        """Recent comments/replies on the Page's own posts (bounded).

        Comments on other Pages' posts are not delivered to this app; this
        read matches the comments webhook surface so missed deliveries can be
        reconciled idempotently by ``channel_comments.platform_comment_id``.
        """
        resp = await self._graph(
            "GET", f"/{page_id}/posts", token,
            params={
                "limit": max(1, min(int(limit_posts), 25)),
                "fields": (
                    "id,created_time,"
                    f"comments.limit({max(1, min(int(comment_limit), 100))})"
                    "{id,message,created_time,from{id,name},like_count,"
                    "comments.limit(20){id,message,created_time,"
                    "from{id,name},like_count}}"
                ),
            },
        )
        flattened: list[dict] = []
        for post in resp.json().get("data", []) or []:
            media_id = str(post.get("id") or "")
            for comment in (post.get("comments") or {}).get("data", []) or []:
                item = dict(comment)
                item["media_id"] = media_id
                fixed_parent = comment.get("parent")
                item["parent_id"] = (
                    fixed_parent.get("id")
                    if isinstance(fixed_parent, dict)
                    else None
                )
                flattened.append(item)
                for reply in (
                    (comment.get("comments") or {}).get("data", []) or []
                ):
                    reply_item = dict(reply)
                    reply_item["media_id"] = media_id
                    reply_item["parent_id"] = comment.get("id")
                    flattened.append(reply_item)
        return flattened

    async def get_media_context(self, post_id: str, token: str) -> dict:
        """Message/type of one Page post for comment triage - {} on failure.

        Same contract as InstagramAdapter.get_media_context (the triage block
        reads ``caption`` and ``media_type``); a refused read must never break
        triage. Facebook posts carry their text in ``message``, not ``caption``.
        """
        try:
            resp = await self._graph(
                "GET", f"/{post_id}", token,
                params={"fields": "message,type"},
            )
            data = resp.json() or {}
        except MetaAPIError:
            return {}
        return {
            "caption": data.get("message") or "",
            "media_type": data.get("type") or "post",
        }

    async def publish_post(self, *args, **kwargs) -> dict:
        """POST /{page}/feed for one destination+format."""
        # --- Resolve calling convention ---
        if "token" in kwargs and (
            "asset_id" in kwargs
            or "method" in kwargs
            or "media_url" in kwargs
            or "caption" in kwargs
            or "description" in kwargs
        ):
            token = kwargs["token"]
            asset_id = kwargs.get("asset_id")
            if asset_id is None and len(args) >= 1:
                asset_id = args[0]
            caption = kwargs.get("caption") or ""
            description = kwargs.get("description") or ""
            media_url = kwargs.get("media_url")
            media_type = kwargs.get("media_type")
            method = str(kwargs.get("method") or "post")
            scheduled_at = kwargs.get("scheduled_at")
            page_id = asset_id
            if method == "story":
                # Meta's Page Stories API has its own two-step flow; posting
                # it to /feed would silently publish a normal post instead.
                return await self._publish_story(
                    page_id, token, media_url, media_type
                )
            message = caption or description or ""
            data = {}
            if message:
                data["message"] = str(message)[:5000]
            attach_fbids = []
            if media_url:
                photo = await self.publish_photo(
                    page_id, token, url=media_url, caption=caption or None,
                    published=False,
                )
                fbid = photo.get("id")
                if fbid:
                    attach_fbids.append(fbid)
            for i, fbid in enumerate(attach_fbids):
                data[f"attached_media[{i}][media_fbid]"] = fbid
        else:
            page_id = kwargs.get("asset_id")
            if page_id is None and len(args) >= 1:
                page_id = args[0]
            token = kwargs.get("token")
            if token is None and len(args) >= 2:
                token = args[1]
            message = kwargs.get("message")
            attached_media = kwargs.get("attached_media")
            link = kwargs.get("link")
            scheduled_at = kwargs.get("scheduled_at")
            data = {}
            if message:
                data["message"] = str(message)[:5000]
            if link:
                data["link"] = str(link)
            for i, fbid in enumerate(attached_media or []):
                data[f"attached_media[{i}][media_fbid]"] = fbid

        if scheduled_at is not None and scheduled_at != "":
            unix = None
            if isinstance(scheduled_at, (int, float)):
                unix = int(scheduled_at)
            else:
                sval = str(scheduled_at).strip()
                if sval.isdigit():
                    unix = int(sval)
                else:
                    from datetime import datetime as _dt
                    try:
                        dt = _dt.fromisoformat(sval.replace("Z", "+00:00"))
                        unix = int(dt.timestamp())
                    except ValueError:
                        unix = None
            if unix is not None:
                data["published"] = "false"
                data["scheduled_publish_time"] = str(unix)

        resp = await self._graph("POST", f"/{page_id}/feed", token, data=data)
        return resp.json()

    async def _publish_story(
        self, page_id: str, token: str, media_url: str | None, media_type: str | None
    ) -> dict:
        """Publish a Story on the Page (Meta's Page Stories API).

        Photo: upload the photo with published=false, then
        POST /{page}/photo_stories with its id.
        Video: POST /{page}/video_stories upload_phase=start, upload the
        hosted file to the returned rupload URL, then upload_phase=finish.
        """
        if not media_url:
            raise MetaAPIError("A story needs media_url", 400)
        if (media_type or "").lower() == "video":
            started = (
                await self._graph(
                    "POST", f"/{page_id}/video_stories", token,
                    json={"upload_phase": "start"},
                )
            ).json()
            video_id = started.get("video_id")
            upload_url = started.get("upload_url")
            if not video_id or not upload_url:
                raise MetaAPIError("Facebook video story init returned no upload URL", 502)
            async with httpx.AsyncClient(timeout=120) as http:
                uploaded = await http.post(
                    upload_url,
                    headers={
                        "Authorization": f"OAuth {token}",
                        "file_url": media_url,
                    },
                )
            if uploaded.status_code >= 400:
                raise MetaAPIError(
                    f"Facebook video story upload failed: {uploaded.text[:200]}",
                    uploaded.status_code,
                )
            finished = (
                await self._graph(
                    "POST", f"/{page_id}/video_stories", token,
                    json={"video_id": video_id, "upload_phase": "finish"},
                )
            ).json()
            return {
                "provider": "facebook",
                "id": str(finished.get("post_id") or video_id),
                "method": "story",
                "media_type": "video",
            }

        photo = await self.publish_photo(page_id, token, url=media_url, published=False)
        photo_id = photo.get("id")
        if not photo_id:
            raise MetaAPIError("Facebook photo upload returned no id", 502)
        finished = (
            await self._graph(
                "POST", f"/{page_id}/photo_stories", token,
                json={"photo_id": photo_id},
            )
        ).json()
        if not finished.get("success") and not finished.get("post_id"):
            raise MetaAPIError("Facebook did not accept the story", 502)
        return {
            "provider": "facebook",
            "id": str(finished.get("post_id") or photo_id),
            "method": "story",
            "media_type": "photo",
        }

    async def delete_post(self, token: str, post_id: str) -> dict:
        """Delete a published Facebook post.

        Returns {"deleted": True} on success. Raises MetaAPIError on failure.
        """
        if not post_id:
            raise MetaAPIError("post_id is required for delete", 400)
        resp = await self._graph("DELETE", f"/{post_id}", token)
        # Facebook returns {"success": true} on delete
        try:
            data = resp.json()
        except Exception:
            data = {"success": True}
        return {"deleted": True, "platform": "facebook", "post_id": post_id, **data}

    async def publish_photo(
        self,
        page_id: str,
        token: str,
        *,
        url: str,
        caption: str | None = None,
        published: bool = True,
    ) -> dict:
        """POST /{page}/photos. A published photo returns {id, post_id};
        an unpublished (carousel child) returns {id} only."""
        data = {"url": url, "published": "true" if published else "false"}
        if caption:
            data["caption"] = caption
        resp = await self._graph("POST", f"/{page_id}/photos", token, data=data)
        return resp.json()

    async def set_page_profile_picture(self, page_id: str, token: str, *, url: str) -> dict:
        """POST /{page}/picture — replace the Page's profile picture.

        The parameter is ``picture`` (a public URL Meta fetches), NOT
        ``url`` — Graph ignores a stray ``url`` and answers "Missing or
        invalid image file" (#324). The Page token must belong to
        someone with the MANAGE task on the Page.
        """
        resp = await self._graph("POST", f"/{page_id}/picture", token, data={"picture": url})
        return resp.json()

    async def set_page_cover_photo(self, page_id: str, token: str, *, url: str) -> dict:
        """POST /{page}/photos (unpublished) then POST /{page} with cover=<id>.

        The Page's ``cover`` field is writable only as a photo id, so the
        image is first uploaded as an unpublished photo and that id is
        then set on the Page. Updating ``cover`` needs the EDIT_PROFILE
        task and the ``business_management`` permission.
        """
        photo = await self.publish_photo(page_id, token, url=url, published=False)
        photo_id = photo.get("id")
        if not photo_id:
            raise MetaAPIError("Facebook cover photo upload returned no photo id", 502)
        resp = await self._graph("POST", f"/{page_id}", token, data={"cover": str(photo_id)})
        return {"cover_photo_id": str(photo_id), **(resp.json() or {})}

    async def reply_to_comment(self, comment_id: str, token: str, message: str) -> str:
        resp = await self._graph(
            "POST", f"/{comment_id}/comments", token, data={"message": message},
        )
        return resp.json().get("id", "")

    # ── Messenger DMs ────────────────────────────────────────
    # Same Send API as Instagram, addressed by the Page id with the
    # customer's PSID as recipient; RESPONSE keeps us inside Meta's 24h
    # window (the consumer refuses to answer outside it).
    MESSENGER_TEXT_MAX = 2000

    async def send_text_message(
        self, page_id: str, page_token: str, psid: str, text: str
    ) -> str:
        body = (text or "")[: self.MESSENGER_TEXT_MAX]
        resp = await self._graph(
            "POST", f"/{page_id}/messages", page_token,
            json={
                "recipient": {"id": psid},
                "messaging_type": "RESPONSE",
                "message": {"text": body},
            },
        )
        return resp.json().get("message_id", "")

    async def send_attachment(
        self,
        page_id: str,
        page_token: str,
        psid: str,
        attachment_type: str,
        url: str,
        caption: str | None = None,
    ) -> str:
        """Send one image or audio attachment to a PSID via the Send API.

        The URL must be publicly fetchable by Meta. Unlike Instagram, Messenger
        accepts the caption text in the same message as the attachment.
        """
        kind = attachment_type if attachment_type in ("image", "audio") else "image"
        message: dict = {
            "attachment": {"type": kind, "payload": {"url": url}},
        }
        if caption:
            message["text"] = caption[:2000]
        resp = await self._graph(
            "POST", f"/{page_id}/messages", page_token,
            json={
                "recipient": {"id": psid},
                "messaging_type": "RESPONSE",
                "message": message,
            },
        )
        return resp.json().get("message_id", "")

    async def send_typing_indicator(
        self, page_id: str, page_token: str, psid: str
    ) -> bool:
        try:
            await self._graph(
                "POST", f"/{page_id}/messages", page_token,
                json={"recipient": {"id": psid}, "sender_action": "typing_on"},
            )
            return True
        except MetaAPIError:
            return False

    async def get_contact_profile(self, page_token: str, psid: str) -> dict:
        """Best-effort name/avatar for the inbox - {} on any failure.

        Messenger users have no public username, and the User Profile API
        exposes first_name/last_name/profile_pic - not a combined "name"
        field (asking for it fails the whole read).
        """
        try:
            resp = await self._graph(
                "GET", f"/{psid}", page_token,
                params={"fields": "first_name,last_name,profile_pic"},
            )
            data = resp.json() or {}
            composed = " ".join(
                part for part in (data.get("first_name"), data.get("last_name")) if part
            )
            return {**data, "name": composed or data.get("name")}
        except MetaAPIError as e:
            # Say WHY (never the token): without a profile the inbox falls
            # back to the numeric PSID, and this line is the only clue.
            logger.info(
                "Messenger profile read refused for %s: %s", psid[-6:], str(e)[:200]
            )
            return {}

    async def set_comment_hidden(self, comment_id: str, token: str, hidden: bool) -> None:
        # Page Comment's update field is `is_hidden` (form-encoded).
        await self._graph(
            "POST", f"/{comment_id}", token,
            data={"is_hidden": "true" if hidden else "false"},
        )

    async def delete_comment(self, comment_id: str, token: str) -> None:
        await self._graph("DELETE", f"/{comment_id}", token)
