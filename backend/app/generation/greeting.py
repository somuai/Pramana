"""Strict pure-greeting & identity handler across EN, HI (Devanagari + Hinglish), and BN (Bengali + Banglish)."""

from __future__ import annotations

import json
import re
import unicodedata

from app.voice.lang import SupportedLang, detect_query_language

_CLAUSE_SPLIT_RE = re.compile(r"[,!?.।॥;:\-]+")
_ADDRESS_NAME_RE = re.compile(r"\b(?:pramana|assistant|ai|there|friend|bro|boss|sir|madam|yar|yaar|bondhu)\b", re.IGNORECASE)

_EN_CLAUSES = re.compile(
    r"^(?:"
    r"hi+|hello+|helo|hey+|yo|greetings|good\s+(?:morning|afternoon|evening|night)"
    r"|how\s+(?:are|r)\s+(?:you|u)(?:\s+doing)?|how\s+(?:is|s)\s+it\s+going|what'?s\s+up|whats\s+up|sup|how\s+do\s+you\s+do"
    r"|who\s+(?:are|r)\s+(?:you|u)|what\s+(?:are|r)\s+(?:you|u)|introduce\s+yourself|tell\s+me\s+about\s+yourself"
    r"|what\s+(?:can|do)\s+(?:you|u)\s+do|how\s+can\s+(?:you|u)\s+help|help(?:\s+me)?"
    r")$",
    re.IGNORECASE,
)

_HI_DEV_CLAUSES = re.compile(
    r"^(?:"
    r"नमस्ते|नमस्कार|प्रणाम|हैलो|हेलो|हाय|सुप्रभात|शुभ\s+(?:प्रभात|संध्या)"
    r"|(?:आप|तुम)?\s*कैसे\s+(?:हैं|हो)(?:\s+(?:आप|तुम))?|क्या\s+हाल\s+(?:है|हैं|चाल\s+है)|सब\s+ठीक(?:\s+है)?"
    r"|(?:आप|तुम)\s+कौन\s+(?:हैं|हो)|तुम्हारा\s+नाम\s+क्या\s+है|आपका\s+नाम\s+क्या\s+है"
    r"|(?:आप|तुम)\s+क्या\s+(?:कर\s+सकते\s+(?:हैं|हो)|करते\s+(?:हैं|हो)|कर\s+रहे\s+हो)"
    r")$",
    re.UNICODE,
)

_HINGLISH_CLAUSES = re.compile(
    r"^(?:"
    r"namaste|namaskar|pranam|pranaam|suprabhat|shubh\s+sandhya"
    r"|(?:aap|tum)?\s*kaise\s+(?:ho|hain|hai)(?:\s+(?:aap|tum))?"
    r"|kya\s+haal(?:\s+(?:hai|hain|chaal|chal))?|sab\s+(?:theek|thik)(?:\s+hai)?"
    r"|(?:aap|tum)\s+(?:kaun|kon)\s+(?:ho|hain|hai)|(?:kaun|kon)\s+(?:ho|hain)\s+(?:tum|aap)"
    r"|tumhara\s+naam\s+kya\s+hai|aapka\s+naam\s+kya\s+hai"
    r"|(?:aap|tum)\s+kya\s+(?:kar\s+sakte\s+(?:ho|hain)|karte\s+(?:ho|hain)|krte\s+ho)"
    r")$",
    re.IGNORECASE,
)

_BN_SCRIPT_CLAUSES = re.compile(
    r"^(?:"
    r"হ্যালো|হাই|হেলো|নমস্কার|আসসালামু\s+আলাইকুম|শুভ\s+(?:সকাল|অপরাহ্ণ|সন্ধ্যা|রাত্রি)"
    r"|(?:তুমি|আপনি)?\s*কেমন\s+(?:আছো|আছ|আছেন)(?:\s+(?:তুমি|আপনি))?|সব\s+ভালো(?:\s+তো)?"
    r"|(?:তুমি|আপনি)\s+কে|তোমার\s+নাম\s+কী|আপনার\s+নাম\s+কী"
    r"|(?:তুমি|আপনি)\s+(?:কী|কি)\s+(?:করো|কর|করেন|করতে\s+(?:পারো|পারেন))"
    r")$",
    re.UNICODE,
)

_BANGLISH_CLAUSES = re.compile(
    r"^(?:"
    r"nomoshkar|nomoskar|assalamu\s+alaikum|subho\s+(?:sokal|sandhya|shondha)"
    r"|(?:tumi|apni)?\s*kemon\s+(?:acho|achho|achen|achhen|aacho)(?:\s+(?:tumi|apni))?"
    r"|(?:tumi|apni)\s+bhalo\s+(?:acho|achen)|val[oa]\s+(?:acho|achen)"
    r"|(?:tumi|apni)\s+ke|tomar\s+naam\s+ki|apnar\s+naam\s+ki"
    r"|(?:tumi|apni)\s+ki\s+(?:koro|koren|korcho|korte\s+(?:paro|paren))"
    r")$",
    re.IGNORECASE,
)

_SALUTATION_PREFIX_RE = re.compile(
    r"^(?:hi+|hello+|helo|hey+|yo|namaste|namaskar|nomoshkar|nomoskar|pranam|"
    r"नमस्ते|नमस्कार|प्रणाम|हैलो|हेलो|হ্যালো|হাই|নমস্কার)\s+",
    re.IGNORECASE | re.UNICODE,
)

_GREETING_COPY = {
    "en": {
        "title": "Pramana · Enterprise Evidence Assistant",
        "prose": (
            "Hello! I am doing well—I am **Pramana**, your grounded enterprise knowledge assistant for English, Hindi, and Bengali documents. "
            "Ask me any policy, SLA, architecture, or runbook question; every claim is backed by hybrid retrieval and exact `[doc_name, p. X]` citations, "
            "and I abstain automatically whenever verified evidence is missing."
        ),
        "tts": "Hello! I am Pramana, your multilingual enterprise knowledge assistant. How can I help you with your indexed documents today?",
        "metrics": [
            {"label": "Languages", "value": "EN · HI · BN", "unit": "Multilingual RAG & Voice", "status": "ok"},
            {"label": "Grounding", "value": "Two-Stage", "unit": "Pre-LLM Abstention + Citations", "status": "info"},
        ],
    },
    "hi": {
        "title": "प्रमाणा · एंटरप्राइज़ साक्ष्य सहायक",
        "prose": (
            "नमस्ते! मैं बिल्कुल ठीक हूँ। मैं **प्रमाणा** हूँ—अंग्रेज़ी, हिंदी और बंगाली दस्तावेज़ों के लिए आपका प्रमाण-आधारित एंटरप्राइज़ ज्ञान सहायक। "
            "आप नीतियों, SLA, सुरक्षा नियंत्रण या संचालन प्रक्रियाओं से जुड़ा कोई भी प्रश्न पूछ सकते हैं; हर उत्तर सटीक `[doc_name, p. X]` प्रमाण के साथ दिया जाता है।"
        ),
        "tts": "नमस्ते! मैं बिल्कुल ठीक हूँ। मैं प्रमाणा हूँ, आपका बहुभाषी एंटरप्राइज़ ज्ञान सहायक। आप अपने दस्तावेज़ों से जुड़ा कोई भी प्रश्न पूछ सकते हैं।",
        "metrics": [
            {"label": "समर्थित भाषाएँ", "value": "EN · HI · BN", "unit": "अंग्रेज़ी, हिंदी, बंगाली", "status": "ok"},
            {"label": "सत्यापन", "value": "Two-Stage", "unit": "प्रमाण-आधारित उत्तर", "status": "info"},
        ],
    },
    "bn": {
        "title": "প্রমাণ · এন্টারপ্রাইজ তথ্য সহায়ক",
        "prose": (
            "নমস্কার! আমি ভালো আছি। আমি **প্রমাণ**—ইংরেজি, হিন্দি এবং বাংলা নথিপত্রের জন্য আপনার যাচাইকৃত এন্টারপ্রাইজ জ্ঞান সহায়ক। "
            "আমি আপনার নথি থেকে নিরাপত্তা নীতি, SLA বা ক্লাউড নির্দেশিকা খুঁজে সুনির্দিষ্ট `[doc_name, p. X]` উদ্ধৃতি সহ উত্তর দিতে পারি।"
        ),
        "tts": "নমস্কার! আমি ভালো আছি। আমি প্রমাণ, আপনার বহুভাষিক এন্টারপ্রাইজ তথ্য সহায়ক। আপনি আপনার নথি থেকে যেকোনো প্রশ্ন জিজ্ঞাসা করতে পারেন।",
        "metrics": [
            {"label": "সমর্থিত ভাষা", "value": "EN · HI · BN", "unit": "ইংরেজি, হিন্দি, বাংলা", "status": "ok"},
            {"label": "যাচাইকরণ", "value": "Two-Stage", "unit": "উদ্ধৃতি-যাচাইকৃত উত্তর", "status": "info"},
        ],
    },
}


def _classify_clause(clause: str) -> str | None:
    """Return 'en' | 'hi' | 'bn' if clause is strictly conversational greeting/identity, else None."""
    c = " ".join(_ADDRESS_NAME_RE.sub("", clause).split()).strip()
    if not c:
        return "neutral"

    # Strip optional inline leading salutation so phrases like 'hi tumi ke' match cleanly
    stripped = _SALUTATION_PREFIX_RE.sub("", c).strip()
    candidates = [c] + ([stripped] if stripped and stripped != c else [])

    for cand in candidates:
        if _BN_SCRIPT_CLAUSES.match(cand) or _BANGLISH_CLAUSES.match(cand):
            return "bn"
        if _HI_DEV_CLAUSES.match(cand) or _HINGLISH_CLAUSES.match(cand):
            return "hi"
        if _EN_CLAUSES.match(cand):
            return "en"
    return None


def analyze_greeting(
    query: str, lang_override: str | None = None
) -> tuple[bool, SupportedLang]:
    """Check whether query consists strictly of salutations/status/identity checks and resolve language."""
    clean = unicodedata.normalize("NFC", query).strip()
    if not clean or len(clean) > 96:
        return False, detect_query_language(clean, lang_override)

    # Reject any query containing numbers/codes or doc references cleanly
    if re.search(r"\d", clean):
        return False, detect_query_language(clean, lang_override)

    raw_clauses = [part.strip() for part in _CLAUSE_SPLIT_RE.split(clean) if part.strip()]
    if not raw_clauses:
        return False, detect_query_language(clean, lang_override)

    detected_langs: list[str] = []
    for clause in raw_clauses:
        cls = _classify_clause(clause)
        if cls is None:
            return False, detect_query_language(clean, lang_override)
        if cls in ("en", "hi", "bn"):
            detected_langs.append(cls)

    if not detected_langs:
        return False, detect_query_language(clean, lang_override)

    if lang_override in ("en", "hi", "bn"):
        return True, lang_override  # type: ignore[return-value]

    # Prefer Indic script/Hinglish/Banglish over generic 'hi'/'hello' prefix when mixed
    if "bn" in detected_langs:
        return True, "bn"
    if "hi" in detected_langs:
        return True, "hi"
    return True, detect_query_language(clean, None)


def is_pure_greeting(query: str) -> bool:
    """Return True strictly when query is a conversational greeting, status, or identity check."""
    is_greet, _ = analyze_greeting(query)
    return is_greet


def build_greeting_openui(lang: str) -> tuple[str, str]:
    """Build an editorial OpenUI 1.0 Stack capability card at $0.00 cost."""
    copy = _GREETING_COPY.get(lang, _GREETING_COPY["en"])
    metrics = copy["metrics"]
    m0 = metrics[0]
    m1 = metrics[1]
    followups_by_lang = {
        "en": [
            "Build an executive breakdown of our API rate limits, burst quotas, and monthly uptime SLAs across all tiers.",
            "Compare NIST controls SC-7(4) and SC-7(5) in a structured compliance view.",
        ],
        "hi": [
            "कर्मचारी अवकाश और यात्रा व्यय नीति के प्रमुख नियम क्या हैं?",
            "डेटा गोपनीयता एवं सुरक्षा मानक के अंतर्गत एन्क्रिप्शन और ऑडिट नियम क्या हैं?",
        ],
        "bn": [
            "তথ্য নিরাপত্তা ও অ্যাক্সেস নীতি অনুযায়ী মূল নিয়মাবলী কী কী?",
            "ক্লাউড ব্যয় ও ভেন্ডর নির্দেশিকার বাজেট সীমা কত?",
        ],
    }
    fu_list = followups_by_lang.get(lang, followups_by_lang["en"])

    lines = [
        "root = Stack([intro_card, followups])",
        "intro_card = Card([hdr, body, caps])",
        f"hdr = CardHeader({json.dumps(copy['title'], ensure_ascii=False)}, null)",
        f"body = MarkDownRenderer({json.dumps(copy['prose'], ensure_ascii=False)})",
        "caps = SnippetCardBlock([cap1, cap2])",
        (
            f"cap1 = SnippetCardItem(\"lang\", "
            f"IconText(Icon(\"languages\", \"text\"), \"neutral\", \"m\", {json.dumps(m0['label'], ensure_ascii=False)}, {json.dumps(m0['unit'], ensure_ascii=False)}, false, \"horizontal\"), "
            f"BoldText(\"text\", {json.dumps(m0['value'], ensure_ascii=False)}))"
        ),
        (
            f"cap2 = SnippetCardItem(\"grounding\", "
            f"IconText(Icon(\"shield-check\", \"security\"), \"neutral\", \"m\", {json.dumps(m1['label'], ensure_ascii=False)}, {json.dumps(m1['unit'], ensure_ascii=False)}, false, \"horizontal\"), "
            f"BoldText(\"text\", {json.dumps(m1['value'], ensure_ascii=False)}))"
        ),
        "followups = FollowUpBlock([fu1, fu2])",
        f"fu1 = FollowUpItem({json.dumps(fu_list[0], ensure_ascii=False)})",
        f"fu2 = FollowUpItem({json.dumps(fu_list[1], ensure_ascii=False)})",
    ]
    return "\n".join(lines), copy["tts"]


_CLARIFY_EMPTY_COPY = {
    "en": {
        "title": "Tell Me What You'd Like Explained",
        "prose": (
            "I don't have an earlier question in this conversation yet. "
            "Ask about a specific policy, security control, financial metric, or document section—and if anything feels unclear afterwards, "
            "just ask me to simplify, give an example, or translate into Hindi or Bengali."
        ),
        "tts": "I don't have an earlier question in this chat yet. Please tell me which policy, control, or document topic you would like me to explain.",
    },
    "hi": {
        "title": "कृपया विषय बताएँ जिसे मैं समझाऊँ",
        "prose": (
            "इस बातचीत में अभी कोई पिछला प्रश्न नहीं है। "
            "कृपया बताएँ कि आप किस नीति, सुरक्षा नियंत्रण (जैसे NIST SC-7(4)), या दस्तावेज़ के किस हिस्से को समझना चाहते हैं—उसके बाद मैं उसे सरल शब्दों या उदाहरण के साथ समझा दूँगा।"
        ),
        "tts": "इस बातचीत में अभी कोई पिछला प्रश्न नहीं है। कृपया बताएँ कि आप किस नीति या विषय को सरल शब्दों में समझना चाहते हैं।",
    },
    "bn": {
        "title": "আপনি কোন বিষয়টি বুঝতে চান তা জানান",
        "prose": (
            "এই কথোপকথনে এখনো কোনো পূর্ববর্তী প্রশ্ন নেই। "
            "অনুগ্রহ করে জানান আপনি কোন নীতি, নিরাপত্তা নিয়ন্ত্রণ (যেমন NIST SC-7(4)), বা নথির কোন অংশটি সহজভাবে বুঝতে চান—আমি সাথে সাথে উদাহরণসহ বুঝিয়ে দেব।"
        ),
        "tts": "এই কথোপকথনে এখনো কোনো আগের প্রশ্ন নেই। অনুগ্রহ করে জানান আপনি কোন নীতি বা বিষয়টি সহজভাবে বুঝতে চান।",
    },
}


def build_clarification_needed_openui(lang: str) -> tuple[str, str]:
    """Build a helpful localized OpenUI 1.0 prompt when a user asks for clarification with no prior turn."""
    copy = _CLARIFY_EMPTY_COPY.get(lang, _CLARIFY_EMPTY_COPY["en"])
    followups_by_lang = {
        "en": [
            "What does NIST control SC-7(4) require?",
            "What are the Tier-0 RPO and RTO targets?",
        ],
        "hi": [
            "कर्मचारी अवकाश और यात्रा व्यय नीति के प्रमुख नियम क्या हैं?",
            "NIST नियंत्रण SC-7(4) क्या आवश्यक करता है?",
        ],
        "bn": [
            "তথ্য নিরাপত্তা ও অ্যাক্সেস নীতি অনুযায়ী মূল নিয়মাবলী কী কী?",
            "NIST নিয়ন্ত্রণ SC-7(4) কী প্রয়োজন করে?",
        ],
    }
    fu_list = followups_by_lang.get(lang, followups_by_lang["en"])
    lines = [
        "root = Stack([clarify_card, followups])",
        "clarify_card = Card([hdr, body])",
        f"hdr = CardHeader({json.dumps(copy['title'], ensure_ascii=False)}, null)",
        f"body = MarkDownRenderer({json.dumps(copy['prose'], ensure_ascii=False)})",
        "followups = FollowUpBlock([fu1, fu2])",
        f"fu1 = FollowUpItem({json.dumps(fu_list[0], ensure_ascii=False)})",
        f"fu2 = FollowUpItem({json.dumps(fu_list[1], ensure_ascii=False)})",
    ]
    return "\n".join(lines), copy["tts"]


_CATALOG_QUERY_RE = re.compile(
    r"^(?:please\s+|can you\s+|could you\s+)?"
    r"(?:"
    r"(?:what|which)\s+(?:documents?|docs|files?|pdfs?|policies|reports?)\s+"
    r"(?:are\s+(?:in\s+here|uploaded|indexed|loaded|available|in\s+the\s+(?:knowledge\s+base|corpus|system|workspace))|do\s+(?:you|we)\s+have)"
    r"|(?:list|show|display)\s+(?:all\s+|the\s+)?(?:uploaded\s+|indexed\s+|available\s+)?(?:documents?|docs|files?|pdfs?|policies|reports?|knowledge\s+base)(?:\s+(?:in\s+here|uploaded|indexed|loaded|available|in\s+(?:the\s+)?(?:knowledge\s+base|corpus|system|workspace|hindi|bengali|english)))?"
    r"|(?:how\s+many)\s+(?:documents?|docs|files?|pdfs?|policies|reports?)\s+(?:are\s+(?:uploaded|indexed|loaded|available|in\s+here)|do\s+(?:you|we)\s+have)"
    r"|.*(?:कौन[- ]?कौन\s*(?:से|सी)?\s+(?:दस्तावेज़|फाइलें?|फ़ाइलें?|पीडीएफ)|कितन[ेी]\s+(?:दस्तावेज़|फाइलें?|फ़ाइलें?)).*(?:हैं|अपलोड).*"
    r"|.*(?:কী\s+কী|কোন\s+কোন|কতগুলো)\s+(?:নথি|ডকুমেন্ট|ফাইল|পিডিএফ).*(?:আছে|আপলোড).*"
    r"|\b(?:kitn[ei]|kaun\s+kaun\s+s[ei])\s+(?:files?|documents?|pdfs?)\s+(?:hain|hai|loaded|uploaded)\b"
    r"|\b(?:ki\s+ki|kon\s+kon)\s+(?:file|files|document|documents|pdf)\s+(?:ache|achhe|aachen)\b"
    r")\s*[?.।!]*$",
    re.IGNORECASE | re.UNICODE,
)

_EMPTY_CORPUS_COPY = {
    "en": {
        "title": "No Documents Indexed Yet",
        "verdict": "Upload a PDF or TXT document in the left Knowledge Base rail (or click Add PDF) to start asking grounded questions.",
        "tts": "Your knowledge base is currently empty. Please upload a PDF or text document in the left sidebar first.",
    },
    "hi": {
        "title": "अभी कोई दस्तावेज़ अपलोड नहीं है",
        "verdict": "प्रमाण-आधारित उत्तर पाने के लिए कृपया बाईं ओर Knowledge Base में PDF या TXT फ़ाइल अपलोड करें।",
        "tts": "आपका ज्ञान आधार अभी खाली है। कृपया पहले बाईं ओर कोई PDF या टेक्स्ट फ़ाइल अपलोड करें।",
    },
    "bn": {
        "title": "এখনও কোনো নথি আপলোড করা হয়নি",
        "verdict": "প্রমাণ-ভিত্তিক উত্তর পেতে বাম দিকের Knowledge Base থেকে একটি PDF বা TXT নথি আপলোড করুন।",
        "tts": "আপনার নলেজ বেস বর্তমানে খালি। অনুগ্রহ করে প্রথমে একটি PDF বা টেক্সট ফাইল আপলোড করুন।",
    },
}


def is_catalog_inventory_query(query: str) -> bool:
    """Return True strictly for workspace corpus-inventory questions (what files/docs are loaded)."""
    clean = unicodedata.normalize("NFC", query or "").strip()
    if not clean or len(clean) > 140:
        return False
    return bool(_CATALOG_QUERY_RE.match(clean))


def build_empty_corpus_openui(lang: str) -> tuple[str, str]:
    """Emit a localized OpenUI 1.0 upload prompt when 0 documents are indexed."""
    copy = _EMPTY_CORPUS_COPY.get(lang, _EMPTY_CORPUS_COPY["en"])
    lines = [
        "root = Stack([hdr, verdict])",
        f"hdr = CardHeader({json.dumps(copy['title'], ensure_ascii=False)}, null)",
        f'verdict = Callout("warning", {json.dumps(copy["title"], ensure_ascii=False)}, {json.dumps(copy["verdict"], ensure_ascii=False)})',
    ]
    return "\n".join(lines), copy["tts"]


def build_catalog_openui(
    docs: list[dict],
    corpus_version: int,
    lang: str,
) -> tuple[str, str]:
    """Build a scannable OpenUI 1.0 inventory dashboard from live PostgreSQL documents rows."""
    if not docs:
        return build_empty_corpus_openui(lang)

    total_docs = len(docs)
    total_pages = sum(int(d.get("page_count") or 0) for d in docs)
    langs_present = sorted({str(d.get("language") or "en").upper() for d in docs})
    langs_str = " · ".join(langs_present)

    titles_by_lang = {
        "en": ("Indexed Knowledge Base", "Corpus Summary", f"{total_docs} documents totaling {total_pages} pages are indexed across {langs_str} (corpus v{corpus_version})."),
        "hi": ("अनुक्रमित ज्ञान आधार", "सारांश", f"{total_docs} दस्तावेज़ ({total_pages} पृष्ठ) {langs_str} में अनुक्रमित हैं (corpus v{corpus_version})।"),
        "bn": ("ইনডেক্সকৃত নলেজ বেস", "সারসংক্ষেপ", f"মোট {total_docs}টি নথি ({total_pages} পৃষ্ঠা) {langs_str} ভাষায় ইনডেক্স করা আছে (corpus v{corpus_version})।"),
    }
    hdr_title, verdict_title, verdict_desc = titles_by_lang.get(lang, titles_by_lang["en"])

    shown = docs[:12]
    col_names = [str(d.get("filename") or "document") for d in shown]
    col_langs = [str(d.get("language") or "en").upper() for d in shown]
    col_pages = [f"{int(d.get('page_count') or 0)}p" for d in shown]
    col_chunks = [str(int(d.get("chunk_count") or 0)) for d in shown]

    lines = [
        "root = Stack([hdr, verdict, kpis, tbl, followups])",
        f"hdr = CardHeader({json.dumps(hdr_title, ensure_ascii=False)}, {json.dumps(f'Live PostgreSQL catalog · v{corpus_version}', ensure_ascii=False)})",
        f'verdict = Callout("info", {json.dumps(verdict_title, ensure_ascii=False)}, {json.dumps(verdict_desc, ensure_ascii=False)})',
        "kpis = SnippetCardBlock([k_docs, k_pages, k_langs])",
        f'k_docs = SnippetCardItem("docs", IconText(Icon("file-text", "files"), "neutral", "m", "Documents", "Indexed", false, "horizontal"), BoldText("number", {json.dumps(str(total_docs))}))',
        f'k_pages = SnippetCardItem("pages", IconText(Icon("book-open", "general"), "neutral", "m", "Pages", "Total", false, "horizontal"), BoldText("number", {json.dumps(str(total_pages))}))',
        f'k_langs = SnippetCardItem("langs", IconText(Icon("languages", "text"), "neutral", "m", "Languages", "Active", false, "horizontal"), BoldText("text", {json.dumps(langs_str)}))',
        (
            "tbl = Table(["
            f"Col(\"Document\", {json.dumps(col_names, ensure_ascii=False)}), "
            f"Col(\"Lang\", {json.dumps(col_langs, ensure_ascii=False)}), "
            f"Col(\"Pages\", {json.dumps(col_pages, ensure_ascii=False)}), "
            f"Col(\"Chunks\", {json.dumps(col_chunks, ensure_ascii=False)})"
            "])"
        ),
        "followups = FollowUpBlock([fu1, fu2])",
        'fu1 = FollowUpItem("Compare NIST controls SC-7(4) and SC-7(5)")',
        'fu2 = FollowUpItem("Compare standard SSO session lifetime versus privileged administrative sessions")',
    ]
    return "\n".join(lines), verdict_desc
