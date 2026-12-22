"""Kafka topic provisioning.

Explicit topic creation with real partition counts — replaces auto-create
(which defaults to 1 partition and buys zero throughput when scaling workers).
Run from workers/main.py warmup before any consumer starts.
See docs/specs/2026-10-10-unified-job-processing-design.md §D.1
"""

import logging

from aiokafka.admin import (
    AIOKafkaAdminClient as AIOAdminClient,
    NewPartitions,
    NewTopic,
)

from ...config import settings

logger = logging.getLogger(__name__)

# Topic plan: (name, partitions, replication_factor)
TOPICS = [
    ("realtime-dispatch", 24, 1),
    ("publishing-dispatch", 12, 1),
    ("media-dispatch", 6, 1),
    ("bulk-dispatch", 6, 1),
    ("realtime-dispatch-dlq", 1, 1),
    ("publishing-dispatch-dlq", 1, 1),
    ("media-dispatch-dlq", 1, 1),
    ("bulk-dispatch-dlq", 1, 1),
    # Existing domains — provision explicitly. meta-events is sized for the
    # 167 msg/s target: 96 partitions × ~2 msg/s per consumer ~= 192 msg/s.
    ("review-events", 6, 1),
    ("meta-events", 96, 1),
    ("x-events", 12, 1),
    ("foodics-events", 6, 1),
    ("auth-events", 6, 1),
]


def _topic_partition_counts(described) -> dict[str, int | None]:
    """Map topic name -> current partition count from describe_topics()."""
    counts: dict[str, int | None] = {}
    for topic in described or []:
        name = topic.get("name") or topic.get("topic")
        if not name:
            continue
        partitions = topic.get("partitions")
        counts[name] = (
            len(partitions)
            if isinstance(partitions, list) and partitions
            else None
        )
    return counts


async def provision_topics() -> None:
    """Create missing topics and expand under-provisioned ones. Idempotent.

    Expansion is additive only: Kafka cannot shrink partitions, and a topic
    already above its plan count is left alone. A worker racing another
    worker on the same expansion re-describes and succeeds if the target was
    reached concurrently.
    """
    from ...config import settings

    if not getattr(settings, "KAFKA_PROVISION_TOPICS", True):
        logger.info("KAFKA_PROVISION_TOPICS=false — skipping topic provisioning")
        return

    from ...modules.kafka.client import _kafka_security_kwargs

    admin = AIOAdminClient(
        bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
        client_id="sayvors-topic-provisioner",
        request_timeout_ms=10000,
        **_kafka_security_kwargs(),
    )
    rf = getattr(settings, "KAFKA_REPLICATION_FACTOR", 1)
    try:
        await admin.start()
        existing = await admin.describe_topics()
        counts = _topic_partition_counts(existing)
        existing_names = set(counts)

        new_topics = [
            NewTopic(name=name, num_partitions=parts, replication_factor=rf)
            for name, parts, _ in TOPICS
            if name not in existing_names
        ]

        if new_topics:
            await admin.create_topics(new_topics=new_topics, validate_only=False)
            for t in new_topics:
                logger.info("Created Kafka topic: %s (%d partitions, rf=%d)", t.name, t.num_partitions, rf)

        expand: dict[str, NewPartitions] = {}
        for name, parts, _ in TOPICS:
            current = counts.get(name)
            if current is None:
                continue
            if current < parts:
                expand[name] = NewPartitions(total_count=parts)
            elif current > parts:
                logger.info(
                    "Kafka topic %s has %d partitions (plan %d); never shrinking",
                    name,
                    current,
                    parts,
                )

        if expand:
            try:
                await admin.create_partitions(
                    topic_partitions=expand, validate_only=False
                )
                for name, new_partitions in expand.items():
                    logger.info(
                        "Expanded Kafka topic %s to %d partitions",
                        name,
                        new_partitions.total_count,
                    )
            except Exception:
                # Another worker may have expanded between describe and
                # create_partitions. Only fail if the target still isn't met.
                after = _topic_partition_counts(await admin.describe_topics())
                still_short = [
                    name
                    for name, new_partitions in expand.items()
                    if (after.get(name) or 0) < new_partitions.total_count
                ]
                if still_short:
                    logger.exception(
                        "Kafka topic expansion failed for %s",
                        ", ".join(sorted(still_short)),
                    )
                    raise
                logger.info(
                    "Kafka topic expansion already applied concurrently: %s",
                    ", ".join(sorted(expand)),
                )

        if not new_topics and not expand:
            logger.info("All Kafka topics already provisioned")
    except Exception:
        logger.exception("Kafka topic provisioning failed — topics may already exist or broker down")
        raise
    finally:
        await admin.close()
