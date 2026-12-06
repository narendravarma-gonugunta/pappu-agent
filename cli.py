"""Chat CLI for the Pappu agent. Works with or without a Gemini key:
- With a key: full chat with tools (search, jobs, YouTube, replies, voice).
- Without a key: offline mode — /jobs, /youtube, /reply, /todo, /search
  and /speak still work; /chat explains how to add the free key.

Run:  python cli.py            # chat in the terminal
      python cli.py --voice     # Jarvis-style voice mode (mic -> work -> spoken reply)
Quit:  /quit  or  Ctrl+C
"""

import argparse
import json
import sys

from agent import AgentError, chat_once, llm_text
from jobs import find_roles, prepare_application, tailor_cv
from replies import draft_reply, llm_reply_prompt
from tasks import run_task
from tools import add_todo, list_todos, load_profile, search_text
from voice import prepare_call_notes, speak
from youtube import make_video_package, short_from_video

HELP = """Commands:
  /help              show this help
  /chat <message>    talk to the agent (needs GEMINI_API_KEY)
  /voice             Jarvis-style voice mode: speak, it works, it answers aloud
  /task <instruction>  one instruction, done end-to-end with a plan
                     (e.g. /task reply to this recruiter message: "Hi, we have an opening...")
                     Nothing is ever sent/applied/uploaded without your yes.
  /search <query>    free web search
  /jobs <keywords>   find roles, e.g. /jobs Fraud Analyst
  /apply <title> | <company> | <job description>   prepare an application pack
  /reply <channel> | <incoming message>   draft a reply (whatsapp/linkedin/gmail/telegram)
  /youtube <song> | <verse 1> | <verse 2> ...   build a video package
  /short <title>     plan a vertical Short from a video
  /todo              list to-dos     /todo add <text>   add one
  /call <topic> | <point 1> | <point 2> ...   prepare call talking points
  /speak <text>      agent speaks aloud in its own voice (free Edge neural voice, offline fallback)
  /quit             exit
Just typing a message chats with the agent (needs a key).
"""


def _llm_reply(incoming, channel, context):
    from tools import load_profile
    return llm_text(llm_reply_prompt(incoming, channel, context, load_profile()))


def _llm_tailor(job_description, base_cv, profile):
    return llm_text(
        "Tailor this CV summary to the job description below, using ONLY the "
        "candidate's real experience (never invent skills). Keep it short.\n"
        f"CV: {base_cv}\nJob description: {job_description}\n"
        "Return only the tailored CV text."
    )


def main():
    parser = argparse.ArgumentParser(
        description="Pappu — personal agent (free, own voice only)")
    parser.add_argument("--voice", action="store_true",
                        help="start in Jarvis-style voice mode")
    parser.add_argument("--text", action="store_true",
                        help="voice mode with typed input (no mic)")
    args = parser.parse_args()
    if args.voice:
        from voice_chat import VoiceSession
        VoiceSession(typed=args.text).run()
        return

    print("Pappu — personal agent (free, own voice only)")
    print("Type /help for commands, /quit to exit.")
    try:
        from agent import _load_key
        _load_key()
        print("Gemini key found — full chat is on.")
    except AgentError as e:
        print("\n[Offline mode] " + str(e).split("\n")[0])
        print("Offline tools still work: /jobs /youtube /reply /todo /search /speak.\n")

    while True:
        try:
            line = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nBye!")
            break
        if not line:
            continue
        if line in ("/quit", "/exit"):
            print("Bye!")
            break
        if line == "/help":
            print(HELP)
            continue
        if line == "/voice":
            from voice_chat import VoiceSession
            VoiceSession().run()
            print("Back in text chat. Type /help for commands, /quit to exit.")
            continue
        if line.startswith("/task "):
            instruction = line[len("/task "):].strip()
            if not instruction:
                print("Use: /task <instruction>  e.g. /task find new fraud analyst jobs")
                continue
            result = run_task(instruction)
            print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
            continue
        if line == "/todo":
            print(list_todos())
            continue
        if line.startswith("/todo add "):
            print(add_todo(line[len("/todo add "):]))
            continue
        if line.startswith("/search "):
            print(search_text(line[len("/search "):]))
            continue
        if line.startswith("/speak "):
            print(speak(line[len("/speak "):]))
            continue
        if line.startswith("/jobs"):
            kw = line[len("/jobs"):].strip() or "Fraud Analyst"
            roles = find_roles(kw)
            for r in roles:
                print(f"- {r['title']}\n  {r['url']}\n  {r['snippet']}")
            print("(Check the posting date on the employer's own page — "
                  "only apply to roles posted in the last 48 hours.)")
            continue
        if line.startswith("/apply "):
            parts = [p.strip() for p in line[len("/apply "):].split("|")]
            if len(parts) < 3:
                print("Use: /apply <title> | <company> | <job description>")
                continue
            pack = prepare_application(parts[0], parts[1], parts[2],
                                       llm_tailor=_llm_tailor)
            print(json.dumps(pack, indent=2, ensure_ascii=False))
            continue
        if line.startswith("/reply "):
            parts = [p.strip() for p in line[len("/reply "):].split("|", 1)]
            if len(parts) < 2:
                print("Use: /reply <channel> | <incoming message>")
                continue
            try:
                d = draft_reply(parts[1], parts[0], llm_draft=_llm_reply)
            except AgentError:
                d = draft_reply(parts[1], parts[0])
            print(f"[{d['channel']}] draft ({d['source']}):\n{d['draft']}")
            print("Draft only — copy and send it yourself.")
            continue
        if line.startswith("/youtube "):
            parts = [p.strip() for p in line[len("/youtube "):].split("|")]
            pkg = make_video_package(parts[0], parts[1:] or [""])
            print(json.dumps(pkg, indent=2, ensure_ascii=False)[:4000])
            print("... (full package saved in the returned JSON above)")
            continue
        if line.startswith("/short "):
            print(json.dumps(short_from_video(line[len("/short "):].strip()),
                             indent=2))
            continue
        if line.startswith("/call "):
            parts = [p.strip() for p in line[len("/call "):].split("|")]
            print(json.dumps(prepare_call_notes(parts[0], parts[1:]),
                             indent=2))
            continue

        msg = line[5:].strip() if line.startswith("/chat ") else line
        try:
            print("pappu> " + chat_once(msg))
        except AgentError as e:
            print("pappu> " + str(e))
        except Exception as e:
            print(f"pappu> Something went wrong: {e}")


if __name__ == "__main__":
    main()
