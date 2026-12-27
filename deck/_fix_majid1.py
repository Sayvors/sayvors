"""Majid's 3 data points: Guard last_error, tickets SLA mix, Google review reply approval."""
import asyncio, json, sys, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

TENANT = "20d0ffa3-667c-4b9a-bd12-866d5d4194bd"
AR_REVIEWER = "نورة العتيبي"
AR_TITLE = "نشر الرد على تقييم 1★ في Saffron & Co. — Al Nakheel"


async def main():
    from app.database import async_session
    from app.modules.channels.models import Channel, ReviewReply
    from app.modules.tickets import service as tickets_service
    from app.modules.tickets.models import Ticket
    from app.modules.guard.models import GuardState
    from app.modules.mcp_server import approvals as mcp_approvals
    from app.modules.mcp_server.models import McpApprovalEvent, McpApprovalRequest
    from sqlalchemy import select, delete, text

    now = datetime.now(timezone.utc)

    async with async_session() as db:
        # ── 1. Guard states: clear the stale 'account not connected' error ──
        states = (await db.execute(
            select(GuardState).where(GuardState.tenant_id == TENANT)
        )).scalars().all()
        for st in states:
            st.last_error = None
            st.consecutive_failures = 0
            st.last_checked_at = now - timedelta(hours=2)
            st.next_check_at = now + timedelta(hours=10)
        print("guard states cleared:", len(states))

        # ── 2. Tickets: one overdue + one within SLA ──────────────────────
        await db.execute(delete(Ticket).where(Ticket.tenant_id == TENANT))
        # overdue (critical, 60m SLA, opened 8h ago)
        t1 = await tickets_service.open_ticket(
            db, TENANT, source="review", source_ref="deck-demo-ticket-overdue",
            subject="Wrong order twice + no phone answer",
            body="Very disappointed. My order was wrong twice and nobody answered the phone. Won't order again.",
            severity="critical",
        )
        t1.created_at = now - timedelta(hours=8)
        t1.sla_due_at = t1.created_at + timedelta(minutes=60)
        # on time (high, 4h SLA, opened 40m ago -> still 3h20m left)
        t2 = await tickets_service.open_ticket(
            db, TENANT, source="review", source_ref="deck-demo-ticket-ontime",
            subject="Dirty table and cold fries",
            body="Dirty table and cold fries. Asked for ketchup twice.",
            severity="high",
        )
        t2.created_at = now - timedelta(minutes=40)
        t2.sla_due_at = t2.created_at + timedelta(minutes=240)
        print("tickets reseeded: 1 overdue, 1 within SLA")

        # ── 3. Approval: replace the WhatsApp DM request with a Google
        #       review reply request for the pending Arabic 1★ reply ─────
        old = (await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == TENANT,
                McpApprovalRequest.idempotency_key == "deck-demo-approval-1",
            )
        )).scalar_one_or_none()
        if old is not None:
            await db.execute(delete(McpApprovalEvent).where(McpApprovalEvent.request_id == old.id))
            await db.execute(delete(McpApprovalRequest).where(McpApprovalRequest.id == old.id))
            print("removed old dm_reply approval")

        existing = (await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == TENANT,
                McpApprovalRequest.idempotency_key == "deck-demo-approval-review-1",
            )
        )).scalar_one_or_none()
        if existing is None:
            row = (await db.execute(text(
                "select rr.id, rr.reply_text, rr.reviewer_name, ch.id, ch.display_name "
                "from review_replies rr join channels ch on ch.id = rr.channel_id "
                "where ch.user_id = :t and rr.status = 'pending_approval' and rr.reviewer_name = :n "
                "order by rr.created_at desc limit 1"
            ), {"t": TENANT, "n": AR_REVIEWER})).first()
            if row is None:
                print("ERROR: Arabic pending reply not found")
            else:
                reply_id, reply_text, reviewer, channel_id, channel_name = row
                target = {"channel_id": channel_id, "reply_id": reply_id}
                payload = {
                    "title": AR_TITLE,
                    "text": (reply_text or "")[:500],
                    "citations": [
                        f"معرّف الرد: {reply_id} · المراجعة: {reviewer} 1★",
                        f"الموقع: {channel_name} · المراجع: {reviewer}",
                    ],
                    "warnings": [
                        "النشر يرسل الرد علناً إلى Google؛ والموافقة تعيد التحقق من أن الرد ما زال بانتظار الموافقة.",
                        "لا يُنشر شيء حتى توافق في Sayvors.",
                    ],
                }
                db.add(McpApprovalRequest(
                    id=str(uuid.uuid4()),
                    tenant_id=TENANT,
                    kind="review_reply_publish",
                    target=target,
                    payload_encrypted=mcp_approvals.encode_payload(payload),
                    status="pending",
                    scope_required=mcp_approvals.PUBLISH_SCOPE,
                    idempotency_key="deck-demo-approval-review-1",
                    execution_kind="review_reply_publish",
                    created_by_kind="mcp",
                    created_by_client_id="muse",
                ))
                print("review_reply_publish approval seeded for", reviewer)
        await db.commit()
    print("majid1 fixes done")


if __name__ == "__main__":
    asyncio.run(main())
