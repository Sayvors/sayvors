"""My Business Place Actions API client (Google action links).

Uses the same OAuth tokens and retry/refresh mechanics as the reviews client;
scope `business.manage` covers it. API reference:
https://developers.google.com/my-business/reference/placeactions/rest/v1
"""
from __future__ import annotations

from .google_reviews import GoogleReviewsClient, GoogleReviewsError

PLACE_ACTIONS_API = "https://mybusinessplaceactions.googleapis.com/v1"

PLACE_ACTION_TYPES = frozenset(
    {
        "APPOINTMENT",
        "ONLINE_APPOINTMENT",
        "DINING_RESERVATION",
        "FOOD_ORDERING",
        "FOOD_DELIVERY",
        "FOOD_TAKEOUT",
        "SHOP_ONLINE",
        "SOLOPRENEUR_APPOINTMENT",
    }
)


class GooglePlaceActionsClient(GoogleReviewsClient):
    """Place action links (ordering/reservation/booking) for one location."""

    @staticmethod
    def _location_name(location_id: str) -> str:
        lid = str(location_id or "").strip().split("/")[-1]
        if not lid:
            raise GoogleReviewsError("location_id is required for action links", 400)
        return f"locations/{lid}"

    @staticmethod
    def _link_name(name: str) -> str:
        value = str(name or "").strip()
        if not value.startswith("locations/") or "/placeActionLinks/" not in value:
            raise GoogleReviewsError(
                "A full locations/{location}/placeActionLinks/{id} name is required",
                400,
            )
        return value

    async def list_place_action_links(
        self,
        location_id: str,
        *,
        place_action_type: str | None = None,
        page_size: int = 100,
    ) -> list[dict]:
        parent = self._location_name(location_id)
        size = max(1, min(int(page_size or 100), 100))
        params: dict = {"pageSize": size}
        if place_action_type:
            params["filter"] = f"placeActionType={place_action_type}"
        out: list[dict] = []
        page_token: str | None = None
        for _ in range(10):
            page_params = dict(params)
            if page_token:
                page_params["pageToken"] = page_token
            resp = await self._authed_request(
                "GET", f"{PLACE_ACTIONS_API}/{parent}/placeActionLinks", params=page_params
            )
            if resp.status_code != 200:
                raise GoogleReviewsError(
                    f"list placeActionLinks failed ({resp.status_code}): "
                    f"{resp.text[:300]}",
                    resp.status_code,
                )
            data = resp.json() or {}
            out.extend(
                item
                for item in (data.get("placeActionLinks") or [])
                if isinstance(item, dict)
            )
            page_token = data.get("nextPageToken")
            if not page_token:
                break
        return out

    async def list_place_action_types(
        self,
        *,
        location_id: str | None = None,
        region_code: str | None = None,
        language_code: str = "en",
        page_size: int = 100,
    ) -> list[dict]:
        size = max(1, min(int(page_size or 100), 100))
        base: dict = {
            "pageSize": size,
            "languageCode": (language_code or "en")[:16],
        }
        if location_id:
            base["filter"] = f"location={self._location_name(location_id)}"
        elif region_code:
            base["filter"] = f"regionCode={str(region_code).strip().upper()[:2]}"
        out: list[dict] = []
        page_token: str | None = None
        for _ in range(5):
            params = dict(base)
            if page_token:
                params["pageToken"] = page_token
            resp = await self._authed_request(
                "GET", f"{PLACE_ACTIONS_API}/placeActionTypeMetadata", params=params
            )
            if resp.status_code != 200:
                raise GoogleReviewsError(
                    f"list placeActionTypeMetadata failed ({resp.status_code}): "
                    f"{resp.text[:300]}",
                    resp.status_code,
                )
            data = resp.json() or {}
            out.extend(
                item
                for item in (data.get("placeActionTypeMetadata") or [])
                if isinstance(item, dict)
            )
            page_token = data.get("nextPageToken")
            if not page_token:
                break
        return out

    async def create_place_action_link(
        self,
        location_id: str,
        *,
        uri: str,
        place_action_type: str,
        is_preferred: bool | None = None,
    ) -> dict:
        parent = self._location_name(location_id)
        body: dict = {
            "uri": str(uri).strip(),
            "placeActionType": str(place_action_type).strip().upper(),
        }
        if is_preferred is not None:
            body["isPreferred"] = bool(is_preferred)
        resp = await self._authed_request(
            "POST", f"{PLACE_ACTIONS_API}/{parent}/placeActionLinks", json=body
        )
        if resp.status_code not in (200, 201):
            raise GoogleReviewsError(
                f"create placeActionLink failed ({resp.status_code}): "
                f"{resp.text[:500]}",
                resp.status_code,
            )
        data = resp.json()
        return data if isinstance(data, dict) else {}

    async def update_place_action_link(
        self,
        name: str,
        *,
        uri: str | None = None,
        place_action_type: str | None = None,
        is_preferred: bool | None = None,
        is_disabled: bool | None = None,
    ) -> dict:
        link_name = self._link_name(name)
        body: dict = {"name": link_name}
        mask: list[str] = []
        if uri is not None:
            body["uri"] = str(uri).strip()
            mask.append("uri")
        if place_action_type is not None:
            body["placeActionType"] = str(place_action_type).strip().upper()
            mask.append("placeActionType")
        if is_preferred is not None:
            body["isPreferred"] = bool(is_preferred)
            mask.append("isPreferred")
        if is_disabled is not None:
            body["isDisabled"] = bool(is_disabled)
            mask.append("isDisabled")
        if not mask:
            raise GoogleReviewsError("No action-link fields to update", 400)
        from urllib.parse import urlencode

        qs = urlencode({"updateMask": ",".join(mask)})
        resp = await self._authed_request(
            "PATCH", f"{PLACE_ACTIONS_API}/{link_name}?{qs}", json=body
        )
        if resp.status_code not in (200, 201):
            raise GoogleReviewsError(
                f"update placeActionLink failed ({resp.status_code}): "
                f"{resp.text[:500]}",
                resp.status_code,
            )
        data = resp.json()
        return data if isinstance(data, dict) else {}

    async def delete_place_action_link(self, name: str) -> None:
        link_name = self._link_name(name)
        resp = await self._authed_request("DELETE", f"{PLACE_ACTIONS_API}/{link_name}")
        if resp.status_code not in (200, 204):
            raise GoogleReviewsError(
                f"delete placeActionLink failed ({resp.status_code}): "
                f"{resp.text[:300]}",
                resp.status_code,
            )


async def open_client(db, channel) -> GooglePlaceActionsClient:
    """Build a place-actions client with the channel's OAuth tokens.

    Refreshed access tokens are persisted back on the channel, mirroring the
    existing Google clients.
    """
    from .service import decrypt_token, encrypt_token

    access = decrypt_token(channel.access_token) if channel.access_token else None
    refresh = decrypt_token(channel.refresh_token) if channel.refresh_token else None
    if not access and not refresh:
        raise GoogleReviewsError(
            "Google account is not connected; reconnect Google first.", 401
        )
    client = GooglePlaceActionsClient(access or "", refresh)
    client.set_known_expiry(channel.token_expires_at)

    async def _persist(token: str, expires_at) -> None:
        channel.access_token = encrypt_token(token)
        channel.token_expires_at = expires_at
        db.add(channel)
        await db.commit()

    client.set_token_persister(_persist)
    return client
