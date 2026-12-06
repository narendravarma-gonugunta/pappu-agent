"""Server text-to-speech + speech-to-text for the cloud app (v36).

Voice OUTPUT (/api/speak) — the diagnosis (6 Dec 2026):
Edge TTS (edge-tts, websocket to speech.platform.bing.com) FAILS
from this server: the websocket TLS handshake is rejected
(SSL: WRONG_VERSION_NUMBER through the egress proxy) — the same
failure v23 saw on the laptop, where the agent fell back to
offline pyttsx3. On the cloud server there is no offline voice,
so Edge alone left /api/speak returning 502 and the phone silent.
The chain now is:
  1. Edge TTS when it works (best voice: Neerja, or the voice for
     the reply language),
  2. Google Translate TTS (free, no key, plain HTTPS GET —
     verified working from this VM: HTTP 200, valid MP3) —
     chunked to <=190 chars per request, concatenated,
  3. raise TtsError — the browser then falls back to its own
     speechSynthesis voice, and if that is missing too the app
     says so plainly instead of staying silent.

Voice INPUT (/api/listen) — iOS Safari has no SpeechRecognition,
so the mic records with MediaRecorder and posts the audio here.
Transcription is Groq Whisper (free tier, the user's own saved
Groq key — the same key chat already uses). No key -> a plain
400 telling the user to add the free Groq key in Settings.
Audio is transcribed and dropped; it is never stored or logged.
"""

import io
import re

try:
    import requests
except Exception:  # pragma: no cover - requests is a hard dep
    requests = None

from language import detect_language, edge_voice_for, google_tts_lang

GROQ_TRANSCRIBE_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
GROQ_WHISPER_MODEL = "whisper-large-v3-turbo"
GOOGLE_TTS_URL = "https://translate.google.com/translate_tts"
_EDGE_TIMEOUT_S = 15
_GOOGLE_TIMEOUT_S = 10
_MAX_CHUNK = 190


class TtsError(Exception):
    """No server TTS route worked."""


class TranscribeError(Exception):
    """Speech-to-text could not run (plain message for the user)."""


def _split_chunks(text: str, limit: int = _MAX_CHUNK):
    """Split text into <=limit-char chunks on sentence/word breaks."""
    chunks, buf = [], ""
    for sentence in re.split(r"(?<=[.!?।\n])\s+", text):
        if not sentence:
            continue
        if len(buf) + len(sentence) + 1 <= limit:
            buf = (buf + " " + sentence).strip()
            continue
        if buf:
            chunks.append(buf)
        while len(sentence) > limit:
            cut = sentence.rfind(" ", 0, limit)
            cut = cut if cut > limit // 2 else limit
            chunks.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        buf = sentence
    if buf:
        chunks.append(buf)
    return [c for c in chunks if c]


def _edge_mp3(text: str, voice: str, timeout: int = _EDGE_TIMEOUT_S):
    """Edge TTS mp3 bytes, or raise. Imported lazily so the server
    still starts when edge-tts is missing."""
    import asyncio
    import edge_tts

    async def _gen():
        buf = io.BytesIO()
        coro = edge_tts.Communicate(text, voice).stream()
        async for chunk in asyncio.wait_for(coro, timeout=timeout):
            if chunk["type"] == "audio":
                buf.write(chunk["data"])
        return buf.getvalue()

    try:
        return asyncio.run(_gen())
    except RuntimeError:
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
            return ex.submit(asyncio.run, _gen()).result(timeout=timeout + 5)


def _google_mp3(text: str, lang: str, timeout: int = _GOOGLE_TIMEOUT_S):
    """Google Translate TTS mp3 bytes (free, no key), or raise."""
    if requests is None:
        raise TtsError("requests is not available for the TTS fallback.")
    out = io.BytesIO()
    for chunk in _split_chunks(text):
        r = requests.get(
            GOOGLE_TTS_URL,
            params={"ie": "UTF-8", "q": chunk, "tl": lang,
                    "client": "tw-ob"},
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) "
                                  "AppleWebKit/537.36 Chrome/120 Safari/537.36"},
            timeout=timeout)
        if r.status_code != 200 or not r.content:
            raise TtsError(
                f"Google TTS failed (HTTP {r.status_code}).")
        out.write(r.content)
    data = out.getvalue()
    if not data:
        raise TtsError("Google TTS returned no audio.")
    return data


def synthesize(text: str, voice: str = None, language: str = None,
               timeout: int = _EDGE_TIMEOUT_S):
    """Speak `text` -> (mp3 bytes, source).

    source is "edge" or "google". Voice is picked from the reply
    language when not given (Neerja for English, Shruti for
    Telugu, Swara for Hindi...). Raises TtsError when neither
    route works — the caller must say so plainly, never pretend
    the reply was spoken.
    """
    text = (text or "").strip()
    if not text:
        raise TtsError("No text to speak.")
    code = language or detect_language(text) or "en"
    voice = voice or edge_voice_for(code)
    errors = []
    try:
        data = _edge_mp3(text, voice, timeout=timeout)
        if data:
            return data, "edge"
        errors.append("Edge TTS returned no audio.")
    except Exception as e:  # noqa: BLE001 - tried next, kept for the message
        errors.append(f"Edge TTS failed: {e}")
    try:
        data = _google_mp3(text, google_tts_lang(code))
        if data:
            return data, "google"
    except Exception as e:  # noqa: BLE001 - reported below
        errors.append(f"Google TTS failed: {e}")
    raise TtsError("; ".join(errors))


# ------------------------------------------------------------ listen
_MIME = {
    ".webm": "audio/webm", ".mp4": "audio/mp4", ".m4a": "audio/mp4",
    ".ogg": "audio/ogg", ".oga": "audio/ogg", ".wav": "audio/wav",
    ".mp3": "audio/mpeg", ".flac": "audio/flac",
}


def _groq_key(ctx=None):
    if ctx is None:
        return ""
    return (getattr(ctx, "groq_key", "") or "").strip()


def transcribe_audio(data: bytes, filename: str = "voice.webm",
                     ctx=None, timeout: int = 30) -> str:
    """Transcribe recorded mic audio with Groq Whisper (free tier,
    the user's own saved Groq key). Returns the transcript text
    ("" when nothing was heard). Raises TranscribeError with a
    plain message when it cannot run — never a stack trace."""
    if not data:
        raise TranscribeError("No audio was recorded — try again.")
    key = _groq_key(ctx)
    if not key:
        raise TranscribeError(
            "Voice input needs your free Groq key — add it in "
            "Settings → API keys (console.groq.com, free, no card), "
            "then tap the mic again.")
    if requests is None:
        raise TranscribeError("The server cannot reach Groq right now.")
    ext = "." + (filename or "").rsplit(".", 1)[-1].lower() \
        if "." in (filename or "") else ".webm"
    mime = _MIME.get(ext, "audio/webm")
    try:
        r = requests.post(
            GROQ_TRANSCRIBE_URL,
            headers={"Authorization": f"Bearer {key}"},
            files={"file": (filename or "voice.webm", data, mime)},
            data={"model": GROQ_WHISPER_MODEL,
                  "response_format": "json"},
            timeout=timeout)
    except Exception as e:  # noqa: BLE001 - network failure, plain message
        raise TranscribeError(f"Could not reach Groq: {e}")
    if r.status_code == 401:
        raise TranscribeError(
            "Groq rejected the saved key — check it in Settings → "
            "API keys and re-save it.")
    if r.status_code == 429:
        raise TranscribeError(
            "Groq is rate-limited right now — wait a moment and tap "
            "the mic again.")
    if r.status_code != 200:
        raise TranscribeError(
            f"Groq transcription failed (HTTP {r.status_code}).")
    try:
        text = (r.json().get("text") or "").strip()
    except Exception:
        raise TranscribeError("Groq returned an unreadable reply.")
    return text
