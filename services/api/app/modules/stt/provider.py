"""Speech-to-text provider using faster-whisper (CTranslate2).

General-purpose speech transcription: any audio URL from any channel
(WhatsApp voice notes, Instagram voice messages, Facebook voice notes,
Telegram voice messages, Google voice posts, user uploads, etc.). Not
hardcoded to any platform — any caller can enqueue an STT job.

Model weights are loaded once and cached for the life of the process so
transcription latency is dominated by inference, not model loading.

Requires `faster-whisper` (pip install faster-whisper). If it is not
installed or model loading fails, transcription degrades gracefully:
the job fails with a clear error instead of silently producing garbage.
"""
from __future__ import annotations

import logging
import os
import tempfile
import time
from pathlib import Path

import httpx

from ...config import settings

logger = logging.getLogger(__name__)


# One 25 MB clip is the ceiling for a customer-supplied media URL. See
# `_download_audio_bytes` for why the cap exists.
MAX_AUDIO_BYTES = 25 * 1024 * 1024

# Cached model instance — loaded once on first use.
_model: "WhisperModel | None" = None
_model_loading_error: str | None = None


def _load_model() -> "WhisperModel | None":
    """Load the faster-whisper model once, cache it.

    Returns None (and logs a warning) if faster-whisper is not installed
    or the model cannot be loaded — callers degrade gracefully.
    """
    global _model, _model_loading_error

    if _model is not None:
        return _model
    if _model_loading_error is not None:
        return None

    try:
        from faster_whisper import WhisperModel
    except ImportError:
        _model_loading_error = (
            "faster-whisper is not installed. "
            "pip install faster-whisper to enable STT."
        )
        logger.warning(_model_loading_error)
        return None

    try:
        _model = WhisperModel(
            settings.STT_MODEL,
            device=settings.STT_DEVICE,
            compute_type=settings.STT_COMPUTE_TYPE,
        )
        logger.info(
            "Faster-Whisper model loaded: model=%s device=%s compute_type=%s",
            settings.STT_MODEL,
            settings.STT_DEVICE,
            settings.STT_COMPUTE_TYPE,
        )
    except Exception as e:  # noqa: BLE001 — model load can fail for many reasons
        _model_loading_error = str(e)
        logger.warning("Faster-Whisper model load failed: %s", e)
        return None

    return _model


async def transcribe_audio(
    audio_url: str,
    language: str | None = None,
    model: str | None = None,
    beam_size: int | None = None,
    vad_filter: bool | None = None,
    db=None,
    *,
    tenant_id: str | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """Transcribe audio from a public URL.

    Provider resolution mirrors the LLM/embedding stacks: the admin activates
    a hosted engine in the database and this function uses it. With no active
    engine (or a misconfigured one) it falls back to the local faster-whisper
    model, so a bad key degrades quality rather than killing every voice note.

    Passing ``tenant_id`` meters the completed transcription (duration,
    provider identity, cost) and debits the configured ASR rate post-paid;
    ``idempotency_key`` makes a retried job bill exactly once.

    Returns a dict with:
        text            — transcribed text
        language        — detected or requested language code
        confidence      — average word-level confidence (0..1)
        duration_ms     — audio duration in milliseconds
        segments        — per-segment transcription with timestamps
    """
    started = time.perf_counter()
    hosted = await _active_hosted_engine(db, language)
    handle = None
    if hosted is not None:
        hosted_provider = str(hosted.get("provider") or "hosted")
        hosted_model = str(model or hosted.get("model") or "")
        if tenant_id:
            handle = await _start_asr_event(
                tenant_id, hosted_provider, hosted_model, idempotency_key
            )
        hosted_result = None
        try:
            hosted_result = await _transcribe_hosted(
                hosted, audio_url, language, model
            )
        except Exception as e:  # noqa: BLE001 - never lose the voice note
            logger.warning(
                "ASR provider %s failed (%s: %s) - falling back to faster-whisper",
                hosted.get("provider"), type(e).__name__, str(e)[:160],
            )
        if hosted_result is not None:
            return await _finalize_transcription(
                hosted_result,
                hosted_provider,
                hosted_model,
                started, tenant_id, idempotency_key,
                handle=handle,
            )

    local_provider = "faster_whisper"
    local_model = str(model or settings.STT_MODEL)
    if tenant_id and handle is None:
        handle = await _start_asr_event(
            tenant_id, local_provider, local_model, idempotency_key
        )
    # Download audio to a temp file (providers serve media over public URLs).
    try:
        audio_path = await _download_audio(audio_url)
        try:
            result = await _transcribe_path(
                audio_path, language, model, beam_size, vad_filter
            )
        finally:
            _cleanup(audio_path)
    except Exception as e:
        if tenant_id and handle is not None and handle.active:
            await _record_asr_failure(
                tenant_id, local_provider, local_model,
                int((time.perf_counter() - started) * 1000),
                e, handle, idempotency_key,
            )
        raise
    return await _finalize_transcription(
        result, local_provider, local_model,
        started, tenant_id, idempotency_key,
        handle=handle,
    )


async def transcribe_bytes(
    audio: bytes,
    *,
    filename: str = "audio.ogg",
    content_type: str = "audio/ogg",
    language: str | None = None,
    db=None,
    allow_local_fallback: bool = True,
    tenant_id: str | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """Transcribe audio already in memory (an inbound voice note).

    The channel path downloads the media itself — WhatsApp media URLs require
    the tenant's token — so there is nothing for this function to fetch.

    ``allow_local_fallback=False`` is for the API process: loading a Whisper
    model there can exhaust a container sized for web traffic. The caller
    prefers an honest "couldn't hear that" over an OOM that kills every
    conversation in flight.
    """
    started = time.perf_counter()
    hosted = await _active_hosted_engine(db, language)
    handle = None
    if hosted is not None:
        hosted_provider = str(hosted.get("provider") or "hosted")
        hosted_model = str(hosted.get("model") or "")
        if tenant_id:
            handle = await _start_asr_event(
                tenant_id, hosted_provider, hosted_model, idempotency_key
            )
        hosted_result = None
        try:
            hosted_result = await _transcribe_hosted_bytes(
                hosted, audio, filename, content_type, language
            )
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "ASR provider %s failed (%s: %s)",
                hosted.get("provider"), type(e).__name__, str(e)[:160],
            )
            if not allow_local_fallback:
                if tenant_id and handle is not None and handle.active:
                    await _record_asr_failure(
                        tenant_id, hosted_provider, hosted_model,
                        int((time.perf_counter() - started) * 1000),
                        e, handle, idempotency_key,
                    )
                raise
        if hosted_result is not None:
            return await _finalize_transcription(
                hosted_result,
                hosted_provider,
                hosted_model,
                started, tenant_id, idempotency_key,
                handle=handle,
            )
    elif not allow_local_fallback:
        raise RuntimeError("no hosted ASR engine is configured")

    import tempfile
    from pathlib import Path

    local_provider = "faster_whisper"
    local_model = str(settings.STT_MODEL)
    if tenant_id and handle is None:
        handle = await _start_asr_event(
            tenant_id, local_provider, local_model, idempotency_key
        )
    suffix = Path(filename).suffix or ".ogg"
    tmp_path = Path(tempfile.gettempdir()) / f"stt_{os_urandom_hex(8)}{suffix}"
    tmp_path.write_bytes(audio)
    try:
        try:
            result = await _transcribe_path(
                tmp_path, language, None, None, None
            )
        except Exception as e:
            if tenant_id and handle is not None and handle.active:
                await _record_asr_failure(
                    tenant_id, local_provider, local_model,
                    int((time.perf_counter() - started) * 1000),
                    e, handle, idempotency_key,
                )
            raise
    finally:
        _cleanup(tmp_path)
    return await _finalize_transcription(
        result, local_provider, local_model,
        started, tenant_id, idempotency_key,
        handle=handle,
    )


async def _finalize_transcription(
    result: dict,
    provider: str,
    model: str,
    started: float,
    tenant_id: str | None,
    idempotency_key: str | None,
    *,
    handle=None,
) -> dict:
    """Attach provider identity and finalize the pre-created ASR event.

    Metering failures are logged and never fail the transcript: the customer
    still gets their voice note, and the wallet state remains authoritative.
    """
    if isinstance(result, dict):
        result = dict(result)
        result.setdefault("provider", provider)
        result.setdefault("model", model)
        result["provider"] = provider
        result["model"] = model
    duration_ms = int((result or {}).get("duration_ms") or 0)
    if tenant_id and (handle is None or handle.active):
        latency_ms = int((time.perf_counter() - started) * 1000)
        try:
            await _record_asr_usage(
                tenant_id, duration_ms, provider, model,
                latency_ms, idempotency_key,
                existing_id=handle.event_id if handle is not None else None,
            )
        except Exception as e:  # noqa: BLE001 - metering is not the product
            logger.warning("ASR metering failed tenant=%s: %s", tenant_id, e)
    return result


async def _start_asr_event(
    tenant_id: str,
    provider: str,
    model: str,
    idempotency_key: str | None,
):
    """Pre-create the durable pending ASR usage row before the provider call."""
    from ..llm.usage import start_usage_event

    model_label = model or "default"
    return await start_usage_event(
        tenant_id=tenant_id,
        provider=provider,
        model_id=f"{provider}:{model_label}",
        api_model=model_label,
        purpose="voice.asr",
        idempotency_key=idempotency_key,
    )


async def _record_asr_failure(
    tenant_id: str,
    provider: str,
    model: str,
    latency_ms: int,
    error: Exception,
    handle,
    idempotency_key: str | None,
) -> None:
    """Finalize a pre-created ASR row as a zero-cost error event."""
    from ..billing import pricing
    from ..llm.usage import await_maybe, record_voice_event

    try:
        fields = pricing.voice_cost_fields(
            retail_charge_micro_usd=0,
            provider_cost_micro_usd=0,
        )
        model_label = model or "default"
        await await_maybe(record_voice_event(
            tenant_id,
            provider,
            f"{provider}:{model_label}",
            model_label,
            0,
            max(0, int(latency_ms or 0)),
            status="error",
            error=f"{type(error).__name__}: {str(error)[:200]}",
            purpose="voice.asr",
            cost_micro_usd=0,
            idempotency_key=idempotency_key,
            existing_id=handle.event_id if handle is not None else None,
            **fields,
        ))
    except Exception as e:  # noqa: BLE001 - metering is not the product
        logger.warning("ASR failure metering failed tenant=%s: %s", tenant_id, e)


async def _record_asr_usage(
    tenant_id: str,
    duration_ms: int,
    provider: str,
    model: str,
    latency_ms: int,
    idempotency_key: str | None,
    *,
    existing_id: str | None = None,
) -> None:
    """Charge and finalize one ASR event (purpose ``voice.asr``)."""
    from ..billing import pricing
    from ..billing.units import micro_to_cents_ceil
    from ..llm.usage import await_maybe, record_voice_event

    await pricing.ensure_fresh()
    retail_micro = pricing.asr_charge_micro_usd(duration_ms)
    provider_micro = pricing.asr_provider_cost_micro_usd(
        provider, model, duration_ms
    )
    charged_micro = 0
    ledger_id: str | None = None
    if retail_micro > 0:
        charged_micro, ledger_id = await pricing.charge_voice_micro_ledger(
            tenant_id,
            retail_micro,
            purpose=f"asr {duration_ms}ms",
            idempotency_key=idempotency_key,
        )
    fields = pricing.voice_cost_fields(
        retail_charge_micro_usd=charged_micro,
        provider_cost_micro_usd=provider_micro,
    )
    model_label = model or "default"
    await await_maybe(record_voice_event(
        tenant_id,
        provider,
        f"{provider}:{model_label}",
        model_label,
        max(0, int(duration_ms or 0)),
        latency_ms,
        status="ok",
        purpose="voice.asr",
        cost_cents=micro_to_cents_ceil(charged_micro) if charged_micro else 0,
        cost_micro_usd=charged_micro,
        ledger_id=ledger_id,
        idempotency_key=idempotency_key,
        existing_id=existing_id,
        **fields,
    ))


async def _transcribe_path(
    audio_path: Path,
    language: str | None,
    model: str | None,
    beam_size: int | None,
    vad_filter: bool | None,
) -> dict:
    """Local faster-whisper transcription of a file already on disk."""
    loaded = _load_model()
    if loaded is None:
        raise RuntimeError(
            _model_loading_error
            or "faster-whisper model unavailable (not installed or load failed)"
        )

    # Run the blocking CPU/GPU inference in a thread pool so the event
    # loop is not blocked while Whisper crunches audio.
    import asyncio

    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None,
        _transcribe_sync,
        loaded,
        str(audio_path),
        language,
        beam_size,
        vad_filter,
    )


def _cleanup(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001 — best effort cleanup
        pass


def _transcribe_sync(
    model: "WhisperModel",
    audio_path: str,
    language: str | None,
    beam_size: int | None,
    vad_filter: bool | None,
) -> dict:
    """Synchronous transcription (runs in a thread pool)."""
    segments_iter, info = model.transcribe(
        audio_path,
        language=language,
        beam_size=beam_size or settings.STT_BEAM_SIZE,
        vad_filter=vad_filter if vad_filter is not None else settings.STT_VAD_FILTER,
        word_timestamps=True,
    )

    segments = []
    total_duration_ms = 0.0

    for segment in segments_iter:
        segments.append(
            {
                "id": segment.id,
                "start": segment.start,
                "end": segment.end,
                "start_ms": round(segment.start * 1000),
                "end_ms": round(segment.end * 1000),
                "text": segment.text,
                "avg_logprob": segment.avg_logprob,
                "no_speech_prob": segment.no_speech_prob,
            }
        )
        total_duration_ms = max(total_duration_ms, segment.end)

    # Average word-level confidence across all words in all segments.
    all_words = [w for segment in segments_iter for w in segment.words]
    avg_confidence = None
    if all_words:
        confidences = [
            w.probability for w in all_words if w.probability is not None
        ]
        if confidences:
            avg_confidence = sum(confidences) / len(confidences)

    return {
        "text": " ".join(s.text for s in segments).strip(),
        "language": info.language,
        "language_probability": info.language_probability,
        "confidence": round(avg_confidence, 4) if avg_confidence is not None else None,
        "duration_ms": round(total_duration_ms * 1000),
        "segments": segments,
    }


async def _download_audio(audio_url: str) -> Path:
    """Download audio from a public URL to a temp file.

    Returns the local path. Caller is responsible for cleanup.
    """
    audio, ext, _content_type = await _download_audio_bytes(audio_url)
    tmp_path = Path(tempfile.gettempdir()) / f"stt_{os_urandom_hex(8)}{ext}"
    tmp_path.write_bytes(audio)
    return tmp_path


async def _download_audio_bytes(audio_url: str) -> tuple[bytes, str, str]:
    """Download the media once and report (bytes, extension, content type).

    Streamed with a hard cap: a bulk lane worker has ~384 MB of heap and a
    media URL is customer-controlled data. Without the cap one oversized (or
    malicious) file could OOM the process and take every queued voice note
    with it. WhatsApp voice notes are well under 16 MB; 25 MB leaves room for
    forwarded clips without trusting the sender.
    """
    ext = ".bin"
    content_type = "application/octet-stream"
    chunks: list[bytes] = []
    total = 0
    async with httpx.AsyncClient(timeout=60.0) as client:
        async with client.stream("GET", audio_url, follow_redirects=True) as resp:
            resp.raise_for_status()
            content_type = resp.headers.get("content-type") or content_type
            declared = resp.headers.get("content-length")
            if declared:
                try:
                    if int(declared) > MAX_AUDIO_BYTES:
                        raise RuntimeError(
                            f"audio too large: {declared} bytes (max {MAX_AUDIO_BYTES})"
                        )
                except ValueError:
                    pass
            async for chunk in resp.aiter_bytes():
                total += len(chunk)
                if total > MAX_AUDIO_BYTES:
                    raise RuntimeError(
                        f"audio too large: exceeded {MAX_AUDIO_BYTES} bytes"
                    )
                chunks.append(chunk)

    # Guess extension from content-type so providers can sniff it.
    if "audio/mpeg" in content_type or "audio/mp3" in content_type:
        ext = ".mp3"
    elif "audio/wav" in content_type:
        ext = ".wav"
    elif "audio/ogg" in content_type or "audio/opus" in content_type:
        ext = ".ogg"
    elif "audio/mp4" in content_type or "audio/aac" in content_type:
        ext = ".m4a"
    elif "audio/webm" in content_type:
        ext = ".webm"
    elif "audio/flac" in content_type:
        ext = ".flac"
    elif "audio/x-m4a" in content_type:
        ext = ".m4a"

    return b"".join(chunks), ext, content_type


async def _active_hosted_engine(db, language: str | None) -> dict | None:
    """The configured hosted engine, when it can serve this language.

    `faster_whisper` is never returned: it is the local path this function
    guards. A language outside the engine's declared coverage also falls
    back, so an engine pinned to Arabic does not mangle an English note.
    """
    try:
        from .config import get_active_asr_config

        config = await get_active_asr_config(db)
    except Exception as e:  # noqa: BLE001 - config must never block audio
        logger.warning("ASR config lookup failed: %s", e)
        return None
    if not config or config.get("provider") == "faster_whisper":
        return None
    if not config.get("api_key"):
        logger.warning(
            "ASR engine %s is active but has no API key - using local whisper",
            config.get("provider"),
        )
        return None
    languages = (config.get("languages") or "*").strip()
    if language and languages != "*":
        allowed = {part.strip().lower() for part in languages.split(",") if part.strip()}
        if allowed and language.lower()[:2] not in allowed:
            return None
    return config


async def _transcribe_hosted(
    config: dict,
    audio_url: str,
    language: str | None,
    model: str | None,
) -> dict:
    """Download then transcribe through the configured hosted provider."""
    audio, ext, content_type = await _download_audio_bytes(audio_url)
    return await _transcribe_hosted_bytes(
        config, audio, f"audio{ext}", content_type, language, model
    )


async def _transcribe_hosted_bytes(
    config: dict,
    audio: bytes,
    filename: str,
    content_type: str,
    language: str | None,
    model: str | None = None,
) -> dict:
    """Transcribe in-memory audio through the configured hosted provider."""
    import time

    from .providers import transcribe_elevenlabs

    provider = config.get("provider")
    if provider != "elevenlabs":
        raise RuntimeError(f"no client for ASR provider {provider!r}")

    started = time.perf_counter()
    result = await transcribe_elevenlabs(
        api_key=config["api_key"],
        audio=audio,
        filename=filename,
        content_type=content_type,
        model=model or config.get("model"),
        language=language,
        base_url=config.get("base_url"),
    )
    # Capacity numbers for the bulk lane: bytes in, wall time, characters out.
    # Without this an ASR slowdown is invisible until the queue backs up.
    logger.info(
        "ASR provider=%s model=%s bytes=%d lang=%s latency_ms=%d chars=%d",
        provider,
        model or config.get("model"),
        len(audio),
        result.get("language") or language or "auto",
        int((time.perf_counter() - started) * 1000),
        len(result.get("text") or ""),
    )
    return result


def os_urandom_hex(n: int) -> str:
    return os.urandom(n).hex()