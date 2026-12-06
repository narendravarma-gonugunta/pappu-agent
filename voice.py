"""Voice for the agent — its OWN voice only, by the user's choice.

His words: "na voice tho avasaram ledu, dani voice tho matladithe chalu"
— the agent does NOT need his voice; its own voice is enough.

So this module:
- Speaks in the agent's own voice using FREE Microsoft Edge neural
  voices (edge-tts — no API key, no payment, no card). Default voice is
  en-IN-NeerjaNeural (female Indian English); change it in profile.json
  under calls.voice_edge (e.g. "en-IN-PrabhatNeural" for a male Indian
  English voice). Only STOCK Edge neural voices are ever used.
- NEVER clones a voice. There is no voice-cloning code here, on purpose.
  It never speaks as the user and never copies Muse's voice either.
- Falls back to free OFFLINE speech (pyttsx3, then OS built-in tools)
  when there is no internet or Edge TTS is unreachable.
- The call route is: the user puts the agent on speaker during a call
  and it talks as itself. It cannot join a call or speak as him.

If no speech method works at all, speak() falls back to printing the
text clearly and saying how to enable speech.
"""

import asyncio
import json
import os
import shutil
import subprocess
import tempfile
import threading

try:
    import edge_tts
except Exception:
    edge_tts = None

try:
    import pyttsx3
except Exception:
    pyttsx3 = None

DEFAULT_EDGE_VOICE = "en-IN-NeerjaNeural"
# Other free Edge voices he can pick in profile.json, e.g.:
#   en-IN-PrabhatNeural (male, Indian English)
#   en-IN-AaravNeural (male, Indian English)
#   en-GB-SoniaNeural / en-GB-RyanNeural (British English)
#   en-US-AriaNeural / en-US-GuyNeural (American English)
from tools import app_dir as _app_dir

_PROFILE_PATH = str(_app_dir() / "profile.json")


def get_edge_voice() -> str:
    """Voice name from profile.json (calls.voice_edge), else the default."""
    try:
        with open(_PROFILE_PATH, encoding="utf-8") as f:
            profile = json.load(f)
        voice = profile.get("calls", {}).get("voice_edge")
        if isinstance(voice, str) and voice.strip():
            return voice.strip()
    except Exception:
        pass
    return DEFAULT_EDGE_VOICE


def _play_audio(path: str) -> bool:
    """Play an audio file with the first available player. Returns success."""
    players = (
        ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet"],
        ["mpv", "--no-video", "--really-quiet"],
        ["cvlc", "--play-and-exit", "-q"],
    )
    for player in players:
        if shutil.which(player[0]):
            try:
                subprocess.run(player + [path], check=False, timeout=180)
                return True
            except Exception:
                continue
    return False


async def _edge_generate(text: str, voice: str, path: str) -> None:
    communicate = edge_tts.Communicate(text, voice)
    await asyncio.wait_for(communicate.save(path), timeout=90)


def _run_edge_async(text: str, voice: str, path: str) -> None:
    """Run the Edge TTS coroutine, even if an event loop is already running."""
    try:
        asyncio.run(_edge_generate(text, voice, path))
    except RuntimeError:
        # A loop is already running in this thread — run it in a fresh one.
        result = {}

        def _target():
            try:
                asyncio.run(_edge_generate(text, voice, path))
            except Exception as e:  # noqa: BLE001 - re-raised in caller
                result["error"] = e

        t = threading.Thread(target=_target, daemon=True)
        t.start()
        t.join(timeout=120)
        if "error" in result:
            raise result["error"]
        if t.is_alive():
            raise TimeoutError("Edge TTS timed out")


def _edge_say(text: str) -> bool:
    """Speak via free Edge neural TTS. Returns True if it spoke."""
    if edge_tts is None:
        return False
    voice = get_edge_voice()
    tmp = tempfile.NamedTemporaryFile(suffix=".mp3", delete=False)
    tmp_path = tmp.name
    tmp.close()
    try:
        _run_edge_async(text, voice, tmp_path)
        if os.path.getsize(tmp_path) == 0:
            return False
        return _play_audio(tmp_path)
    except Exception:
        return False
    finally:
        try:
            os.unlink(tmp_path)
        except Exception:
            pass


def _pyttsx3_say(text: str) -> bool:
    """Speak via free offline pyttsx3. Returns True if it spoke."""
    if pyttsx3 is None:
        return False
    try:
        engine = pyttsx3.init()
        engine.setProperty("rate", 175)
        engine.say(text)
        engine.runAndWait()
        return True
    except Exception:
        return False


def _system_say(text: str) -> bool:
    """Try OS built-in speech tools (macOS `say`, Linux `espeak`/`spd-say`)."""
    for cmd in (["say", text], ["espeak", text], ["spd-say", text]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, check=False, timeout=120)
                return True
            except Exception:
                continue
    return False


def speak(text: str) -> str:
    """Speak `text` aloud in the agent's own voice. Returns what happened.

    Tries, in order: free Edge neural voice (needs internet) ->
    free offline pyttsx3 -> OS built-in speech -> printed text.
    """
    if _edge_say(text):
        return (f"Spoke aloud (own voice, free Edge neural voice "
                f"{get_edge_voice()}).")
    if _pyttsx3_say(text):
        return ("Spoke aloud (own voice, offline pyttsx3 — Edge voice was "
                "unreachable, so the offline voice was used).")
    if _system_say(text):
        return "Spoke aloud (own voice, system TTS)."
    return (
        "Could not speak aloud here — no speech method worked. "
        "Edge TTS needs internet; the offline fallback needs a system "
        "voice (on Linux install espeak: `sudo apt install espeak`). "
        "The text is printed below instead:\n" + text
    )


def prepare_call_notes(topic: str, points: list) -> dict:
    """Prepare what to say on a call: talking points + likely answers.

    The agent prepares the words; the user (or the agent on speaker, in
    its own voice) says them. It never pretends to be him.
    """
    return {
        "topic": topic,
        "talking_points": list(points),
        "how_to_use": (
            "Read these before the call, or put the agent on speaker and "
            "let it talk as itself. The agent speaks in its own voice only."
        ),
        "never": "Never introduce the agent as the user, and never let it "
                 "claim to be him.",
    }
