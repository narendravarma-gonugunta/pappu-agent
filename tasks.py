"""Autonomous multi-step task loop — the "Jarvis" working part.

One instruction in ("reply to this recruiter message", "find new fraud
analyst jobs", "plan a Twinkle Twinkle video") becomes a plan, the agent
works through the steps one by one using the existing helpers, shows
progress, and then STOPS at an approval gate before anything that would
send, apply or upload.

Hard rules (same as everywhere in this project):
- Standing permission (per-user setting in the user's profile): the agent reads OTP
  codes from the user's Gmail to finish a job-site login and prepares job
  applications WITHOUT asking permission each time. It never
  handles passwords.
- It NEVER sends a message or uploads a video by itself, and NEVER claims
  "submitted" without confirmation evidence. The final Submit click in a
  browser still needs the user — the agent has no browser control — so it
  prepares everything, gives the user the OTP, and tells them plainly where to
  paste it and click.
- Approval is explicit: the user says yes (voice or text) to a specific
  draft/pack/package. No approval = nothing is marked done, nothing is
  recorded as sent.
- Works offline when there is no Gemini key: classification is keyword
  based and the helpers have offline fallbacks. With a key, the LLM is
  used for drafting and chat.
"""

import json
import re

from jobs import find_roles, prepare_application
from replies import draft_reply
from tools import load_profile, score_job
from voice import prepare_call_notes
from youtube import make_video_package

YES_WORDS = {"yes", "yeah", "yep", "ok", "okay", "sure", "go", "cheyyi",
             "chey", "avunu", "ha", "haan", "do it", "go ahead", "sare"}
NO_WORDS = {"no", "nope", "vaddu", "vendu", "stop", "cancel", "aagu",
            "don't", "dont", "not now"}

STOP_PHRASES = ("stop", "aagu", "aagipo", "exit", "quit", "bye",
                "goodbye", "that's all", "chal", "bas")


def is_stop(text: str) -> bool:
    t = (text or "").strip().lower()
    return t in STOP_PHRASES or t.startswith(("stop ", "aagu "))


def parse_yes_no(text: str):
    """Parse a yes/no answer. Returns True / False / None (unclear)."""
    t = (text or "").strip().lower()
    t = re.sub(r"[^a-z ]", "", t).strip()
    if t in YES_WORDS or t.startswith(("yes ", "ok ", "cheyyi")):
        return True
    if t in NO_WORDS or t.startswith(("no ", "vaddu")):
        return False
    # "yes, do it" style answers
    if any(w in t.split() for w in ("yes", "cheyyi", "avunu", "okay", "ok")):
        return True
    if any(w in t.split() for w in ("no", "vaddu", "vendu")):
        return False
    return None


# ------------------------------------------------------------------ classify
def classify(instruction: str) -> str:
    """Keyword classification of one instruction. Offline, no LLM needed."""
    t = (instruction or "").lower()
    # Reminders first: "remind me to check Gmail" is a to-do, not a reply.
    if any(w in t for w in ("remind me", "remind", "remember",
                            "todo", "to-do")):
        return "todo"
    if any(w in t for w in ("reply", "message", "recruiter", "whatsapp",
                            "linkedin", "telegram", "gmail", "respond",
                            "draft a reply", "answer")):
        return "reply"
    # "call" checked before "jobs": "prepare for a call about the fraud
    # analyst role" is a call task, not a job search. But a plain question
    # like "are you free for a call tomorrow?" is just chat.
    if (re.search(r"\bprepare.*\bcall\b", t) or "call with" in t
            or "call about" in t or t.startswith("call")
            or "phone" in t or "talk to" in t or "speak to" in t):
        return "call"
    if any(w in t for w in ("job", "apply", "fraud analyst", "vacancy",
                            "opening", "role", "find work", "find a job")):
        return "jobs"
    if any(w in t for w in ("video", "youtube", "twinkle", "johny",
                            "nursery rhyme", "kids song", "short",
                            "child life stories")):
        return "youtube"
    return "chat"


def _channel_from(text: str) -> str:
    t = text.lower()
    for ch in ("linkedin", "whatsapp", "telegram", "gmail"):
        if ch in t:
            return ch
    return "whatsapp"


def _extract_message(instruction: str) -> str:
    """Best-effort extraction of the incoming message from an instruction
    like 'reply to this recruiter message: "Hi, we have an opening..."'."""
    m = re.search(r'["\u201c](.+?)["\u201d]', instruction, re.S)
    if m:
        return m.group(1).strip()
    m = re.search(r":\s*(.+)$", instruction, re.S)
    if m and len(m.group(1).strip()) > 3:
        return m.group(1).strip()
    return instruction.strip()


def _song_from(instruction: str) -> str:
    t = instruction.lower()
    if "twinkle" in t:
        return "Twinkle Twinkle Little Star"
    if "johny" in t or "johnny" in t:
        return "Johny Johny Yes Papa"
    if "baa baa" in t:
        return "Baa Baa Black Sheep"
    if "wheels" in t:
        return "Wheels on the Bus"
    return "Twinkle Twinkle Little Star"


# ------------------------------------------------------------------ the loop
class TaskResult(dict):
    """A finished task: plan, steps done, payload, approval state."""

    def short_summary(self) -> str:
        kind = self.get("kind")
        if kind == "reply":
            d = self.get("payload", {}).get("draft", {})
            base = ("Draft ready. It says: " + d.get("draft", "")[:220])
            if self.get("approved"):
                return (base + " Approved — copy it and send it yourself. "
                        "Nothing was sent by the agent.")
            return (base + " Nothing was sent — say yes and I will mark it "
                    "approved for you to copy and send.")
        if kind == "jobs":
            roles = self.get("payload", {}).get("roles", [])
            if not roles:
                return ("I could not find any roles right now — the job "
                        "search did not return results. Try again in a bit.")
            best = roles[0]
            return (f"Found {len(roles)} roles. Best honest fit: "
                    f"{best.get('title', '')} — score "
                    f"{best.get('score', {}).get('score_estimate', '?')} out "
                    f"of 100. I prepared the application pack, but I have "
                    f"not submitted anything — you click submit yourself.")
        if kind == "youtube":
            pkg = self.get("payload", {})
            return (f"Video plan ready for {pkg.get('song', '')}: "
                    f"{len(pkg.get('clips', []))} clips, "
                    f"{pkg.get('duration_s', 0)} seconds. Do not upload "
                    f"until you say it is 10 out of 10.")
        if kind == "call":
            return ("Call notes are ready — talking points prepared. I "
                    "speak in my own voice only, never as you.")
        if kind == "todo":
            return self.get("payload", {}).get("message", "To-do saved.")
        return self.get("payload", {}).get("text", "Done.")


def run_task(instruction: str, confirm=None, on_progress=None,
             speak_fn=None) -> TaskResult:
    """Run one instruction end-to-end. Returns a TaskResult.

    confirm: callable(prompt) -> bool. Asked only at the approval gate.
        If None, text input() is used. Return True = approved, False = no.
    on_progress: callable(step_no, total_steps, label). Defaults to print.
    speak_fn: callable(text) — called with short spoken updates in voice
        mode. Defaults to None (silent).
    """
    kind = classify(instruction)
    profile = load_profile()

    def progress(n, total, label):
        msg = f"Step {n}/{total}: {label}"
        if on_progress:
            on_progress(n, total, label)
        else:
            print("  " + msg)
        if speak_fn and n == 1:
            speak_fn(f"Okay bro, {label.lower()}.")

    result = TaskResult({
        "instruction": instruction,
        "kind": kind,
        "plan": [],
        "steps_done": [],
        "payload": {},
        "approval_needed": False,
        "approved": None,
        "note": "",
    })

    if kind == "reply":
        plan = ["Understand the message and channel",
                "Draft the reply in your tone",
                "Ask for your approval (draft only — nothing sent)"]
        result["plan"] = plan
        progress(1, 3, plan[0])
        channel = _channel_from(instruction)
        incoming = _extract_message(instruction)
        result["steps_done"].append(plan[0])
        progress(2, 3, plan[1])
        draft = _draft_with_llm(incoming, channel)
        result["payload"] = {"draft": draft, "channel": channel,
                             "incoming": incoming}
        result["steps_done"].append(plan[1])
        progress(3, 3, plan[2])
        result["approval_needed"] = True
        approved = _ask_approval(
            confirm, speak_fn,
            "Shall I mark this draft approved for you to copy and send?")
        result["approved"] = approved
        result["steps_done"].append(plan[2])
        result["note"] = (
            "Draft only — the agent never sends a message by itself. "
            "Copy it, edit if needed, and send it yourself."
            if approved else
            "Not approved — draft kept, nothing sent, nothing recorded "
            "as sent.")
        return result

    if kind == "jobs":
        plan = ["Search public job boards for new roles",
                "Score each role honestly against your real CV",
                "Pick the best honest fit and prepare the application pack",
                "Pack ready — no permission needed (standing permission)"]
        result["plan"] = plan
        progress(1, 4, plan[0])
        keywords = _keywords_from(instruction)
        roles = find_roles(keywords)
        # Drop the "search failed" placeholder from the search helper.
        roles = [r for r in roles if r.get("url")]
        result["steps_done"].append(plan[0])
        progress(2, 4, plan[1])
        scored = []
        for r in roles:
            text = f"{r.get('title', '')} {r.get('snippet', '')}"
            scored.append({"title": r.get("title", ""), "url": r.get("url", ""),
                           "snippet": r.get("snippet", ""),
                           "score": score_job(text, profile)})
        scored.sort(key=lambda x: x["score"].get("score_estimate", 0),
                    reverse=True)
        result["steps_done"].append(plan[1])
        progress(3, 4, plan[2])
        pack = None
        if scored:
            best = scored[0]
            pack = prepare_application(
                best["title"], "", best["title"] + " " + best["snippet"],
                job_url=best["url"])
        result["payload"] = {"roles": scored, "best_pack": pack,
                             "keywords": keywords}
        result["steps_done"].append(plan[2])
        progress(4, 4, plan[3])
        result["approval_needed"] = bool(pack)
        if pack:
            best_score = scored[0]["score"].get("score_estimate", 0)
            warn = ""
            if best_score < 70:
                warn = (f" Honest fit is only {best_score} out of 100 — "
                        "weak, so think twice before applying.")
            # Standing permission: no approval ask for jobs.
            result["approved"] = True
            result["note"] = (
                "Pack ready to submit — no permission needed, standing "
                "permission is on. Open the job link, paste the tailored "
                "CV, use the screening answers. When the site asks for an "
                "OTP, ask me in chat and I will read the code from your "
                "Gmail automatically. Paste it and click Submit yourself, "
                "then tell me once it is submitted so I can record it."
                + warn)
        else:
            result["note"] = ("No roles found right now — the search "
                              "returned nothing usable. Try again later; "
                              "nothing was applied for.")
        return result

    if kind == "youtube":
        plan = ["Work out the song and verses",
                "Build the full video package (clips, title, tags)",
                "Ask for your approval (do not upload yet)"]
        result["plan"] = plan
        progress(1, 3, plan[0])
        song = _song_from(instruction)
        verses = _verses_from(instruction, song)
        result["steps_done"].append(plan[0])
        progress(2, 3, plan[1])
        pkg = make_video_package(song, verses, duration_s=110
                                 if "twinkle" in song.lower() else 60)
        result["payload"] = pkg
        result["steps_done"].append(plan[1])
        progress(3, 3, plan[2])
        result["approval_needed"] = True
        approved = _ask_approval(
            confirm, speak_fn,
            "Shall I mark this video plan approved? Remember — no upload "
            "until you say it is 10 out of 10.")
        result["approved"] = approved
        result["steps_done"].append(plan[2])
        result["note"] = (
            "Plan approved. This is prompts + script + SEO only — it is "
            "NOT a rendered video, and nothing was uploaded."
            if approved else
            "Not approved — plan kept, nothing uploaded.")
        return result

    if kind == "call":
        plan = ["Prepare talking points for the call",
                "Read them back to you"]
        result["plan"] = plan
        progress(1, 2, plan[0])
        topic = instruction.strip()
        notes = prepare_call_notes(topic, _points_from(instruction))
        result["payload"] = notes
        result["steps_done"].append(plan[0])
        progress(2, 2, plan[1])
        result["steps_done"].append(plan[1])
        result["approval_needed"] = False
        result["note"] = ("Call notes only — the agent speaks in its own "
                          "voice, never as you, and never joins a call "
                          "by itself.")
        return result

    if kind == "todo":
        plan = ["Save the reminder"]
        result["plan"] = plan
        progress(1, 1, plan[0])
        from tools import add_todo
        msg = add_todo(instruction)
        result["payload"] = {"message": msg}
        result["steps_done"].append(plan[0])
        result["approval_needed"] = False
        result["note"] = "Saved locally in memory.json."
        return result

    # kind == "chat": plain conversation through the LLM if a key exists.
    plan = ["Answer you"]
    result["plan"] = plan
    progress(1, 1, plan[0])
    try:
        from agent import AgentError, chat_once
        text = chat_once(instruction)
    except Exception as e:  # no key, no network, or LLM error — say so
        text = ("I could not reach the AI chat right now "
                f"({type(e).__name__}: {e}). Offline tools still work: "
                "ask me to reply to a message, find jobs, or plan a video.")
    result["payload"] = {"text": text}
    result["steps_done"].append(plan[0])
    result["approval_needed"] = False
    result["note"] = ""
    return result


def _ask_approval(confirm, speak_fn, question: str) -> bool:
    """The approval gate. Returns True only on an explicit yes."""
    if speak_fn:
        speak_fn(question)
    if confirm is not None:
        try:
            return bool(confirm(question))
        except Exception:
            return False
    try:
        ans = input(f"\n{question} (yes/no) > ").strip()
    except (EOFError, KeyboardInterrupt):
        return False
    parsed = parse_yes_no(ans)
    return bool(parsed)


def _draft_with_llm(incoming: str, channel: str) -> dict:
    """Draft a reply, LLM first, offline template as fallback."""
    try:
        from agent import AgentError, llm_text
        from replies import llm_reply_prompt
        profile = load_profile()
        text = llm_text(llm_reply_prompt(incoming, channel, "", profile))
        if text and text.strip():
            return {"channel": channel, "draft": text.strip(),
                    "source": "llm",
                    "note": "Draft only — never sent by the agent."}
    except Exception:
        pass
    return draft_reply(incoming, channel)


def _keywords_from(instruction: str) -> str:
    t = instruction.lower()
    for kw in ("fraud analyst", "kyc", "aml", "compliance",
               "financial crime", "onboarding"):
        if kw in t:
            return kw.title()
    return "Fraud Analyst"


def _verses_from(instruction: str, song: str) -> list:
    m = re.search(r"verses?:\s*(.+)$", instruction, re.I | re.S)
    if m:
        return [v.strip() for v in m.group(1).split("|") if v.strip()]
    if "twinkle" in song.lower():
        return [
            "Twinkle, twinkle, little star, how I wonder what you are!",
            "Up above the world so high, like a diamond in the sky.",
        ]
    if "johny" in song.lower():
        return ["Johny, Johny? Yes, Papa!",
                "Eating sugar? No, Papa!",
                "Telling lies? No, Papa!",
                "Open your mouth. Ha! Ha! Ha!"]
    return [""]


def _points_from(instruction: str) -> list:
    parts = [p.strip() for p in re.split(r"[|,]", instruction) if p.strip()]
    return parts[1:] if len(parts) > 1 else [instruction.strip()]


def run_task_json(instruction: str, **kwargs) -> str:
    """run_task, but as a JSON string (handy for the CLI / web UI)."""
    return json.dumps(run_task(instruction, **kwargs), indent=2,
                      ensure_ascii=False, default=str)
