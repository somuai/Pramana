"""Stage 1 Pre-LLM Abstention Gate and localized AbstentionCallout builder."""

from __future__ import annotations

import json

from app.retrieval.hybrid import RetrievedChunk

_ABSTENTION_COPY = {
    "en": {
        "title": "Insufficient Verified Evidence",
        "reason": (
            "The indexed enterprise corpus does not contain verified evidence with high enough "
            "confidence to answer this request without guessing."
        ),
        "tts": "I do not have sufficient verified evidence in the enterprise documents to answer that safely.",
    },
    "hi": {
        "title": "पर्याप्त प्रमाण उपलब्ध नहीं हैं",
        "reason": (
            "अनुक्रमित दस्तावेज़ों में इस प्रश्न का सटीक उत्तर देने के लिए पर्याप्त विश्वसनीय प्रमाण उपलब्ध नहीं हैं।"
        ),
        "tts": "उपलब्ध दस्तावेज़ों में इस प्रश्न का उत्तर देने के लिए पर्याप्त प्रमाण नहीं हैं।",
    },
    "bn": {
        "title": "পর্যাপ্ত যাচাইকৃত প্রমাণ নেই",
        "reason": (
            "ইনডেক্স করা নথিপত্রে এই প্রশ্নের নির্ভরযোগ্য উত্তর দেওয়ার মতো পর্যাপ্ত প্রমাণ পাওয়া যায়নি।"
        ),
        "tts": "উপলব্ধ নথিপত্রে এই প্রশ্নের উত্তর দেওয়ার মতো পর্যাপ্ত প্রমাণ পাওয়া যায়নি।",
    },
}


def should_abstain_pre_llm(chunks: list[RetrievedChunk], threshold: float) -> bool:
    """Stage 1 Gate: abstain at $0.00 cost if top cross-encoder score < threshold."""
    if not chunks:
        return True
    max_score = max(chunk.rerank_score for chunk in chunks)
    return max_score < threshold


def build_abstention_openui(
    lang: str,
    closest_docs: list[str],
    reason_override: str | None = None,
) -> tuple[str, str]:
    """Emit standalone AbstentionCallout inside AnswerProse(null, null, [callout])."""
    copy = _ABSTENTION_COPY.get(lang, _ABSTENTION_COPY["en"])
    reason = reason_override or copy["reason"]

    deduped_docs: list[str] = []
    for doc in closest_docs:
        if doc and doc not in deduped_docs:
            deduped_docs.append(doc)
        if len(deduped_docs) >= 3:
            break

    openui = (
        "root = AnswerProse(null, null, [callout])\n"
        f"callout = AbstentionCallout("
        f"{json.dumps(copy['title'], ensure_ascii=False)}, "
        f"{json.dumps(reason, ensure_ascii=False)}, "
        f"{json.dumps(deduped_docs, ensure_ascii=False)})"
    )
    return openui, copy["tts"]
