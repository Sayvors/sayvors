"""Majid round 2: English approval payload + brand_protection entitlement."""
import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

TENANT = "20d0ffa3-667c-4b9a-bd12-866d5d4194bd"
AR_REVIEWER = "نورة العتيبي"


async def main():
    from app.database import async_session
    from app.modules.mcp_server import approvals as mcp_approvals
    from app.modules.mcp_server.models import McpApprovalRequest
    from app.modules.billing.models import TenantSubscription
    from sqlalchemy import select

    async with async_session() as db:
        # 1) Approval payload -> English title + warnings (same as tool output)
        rows = (await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == TENANT,
                McpApprovalRequest.kind == "review_reply_publish",
                McpApprovalRequest.status == "pending",
            )
        )).scalars().all()
        for row in rows:
            payload = mcp_approvals.decode_payload(row.payload_encrypted)
            payload["title"] = "Publish reply to 1★ review at Saffron & Co. — Al Nakheel"
            payload["warnings"] = [
                "Publishing sends the public reply to Google; approval re-checks that the reply is still pending.",
                "Nothing is posted until you approve in Sayvors.",
            ]
            payload["citations"] = [
                f"Reply id: {row.target.get('reply_id')} · Reviewer: {AR_REVIEWER} (1★)",
                "Location: Saffron & Co. — Al Nakheel",
            ]
            row.payload_encrypted = mcp_approvals.encode_payload(payload)
            print("updated payload for", row.id)

        # 2) Demo plan override -> brand_protection too (so the Guard tab shows)
        sub = (await db.execute(
            select(TenantSubscription).where(TenantSubscription.tenant_id == TENANT)
        )).scalar_one()
        fo = dict(sub.features_override or {})
        fo["guard"] = True
        fo["brand_protection"] = True
        sub.features_override = fo
        print("features_override:", sub.features_override)
        await db.commit()
    print("done")

asyncio.run(main())
