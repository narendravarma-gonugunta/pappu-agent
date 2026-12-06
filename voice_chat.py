"""Jarvis-style voice conversation mode for Pappu.

A continuous listen -> understand -> speak loop:

    you speak  ->  microphone + free speech-to-text
               ->  the agent understands (Gemini when a key is set,
                   offline helpers otherwise) and does multi-step work
               ->  it answers aloud in its OWN voice (free Edge neural
                   voice, offline fallback)

Free only, no paid API, no key for speech:
- Speech-to-text is SpeechRecognition with the free Google Web Speech
  API (no key, no account). It needs a microphone, captured in one of
  two free ways: PyAudio (SpeechRecognition's own Microphone) or
  sounddevice (recorded raw audio wrapped as SpeechRecognition
  AudioData). sounddevice is the reliable one on very new Python
  (3.13/3.14), where PyAudio has no prebuilt wheel and pipwin is
  broken (js2py bytecode error). If neither mic backend works, the
  loop falls back to typed input with spoken replies.
- Speech is the existing voice.py (Edge TTS, own voice only — NEVER
  voice cloning, NEVER speaking as the user).

Run:
    python voice_chat.py            # mic mode (falls back to typed input
                                    # if no mic is found)
    python voice_chat.py --text     # typed input, spoken replies
    python cli.py --voice           # same voice mode from the CLI

Say "stop" / "aagu" / "bye" to exit cleanly.

Honest limits (same as the rest of this project):
- It cannot join a phone/WhatsApp call by itself and cannot speak as
  the user — on a call they put it on speaker and it talks as itself.
- It never sends messages, submits applications or uploads videos on
  its own. Anything like that stops at an approval question, and only
  an explicit "yes" marks a draft/pack approved — for him to send or
  submit himself.
- The mic and the natural Edge voice were NOT verified live in the
  workspace VM (no microphone there, and the proxy blocks Edge TTS).
  They need a real check on his Windows laptop — see README.
"""

import argparse
import sys

from tasks import STOP_PHRASES, is_stop, parse_yes_no, run_task
from voice import speak as speak_aloud

# ------------------------------------------------------------------ listening
_SR = None          # speech_recognition module, or None
_SR_ERROR = ""      # why listening is unavailable, for the user message
_MIC_CHECKED = False
_MIC_OK = False
_SD = None          # sounddevice module, or None (mic backend #2)
_SD_ERROR = ""


def _load_sr():
    global _SR, _SR_ERROR
    if _SR is not None or _SR_ERROR:
        return _SR
    try:
        import speech_recognition as sr
        _SR = sr
    except ImportError:
        _SR_ERROR = ("SpeechRecognition is not installed. Run:\n"
                     "  pip install -r requirements.txt")
    return _SR


def _load_sd():
    """sounddevice, the PyAudio-free mic backend (works on Python 3.14)."""
    global _SD, _SD_ERROR
    if _SD is not None or _SD_ERROR:
        return _SD
    try:
        import sounddevice as sd
        _SD = sd
    except ImportError:
        _SD_ERROR = "sounddevice is not installed."
    except Exception as e:  # e.g. PortAudio library missing on Linux
        _SD_ERROR = f"sounddevice could not load: {e}"
    return _SD


def _pyaudio_mic_ok() -> bool:
    """True if SpeechRecognition can open a PyAudio microphone."""
    sr = _load_sr()
    if sr is None:
        return False
    try:
        return bool(sr.Microphone.list_microphone_names())
    except Exception:
        return False


def _sounddevice_mic_ok() -> bool:
    """True if sounddevice sees an input device (no PyAudio needed)."""
    sd = _load_sd()
    if sd is None:
        return False
    try:
        sd.query_devices(kind="input")
        return True
    except Exception:
        return False


def mic_available() -> bool:
    """True if a microphone can be opened (PyAudio or sounddevice)."""
    global _MIC_CHECKED, _MIC_OK, _SR_ERROR
    if _MIC_CHECKED:
        return _MIC_OK
    _MIC_CHECKED = True
    if _load_sr() is None:
        _MIC_OK = False
        return False
    if _pyaudio_mic_ok() or _sounddevice_mic_ok():
        _MIC_OK = True
        return True
    _MIC_OK = False
    if _SD_ERROR and "not installed" not in _SD_ERROR:
        _SR_ERROR = f"Microphone unavailable: {_SD_ERROR}"
    else:
        _SR_ERROR = ("Microphone unavailable: Could not find PyAudio; "
                     "check installation")
    return False


def mic_error() -> str:
    _load_sr()
    if _SR is None:
        return _SR_ERROR
    if not mic_available():
        return _SR_ERROR or "Microphone unavailable."
    return ""


def _record_with_sounddevice(timeout: int = 8,
                             phrase_time_limit: int = 20):
    """Record raw mic audio with sounddevice (no PyAudio needed).

    Listens in 0.5s chunks: waits up to `timeout` seconds for speech,
    then records until 1.5s of silence or `phrase_time_limit` seconds.
    Returns raw 16-bit mono 16kHz audio bytes, or None if nothing was
    heard in time. Raises RuntimeError if the mic backend itself is
    broken (e.g. numpy missing) so the caller can fall back to typed
    input instead of looping forever.
    """
    sd = _load_sd()
    if sd is None:
        raise RuntimeError(_SD_ERROR or "sounddevice is not available")
    try:
        import numpy as np
    except ImportError:
        raise RuntimeError("numpy is not installed")
    sample_rate = 16000
    chunk = int(0.5 * sample_rate)
    frames = []
    heard_speech = False
    silence_after = 0.0
    elapsed = 0.0
    print("  [listening... speak now]")
    try:
        with sd.InputStream(samplerate=sample_rate, channels=1,
                            dtype="int16") as stream:
            while elapsed < phrase_time_limit:
                data, _ = stream.read(chunk)
                elapsed += 0.5
                rms = (float(np.sqrt(np.mean(
                    data.astype(np.float64) ** 2)))
                    if data.size else 0.0)
                speaking = rms > 300
                if speaking:
                    heard_speech = True
                    silence_after = 0.0
                    frames.append(data.copy())
                elif heard_speech:
                    silence_after += 0.5
                    frames.append(data.copy())
                    if silence_after >= 1.5:
                        break
                elif elapsed >= timeout:
                    break
    except Exception as e:
        raise RuntimeError(f"mic error: {e}")
    if not heard_speech or not frames:
        return None
    return b"".join(f.tobytes() for f in frames)


def listen_once(timeout: int = 8, phrase_time_limit: int = 20):
    """Listen once on the mic. Returns:
    - recognised text (str), or
    - "" if speech was heard but could not be understood, or
    - None if listening is impossible (no mic / no network / API error).
    Tries the PyAudio mic first, then the sounddevice mic.
    """
    sr = _load_sr()
    if sr is None or not mic_available():
        return None
    recognizer = sr.Recognizer()
    recognizer.energy_threshold = 300
    recognizer.dynamic_energy_threshold = True
    audio = None
    if _pyaudio_mic_ok():
        try:
            with sr.Microphone() as source:
                recognizer.adjust_for_ambient_noise(source, duration=0.5)
                print("  [listening... speak now]")
                audio = recognizer.listen(source, timeout=timeout,
                                          phrase_time_limit=phrase_time_limit)
        except sr.WaitTimeoutError:
            return ""
        except Exception as e:
            print(f"  [mic error: {e}] — trying the other mic backend")
            audio = None
    if audio is None:
        # sounddevice backend: raw bytes -> SpeechRecognition AudioData.
        # A broken backend returns None so the session falls back to
        # typed input; no speech in time returns "" (ask to repeat).
        try:
            raw = _record_with_sounddevice(timeout, phrase_time_limit)
        except RuntimeError as e:
            print(f"  [mic error: {e}]")
            return None
        if raw is None:
            return ""
        audio = sr.AudioData(raw, 16000, 2)
    try:
        # Free Google Web Speech API — no key, no account.
        return recognizer.recognize_google(audio, language="en-IN")
    except sr.UnknownValueError:
        return ""
    except sr.RequestError as e:
        print(f"  [speech service unreachable: {e}]")
        return None


def listen_typed(prompt: str = "you (type)> ") -> str:
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        return "stop"


# ------------------------------------------------------------------ speaking
def say(text: str, quiet: bool = False) -> str:
    """Speak `text` aloud (own voice) and print what was said."""
    print(f"pappu (voice)> {text}")
    if quiet:
        return ""
    status = speak_aloud(text)
    # speak_aloud already prints the text itself when nothing can speak.
    if "Could not speak aloud" not in status:
        print(f"  [{status}]")
    return status


# ------------------------------------------------------------------ the loop
class VoiceSession:
    """One voice conversation. `simulated` is a list of texts used in
    place of the microphone (for testing without a mic)."""

    def __init__(self, simulated=None, typed=False, speak_replies=True):
        self.simulated = list(simulated or [])
        self.typed = typed
        self.speak_replies = speak_replies
        self.turns = 0

    def _next_input(self):
        """Get the next thing he said: simulated text, mic, or typed."""
        if self.simulated:
            text = self.simulated.pop(0)
            print(f"  [simulated mic] {text!r}")
            return text
        if self.typed or not mic_available():
            return listen_typed()
        return listen_once()

    def _confirm(self, question: str) -> bool:
        """Approval question in voice mode: listen for yes/no."""
        if self.simulated:
            ans = self._next_input()
            parsed = parse_yes_no(ans or "")
            print(f"  [approval answer heard: {ans!r} -> {parsed}]")
            return bool(parsed)
        if self.typed or not mic_available():
            try:
                ans = input(f"{question} (yes/no) > ").strip()
            except (EOFError, KeyboardInterrupt):
                return False
            return bool(parse_yes_no(ans))
        say(question, quiet=False)
        heard = listen_once(timeout=10, phrase_time_limit=10)
        if heard is None:
            return False
        parsed = parse_yes_no(heard)
        if parsed is None:
            say("Sorry bro, I did not catch a yes or no — treating that "
                "as a no. Nothing was sent.")
            return False
        return parsed

    def run(self):
        print("Pappu — voice mode (Jarvis-style). Say 'stop' to exit.")
        if self.simulated:
            print("[Simulated mic: feeding typed lines as speech.]")
        elif self.typed:
            print("[Typed mode: type what you would say; replies are "
                  "spoken aloud.]")
        elif not mic_available():
            print(f"[No microphone here: {mic_error()}]")
            print("[Falling back to typed input — replies are still "
                  "spoken aloud.]")
            self.typed = True
        else:
            print("[Microphone ready.]")

        greeting = ("Hey bro, nenu Pappu. Cheppu, em cheyyali?")
        say(greeting, quiet=not self.speak_replies)

        while True:
            heard = self._next_input()
            if heard is None:
                # Mic/API failed mid-conversation — fall back to typing.
                print("[Mic stopped working — switching to typed input.]")
                self.typed = True
                continue
            heard = (heard or "").strip()
            if not heard:
                say("Sorry bro, vinapadaledu — malli cheppava?",
                    quiet=not self.speak_replies)
                continue
            print(f"you (voice)> {heard}")
            if is_stop(heard):
                say("Okay bro, aagipothunna. Malli piluvu!",
                    quiet=not self.speak_replies)
                break
            self.turns += 1
            try:
                result = run_task(
                    heard,
                    confirm=self._confirm,
                    speak_fn=(lambda t: say(t, quiet=not self.speak_replies)),
                )
            except Exception as e:  # never crash the voice loop
                say(f"Sorry bro, something went wrong: {e}",
                    quiet=not self.speak_replies)
                continue
            summary = result.short_summary()
            say(summary, quiet=not self.speak_replies)
            if result.get("approval_needed") and result.get("approved"):
                print("  [Approved — draft/pack ready for YOU to send or "
                      "submit yourself. The agent never sends it.]")
            elif result.get("approval_needed"):
                print("  [Not approved — nothing sent, nothing recorded.]")
        print(f"Voice session ended after {self.turns} turn(s). Bye!")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Pappu voice mode — talk to the agent, it works and "
                    "answers aloud.")
    parser.add_argument("--text", action="store_true",
                        help="typed input instead of the microphone "
                             "(replies are still spoken aloud)")
    parser.add_argument("--no-speak", action="store_true",
                        help="do not speak replies aloud (print only)")
    parser.add_argument("--simulate", nargs="*", default=None,
                        help="feed these texts as if heard on the mic "
                             "(testing without a microphone)")
    args = parser.parse_args(argv)

    session = VoiceSession(simulated=args.simulate, typed=args.text,
                           speak_replies=not args.no_speak)
    session.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
