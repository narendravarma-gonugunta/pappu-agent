"""Double-click entry point for the Pappu Windows app (Pappu.exe).

PyInstaller builds this file into a single .exe: double-click it and
the voice mode starts — no PowerShell, no commands. The Gemini key is
read from the GEMINI_API_KEY environment variable (saved by setup.bat).
"""

import sys

from voice_chat import VoiceSession


def main():
    session = VoiceSession()
    try:
        session.run()
    except KeyboardInterrupt:
        print("\nVoice session ended. Bye!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
