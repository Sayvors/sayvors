"""Worker entrypoint: `python -m app.workers`.

Runs every queue/poll workload OUTSIDE the HTTP process — the WhatsApp
AI reply pipeline (webhook events -> LLM -> Cloud API send), the Google
Reviews auto-reply worker, the scheduled post publisher, the analytics
Kafka consumer + performance sync, and the outbox drainer. These are the
same loops the API's lifespan used to run inline; isolating them
guarantees dashboard traffic can never delay a message reply, and the
worker scales independently of the API.

The api service sets RUN_BACKGROUND_WORKERS=false in the worker
deployment (docker-compose worker service). Locally the flag defaults
true so a single uvicorn process stays self-sufficient.
"""
import asyncio
import logging
import signal

from ..config import settings
from ..database import engine
from ..modules.kafka.client import close_kafka, get_kafka_producer
from ..modules.outbox.worker import OutboxWorker
from ..modules.redis.client import close_redis, get_redis, mark_redis_unavailable

logger = logging.getLogger("app.worker")


async def _warmup() -> None:
    """Same readiness steps as the API lifespan — the worker is not a
    second-class deployable and needs the DB pool, LLM provider keys
    (the AI reply pipeline resolves models at generation time), Redis and
    Kafka before its loops start. Every step degrades gracefully."""
    import sqlalchemy as sa

    try:
        async with engine.connect() as conn:
            await conn.execute(sa.text("SELECT 1"))
        logger.info("Database pool warmed up")
    except Exception as e:
        logger.error("Database pool warmup failed: %s", e)

    try:
        from ..modules.llm.providers.registry import refresh_provider_keys

        n = await refresh_provider_keys()
        logger.info("LLM provider keys loaded from DB: %d", n)
    except Exception as e:
        logger.warning("LLM provider key refresh failed — generation stays unavailable until it succeeds: %s", e)

    try:
        redis = await get_redis()
        await redis.ping()
        logger.info("Redis connected")
    except Exception:
        mark_redis_unavailable()

    try:
        await get_kafka_producer()
        logger.info("Kafka connected")
    except Exception:
        from ..modules.kafka.client import mark_kafka_unavailable

        mark_kafka_unavailable()


async def _amain() -> None:
    # Same log shape as the API process, so one log query covers both.
    from ..observability import configure_logging, init_observability

    configure_logging("worker")

    # Same warning as the API: local doc files are invisible to another
    # worker replica/container, which breaks the crawl → ingest pipeline.
    from ..core.storage import docs_configured

    if not docs_configured():
        logging.getLogger(__name__).warning(
            "GCS_PRIVATE_BUCKET is not set — documents use LOCAL disk; "
            "crawled markdown may be unreadable by the ingest worker"
        )

    # The worker is a separate process from the API, and sentry_sdk patches
    # handlers in-process only. Without this call every failure in the
    # outbox/review/post-publish loops is invisible in GlitchTip.
    init_observability("worker")

    if not settings.RUN_BACKGROUND_WORKERS:
        # Guard against a misconfigured deploy where BOTH api and worker
        # run with the flag flipped the wrong way: the worker entrypoint
        # exists to run the loops, so an explicit false here is a mistake.
        logger.warning(
            "RUN_BACKGROUND_WORKERS=false on the worker entrypoint is "
            "ignored — this process exists to run the workers"
        )

    await _warmup()

    from ..modules.analytics.consumer import run_analytics_consumer
    from ..modules.analytics.messaging_rollup import run_messaging_rollup_worker
    from ..modules.analytics.performance import run_performance_sync_worker
    from ..modules.analytics.insights_worker import run_conversation_insights_worker
    from ..modules.analytics.market_benchmarks_worker import run_market_benchmarks_worker
    from ..modules.analytics.monthly_summaries import run_review_monthly_summary_worker
    from ..modules.benchmark.topic_sentiment import run_topic_sentiment_worker
    from ..modules.benchmark.topics import run_topic_label_worker
    from ..modules.analytics.follower_snapshot_worker import run_follower_snapshot_worker
    from ..modules.analytics.competitor_refresh_worker import run_competitor_refresh_worker
    from ..modules.channels.meta.meta_events_worker import run_meta_events_worker
    from ..modules.channels.meta.comment_sync_worker import run_meta_comment_sync_worker
    from ..modules.channels.meta.token_rotation import run_token_rotation_worker
    from ..modules.channels.meta.lead_action_worker import run_lead_action_worker
    from ..modules.channels.meta.digest_worker import run_lead_digest_sweeps
    from ..modules.channels.meta.escalation_worker import run_escalation_sweeps
    from ..modules.channels.x.events_worker import run_x_events_worker
    from ..modules.integrations.foodics.events_worker import run_foodics_events_worker
    from ..modules.integrations.foodics.sync_worker import run_foodics_sync_worker
    from ..modules.audit.worker import run_audit_worker
    from ..modules.reports.worker import run_monthly_reports_worker
    from ..modules.guard.worker import run_guard_monitor_worker
    from ..modules.guard.brand_worker import run_guard_brand_scan_worker
    from ..modules.channels.x.poll_worker import run_x_dm_poll_worker
    from ..modules.channels.x.analytics_worker import run_x_analytics_worker
    from ..modules.locations.verification_reminders import run_location_verification_reminders
    from ..modules.channels.meta.spend_worker import run_whatsapp_spend_worker
    from ..modules.billing.ledger import run_hold_reaper
    from ..modules.billing.allowance import run_credit_allowance_worker
    from ..modules.email.campaigns import run_campaign_worker
    from ..modules.email.outbox import run_email_worker
    from ..modules.users.unverified_purge import run_unverified_purge
    from ..modules.channels.reviews_worker import run_google_reviews_worker
    from ..modules.channels.connect_import import run_connect_import_worker
    from ..modules.jobs.reaper import run_job_reaper
    from ..modules.jobs.runner import JobRunner
    from ..modules.posts.worker import run_post_publish_worker
    from ..modules.rag import jobs as rag_jobs
    from ..modules.redis.client import run_redis_rearmer
    from ..modules.kafka.client import run_kafka_rearmer
    from ..modules.admin.backup import run_db_backup_scheduler
    from ..modules.benchmark.scraper import run_benchmark_scraper
    from ..modules.ai_visibility.retention import run_cleanup_worker
    from ..modules.ai_visibility.batch_jobs import run_query_set_finalizer

    # Provision Kafka topics with explicit partition counts before any consumer
    # or runner starts. Prevents auto-create from making 1-partition topics.
    try:
        from ..modules.kafka.topics import provision_topics

        await provision_topics()
    except Exception:
        logger.exception("Topic provisioning failed - continuing without it")

    # JOB_LANES: comma-separated lane allowlist (e.g. "realtime,publishing").
    # Empty = all lanes. Maps to the job-runner-* loop names.
    job_lanes_raw = settings.JOB_LANES.strip()
    if job_lanes_raw:
        wanted_lanes = {l.strip() for l in job_lanes_raw.split(",") if l.strip()}
    else:
        wanted_lanes = {"realtime", "publishing", "media", "bulk"}

    loops = {
        "google-reviews-auto-reply": run_google_reviews_worker,
        "connect-import": run_connect_import_worker,
        "post-publisher": run_post_publish_worker,
        "analytics-consumer": run_analytics_consumer,
        "performance-sync": run_performance_sync_worker,
        "messaging-rollup": run_messaging_rollup_worker,
        "conversation-insights": run_conversation_insights_worker,
        "market-benchmarks": run_market_benchmarks_worker,
        "review-monthly-summary": run_review_monthly_summary_worker,
        "benchmark-topic-sentiment": run_topic_sentiment_worker,
        "benchmark-topic-labels": run_topic_label_worker,
        "follower-snapshot": run_follower_snapshot_worker,
        "competitor-refresh": run_competitor_refresh_worker,
        "meta-events-ai-replies": run_meta_events_worker,
        "meta-comment-sync": run_meta_comment_sync_worker,
        "x-events": run_x_events_worker,
        "foodics-events": run_foodics_events_worker,
        "foodics-sync": run_foodics_sync_worker,
        "monthly-reports": run_monthly_reports_worker,
        "audit-worker": run_audit_worker,
        "guard-monitor": run_guard_monitor_worker,
        "guard-brand-scan": run_guard_brand_scan_worker,
        "x-dm-poll": run_x_dm_poll_worker,
        "x-analytics": run_x_analytics_worker,
        "meta-token-rotation": run_token_rotation_worker,
        "whatsapp-spend-sync": run_whatsapp_spend_worker,
        "lead-actions": run_lead_action_worker,
        "email-outbox": run_email_worker,
        "email-campaigns": run_campaign_worker,
        "unverified-purge": run_unverified_purge,
        "db-backup-scheduler": run_db_backup_scheduler,
        # Scheduled Google Places scrape behind the benchmark period filter.
        # Inert until an admin sets refresh_hours/retention_days; disabled by
        # place_cache_enabled=false without deleting stored history.
        "benchmark-scraper": run_benchmark_scraper,
        "ai-visibility-cleanup": run_cleanup_worker,
        "ai-visibility-finalizer": run_query_set_finalizer,
    }
    # RAG ingest worker (was lazily started from request handlers).
    loops["rag-ingest"] = rag_jobs.start_worker

    # Job queue lanes — only start the requested lanes.
    if "realtime" in wanted_lanes:
        loops["job-runner-realtime"] = lambda: JobRunner(lane="realtime").start()
    if "publishing" in wanted_lanes:
        loops["job-runner-publishing"] = lambda: JobRunner(lane="publishing").start()
    if "media" in wanted_lanes:
        loops["job-runner-media"] = lambda: JobRunner(lane="media").start()
    if "bulk" in wanted_lanes:
        loops["job-runner-bulk"] = lambda: JobRunner(lane="bulk").start()

    # Lease reaper + `accepted` reconciler — returns crashed workers'
    # jobs to the queue and un-strands rows the dispatcher never
    # promoted.
    loops["job-reaper"] = run_job_reaper
    # AI-credit hold reaper — settles holds that already have a priced
    # usage row, then refunds crashed/abandoned holds after the TTL.
    loops["credit-hold-reaper"] = run_hold_reaper
    # Monthly AI-credit allowance resets for paid subscription terms.
    loops["credit-allowance"] = run_credit_allowance_worker
    # Redis re-arm prober — re-latches Redis after an outage so fail-closed
    # paths (rate limiting, auth) recover once Redis is back.
    loops["redis-rearmer"] = run_redis_rearmer
    # Kafka re-arm prober — re-latches Kafka after an outage so consumers
    # and producers can retry instead of staying latched offline.
    loops["kafka-rearmer"] = run_kafka_rearmer
    # Reminder + handover resume for escalated leads. Cheap enough to run
    # everywhere; an AI-only deployment still wants the 24h resume, since
    # that is what stops a misrouted escalation silencing a customer.
    loops["escalation-sweeps"] = run_escalation_sweeps
    # Daily pending-leads summary, hourly poll, one send per tenant per
    # local day. Opt-in per tenant, so it is inert until enabled.
    loops["lead-digest"] = run_lead_digest_sweeps
    # One reminder per channel/status per week; bounded keyset scan, no Google
    # calls, and the verification page remains the live state refresher.
    loops["location-verification-reminders"] = run_location_verification_reminders
    # Deployment-only split by role, no code changes: WORKER_LOOPS is a
    # comma-separated allowlist of loop names ("meta-events-ai-replies,
    # lead-actions" -> an AI-only container on the same image). Unknown
    # names fail fast — a typo'd env var must not silently run nothing.
    # Unset = every loop, the default single-container topology.
    only = settings.WORKER_LOOPS.strip()
    if only:
        wanted = {name.strip() for name in only.split(",") if name.strip()}
        unknown = wanted - loops.keys()
        if unknown:
            raise SystemExit(
                "WORKER_LOOPS names unknown loops: "
                f"{', '.join(sorted(unknown))} (known: {', '.join(sorted(loops))})"
            )
        loops = {name: fn for name, fn in loops.items() if name in wanted}

    tasks = [asyncio.create_task(fn(), name=name) for name, fn in loops.items()]

    outbox_worker = OutboxWorker()
    await outbox_worker.start()

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            # Windows dev: no add_signal_handler — Ctrl+C raises
            # KeyboardInterrupt out of asyncio.run instead.
            pass

    logger.info(
        "Worker up — running: %s + outbox-drainer", ", ".join(loops)
    )
    await stop.wait()

    logger.info("Shutdown: cancelling worker loops")
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await outbox_worker.stop()
    try:
        producer = await get_kafka_producer()
        await producer.flush()
    except Exception:
        pass
    await close_redis()
    await close_kafka()
    logger.info("Worker stopped cleanly")


def main() -> None:
    try:
        asyncio.run(_amain())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
