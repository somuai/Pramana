"""Strict pure-greeting & identity handler (keeps Stage-1 abstention 100% intact for factual probes)."""

from __future__ import annotations

import json
import re
import unicodedata

# Matches strictly conversational salutations / identity questions with zero factual topic words.
_PURE_GREETING_RE = re.compile(
    r"^(?:"
    r"(?:hi|hello|hey|hii+|helo|greetings|good\s+(?:morning|afternoon|evening)|yo)"
    r"(?:[\s,!.\-]+(?:pramana|there|assistant|ai|friend|who\s+(?:are|r)\s+(?:you|u)|what\s+(?:are|r)\s+(?:you|u)|what\s+can\s+(?:you|u)\s+do))?"
    r"|(?:who\s+(?:are|r)\s+(?:you|u)|what\s+(?:are|r)\s+(?:you|u)|introduce\s+yourself|what\s+can\s+(?:you|u)\s+do|help)"
    r"|(?:नमस्ते|नमस्कार|प्रणाम|हैलो|हेलो|आप\s+कौन\s+हैं|तुम\s+कौन\s+हो)"
    r"|(?:হ্যালো|নমস্কার|আসসালামু\s+আলাইকুম|আপনি\s+কে|তুমি\s+কে)"
    r")[?!.,\s]*$",
    re.IGNORECASE | re.UNICODE,
)

_GREETING_COPY = {
    "en": {
        "title": "Pramana · Enterprise Evidence Assistant",
        "prose": (
            "Hello! I am **Pramana**, your grounded enterprise knowledge assistant for English, Hindi, and Bengali documents. "
            "Ask any policy, SLA, architecture, or runbook question—every claim is backed by hybrid retrieval and exact `[doc_name, p. X]` verification, "
            "and I abstain automatically whenever evidence is missing."
        ),
        "tts": "Hello! I am Pramana, your multilingual enterprise evidence assistant. Ask me any question from the indexed English, Hindi, or Bengali documents.",
        "metrics": [
            {"label": "Languages", "value": "EN · HI · BN", "unit": "Multilingual RAG & Voice", "status": "ok"},
            {"label": "Grounding", "value": "Two-Stage", "unit": "Pre-LLM Abstention + Citations", "status": "info"},
        ],
    },
    "hi": {
        "title": "प्रमाणा · एंटरप्राइज़ साक्ष्य सहायक",
        "prose": (
            "नमस्ते! मैं **प्रमाणा** हूँ—अंग्रेज़ी, हिंदी और बंगाली दस्तावेज़ों के लिए आपका प्रमाण-आधारित सहायक। "
            "आप नीतियों, SLA, सुरक्षा या संचालन प्रक्रियाओं से जुड़ा कोई भी प्रश्न पूछ सकते हैं।"
        ),
        "tts": "नमस्ते! मैं प्रमाणा हूँ, आपका बहुभाषी एंटरप्राइज़ ज्ञान सहायक। कृपया अपना प्रश्न पूछें।",
        "metrics": [
            {"label": "समर्थित भाषाएँ", "value": "EN · HI · BN", "unit": "अंग्रेज़ी, हिंदी, बंगाली", "status": "ok"},
            {"label": "सत्यापन", "value": "Two-Stage", "unit": "प्रमाण-आधारित उत्तर", "status": "info"},
        ],
    },
    "bn": {
        "title": "প্রমাণ · এন্টারপ্রাইজ তথ্য সহায়ক",
        "prose": (
            "নমস্কার! আমি **প্রমাণ**—ইংরেজি, হিন্দি এবং বাংলা নথিপত্রের জন্য আপনার যাচাইকৃত এন্টারপ্রাইজ সহায়ক। "
            "নিরাপত্তা নীতি, SLA বা ক্লাউড নির্দেশিকা সম্পর্কে যেকোনো প্রশ্ন জিজ্ঞাসা করতে পারেন।"
        ),
        "tts": "নমস্কার! আমি প্রমাণ, আপনার বহুভাষিক এন্টারপ্রাইজ তথ্য সহায়ক। অনুগ্রহ করে আপনার প্রশ্ন করুন।",
        "metrics": [
            {"label": "সমর্থিত ভাষা", "value": "EN · HI · BN", "unit": "ইংরেজি, হিন্দি, বাংলা", "status": "ok"},
            {"label": "যাচাইকরণ", "value": "Two-Stage", "unit": "উদ্ধৃতি-যাচাইকৃত উত্তর", "status": "info"},
        ],
    },
}


def is_pure_greeting(query: str) -> bool:
    """Return True strictly when query is a brief salutation or assistant identity check."""
    clean = unicodedata.normalize("NFC", query).strip()
    if not clean or len(clean) > 64:
        return False
    return bool(_PURE_GREETING_RE.match(clean))


def build_greeting_openui(lang: str) -> tuple[str, str]:
    """Build an editorial AnswerProse + MetricGrid capability card at $0.00 cost."""
    copy = _GREETING_COPY.get(lang, _GREETING_COPY["en"])
    openui = (
        f"root = AnswerProse("
        f"{json.dumps(copy['title'], ensure_ascii=False)}, "
        f"{json.dumps(copy['prose'], ensure_ascii=False)}, "
        "[intro_metrics])\n"
        f"intro_metrics = MetricGrid({json.dumps(copy['metrics'], ensure_ascii=False)})"
    )
    return openui, copy["tts"]
