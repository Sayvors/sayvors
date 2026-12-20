"""Shared MCP credential prefixes, scopes and tool policy constants."""

from __future__ import annotations

from typing import Any, Iterable, Sequence

READ_SCOPE = "sayvors:read"
DRAFT_SCOPE = "sayvors:draft"
WRITE_SCOPE = "sayvors:write"
PUBLISH_SCOPE = "sayvors:publish"

# Canonical order, least -> most privilege. Read is the default; discovery
# now advertises all four scopes because each has registered tools/request
# surfaces (DCR default still read-only so clients opt in explicitly).
READ_SCOPES = (READ_SCOPE,)
SUPPORTED_SCOPES = (READ_SCOPE, DRAFT_SCOPE, WRITE_SCOPE, PUBLISH_SCOPE)
ADVERTISED_SCOPES = (READ_SCOPE, DRAFT_SCOPE, WRITE_SCOPE, PUBLISH_SCOPE)
DEFAULT_SCOPES = READ_SCOPES

PAT_PREFIX = "svm_"
ACCESS_TOKEN_PREFIX = "svo_at_"
REFRESH_TOKEN_PREFIX = "svo_rt_"
CODE_PREFIX = "svo_ac_"


def parse_scope_string(raw: str | None) -> tuple[str, ...]:
    """Parse a stored/requested space-separated scope string.

    Unknown tokens are ignored rather than widening access (stored rows may
    carry a scope from a newer/older deployment); an empty result falls back
    to read-only so an existing credential never loses a safe baseline.
    """
    tokens = {token for token in (raw or "").split() if token}
    scopes = tuple(scope for scope in SUPPORTED_SCOPES if scope in tokens)
    return scopes or DEFAULT_SCOPES


def validate_scope_string(
    raw: str | None, *, default: Iterable[str] = DEFAULT_SCOPES
) -> tuple[str, ...]:
    """Validate a requested scope string; raise ValueError on unknown scopes.

    Empty/missing requests fall back to ``default`` (read-only by default).
    The returned tuple is deduped in canonical privilege order.
    """
    tokens = [token for token in (raw or "").split() if token]
    default_tuple = tuple(default)
    if not tokens:
        return default_tuple
    unknown = sorted({token for token in tokens if token not in SUPPORTED_SCOPES})
    if unknown:
        raise ValueError(f"Unsupported scope(s): {', '.join(unknown)}")
    requested = set(tokens)
    return tuple(scope for scope in SUPPORTED_SCOPES if scope in requested)


def validate_scope_list(scopes: Iterable[str] | None) -> tuple[str, ...]:
    """Validate a requested list of scopes (PAT token creation)."""
    if scopes is None:
        return DEFAULT_SCOPES
    return validate_scope_string(" ".join(str(scope) for scope in scopes))


def join_scopes(scopes: Iterable[str]) -> str:
    """Store scopes in canonical order as one space-separated string."""
    requested = set(scopes)
    ordered = tuple(scope for scope in SUPPORTED_SCOPES if scope in requested)
    return " ".join(ordered or DEFAULT_SCOPES)


MAX_SCOPED_CHANNELS = 100
MAX_CHANNEL_ID_LENGTH = 64


def parse_channel_scope_request(raw: Any) -> list[str] | None:
    """Strict validation for a requested scope. None/[] => unrestricted.

    None/empty means "all locations" to keep existing token behaviour; any
    non-empty list is stored sorted and used as an explicit restriction.
    """
    if raw is None:
        return None
    if not isinstance(raw, (list, tuple, set)):
        raise ValueError("channel_scope must be a list of channel ids.")
    cleaned: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            raise ValueError("channel_scope entries must be strings.")
        value = item.strip()
        if not value:
            continue
        if len(value) > MAX_CHANNEL_ID_LENGTH:
            raise ValueError("channel_scope contains an invalid channel id.")
        cleaned.add(value)
    if len(cleaned) > MAX_SCOPED_CHANNELS:
        raise ValueError(
            f"channel_scope may contain at most {MAX_SCOPED_CHANNELS} channels."
        )
    return sorted(cleaned) or None


def parse_auth_channel_scope(raw: Any) -> frozenset[str] | None:
    """Read a stored channel_scope for auth. Fail closed on corrupt values.

    None means unrestricted (legacy credentials). Anything else is a
    restriction; malformed stored data becomes an empty set so the credential
    is denied rather than accidentally widened to the whole workspace.
    """
    if raw is None:
        return None
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return frozenset()
    return frozenset(
        str(item).strip()
        for item in raw
        if isinstance(item, str) and item.strip()
    )
