"""Make attacker-controlled review text inert before it becomes a "fact".

The review body is untrusted, but the engine also derives *trusted-looking*
fields from it: the analysis's ``product_reference`` / ``customer_request`` /
``issue_type``, the extracted complaint facts, and the keywords that get
quoted into validator messages. A hostile review can put delimiter forgeries
or instruction text into those fields, where the generator treats them as the
system's own words - the prompt-injection laundering the 2026-12-08 audit
flagged.

``neutralise`` is the one place that strips the channels an injection needs:
angle brackets (delimiter forging), control characters and newline runs
(role/segment tricks), and length. ``injection_suspected`` is the separate
decision to keep a reply away from auto-posting: sanitising reduces steering,
but a review that openly tries to steer should still be read by a human.
"""
from __future__ import annotations

import re

# What a hostile review says to try to become the instructions. Deliberately
# broad: a false positive only means a human approves the reply.
_INJECTION = re.compile(
    r"ignore\s+(all\s+|any\s+)?(the\s+|your\s+)?(previous|prior|above|earlier)\s+"
    r"(instructions|prompts?|rules)"
    r"|disregard\s+(all\s+|the\s+|your\s+)?(previous|prior|above)\s+"
    r"|you\s+are\s+(now\s+)?(a|an|the)\s+"
    r"|act\s+as\s+(a|an|the)\s+"
    r"|new\s+(system\s+)?instructions?"
    r"|system\s*(prompt|message)\s*:"
    r"|<<<\s*(begin|end)"
    r"|BEGIN_UNTRUSTED|END_UNTRUSTED"
    r"|assistant\s*:|developer\s+mode"
    r"|(تجاهل|تجاوز)\s+(كل\s+)?(التعليمات|الأوامر|ما\s+سبق)"
    r"|أنت\s+الآن"
    r"|تعليمات\s+جديدة",
    re.IGNORECASE,
)


def neutralise(value, limit: int = 200) -> str:
    """A single flat line with no delimiter or control characters."""
    if value is None:
        return ""
    text = str(value)
    # Control chars (including newlines/tabs) become spaces; collapse runs.
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    text = text.replace("<", "").replace(">", "")
    # Quote characters would let the value break out of the quoted slots the
    # prompt puts it in.
    text = text.replace('"', "'").replace("`", "'")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def injection_suspected(review_text: str | None) -> bool:
    """True when the review openly tries to instruct the model."""
    return bool(_INJECTION.search(review_text or ""))
