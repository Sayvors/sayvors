"""A translated Google review must not make us answer in the wrong language.

Google returns one `comment` containing its machine translation AND the
customer's original text. Detecting on that blob reads as English; the model
then sees Urdu script further down the prompt and answers in Arabic. This
reproduces the 2026-11-30 "Shah Shah" review exactly.
"""
import json
from types import SimpleNamespace

import pytest

from app.core.language import (
    customer_review_text,
    detect_language,
    split_google_translation,
)
from app.modules.review_engine import generator, understanding
from app.modules.review_engine.schemas import ReviewAnalysis

FULL = (
    "(Translated by Google) Assalamu Alaikum, this is a really good service "
    "that I was checking out, it's great, keep it up 😊.\n\n(Original)\n"
    "السلام علیکم ، یہ واقعی بہت اچھی سروس ہے جسے میں چیک کر رہا تھا، "
    "بہت اچھا ہے اسے جاری 😊رکھیں۔"
)
ORIGINAL = (
    "السلام علیکم ، یہ واقعی بہت اچھی سروس ہے جسے میں چیک کر رہا تھا، "
    "بہت اچھا ہے اسے جاری 😊رکھیں۔"
)


def test_split_google_translation_keeps_only_the_customers_words():
    translated, original = split_google_translation(FULL)

    assert translated and translated.startswith("Assalamu Alaikum")
    assert original == ORIGINAL
    assert customer_review_text(FULL) == ORIGINAL


def test_plain_reviews_are_not_split():
    assert split_google_translation("Great service!") == (None, "Great service!")
    assert customer_review_text(None) == ""


def test_detection_on_full_blob_says_english_but_original_is_urdu():
    assert detect_language(FULL).code == "en"
    detected = detect_language(customer_review_text(FULL))
    assert detected.code == "ur"
    assert detected.confident


@pytest.mark.asyncio
async def test_analysis_language_comes_from_the_original_not_the_llm_label(monkeypatch):
    """Even when the LLM says 'ar', the deterministic detector wins for Urdu."""

    class _Response:
        content = json.dumps({
            "sentiment": "positive",
            "emotion": "happy",
            "intent": ["praising"],
            "language": "ar",
        })
        usage = SimpleNamespace(total_tokens=12)

    async def _fake_complete(**kwargs):
        return _Response()

    monkeypatch.setattr(understanding, "complete", _fake_complete)
    if hasattr(understanding.analyze_review, "_cache"):
        understanding.analyze_review._cache.clear()

    analysis, _ = await understanding.analyze_review(
        FULL, 5, "Shah Shah", "fake:model"
    )

    assert analysis.language == "ur"


@pytest.mark.asyncio
async def test_generation_prompt_binds_urdu_and_hides_the_translation(monkeypatch):
    captured: dict[str, str] = {}

    async def _fake_complete(**kwargs):
        captured["user"] = kwargs["messages"][0].content
        captured["system"] = kwargs["system_prompt"]
        return SimpleNamespace(
            content='{"response_text": "آپ کا شکریہ"}',
            finish_reason="stop",
            usage=SimpleNamespace(total_tokens=5),
        )

    monkeypatch.setattr(generator, "complete", _fake_complete)
    analysis = ReviewAnalysis(
        sentiment="positive", emotion="happy", intent=["praising"], language="ur"
    )

    result, _ = await generator.generate_response(
        analysis, [], {}, {}, None, "fake:model", review_text=FULL
    )

    assert "Write your ENTIRE reply in Urdu" in captured["user"]
    assert "واقعی بہت اچھی سروس" in captured["user"]
    assert "Assalamu Alaikum" not in captured["user"]
    assert result.response_text
