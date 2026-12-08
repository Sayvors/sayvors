"""Analyze a review into a structured representation via a single LLM call."""
import json
import logging
import re
import time

from app.core.language import customer_review_text, detect_language

from ..llm.gateway import LLMMessage, ProviderError, complete
from .sanitize import neutralise
from .schemas import ReviewAnalysis

logger = logging.getLogger(__name__)

ANALYSIS_SYSTEM_PROMPT = """Analyze the review - JSON {sentiment,emotion,intent,issue_type,product_reference,urgency,customer_request,language}.
sentiment: very_negative|negative|neutral|positive|very_positive
emotion: one word (anger,frustration,joy,disappointment,indifference)
intent: subset of [complaint,praise,suggestion,refund_request,question,recommendation_request]
issue_type: pricing|billing|product_quality|product_dissatisfaction|service_quality|delivery|wait_time|cleanliness|staff_behavior|facility_premises|technical_issue|general_complaint|null
product_reference: product name or null
product_reference_en: English translation of the product name, or null
urgency: low|medium|high|critical
customer_request: what they ask for or null
language: en|ar|ur|ur-Latn|es|fr|de|zh|ja|… (ISO 639-1)
Urdu uses the Arabic script but is NOT Arabic - language=ur.
Roman Urdu (Latin script with Urdu words like kya, hai, nahi) - language=ur-Latn.
Arabic dialects (Saudi, Egyptian, Levantine) are still language=ar.

PRICING vs BILLING: pricing=price too high (expensive,costly,overpriced,not worth) no transaction error; billing=transaction failed (charged twice,wrong amount,payment failed,invoice wrong,billing error). "cost/price/charge/refund" alone ≠ billing.
"pricing" when price opinion; NOT make it billing without transaction error.
TENANT-AGNOSTIC CLASSIFICATION: any kind of business can receive feedback about
its physical premises. "مبناكم" / "المبنى" means building/premises, not bank or
account. Use facility_premises for a clear building/facility complaint. Never
infer a complaint from the tenant's business type. If review text is Arabic script with Urdu markers (ٹ ڈ ڑ ں ھ ے ک گ چ پ ژ or words like کیا/ہے/نہیں), set language=ur.
If review text is Arabic script without Urdu markers, set language=ar.
QUESTIONS: a review that ASKS something (do you sell X? where are you? is there parking? هل تبيعون …؟ عندكم …؟) has intent "question" — even when the rating is 5★. A question is not praise; include "question" whenever anything is being asked.
Return ONLY JSON."""

# Deterministic question detection — a review that ASKS something is not
# feedback, and thanking it for a "wonderful review" is nonsense. Covers
# Arabic interrogatives (هل / question mark ؟ / common dialect openers)
# and English wh-words/auxiliaries.
_QUESTION_MARK = re.compile(r"[?؟]")
_QUESTION_AR = re.compile(
    r"(?:^|\s)(?:هل|من|ما|ماذا|متى|أين|اين|وين|كيف|ليش|لماذا|ليه|شنو|ايش|إيش|كم|ممكن|هل يمكن)\b"
)
_QUESTION_EN = re.compile(
    r"(?:^|\s)(?:what|where|when|why|who|how|do|does|did|can|could|is|are|was|were|will|would|may|i wonder|any)\b",
    re.I,
)

_QUESTION_UR = re.compile(
    r"(?:^|\s)(?:کیا|کیسے|کیسہ|کہاں|کب|کتنا|کتنے|کون|کیوں|کونسا|آپ کے پاس)\b"
)

_QUESTION_UR_LATN = re.compile(
    r"(?:^|\s)(?:kya|kaise|kahan|kab|kitna|kitne|kaun|kyun|kya aap|aap ke paas)\b",
    re.I,
)


def looks_like_question(review_text: str | None) -> bool:
    """True when the review text is (or contains) a direct question.

    Deliberately conservative about English: a bare "?" or a sentence-starting
    auxiliary counts, but mid-sentence "how" inside praise must not flip a
    review into a question. Arabic and Urdu markers are unambiguous enough to
    match anywhere in the text.
    """
    text = (review_text or "").strip()
    if not text:
        return False
    if _QUESTION_AR.search(text) or _QUESTION_UR.search(text):
        return True
    if "?" in text or "؟" in text:
        # Any explicit question mark: the review asks something.
        return True
    # No question mark — only a leading interrogative counts.
    return bool(_QUESTION_EN.match(text) or _QUESTION_UR_LATN.match(text))


def _salvage_analysis_json(raw: str) -> dict:
    """Extract whatever fields survived a truncated/invalid JSON blob.

    Models sometimes stop mid-object (token cut) - 6 good fields should not
    be trashed because the seventh got cut. Missing fields fall to ReviewAnalysis
    defaults via .get() at the call site.
    """
    import re

    data: dict = {}

    def _str_field(name: str) -> str | None:
        m = re.search(rf'"{name}"\s*:\s*"([^"]*)"', raw)
        return m.group(1) if m else None

    for field in ("sentiment", "emotion", "issue_type", "product_reference",
                  "product_reference_en", "urgency", "customer_request", "language"):
        val = _str_field(field)
        # JSON null literal (unquoted) - treat as absent
        if val is None and re.search(rf'"{field}"\s*:\s*null', raw):
            continue
        if val is not None:
            data[field] = val

    m = re.search(r'"intent"\s*:\s*\[(.*?)\]', raw, re.DOTALL)
    if m:
        data["intent"] = re.findall(r'"([^"]+)"', m.group(1))

    return data


_PLACEHOLDER_VALUES = {"null", "none", "undefined", "n/a", "nil", "nan", ""}


def _clean_placeholder(value) -> str | None:
    """Return None for the placeholder words models emit instead of null.

    A quoted ``"null"`` is the common failure: JSON-wise it is a real string,
    so every downstream check treats the word "null" as a product name or a
    complaint fact.
    """
    if value is None:
        return None
    text = str(value).strip()
    return None if text.lower() in _PLACEHOLDER_VALUES else text


async def analyze_review(
    review_text: str,
    rating: int,
    reviewer_name: str | None,
    model: str,
    tenant_id: str | None = None,
    channel_id: str | None = None,
) -> tuple[ReviewAnalysis, dict]:
    """Analyze a review and return structured analysis + usage stats."""
    user_msg = (
        f"Rating: {rating}/5 stars\n"
        f"Reviewer: {reviewer_name or 'anonymous'}\n"
        f"Review:\n\"{review_text.strip()[:2000]}\""
    )

    # Light in-memory cache: same review - same analysis, no extra tokens
    cache_key = f"{model}:{rating}:{review_text.strip()[:200]}"
    if not hasattr(analyze_review, "_cache"):
        analyze_review._cache = {}  # type: ignore[attr-defined]
    cached = analyze_review._cache.get(cache_key)  # type: ignore[attr-defined]
    if cached and (time.monotonic() - cached[1] < 300):
        return cached[0]

    t0 = time.monotonic()
    try:
        resp = await complete(
            model=model,
            messages=[LLMMessage(role="user", content=user_msg)],
            system_prompt=ANALYSIS_SYSTEM_PROMPT,
            temperature=0.1,
            max_tokens=300,
            tenant_id=tenant_id,
            purpose="review_engine.analysis",
            channel_id=channel_id,
        )
    except ProviderError:
        logger.warning("Analysis model %s failed; no fallback — surfacing error", model)
        raise

    latency = int((time.monotonic() - t0) * 1000)
    raw = resp.content.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("Strict analysis parse failed, salvaging fields: %s", raw[:200])
        data = _salvage_analysis_json(raw)

    # Sanitize enums (salvaged or model-invented values must not fail validation)
    if data.get("sentiment") not in ("very_negative", "negative", "neutral", "positive", "very_positive"):
        data["sentiment"] = "neutral"
    if data.get("urgency") not in ("low", "medium", "high", "critical"):
        data["urgency"] = "low"
    if not isinstance(data.get("intent"), list):
        data["intent"] = []
    if not data.get("emotion"):
        data["emotion"] = "unknown"

    # Placeholder strings are not data. A model that answers `null` or `none`
    # as a quoted string used to smuggle the literal word "null" into
    # product_reference and into complaint facts, which then surfaced as
    # "Mentioned item 'null' matches nothing" and
    # "Unaddressed complaint facts: complaint subject (null)".
    for field in ("issue_type", "product_reference", "product_reference_en",
                  "customer_request", "language"):
        data[field] = _clean_placeholder(data.get(field))
    # These fields are echoed back into the generator prompt as trusted
    # lines, so review-derived text must arrive inert (no delimiter forgery,
    # no control characters, bounded length).
    for field, limit in (
        ("issue_type", 60), ("product_reference", 80),
        ("product_reference_en", 80), ("customer_request", 200),
    ):
        if data.get(field):
            data[field] = neutralise(data[field], limit)

    analysis = ReviewAnalysis(
        sentiment=data.get("sentiment", "neutral"),
        emotion=data.get("emotion", "unknown"),
        intent=data.get("intent", []),
        issue_type=data.get("issue_type"),
        product_reference=data.get("product_reference"),
        product_reference_en=data.get("product_reference_en"),
        urgency=data.get("urgency", "low"),
        customer_request=data.get("customer_request"),
        language=data.get("language", "en"),
    )
    # Language identification: the LLM label is a candidate; the deterministic
    # detector is authoritative for the Arabic-script family, where the model
    # most often mislabels Urdu as Arabic. Google sometimes returns a bilingual
    # comment (machine translation + "(Original)" + customer text); detecting
    # on that blob reads as English and makes us answer in the wrong language,
    # so detect on the customer's own words instead.
    detected = detect_language(customer_review_text(review_text))
    llm_lang = (analysis.language or "en").strip().lower()
    if detected.confident and detected.script == "arabic":
        analysis.language = detected.code
    elif not detected.confident and llm_lang in ("ar", "ur", "ur-latn", "fa", "ps"):
        analysis.language = llm_lang
    elif detected.confident and detected.script != "arabic" and llm_lang == "en":
        # Keep the LLM's label for non-Arabic scripts (it may be more precise).
        pass
    else:
        # Default: prefer a confident detector, else the LLM label.
        if detected.confident:
            analysis.language = detected.code
        else:
            analysis.language = llm_lang or detected.code or "en"
    # Deterministic guard: the LLM sometimes misses a question inside a
    # high-rating review. A question review must never be answered as if
    # it were praise ("thanks for your wonderful review!").
    if "question" not in analysis.intent and looks_like_question(review_text):
        analysis.intent.append("question")
    usage = {
        "model": model,
        "tokens": resp.usage.total_tokens,
        "latency_ms": latency,
    }
    analyze_review._cache[cache_key] = ((analysis, usage), time.monotonic())  # type: ignore[attr-defined]
    # cap cache
    if len(analyze_review._cache) > 200:  # type: ignore[attr-defined]
        analyze_review._cache.pop(next(iter(analyze_review._cache)))  # type: ignore[attr-defined]
    return analysis, usage


def _rule_based_analysis(review_text: str, rating: int) -> ReviewAnalysis:
    """Fallback when LLM fails - basic sentiment from rating."""
    if rating >= 4:
        sentiment = "positive" if rating == 4 else "very_positive"
    elif rating == 3:
        sentiment = "neutral"
    else:
        sentiment = "negative" if rating == 4 else "very_negative"

    text = review_text.lower() if review_text else ""
    issue_type = None
    product_ref = None

    issue_keywords = {
        "facility_premises": ["مبنى", "المبنى", "مبناكم", "عمارة", "مرفق", "building", "premises"],
        "product_quality": ["quality", "broken", "defective", "terrible", "bad"],
        "delivery": ["delivery", "late", "slow", "shipping", "arrived"],
        "service_quality": ["service", "rude", "unhelpful", "staff", "wait"],
        "cleanliness": ["dirty", "clean", "hygiene", "filthy"],
        # Transaction errors only — price opinions are "pricing", not billing.
        "billing": ["charged twice", "double charge", "unexpected charge", "payment failed", "invoice"],
        "pricing": ["expensive", "costly", "overpriced", "pricey", "too expensive", "not worth"],
    }
    for itype, keywords in issue_keywords.items():
        if any(kw in text for kw in keywords):
            issue_type = itype
            break

    if issue_type is None and re.search(
        r"(?:تصلح\w*|صلح\w*|ترميم\w*|صيان\w*|إصلاح\w*|اصلاح\w*).{0,30}(?:مبن\w*|عمار\w*|مرفق\w*)|(?:مبن\w*|عمار\w*|مرفق\w*).{0,30}(?:تصلح\w*|صلح\w*|ترميم\w*|صيان\w*|إصلاح\w*|اصلاح\w*)",
        text,
    ):
        issue_type = "facility_premises"

    if rating <= 2:
        urgency = "medium"
    elif rating == 3:
        urgency = "low"
    else:
        urgency = "low"

    intent = []
    if rating <= 2:
        intent.append("complaint")
    if rating >= 4:
        intent.append("praise")
    if any(w in text for w in ["refund", "money back", "return"]):
        intent.append("refund_request")
    if looks_like_question(review_text):
        intent.append("question")

    return ReviewAnalysis(
        sentiment=sentiment,
        emotion="frustration" if rating <= 2 else "satisfaction" if rating >= 4 else "indifference",
        intent=intent,
        issue_type=issue_type,
        product_reference=product_ref,
        urgency=urgency,
        customer_request=neutralise(review_text, 200) if review_text else None,
        language=detect_language(customer_review_text(review_text)).code if review_text else "en",
    )
