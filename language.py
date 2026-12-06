"""Reply language for Pappu (v36).

The user's rule (refined 6 Dec 2026, voice call): if anyone speaks
to Pappu in their own language, Pappu replies in that language.
Otherwise it speaks English only. English is the default; the user
can change the default language in Settings (profile["language"]).

Decision (reply_language):
- Detect the message's language. When it is detected and is not
  English, reply in it.
- When the message is English, or its language is unclear, reply
  in the user's Settings default ("English" unless they changed it).

Detection is script-first (Telugu script, Devanagari, Tamil...),
then small wordlists for Latin-script messages (Tanglish, Hinglish,
Tamil in Latin letters, Spanish, French...). "bro" is deliberately
NOT a marker — it is neutral. Latin script with no marker words
is plain English. This is a heuristic, not a guarantee: when it
cannot tell, it falls back to the default instead of guessing.
"""

import re

# (code, name) — the languages Settings offers as the default.
LANGUAGES = (
    ("en", "English"),
    ("te", "Telugu"),
    ("hi", "Hindi"),
    ("ta", "Tamil"),
    ("kn", "Kannada"),
    ("ml", "Malayalam"),
    ("bn", "Bengali"),
    ("mr", "Marathi"),
    ("pa", "Punjabi"),
    ("gu", "Gujarati"),
    ("ur", "Urdu"),
    ("es", "Spanish"),
    ("fr", "French"),
    ("de", "German"),
    ("pt", "Portuguese"),
    ("ar", "Arabic"),
    ("ru", "Russian"),
    ("zh", "Chinese"),
    ("ja", "Japanese"),
    ("ko", "Korean"),
    ("tr", "Turkish"),
    ("vi", "Vietnamese"),
    ("id", "Indonesian"),
)
_BY_CODE = dict(LANGUAGES)
_BY_NAME = {name.lower(): code for code, name in LANGUAGES}

# Unicode script ranges -> language code (dominant script wins).
_SCRIPT_RANGES = (
    ((0x0C00, 0x0C7F), "te"),   # Telugu
    ((0x0900, 0x097F), "hi"),   # Devanagari (Hindi / Marathi)
    ((0x0B80, 0x0BFF), "ta"),   # Tamil
    ((0x0C80, 0x0CFF), "kn"),   # Kannada
    ((0x0D00, 0x0D7F), "ml"),   # Malayalam
    ((0x0980, 0x09FF), "bn"),   # Bengali
    ((0x0A80, 0x0AFF), "gu"),   # Gujarati
    ((0x0A00, 0x0A7F), "pa"),   # Gurmukhi (Punjabi)
    ((0x0600, 0x06FF), "ar"),   # Arabic (Arabic / Urdu)
    ((0x0400, 0x04FF), "ru"),   # Cyrillic (Russian)
    ((0x0590, 0x05FF), "he"),   # Hebrew
    ((0x4E00, 0x9FFF), "zh"),   # CJK ideographs (Chinese)
    ((0x3040, 0x30FF), "ja"),   # Hiragana / Katakana (Japanese)
    ((0xAC00, 0xD7AF), "ko"),   # Hangul (Korean)
)

# Latin-script marker words -> language code. "bro" is NOT here
# on purpose: it is neutral English/Tanglish slang, not a marker.
_LATIN_WORDS = {
    "te": ("cheyala", "cheppu", "chey", "cheyamante", "cheyali", "ela",
           "enti", "emi", "nenu", "nuvvu", "meeru", "inka", "kuda",
           "ledu", "ledhu", "vundi", "undi", "chestha", "chesthunna",
           "kavali", "avuthundi", "avuthunna", "chala", "bagundi",
           "neeku", "naaku", "mama", "akka", "chelli", "tinnava",
           "em", "chestunnav", "unna", "unnav", "pothundi", "vastundi",
           "telugu", "avunu", "kadhu", "kadhu", "enduku", "eppudu",
           "ikkada", "akkada", "ra", "raa", "anna"),
    "hi": ("kya", "kaise", "kaisa", "mujhe", "tum", "aap", "mera",
           "meri", "chahiye", "karo", "batao", "kahan", "kab", "kyun",
           "nahi", "haan", "acha", "bhai", "yaar", "karna", "hindi",
           "kaam", "theek", "matlab", "aaj", "kal", "mujhse"),
    "ta": ("eppadi", "epdi", "enna", "neenga", "naan", "ungalukku",
           "seiyya", "vendum", "romba", "nalla", "illai", "irukku",
           "sollu", "tamil", "vandhu", "poitu", "sapadu"),
    "es": ("hola", "gracias", "favor", "como", "estas", "quiero",
           "necesito", "tengo", "eres", "buenos", "dias", "trabajo",
           "ayuda", "puedes", "donde", "cuando", "porque", "mucho"),
    "fr": ("bonjour", "merci", "comment", "veux", "peux", "travail",
           "aide", "s'il", "vous", "avec", "pour", "suis", "etes"),
    "de": ("hallo", "danke", "bitte", "geht", "kannst", "arbeit",
           "hilfe", "nicht", "mein", "dein", "schon", "guten"),
    "pt": ("ola", "obrigado", "obrigada", "favor", "como", "voce",
           "quero", "preciso", "trabalho", "ajuda", "onde", "muito"),
    "id": ("halo", "terima", "kasih", "tolong", "bagaimana", "saya",
           "kamu", "bisa", "kerja", "apa", "kabar", "selamat"),
}

_WORD_RE = re.compile(r"[a-z]+", re.IGNORECASE)


def _script_counts(text: str) -> dict:
    counts = {}
    for ch in text or "":
        cp = ord(ch)
        for (lo, hi), code in _SCRIPT_RANGES:
            if lo <= cp <= hi:
                counts[code] = counts.get(code, 0) + 1
                break
    return counts


def detect_language(text: str):
    """The language code of `text`, or None when it cannot tell.

    Returns "en" for Latin-script text with no other language's
    markers (plain English), another code when a script or the
    marker words dominate, and None for empty / punctuation-only
    text. Mixed messages resolve to the language with the most
    evidence (script letters first, then marker words).
    """
    text = (text or "").strip()
    if not text:
        return None
    counts = _script_counts(text)
    if counts:
        # The script with the most letters wins a mixed message.
        code = max(counts, key=counts.get)
        if counts[code] >= 1:
            return code
    words = set(w.lower() for w in _WORD_RE.findall(text))
    if not words:
        return None
    hits = {}
    for code, markers in _LATIN_WORDS.items():
        n = sum(1 for w in words if w in markers)
        if n:
            hits[code] = n
    if hits:
        return max(hits, key=hits.get)
    # Latin letters, no markers: plain English.
    if any("a" <= ch.lower() <= "z" for ch in text):
        return "en"
    return None


def default_language(profile: dict):
    """The user's Settings default language as (code, name).

    profile["language"] holds a name ("Telugu") or a code ("te").
    Anything unknown or missing is English — the default."""
    value = ""
    if isinstance(profile, dict):
        value = str(profile.get("language") or "").strip()
    if not value:
        return ("en", "English")
    low = value.lower()
    if low in _BY_CODE:
        return (low, _BY_CODE[low])
    if low in _BY_NAME:
        code = _BY_NAME[low]
        return (code, _BY_CODE[code])
    return ("en", "English")


def reply_language(message: str, profile: dict):
    """The language to reply in, as (code, name).

    The message's own language wins when it is detected and is not
    English; English or unclear messages get the Settings default.
    """
    detected = detect_language(message)
    if detected and detected != "en":
        return (detected, _BY_CODE.get(detected, detected))
    return default_language(profile)


def language_line(message: str, profile: dict) -> str:
    """One prompt line, e.g. "Reply in Telugu." — empty when the
    default already is English and the message is English."""
    code, name = reply_language(message, profile)
    return f"Reply in {name}. "


# --- voices -------------------------------------------------------
# Free Edge neural voices per language (first choice for /api/speak).
# If a voice name ever stops existing, Edge errors and the Google
# TTS fallback in tts.py still speaks the reply.
EDGE_VOICES = {
    "en": "en-IN-NeerjaNeural",
    "te": "te-IN-ShrutiNeural",
    "hi": "hi-IN-SwaraNeural",
    "ta": "ta-IN-PallaviNeural",
    "kn": "kn-IN-SapnaNeural",
    "ml": "ml-IN-SobhanaNeural",
    "bn": "bn-IN-TanishaaNeural",
    "mr": "mr-IN-AarohiNeural",
    "pa": "pa-IN-GurpreetNeural",
    "gu": "gu-IN-DhwaniNeural",
    "ur": "ur-PK-AsadNeural",
    "es": "es-ES-ElviraNeural",
    "fr": "fr-FR-DeniseNeural",
    "de": "de-DE-KatjaNeural",
    "pt": "pt-BR-FranciscaNeural",
    "ar": "ar-SA-ZariyahNeural",
    "ru": "ru-RU-SvetlanaNeural",
    "zh": "zh-CN-XiaoxiaoNeural",
    "ja": "ja-JP-NanamiNeural",
    "ko": "ko-KR-SunHiNeural",
    "tr": "tr-TR-EmelNeural",
    "vi": "vi-VN-HoaiMyNeural",
    "id": "id-ID-GadisNeural",
}

# Google Translate TTS language codes (the server fallback).
GOOGLE_TTS_LANGS = {
    "en": "en", "te": "te", "hi": "hi", "ta": "ta", "kn": "kn",
    "ml": "ml", "bn": "bn", "mr": "mr", "pa": "pa", "gu": "gu",
    "ur": "ur", "es": "es", "fr": "fr", "de": "de", "pt": "pt",
    "ar": "ar", "ru": "ru", "zh": "zh-CN", "ja": "ja", "ko": "ko",
    "tr": "tr", "vi": "vi", "id": "id", "he": "iw",
}


def edge_voice_for(code: str) -> str:
    return EDGE_VOICES.get(code or "en", EDGE_VOICES["en"])


def google_tts_lang(code: str) -> str:
    return GOOGLE_TTS_LANGS.get(code or "en", "en")
