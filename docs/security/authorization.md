# Authorization

## Access Control Model

### Resource-Based Access Control

Sayvors uses **resource-based authorization** where every API endpoint validates:
1. **Authentication** - Valid access token
2. **Ownership** - User owns the resource
3. **Scope** - Token has required permissions (future)

### Ownership Validation Pattern

```python
# Standard pattern in all routers
@router.get("/{resource_id}")
async def get_resource(
    resource_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    resource = await service.get_resource(db, user.id, resource_id)
    if not resource:
        raise HTTPException(404, "Resource not found")
    return resource
```

Service layer enforces ownership:

```python
async def get_resource(db: AsyncSession, user_id: str, resource_id: str):
    # Query with user_id filter - never trust client-provided user_id
    result = await db.execute(
        select(Resource).where(
            Resource.id == resource_id,
            Resource.user_id == user_id  # Ownership check
        )
    )
    return result.scalar_one_or_none()
```

## Resource Types & Permissions

### User Resources

| Resource | Owner Field | Access Pattern |
|----------|-------------|----------------|
| User Profile | `id` | Self only (`/auth/me`) |
| Sessions | `user_id` | Self only (`/auth/sessions`) |
| Locations | `user_id` (via Channel) | List/Get/Update own |
| Posts | `user_id` | CRUD own |
| Channels | `user_id` | CRUD own |
| Databanks | `user_id` | CRUD own |
| Conversations | `user_id` | CRUD own |
| Analytics | `user_id` (or demo) | Read own |

### Cross-Resource Access

#### Channels → Reviews/Replies
```python
# Channel ownership verified first
async def _get_owned_channel(channel_id: str, user: User, db: AsyncSession) -> Channel:
    channel = await get_channel(channel_id, user, db)
    if not channel or channel.user_id != user.id:
        raise HTTPException(404, "Channel not found")
    return channel

# Then review operations scoped to channel
@router.get("/{channel_id}/reviews")
async def list_reviews(
    channel_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    channel = await _get_owned_channel(channel_id, user, db)
    # Query reviews for THIS channel only
```

#### Locations → Posts
```python
# Posts require listing_id which maps to user's location
@router.post("/")
async def create_post(
    body: PostCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Service validates user owns the listing_id
    result = await service.create_post(db, user.id, body.model_dump())
```

## Admin Authorization

### Admin Role

The admin plane is **separate from the tenant user plane**. Admin sessions are
minted by the admin login and carry the claim `type: "admin"`; the operator
identity is a `PlatformOperator` row (username, password hash, role, active
flag), not a `User.is_admin` flag:

```python
# modules/admin/models.py
class PlatformOperator(Base):
    ...
    id: Mapped[str]
    username: Mapped[str]
    password_hash: Mapped[str]
    role: Mapped[str]          # e.g. superadmin
    is_active: Mapped[bool]
```

`require_admin` (`core/deps.py`) accepts only admin-typed JWTs, re-loads the
operator row on every request (a removed/disabled operator loses access
immediately), checks the Redis blacklist, and requires `X-Requested-With` for
cookie-authenticated calls. `require_superadmin` additionally gates operator
management. See `docs/security/admin-operator-access.md`.

### Admin Endpoints

```python
async def require_admin(request: Request, db=Depends(get_db)) -> dict:
    # 401 without an admin-typed token (Authorization header or httpOnly cookie)
    # 403 if type != "admin", or cookie auth without X-Requested-With
    # 401 if the PlatformOperator row is missing/inactive or the token is revoked
    return {"admin": True, "operator_id": op_row.id, "username": op_row.username, "role": op_row.role}

@router.get("/admin/users")
async def list_all_users(admin: dict = Depends(require_admin), ...):
    # No user_id filter - admin sees all
```

### Admin Capabilities
- View all users
- Manage operators (superadmin only)
- System health/metrics
- Configuration management
- Admin audit log (`admin_audit_logs`)

## Channel-Level Permissions

### Platform-Specific Scopes

| Platform | Permissions Granted |
|----------|---------------------|
| Google Reviews | Read reviews, reply, manage location, insights |
| Facebook | Read messages, send messages, manage page |
| Instagram | Read comments, reply, manage account |
| X (Twitter) | Read tweets, send DMs, manage account |
| WhatsApp | Send messages, manage templates |
| Telegram | Send messages, manage bot |
| LinkedIn | Read messages, send messages |

### Token Storage & Scope

```python
class Channel(Base):
    ...
    access_token: Mapped[str] = mapped_column(encrypted=True)
    refresh_token: Mapped[str | None] = mapped_column(encrypted=True)
    token_expires_at: Mapped[datetime | None]
    scopes: Mapped[str] = mapped_column(default="")  # Space-separated
    webhook_secret: Mapped[str | None]
    metadata_json: Mapped[str]  # Platform-specific data
```

### Token Encryption

Channel tokens, message content, contact phones and webhook secrets are
encrypted at rest with **Fernet** (`cryptography`): AES-128-CBC for
confidentiality plus HMAC-SHA256 for integrity, with a random IV per value.
The key is SHA-256(`CHANNEL_ENCRYPTION_KEY`) (falling back to `JWT_SECRET` only
when no dedicated key is set, with a startup warning). `core/crypto.py`:

```python
@functools.lru_cache(maxsize=1)
def get_fernet():
    key = hashlib.sha256(settings.CHANNEL_ENCRYPTION_KEY.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))

def encrypt_secret(value: str) -> str:
    return get_fernet().encrypt(value.encode()).decode()

def decrypt_secret(encrypted: str) -> str:
    return get_fernet().decrypt(encrypted.encode()).decode()
```

Decryption tries the primary key first and falls back to the legacy
JWT-derived key so pre-rotation rows stay readable.

## Demo Mode Authorization

### Behavior

When `DEMO_MODE=true`:
- Analytics endpoints return demo user's data regardless of authenticated user
- Used for presentations/test-drives
- **Does not affect** write operations or sensitive data

```python
def _resolve_uid(db: AsyncSession, user) -> str:
    if settings.DEMO_MODE:
        return DEMO_USER_ID_FALLBACK  # Static demo user
    return user.id

@router.get("/overview")
async def get_overview(user: User = Depends(get_current_user), ...):
    uid = _resolve_uid(db, user)  # Demo mode override
    return await service.get_overview(db, uid, ...)
```

## Team RBAC (implemented)

The "future" plan below happened; this is the real model
(`app/modules/team/`).

- **Permissions** are `{area}.{action}` from one catalog
  (`team/permissions.py`: inbox, channels, reviews, posts, analytics,
  benchmark, media, ai, locations, databank, notifications, team, billing,
  settings). Roles are tenant-managed rows; the owner always has everything.
- **Seeded role templates**: `Admin` (everything but billing and team
  management), `Agent` (daily inbox/review/channel work), `Viewer` (read),
  and **`Branch Manager`** - an Agent's daily powers plus post drafting and
  settings read, without team or billing control. Templates are seeded
  idempotently on boot and an admin edit is never overwritten.
- **Per-channel access** is the branch scoping: each member has optional
  per-channel levels (`none` / `view` / `edit`). A stored `none` is a real
  denial; a channel left alone follows the role's `channels.view/edit`
  default. `TenantContext.channel_level()` / `visible_channel_ids()` enforce
  it everywhere, and a denied channel is a 404, never a 403 (no existence
  leak). `test_team_rbac.py` proves a Branch Manager with one branch sees
  only it.
- Permissions are read from the database on every request (no claims in the
  JWT), so a role change applies immediately.
- Destructive inbox actions (permanently deleting a conversation thread,
  removing a message) require `inbox.reply` plus edit access to the channel
  (`can_edit_channel`); a read-only Viewer with `inbox.view` cannot wipe a
  thread. Deleting a thread also cancels pending lead follow-ups for that
  contact.

## Historical: the original RBAC sketch

Kept for context; superseded by the section above.

| Role | Description |
|------|-------------|
| `owner` | Full access to organization resources |
| `admin` | Manage team, settings, billing |
| `manager` | Manage locations, posts, replies |
| `analyst` | Read analytics, export reports |
| `responder` | Reply to reviews/messages only |

## Authorization Testing

### Test Cases

```python
async def test_user_cannot_access_other_user_location(client, user1, user2, location1):
    # User1 creates location
    # User2 tries to access
    response = await client.get(
        f"/api/v1/locations/{location1.id}",
        headers=auth_headers(user2)
    )
    assert response.status_code == 404  # Not found (not 403 to avoid enumeration)

async def test_user_cannot_delete_other_user_post(client, user1, user2, post1):
    response = await client.delete(
        f"/api/v1/posts/{post1.id}",
        headers=auth_headers(user2)
    )
    assert response.status_code == 404

async def test_admin_can_access_all_users(admin_client):
    response = await admin_client.get("/api/v1/admin/users")
    assert response.status_code == 200
    assert len(response.json()) > 1

async def test_channel_isolation(client, user1, user2, channel1):
    # User2 cannot access user1's channel reviews
    response = await client.get(
        f"/api/v1/channels/{channel1.id}/reviews",
        headers=auth_headers(user2)
    )
    assert response.status_code == 404
```

## Authorization Checklist

- [ ] All GET endpoints filter by `user_id`
- [ ] All PUT/PATCH/DELETE endpoints verify ownership
- [ ] Channel operations verify channel ownership first
- [ ] Location operations verify location ownership
- [ ] Post operations verify listing ownership
- [ ] Analytics respects demo mode but not for writes
- [ ] Admin endpoints require `is_admin` flag
- [ ] No direct object references without ownership check
- [ ] Error messages don't leak resource existence (404 vs 403)
- [ ] Token scopes validated for external API calls