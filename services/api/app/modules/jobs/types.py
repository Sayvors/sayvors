"""Job type registry and lane definitions.

Single source of truth for all job types. Each job type maps to exactly one
lane, and handlers live in `app/modules/jobs/handlers/<job_type>.py`.
"""

from enum import Enum


class JobLane(str, Enum):
    realtime = "realtime"
    publishing = "publishing"
    media = "media"
    bulk = "bulk"


class JobType(str, Enum):
    # ── realtime lane ── customer-facing, latency-critical
    meta_send_reply = "meta.send_reply"      # WhatsApp / IG / FB AI reply
    meta_send_template = "meta.send_template"  # template message send
    media_banner_check = "media.banner_check"  # AI photo check; publication waits on it

    # ── publishing lane ── provider-quota-bound
    post_publish = "post.publish"            # Google Business Profile post
    post_delete = "post.delete"              # take a published post down on schedule
    post_remove = "post.remove"              # remove published posts from platforms now
    media_publish = "media.publish"          # Google media upload
    mcp_execute_action = "mcp.execute_action"  # approved MCP action request via executor

    # ── media lane ── memory-bound image processing
    media_process = "media.process"          # image resize / convert

    # ── bulk lane ── best-effort, yielding
    review_request_send = "review_request.send"  # scheduled review ask (bulk)
    rag_ingest = "rag.ingest"                # RAG document ingest (unified)
    databank_ingest = "databank.ingest"      # RAG document ingest (legacy)
    scrape_url = "scrape.url"                # URL scraping
    stt_job = "stt.job"                      # speech-to-text
    tts_job = "tts.job"                      # text-to-speech
    benchmark_theme_extract = "benchmark.theme_extract"  # bounded review-theme analysis
    ai_visibility_research = "ai_visibility.research"  # grounded web research brief
    ai_visibility_query_set = "ai_visibility.query_set"  # business-aware question generation

    @classmethod
    def lane_for(cls, job_type: "JobType") -> JobLane:
        return _LANE_MAP[job_type]


# Module-level map, not an enum attribute: a dict assigned inside an Enum
# body becomes a member (and a classmethod that indexes it would look up the
# member, not the map). Keeping it here makes the mapping data, not a job type.
_LANE_MAP: dict[JobType, JobLane] = {
    JobType.meta_send_reply: JobLane.realtime,
    JobType.meta_send_template: JobLane.realtime,
    JobType.media_banner_check: JobLane.realtime,
    JobType.post_publish: JobLane.publishing,
    JobType.post_delete: JobLane.publishing,
    JobType.post_remove: JobLane.publishing,
    JobType.media_publish: JobLane.publishing,
    JobType.mcp_execute_action: JobLane.publishing,
    JobType.media_process: JobLane.media,
    JobType.review_request_send: JobLane.bulk,
    JobType.rag_ingest: JobLane.bulk,
    JobType.databank_ingest: JobLane.bulk,
    JobType.scrape_url: JobLane.bulk,
    JobType.stt_job: JobLane.bulk,
    JobType.tts_job: JobLane.bulk,
    JobType.benchmark_theme_extract: JobLane.bulk,
    JobType.ai_visibility_research: JobLane.bulk,
    JobType.ai_visibility_query_set: JobLane.bulk,
}


# Per-lane default max attempts. Bulk jobs get more retries (best-effort,
# transient failures are common); realtime gets fewer (latency matters).
MAX_ATTEMPTS_BY_LANE: dict[JobLane, int] = {
    JobLane.realtime: 3,
    JobLane.publishing: 5,
    JobLane.media: 3,
    JobLane.bulk: 10,
}

# JOB_TYPES is the closed registry validated server-side on submit.
JOB_TYPES = [jt.value for jt in JobType]
