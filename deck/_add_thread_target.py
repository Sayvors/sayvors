import asyncio, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

async def main():
    from app.database import async_session
    from app.modules.users.models import User
    from app.modules.channels.models import Channel, ChannelThread
    from app.modules.mcp_server.models import McpApprovalRequest
    from app.modules.mcp_server import approvals as mcp_approvals
    from sqlalchemy import select

    async with async_session() as db:
        u = (await db.execute(select(User).where(User.email == "deck.demo@sayvors.com"))).scalar_one()
        wa = (await db.execute(
            select(Channel).where(Channel.user_id == u.id, Channel.platform == "whatsapp")
        )).scalars().first()
        th = (await db.execute(
            select(ChannelThread).where(ChannelThread.channel_id == wa.id).limit(1)
        )).scalars().first()
        row = (await db.execute(
            select(McpApprovalRequest).where(
                McpApprovalRequest.tenant_id == u.id,
                McpApprovalRequest.idempotency_key == "deck-demo-approval-1",
            )
        )).scalar_one_or_none()
        if row is not None and th is not None:
            row.target = {"channel_id": wa.id, "thread_id": th.id}
            await db.commit()
            print("updated target with thread_id", th.id)
        else:
            print("nothing to update (row or thread missing)")

asyncio.run(main())
