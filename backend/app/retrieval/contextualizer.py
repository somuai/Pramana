"""History-aware follow-up query rewriter (never leaks prior assistant claims as evidence)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import re
import unicodedata
from typing import Literal

import structlog

from app.core.sessions import HistoryTurn
from app.generation.greeting import is_pure_greeting
from app.generation.llm_gateway import BaseLLMProvider
from app.voice.lang import SupportedLang, detect_explicit_language_request

logger = structlog.get_logger(__name__)

ClarificationStyle = Literal["simplify", "example", "summarize", "elaborate", "translate"]


@dataclass(slots=True)
class ClarificationIntent:
    """Structured interpretation of conversational/pedagogical clarification follow-ups."""

    is_clarification: bool
    style: ClarificationStyle | None = None
    requested_lang: SupportedLang | None = None
    topic_query: str | None = None
    needs_topic_prompt: bool = False


_FOLLOWUP_PATTERNS = re.compile(
    r"(\b(it|its|that|this|those|these|they|them|their|both|neither|same|above|previous|former|latter)\b"
    r"|^\s*(what about|how about|and what|and how|compare|elaborate|explain|simplify|summarize|translate|repeat|re-explain|clarify|give an example|why|how)\b"
    r"|(don'?t understand|didn'?t understand|not clear|unclear|confused|plain english|simple words)"
    r"|(इसके|उसकी|उसका|उनका|दोनों|और क्या|तुलना|इसके बारे|समझ नहीं|समझाओ|समझाइए|आसान|सरल|दोबारा|दुबारा)"
    r"|(samajh|samjhao|samjhaiye|batao|bataiye|dobara|dubara|aasan|saral)"
    r"|(এটি|সেটি|তাদের|উভয়|আরও|তুলনা|বুঝতে পার|বুঝিনি|বোঝাও|বুঝিয়ে|সহজ করে|আবার বল)"
    r"|(bujhte|parini|parchina|bujhini|bujhiye|bujhao|sohoj|shohoj))",
    re.IGNORECASE | re.UNICODE,
)

_META_CLARIFY_SIGNAL_RE = re.compile(
    r"(\b(?:don'?t\s+understand|do\s+not\s+understand|did\s+not\s+understand|didn'?t\s+understand"
    r"|not\s+clear|unclear|confused|confusion|make\s+(?:it|this|that)\s+simple|simplify"
    r"|explain\s+(?:it|this|that|again)|re-?explain|explain\s+in\s+simple|simple\s+words|simple\s+terms"
    r"|plain\s+english|layman|eli5|break\s+(?:it|this|that)\s+down|what\s+does\s+(?:it|this|that)\s+mean"
    r"|what\s+do\s+you\s+mean|say\s+(?:it|that)\s+again|repeat\s+(?:it|that)|pardon|clarify"
    r"|elaborate|explain\s+more|tell\s+me\s+more|go\s+deeper|summarize|summary|tldr|tl;dr|briefly|in\s+short"
    r"|translate(?:\s+(?:it|this|that))?|(?:give|show)\s+(?:me\s+)?an?\s+example|for\s+example|for\s+instance)\b"
    r"|^\s*(?:explain|why|how|what|example|summarize|translate)\s*\??\s*$"
    r"|समझ\s*(?:में\s*)?नहीं|नहीं\s+समझ|स्पष्ट\s+नहीं|आसान\s+(?:भाषा|शब्दों)|सरल\s+(?:भाषा|शब्दों)"
    r"|फिर\s+से\s+(?:समझा|बता)|दोबारा\s+(?:समझा|बता)|दुबारा\s+(?:समझा|बता)|समझाओ|समझाइए|उदाहरण|संक्षेप\s+में"
    r"|\b(?:samajh\s+(?:me\s+)?(?:nahi|nhi)|(?:nahi|nhi)\s+samjha|aasan\s+bhasha|saral\s+bhasha|samjhao|samjhaiye|bataiye|dubara|dobara|udaharan|misaal)\b"
    r"|বুঝতে\s+পার(?:ি\s*নি|ছি\s*না)|বুঝি\s*নি|বুঝিনি|স্পষ্ট\s+নয়|সহজ\s+(?:করে|ভাষায়)|আবার\s+(?:বলো|বলুন|বোঝাও)|আরেকবার"
    r"|বুঝিয়ে\s+(?:বলো|বলুন|দাও)|বোঝাও|উদাহরণ|সংক্ষেপে"
    r"|\b(?:bujhte\s+par(?:ini|i\s+ni|china)|bujhini|bujhlam\s+na|sohoj\s+kore|shohoj\s+kore|sohoj\s+bhashay|bujhiye\s+(?:bolo|bolun)|bujhao|abar\s+bolo|udahoron)\b)",
    re.IGNORECASE | re.UNICODE,
)

_META_STOPWORDS = frozenset({
    # English conversational & clarification scaffolding
    "i", "me", "my", "we", "you", "your", "it", "its", "this", "that", "these", "those", "there",
    "do", "don", "dont", "did", "didnt", "didn", "can", "could", "would", "will", "please", "pls",
    "is", "are", "was", "were", "be", "not", "no", "too", "very", "more", "again", "clearly", "clear",
    "unclear", "confused", "understand", "understood", "mean", "meaning", "does", "explain", "reexplain",
    "simplify", "simple", "simpler", "easy", "easier", "plain", "terms", "words", "language", "layman",
    "eli5", "break", "down", "say", "tell", "repeat", "clarify", "elaborate", "detail", "details",
    "deeper", "summarize", "summary", "tldr", "briefly", "brief", "short", "version", "bullet", "points",
    "translate", "translation", "give", "show", "example", "examples", "instance", "why", "how", "what",
    "about", "into", "in", "to", "for", "of", "the", "a", "an", "with", "on", "as", "make", "just",
    "hindi", "bengali", "bangla", "english", "hinglish",
    # Hinglish & Devanagari scaffolding
    "mujhe", "mujhko", "mera", "aap", "tum", "samajh", "samjhao", "samjha", "samjhaiye", "nahi", "nhi",
    "na", "aaya", "aayi", "aasan", "saral", "bhasha", "shabd", "shabdon", "batao", "bataiye", "bolo",
    "kaise", "kyun", "kyon", "kya", "matlab", "kripya", "dubara", "dobara", "phir", "fir", "se", "iska",
    "iski", "iske", "yeh", "woh", "mein", "me", "main", "karo", "kijiye", "udaharan", "misaal", "chahiye",
    "मुझे", "मुझको", "मैं", "आप", "तुम", "यह", "इसे", "इसको", "वह", "उसे", "समझ", "समझाओ", "समझाइए",
    "नहीं", "आया", "आई", "में", "म", "आसान", "सरल", "भाषा", "शब्दों", "बताओ", "बताइए", "फिर", "से",
    "दोबारा", "दुबारा", "क्या", "मतलब", "कृपया", "उदाहरण", "संक्षेप", "विस्तार", "स्पष्ट", "क्लियर",
    "हिंदी", "हिन्दी", "बंगाली", "अंग्रेजी", "अंग्रेज़ी", "है", "हैं", "करो", "कीजिए", "दीजिए", "दो", "साथ", "के",
    # Banglish & Bengali scaffolding
    "ami", "amake", "amar", "tumi", "apni", "eta", "ota", "seta", "bujhte", "parini", "pari", "ni",
    "parchina", "bujhini", "bujhlam", "bujhiye", "bujhao", "sohoj", "shohoj", "bhashay", "kore", "banglay",
    "mane", "abar", "arekbar", "ektu", "dekhao", "keno", "kemon", "koro", "bolun", "udahoron",
    "আমি", "আমাকে", "আমার", "তুমি", "আপনি", "এটা", "ওটা", "সেটা", "এটি", "বুঝতে", "পারিনি", "পারি", "নি",
    "পারছি", "না", "বুঝিনি", "বোঝাও", "বুঝিয়ে", "বলো", "বলুন", "দাও", "সহজ", "করে", "ভাষায়", "আবার",
    "আরেকবার", "একটু", "উদাহরণ", "সংক্ষেপে", "বিস্তারিত", "স্পষ্ট", "পরিষ্কার", "বাংলায়", "বাংলাতে", "হিন্দিতে", "ইংরেজিতে",
})

_STYLE_EXAMPLE_RE = re.compile(
    r"(\b(?:example|examples|for\s+instance|illustrate|udaharan|misaal|udahoron)\b|उदाहरण|मिसाल|উদাহরণ)",
    re.IGNORECASE | re.UNICODE,
)
_STYLE_SUMMARIZE_RE = re.compile(
    r"(\b(?:summarize|summary|tldr|tl;dr|briefly|short\s+version|in\s+short|bullet\s+points)\b|संक्षेप|छोटे\s+में|সংক্ষেপে)",
    re.IGNORECASE | re.UNICODE,
)
_STYLE_ELABORATE_RE = re.compile(
    r"(\b(?:elaborate|more\s+detail|in\s+detail|explain\s+more|tell\s+me\s+more|go\s+deeper)\b|^\s*why\??\s*$|विस्तार|और\s+बता|বিস্তারিত|আরও\s+(?:বলো|বলুন|জানাও))",
    re.IGNORECASE | re.UNICODE,
)

_CODE_TOKEN_RE = re.compile(
    r"\b[A-Za-z]{1,10}\d*[-\u2010\u2013][A-Za-z0-9]{1,10}(?:\(\d+\))?(?:-[A-Za-z0-9]+)*(?![A-Za-z0-9_])"
    r"|\b[A-Za-z]{2,8}-\d+(?:\(\d+\))?(?![A-Za-z0-9_])"
)
_CMP_INTENT_RE = re.compile(
    r"(\b(?:compare|comparison|versus|vs\.?|difference|both|contrast)\b|तुलना|दोनों|পার্থক্য|উভয়)",
    re.IGNORECASE | re.UNICODE,
)

# Extract anchor terms (e.g. policy codes, capitalized subjects, or core nouns) from prior USER prompts only
_ANCHOR_NOISE = {
    "what", "where", "when", "which", "whom", "whose", "why", "how",
    "are", "the", "and", "for", "with", "from", "about", "does", "into",
    "tell", "compare", "explain", "give", "list", "between", "both",
    "these", "those", "this", "that", "there", "have", "has", "been",
}

_REWRITE_SYSTEM_PREFIX = (
    "You are a search query condenser for an enterprise RAG retriever. "
    "Rewrite the user's latest follow-up question into ONE standalone, self-contained search question "
    "using ONLY entities and topics from prior USER questions in the conversation. "
    "CRITICAL: If the latest follow-up introduces a NEW control, policy, or tier identifier "
    "(for example SC-7(5) or Tier-1) that differs from the prior turn's identifier (for example SC-7(4) or Tier-0), "
    "carry forward ONLY the neutral framework/document family (such as 'NIST control' or 'service tier') "
    "and NEVER copy the prior identifier's specific subtitle or topic words onto the new identifier. "
    "Do NOT answer the question. Output ONLY the rewritten question on a single line."
)


def needs_contextual_rewrite(query: str, history_turns: list[HistoryTurn]) -> bool:
    """Return True if history exists and the query looks context-dependent."""
    if not history_turns:
        return False
    clean = unicodedata.normalize("NFC", query).strip()
    if not clean or is_pure_greeting(clean):
        return False
    if _FOLLOWUP_PATTERNS.search(clean):
        return True
    # Very brief non-greeting follow-up without its own subject
    words = clean.split()
    return len(words) <= 4 and "?" in clean


def _extract_framework_prefix(prior_question: str) -> str:
    """Extract generic framework noun phrase (e.g. 'NIST control', 'AWS security') without control subtitles."""
    cleaned = _CODE_TOKEN_RE.sub(" ", prior_question)
    tokens = re.findall(r"[A-Za-z\u0900-\u097F\u0980-\u09FF]+", cleaned)
    stop = _ANCHOR_NOISE | {"require", "requires", "required", "say", "says", "define", "defines", "mean", "means"}
    kept: list[str] = []
    for tok in tokens:
        if tok.lower() in stop:
            continue
        kept.append(tok)
        if tok.lower() in {"control", "policy", "standard", "tier", "section", "guideline", "rule", "requirement"}:
            break
        if len(kept) >= 2:
            break
    return " ".join(kept) if kept else "control"


def _norm_turn_text(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text).strip()).lower()


def _detect_clarification_style(
    clean_query: str, requested_lang: SupportedLang | None
) -> ClarificationStyle:
    if _STYLE_EXAMPLE_RE.search(clean_query):
        return "example"
    if _STYLE_SUMMARIZE_RE.search(clean_query):
        return "summarize"
    if _STYLE_ELABORATE_RE.search(clean_query):
        return "elaborate"
    if requested_lang is not None and not re.search(
        r"(don'?t understand|simple|simpler|explain|समझ|आसान|सरल|বুঝতে|সহজ|bujh|sohoj|samajh)",
        clean_query,
        re.IGNORECASE | re.UNICODE,
    ):
        return "translate"
    return "simplify"


def _non_meta_tokens(clean_query: str) -> list[str]:
    stripped_codes = _CODE_TOKEN_RE.sub(" ", clean_query)
    raw_tokens = re.findall(
        r"[A-Za-z0-9\u0900-\u097F\u0980-\u09FF]+", stripped_codes.lower()
    )
    return [tok for tok in raw_tokens if len(tok) > 1 and tok not in _META_STOPWORDS]


def analyze_clarification(
    raw_query: str,
    history_turns: list[HistoryTurn] | None = None,
) -> ClarificationIntent:
    """Detect meta-cognitive clarification / simplification / translation follow-ups.

    Separates pure pedagogical instructions ("I don't understand it, explain it",
    "मुझे समझ नहीं आया, आसान शब्दों में समझाओ", "ami bujhte parini, bujhiye bolo") from
    the underlying document topic so dense/lexical search and cross-encoder reranking stay crisp.
    """
    clean = unicodedata.normalize("NFC", raw_query or "").strip()
    if not clean or is_pure_greeting(clean):
        return ClarificationIntent(is_clarification=False)

    turns = history_turns or []
    requested_lang = detect_explicit_language_request(clean)
    has_meta_signal = bool(_META_CLARIFY_SIGNAL_RE.search(clean))
    # Also treat explicit bare translation commands like "in Hindi please" / "Banglay" as meta when no topic words exist
    non_meta = _non_meta_tokens(clean)
    codes = list(dict.fromkeys(_CODE_TOKEN_RE.findall(clean)))

    is_pure_meta = (has_meta_signal or requested_lang is not None) and len(non_meta) == 0 and len(codes) == 0
    is_confused_with_code = bool(
        re.search(
            r"(don'?t\s+understand|didn'?t\s+understand|not\s+clear|unclear|confused|"
            r"समझ\s*(?:में\s*)?नहीं|samajh\s*(?:me\s*)?(?:nahi|nhi)|বুঝতে\s+পার|bujhte\s+par)",
            clean,
            re.IGNORECASE | re.UNICODE,
        )
    ) and len(non_meta) <= 1

    if not is_pure_meta and not is_confused_with_code:
        return ClarificationIntent(is_clarification=False)

    style = _detect_clarification_style(clean, requested_lang)
    prior_prompts = _strict_prior_user_prompts(clean, turns)

    # Walk backwards to find the most recent substantive user question (skipping prior meta turns)
    topic_query: str | None = None
    if codes and not is_pure_meta:
        # Match prior prompt containing the same code if available for richer context
        code_lower = {c.lower() for c in codes}
        for prev in reversed(prior_prompts):
            prev_codes = {c.lower() for c in _CODE_TOKEN_RE.findall(prev)}
            if code_lower & prev_codes:
                topic_query = prev
                break
        if topic_query is None:
            topic_query = f"What does {' and '.join(codes)} require?"
    else:
        for idx in range(len(prior_prompts) - 1, -1, -1):
            prev_clean = unicodedata.normalize("NFC", prior_prompts[idx]).strip()
            if not prev_clean or is_pure_greeting(prev_clean):
                continue
            prev_non_meta = _non_meta_tokens(prev_clean)
            prev_codes = _CODE_TOKEN_RE.findall(prev_clean)
            if (_META_CLARIFY_SIGNAL_RE.search(prev_clean) or detect_explicit_language_request(prev_clean)) and not prev_non_meta and not prev_codes:
                continue
            # If the anchor turn itself was a contextual follow-up (e.g. "What about SC-7(5), and compare both?"),
            # expand it against earlier turns so comparison targets aren't lost on Turn 3 clarification.
            if idx > 0 and (_FOLLOWUP_PATTERNS.search(prev_clean) or _CMP_INTENT_RE.search(prev_clean)):
                earlier_turns = [HistoryTurn(role="user", content=p) for p in prior_prompts[:idx]]
                topic_query = _deterministic_rewrite(prev_clean, earlier_turns)
            else:
                topic_query = prev_clean
            break

    if topic_query is None:
        return ClarificationIntent(
            is_clarification=True,
            style=style,
            requested_lang=requested_lang,
            topic_query=None,
            needs_topic_prompt=True,
        )

    return ClarificationIntent(
        is_clarification=True,
        style=style,
        requested_lang=requested_lang,
        topic_query=topic_query,
        needs_topic_prompt=False,
    )


def _strict_prior_user_prompts(raw_query: str, history_turns: list[HistoryTurn]) -> list[str]:
    """Return chronologically ordered prior user prompts, strictly excluding the current query."""
    norm_cur = _norm_turn_text(raw_query)
    prompts = [t.content.strip() for t in history_turns if t.role == "user" and t.content.strip()]
    # Strip trailing repeats of the incoming turn (in case DB already persisted it or user retried)
    while prompts and _norm_turn_text(prompts[-1]) == norm_cur:
        prompts.pop()
    return [p for p in prompts if _norm_turn_text(p) != norm_cur]


def _deterministic_rewrite(raw_query: str, history_turns: list[HistoryTurn]) -> str:
    """Combine prior user-question topic with the follow-up cleanly without leaking prior subtitles."""
    user_prompts = _strict_prior_user_prompts(raw_query, history_turns)
    if not user_prompts:
        return raw_query

    latest_user_topic = user_prompts[-1].rstrip("?.।! ")
    followup = raw_query.strip()

    # Search recent prior user turns backwards for control/policy codes if immediate turn lacked one
    prior_codes: list[str] = []
    anchor_for_framework = latest_user_topic
    for cand in reversed(user_prompts[-4:]):
        found = list(dict.fromkeys(_CODE_TOKEN_RE.findall(cand)))
        if found:
            prior_codes = found
            anchor_for_framework = cand
            break

    new_codes = list(dict.fromkeys(_CODE_TOKEN_RE.findall(followup)))
    prior_lower = {c.lower() for c in prior_codes}
    distinct_new = [c for c in new_codes if c.lower() not in prior_lower]

    if prior_codes and distinct_new:
        framework = _extract_framework_prefix(anchor_for_framework)
        new_str = " and ".join(distinct_new)
        if _CMP_INTENT_RE.search(followup):
            prior_str = " and ".join(prior_codes)
            return (
                f"What does {framework} {new_str} require, "
                f"and how does it compare to {framework} {prior_str}?"
            )
        return f"What does {framework} {new_str} require?"

    # Keep anchor context compact so embeddings & lexical FTS stay crisp
    if len(latest_user_topic) > 120:
        tokens = [
            tok for tok in re.findall(r"[A-Za-z0-9_()\-\u0900-\u097F\u0980-\u09FF]+", latest_user_topic)
            if tok.lower() not in _ANCHOR_NOISE and len(tok) > 1
        ]
        latest_user_topic = " ".join(tokens[:14])

    return f"{latest_user_topic} — {followup}"


async def contextualize_query(
    raw_query: str,
    history_turns: list[HistoryTurn],
    llm_provider: BaseLLMProvider | None = None,
) -> tuple[str, bool]:
    """Rewrite a follow-up query using up to the last 4 turns of user context.

    Strictly avoids feeding prior assistant answers as factual evidence so any prior ambiguity
    never compounds; hybrid retrieval runs fresh against the rewritten standalone query.
    """
    nfc_raw = unicodedata.normalize("NFC", raw_query).strip()
    clarify = analyze_clarification(nfc_raw, history_turns)
    if clarify.is_clarification and clarify.topic_query:
        logger.info(
            "query_contextualized_clarification",
            raw_query=nfc_raw,
            rewritten_query=clarify.topic_query,
            style=clarify.style,
        )
        return unicodedata.normalize("NFC", clarify.topic_query), True

    recent_user_turns = _strict_prior_user_prompts(nfc_raw, history_turns)[-4:]
    if not recent_user_turns or not needs_contextual_rewrite(nfc_raw, history_turns):
        return nfc_raw, False

    # Fast zero-latency deterministic resolution when explicit control/policy codes switch
    det_rewritten = _deterministic_rewrite(nfc_raw, history_turns)
    if _CODE_TOKEN_RE.search(det_rewritten) and det_rewritten != nfc_raw:
        return unicodedata.normalize("NFC", det_rewritten), True

    # Use live LLM condensation when non-mock provider is active, with fast timeout & deterministic fallback
    if llm_provider is not None and llm_provider.provider_name != "mock":
        history_block = "\n".join(
            f"Prior User Question {idx + 1}: {q}" for idx, q in enumerate(recent_user_turns)
        )
        prompt = (
            f"{history_block}\n"
            f"Latest Follow-up Question: {nfc_raw}\n\n"
            "Standalone Search Question:"
        )
        try:
            chunks: list[str] = []

            async def _collect() -> str:
                async for delta in llm_provider.stream_openui(
                    system_prefix=_REWRITE_SYSTEM_PREFIX,
                    user_prompt=prompt,
                    max_output_tokens=120,
                    token_budget=4000,
                ):
                    if delta.text:
                        chunks.append(delta.text)
                return "".join(chunks).strip()

            rewritten = await asyncio.wait_for(_collect(), timeout=3.5)
            # Clean any accidental quotes/prefixes returned by model
            rewritten = rewritten.splitlines()[0].strip().strip('"').strip("'")
            if (
                rewritten
                and len(rewritten) >= 6
                and "AnswerProse" not in rewritten
                and "root =" not in rewritten
            ):
                logger.info(
                    "query_contextualized_llm",
                    raw_query=nfc_raw,
                    rewritten_query=rewritten,
                )
                return unicodedata.normalize("NFC", rewritten), True
        except Exception as exc:
            logger.debug("query_contextualize_llm_fallback", error=str(exc))

    rewritten_det = _deterministic_rewrite(nfc_raw, history_turns)
    logger.info(
        "query_contextualized_deterministic",
        raw_query=nfc_raw,
        rewritten_query=rewritten_det,
    )
    return unicodedata.normalize("NFC", rewritten_det), True
