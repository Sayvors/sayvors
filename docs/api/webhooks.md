# Webhooks

## Overview

Webhooks allow external platforms (Google, Facebook, Instagram, etc.) to send real-time events to the Sayvors API.

## Webhook Endpoint

```
POST /api/v1/channels/webhook/{platform}
```

### Supported Platforms

| Platform | Header | Signature Algorithm |
|----------|--------|---------------------|
| Facebook | `x-hub-signature-256` | HMAC-SHA256 |
| Instagram | `x-hub-signature-256` | HMAC-SHA256 |
| X (Twitter) | `X-Twitter-Webhooks-Signature-OAuth2` (legacy: `X-Twitter-Webhooks-Signature`) | HMAC-SHA256, base64 |
| Telegram | `x-telegram-bot-api-secret-token` | Secret token |
| WhatsApp | `x-hub-signature-256` | HMAC-SHA256 |
| LinkedIn | `x-linkedin-signature` | HMAC-SHA256 |

## Signature Verification

### Process

1. Platform sends webhook with signature header
2. API looks up active channel for platform
3. Retrieves channel's `webhook_secret`
4. Verifies signature matches payload
5. Rejects with 403 if verification fails

### Configuration

Each channel must have a `webhook_secret` configured:

```python
# When creating channel
channel = Channel(
    platform="facebook",
    webhook_secret="your-webhook-secret-here",
    ...
)
```

### Verification Code (Reference)

```python
async def verify_webhook_signature(platform: str, body: bytes, signature: str, channel: Channel) -> bool:
    secret = channel.webhook_secret
    if not secret:
        return False
    
    if platform in ["facebook", "instagram", "whatsapp"]:
        # HMAC-SHA256
        expected = "sha256=" + hmac.new(
            secret.encode(), body, hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(expected, signature)
    
    elif platform == "x":
        # X signs with the app-wide OAuth 2.0 client secret and sends a
        # BASE64 digest (not hex). Prefer the OAuth2 header; the legacy
        # OAuth 1.0a header is accepted during migration.
        expected = "sha256=" + base64.b64encode(
            hmac.new(secret.encode(), body, hashlib.sha256).digest()
        ).decode()
        return hmac.compare_digest(expected, signature)
    
    elif platform == "telegram":
        # Simple token comparison
        return hmac.compare_digest(secret, signature)
    
    elif platform == "linkedin":
        # LinkedIn uses HMAC-SHA256
        expected = hmac.new(
            secret.encode(), body, hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(expected, signature)
    
    return False
```

## Payload Limits

- **Max body size**: 1 MB (1,000,000 bytes)
- **Content-Length** header checked first
- Actual body size verified after reading
- Returns **413 Payload Too Large** if exceeded

## Response Requirements

### Success
- Return **2xx** within **10 seconds**
- Body: `{"status": "ok"}` (any valid JSON)

### Failure
- **4xx/5xx** = retry with exponential backoff
- **Timeout** = retry

### Retry Policy (Platform Dependent)

| Platform | Retries | Backoff |
|----------|---------|---------|
| Facebook/Instagram | Multiple | Exponential |
| X (Twitter) | Multiple | Exponential |
| Telegram | Multiple | Fixed |
| WhatsApp | Multiple | Exponential |
| LinkedIn | Multiple | Exponential |

## Event Types

### Google Reviews (via Channels)

Received via `POST /api/v1/channels/webhook/google_reviews` (OAuth notifications)

```json
{
  "notificationType": "REVIEW",
  "review": {
    "name": "accounts/123/locations/456/reviews/789",
    "reviewId": "789",
    "reviewer": {
      "profilePhotoUrl": "https://...",
      "displayName": "John Doe",
      "isAnonymous": false
    },
    "starRating": "FIVE",
    "comment": "Great service!",
    "createTime": "2024-01-15T10:30:00Z",
    "updateTime": "2024-01-15T10:30:00Z"
  }
}
```

### Facebook/Instagram

```json
{
  "object": "page",
  "entry": [
    {
      "id": "PAGE_ID",
      "time": 1705315800,
      "changes": [
        {
          "field": "reviews",
          "value": {
            "review_id": "123",
            "rating": 5,
            "review_text": "Amazing!",
            "reviewer_name": "Jane Smith",
            "created_time": 1705315800
          }
        }
      ]
    }
  ]
}
```

### X (Twitter)

X delivers events through the X Activity API (XAA) as JSON envelopes. The
`event_uuid` is X's delivery id and is stored uniquely, because X retries and
can deliver duplicates:

```json
{
  "data": {
    "event_uuid": "2080761390344937796",
    "created_at": "2026-12-08T19:17:36.304Z",
    "filter": { "user_id": "1111111111111111111" },
    "event_type": "dm.received",
    "tag": "sayvors:dm.received",
    "payload": {
      "direct_message_events": [
        {
          "type": "message_create",
          "id": "2080765901528535096",
          "created_timestamp": "1784928224372",
          "message_create": {
            "target": { "recipient_id": "1111111111111111111" },
            "sender_id": "2222222222222222222",
            "message_data": { "text": "hello!" }
          }
        }
      ],
      "users": {
        "2222222222222222222": { "data": { "name": "Other", "username": "other" } }
      }
    }
  }
}
```

Encrypted X Chat arrives as a different event (`chat.received`) and is not
covered by the DM integration; see `docs/security/x-integration.md`.

## Registering Webhooks

### Google Business Profile

1. Connect channel via OAuth (`/api/v1/channels/google/connect`)
2. Google sends notifications to registered webhook URL
3. Webhook URL: `https://api.sayvors.com/api/v1/channels/webhook/google_reviews`

### Facebook/Instagram

1. Create Facebook App
2. Add Webhooks product
3. Subscribe to `page` fields: `reviews`, `messages`
4. Callback URL: `https://api.sayvors.com/api/v1/channels/webhook/facebook`
5. Verify token: Set in channel `webhook_secret`

### X (Twitter)

1. The X app (Developer Console → the app inside the Project) has a public
   HTTPS webhook URL with no port; `X_CLIENT_ID` / `X_CLIENT_SECRET` are
   configured.
2. Register the webhook (it triggers X's CRC against
   `/api/v1/channels/x/webhooks`, which answers with the client-secret HMAC):

   ```bash
   # from services/api
   python ../../scripts/x_register_webhook.py
   ```

3. Put the printed id in `X_WEBHOOK_ID` and restart the API. Connecting an X
   account then creates the Activity subscriptions with the channel's user
   token: `dm.received`, `post.mention.create`, `post.reply.create`, plus
   five `profile.update.*` subtypes (picture, banner, screenname, handle,
   bio) that keep the hub profile current without polling. Accounts
   connected before a new event type shipped gain it on reconnect. See
   `docs/security/x-integration.md` for the full flow, caps and operations.

### Telegram

1. Create bot via @BotFather
2. Set webhook: `https://api.telegram.org/bot<token>/setWebhook`
3. URL: `https://api.sayvors.com/api/v1/channels/webhook/telegram`
4. Secret token: Set in channel `webhook_secret`

### WhatsApp (via Meta)

1. Facebook Business Manager
2. WhatsApp Business API
3. Configure webhook in app dashboard
4. Callback URL: `https://api.sayvors.com/api/v1/channels/webhook/whatsapp`
5. Verify token: Set in channel `webhook_secret`

## Testing Webhooks

### Local Development (ngrok)

```bash
# Start ngrok
ngrok http 8000

# Use ngrok URL for webhook registration
# e.g., https://abc123.ngrok.io/api/v1/channels/webhook/facebook
```

### Manual Testing (cURL)

```bash
# Facebook-style webhook
curl -X POST http://localhost:8000/api/v1/channels/webhook/facebook \
  -H "Content-Type: application/json" \
  -H "x-hub-signature-256: sha256=..." \
  -d '{"object":"page","entry":[{"id":"123","time":1705315800,"changes":[{"field":"reviews","value":{"review_id":"456","rating":5,"review_text":"Test","reviewer_name":"Test User","created_time":1705315800}}]}]'
```

### Generate Test Signature

```python
import base64
import hashlib
import hmac

secret = "your-webhook-secret"
payload = b'{"test": "data"}'

# Meta / Google style: hex digest
print("sha256=" + hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest())
# X style: base64 digest
print("sha256=" + base64.b64encode(
    hmac.new(secret.encode(), payload, hashlib.sha256).digest()
).decode())
```

## Security Best Practices

1. **Always verify signatures** - Never process unverified webhooks
2. **Use HTTPS** - Webhook URLs must be HTTPS in production
3. **Rotate secrets** - Periodically update `webhook_secret`
4. **Validate payload structure** - Check required fields before processing
5. **Idempotency** - Handle duplicate deliveries (use event IDs)
6. **Rate limit webhooks** - Per-platform limits configured
7. **Log all webhooks** - For debugging and audit trail

## Monitoring

### Key Metrics

- Webhook received count (per platform)
- Signature verification failures
- Processing latency
- Error rates
- Retry counts

### Alerting

- Alert on > 1% signature failures
- Alert on processing latency > 5s
- Alert on webhook endpoint returning 5xx

## Troubleshooting

### Common Issues

| Issue | Cause | Solution |
|-------|-------|----------|
| 403 Invalid Signature | Wrong secret | Verify `webhook_secret` matches platform config |
| 413 Payload Too Large | Body > 1MB | Platform sending oversized payload |
| 404 Channel Not Found | No active channel | Ensure channel connected and active |
| Timeout | Processing > 10s | Move heavy processing to background worker |

### Debugging

```python
# Enable webhook debug logging
import logging
logging.getLogger("app.modules.channels.router").setLevel(logging.DEBUG)
```

Check logs for:
- `Webhook signature verification failed for platform=X`
- `Webhook received for platform=X with no active channel`
- `Payload too large`