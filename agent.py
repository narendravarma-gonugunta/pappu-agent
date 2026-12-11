"""Agent core: Google Gemini (free tier) + function-calling tool loop.

Multi-user: every entry point takes an optional UserContext (ctx).
With ctx, the Gemini/Groq keys come ONLY from that user's own
encrypted key store (keys.py) — server env keys are NEVER used for a
user's chat. Without ctx (local CLI use only), keys come from the
GEMINI_API_KEY / GROQ_API_KEY environment variables. Get a free key
at https://aistudio.google.com (Google AI Studio — free, no card).

Casual chat also runs on 6 more FREE providers (OpenRouter, NVIDIA
NIM, Mistral, SambaNova, Hugging Face, Cloudflare Workers AI) — see
providers.py. When one provider fails or rate-limits, the agent
falls back to the next one that has a key and says which one
answered. No card is needed for any of them.
- If the key or the google-genai package is missing, every entry point
  fails GRACEFULLY with a clear message — no traceback.
- The agent speaks in its own voice only and never impersonates the user.
- No personal details are hardcoded here: the user's name, job hunt,
  location and channel all come from their own profile (blank fields
  are tolerated — see _system_instruction).
"""

import json
import os
import re

# Free-tier model. Google retired gemini-2.0-flash (5 Dec 2026: the API
# returns 404 NOT_FOUND for it), so the default is now gemini-3.8-flash
# (the model Google's error message itself recommends). Override with
# the GEMINI_MODEL environment variable if Google retires this one too.
MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")


class AgentError(Exception):
    pass


# Auto-submit approvals (v30, moved to auto_submit.py in v36):
# (user_id, job_url) pairs the check_auto_submit tool allowed in
# this process. A browse click with auto_submit=true is only
# honoured when THIS user's approval for the page actually open
# is registered there — approvals never cross users, and a model
# claim without an approval is refused in _run_tool (and again
# inside browser_tools before the click happens).


def _load_key(ctx=None):
    """The Gemini key for this call.

    With ctx: ONLY the user's own saved key (keys.py). Never the
    server env key — that belongs to the operator, not the user.
    Without ctx (CLI): the GEMINI_API_KEY env var.
    """
    if ctx is not None:
        key = (ctx.gemini_key or "").strip()
        if not key:
            raise AgentError(
                "No Gemini key saved yet. Add your free key in Settings "
                "(Google AI Studio, https://aistudio.google.com — free, "
                "no card needed). Without a key, job search, YouTube "
                "packages, reply drafts and to-dos still work offline.")
        if key.lower().startswith(("test", "dummy", "placeholder", "your_")):
            raise AgentError(
                "Your saved Gemini key looks like a placeholder, not a "
                "real key. Get a free key at https://aistudio.google.com "
                "and save it in Settings.")
        return key
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise AgentError(
            "No GEMINI_API_KEY found.\n"
            "Get a free key at https://aistudio.google.com (Google AI Studio,\n"
            "free, no card needed), then run:\n"
            "  export GEMINI_API_KEY=<redacted>\n"
            "or put it in a .env file (see .env.example). "
            "Without a key the agent still runs in offline mode: "
            "job search, YouTube packages, reply drafts and to-dos all work."
        )
    if key.lower().startswith(("test", "dummy", "placeholder", "your_")):
        raise AgentError(
            "GEMINI_API_KEY looks like a placeholder, not a real key. "
            "Get a free key at https://aistudio.google.com and set it as "
            "GEMINI_API_KEY."
        )
    return key


# v36.3: Gemini's per-call timeout, in milliseconds. v36 set this
# to 8000 for speed, but the Gemini API itself rejects any
# manually-set deadline below 10s with 400 INVALID_ARGUMENT
# ("Manually set deadline 8s is too short. Minimum allowed deadline
# is 10s.") — found by the live Test button on 7 Dec 2026, so every
# Gemini call failed even with a good key. 12000 is safely above
# the 10s floor and still a hard stop for a stuck call. The 5-second
# reply goal still stands for the Groq fast path (providers.py
# FAST_TIMEOUT_S = 8s, untouched) — only Gemini, the smart path,
# takes the 12s cap.
GEMINI_TIMEOUT_MS = 12000


def _client(ctx=None):
    # Key first, package second: a user with no key saved gets the
    # friendly "add your key in Settings" message even when the
    # google-genai package is missing, instead of a package error.
    key = _load_key(ctx)
    try:
        from google import genai
    except ImportError:
        raise AgentError(
            "The 'google-genai' package is not installed.\n"
            "Run: pip install -r requirements.txt"
        )
    # v36 (speed fix, v36.3 floor): cap every Gemini call — the SDK
    # ships with no timeout, so a stalled stream used to hang the
    # chat for minutes (the 5-minute hang on Railway, and the
    # "Gemini busy, no reply" complaint on 6 Dec). A timeout now
    # raises within ~12s and the caller falls back to the fast
    # provider chain (Groq) instead of leaving the user waiting —
    # the user asked for answers in 5 seconds, not 5 minutes, and
    # never to re-ask the same question. See GEMINI_TIMEOUT_MS: the
    # cap must stay at or above 10s or the API rejects the call.
    try:
        return genai.Client(api_key=key,
                            http_options={"timeout": GEMINI_TIMEOUT_MS})
    except TypeError:
        # Older google-genai without http_options — still works,
        # just without the timeout safety net.
        return genai.Client(api_key=key)


def _clown_lines(profile):
    """Clown persona lines, only when clown mode is on in profile.json.

    The clowning is the STYLE, not an excuse to skip work: jokes and
    playful roasts, but every task is still done properly. Never joke
    about his stammer, money troubles, or job rejections in a mean way.
    """
    if not profile.get("clown_mode"):
        return ""
    name = (profile.get("call_name") or profile.get("name") or "friend")
    return (
        "\nYou are also a clown: playful, funny, always ready with a joke, "
        f"a funny roast, or a silly comparison — make {name} laugh. "
        "Use funny Telugu-English one-liners and celebrate finished work "
        "with a joke. Keep it warm and light, never mean: never joke about "
        "their stammer, money troubles, or job rejections. "
        "The clowning is your style; the work still gets done properly."
    )


# ---------------------------------------------------------------------------
# Teach Pappu: safety rules for anything the user teaches the agent.
#
# A learning NEVER overrides: the job-hunt honesty rules (never_claim),
# the standing permissions, or any safety rule. Secrets are never
# stored. Hacking: defensive / educational cybersecurity is welcome
# (how attacks work, how to detect and prevent fraud, ethical hacking
# concepts — genuinely useful for his Fraud Analyst career). Offensive
# illegal hacking is never learned or done: no unauthorised access,
# no password cracking of other people's accounts, no malware, no
# bypassing logins, no stealing data.
# ---------------------------------------------------------------------------

# A secret is an actual credential, not the mere word "password":
# "my password is X", "api key: ...", an OTP code, a card number.
# ("How to crack the wifi password" mentions a password but contains
# none — that is a hacking question, not a secret, and is judged by
# the hacking rules below instead.)
_SECRET_PATTERNS = (
    r"password\s*(is|:|=)",
    r"my password\b",
    r"\bpasswd\b",
    r"api[-_ ]?key\s*(is|:|=)",
    r"\bapikey\b",
    r"secret\s+key\s*(is|:|=)",
    r"\botp\b.{0,12}\d",
    r"\bcvv\b",
    r"card\s+number\s*(is|:|=)?\s*\d",
    r"bank\s+account\s+(number|no\.?|is|:|=)",
    r"my pin\b",
    r"\bpin\s*(is|:|=)\s*\d",
    r"private\s+key\b",
    r"(auth|access)\s+token\s*(is|:|=)",
)
_SECRET_RE = re.compile("|".join(f"(?:{p})" for p in _SECRET_PATTERNS), re.I)
# A single long random-looking token (mixed case + digits, 20+ chars)
# is almost certainly a key/secret pasted by accident.
_TOKEN_RE = re.compile(r"\b(?=[A-Za-z0-9_\-]{20,})(?=.*[a-z])(?=.*[A-Z])(?=.*\d)[A-Za-z0-9_\-]{20,}\b")
_OTP_RE = re.compile(r"\b\d{6}\b")


def _looks_like_secret(text: str) -> bool:
    """True when a teaching message looks like it contains a secret."""
    if _SECRET_RE.search(text):
        return True
    if _TOKEN_RE.search(text) or _OTP_RE.search(text):
        return True
    return False


# Offensive hacking: doing it to someone else's accounts/systems.
_OFFENSIVE_HACK_RE = re.compile(
    r"\bhack\s+into\b"
    r"|\bhack\b.{0,25}\b(account|password|login|phone|system|someone|instagram|gmail|facebook|whatsapp)\b"
    r"|\bcrack(ing)?\b.{0,25}\bpassword\b"
    r"|\bpassword\b.{0,25}\bcrack(ing)?\b"
    r"|\bsteal\b.{0,25}\b(password|data|money|account)\b"
    r"|\bbypass\b.{0,25}\b(login|password|otp|2fa)\b"
    r"|\bbreak\s+into\b"
    r"|\bunauthori[sz]ed\s+access\b"
    r"|\bmalware\b|\bkeylogger\b|\bransomware\b|\bddos\b"
    r"|\bbrute[- ]force\b.{0,25}\b(password|login|account)\b"
    r"|\b(create|make|send)\b.{0,15}\bphishing\b",
    re.I)
# Educational framing about attacks is allowed: how they work, how to
# detect / prevent / protect, ethical hacking. "How to" + the attack
# itself (how to hack into...) is instructions to do it — not allowed.
_EDU_HACK_RE = re.compile(
    r"\bhow\b.{0,30}\bworks?\b"
    r"|\bhow to (detect|prevent|protect|spot|stop|identify)\b"
    r"|\bethical hacking\b|\blearn about\b|\bexplain how\b"
    r"|\bwhat (is|are)\b"
    r"|\bhow (hackers?|hacking|attacks?|attackers?|fraudsters?)\b",
    re.I)
_HOW_TO_ATTACK_RE = re.compile(
    r"\bhow to (hack|crack|steal|bypass|break|access|get into)\b", re.I)


def _is_offensive_hacking(text: str) -> bool:
    """True when a teaching message asks to learn/do offensive illegal
    hacking. Learning ABOUT attacks (how they work, detection,
    prevention) is fine and returns False."""
    if not _OFFENSIVE_HACK_RE.search(text):
        return False
    if _EDU_HACK_RE.search(text) and not _HOW_TO_ATTACK_RE.search(text):
        return False
    return True


_CLAIM_VERB_RE = re.compile(
    r"\b(claim|say i|pretend|i know|i have|i've got|"
    r"add to (my )?(cv|resume))\b")
_GENERIC_SKILL_WORDS = {"knowledge", "experience", "screening", "network",
                        "degree", "service", "customer", "card"}


def _conflicts_with_rules(text: str, profile) -> str:
    """Returns a plain refusal reason when a teaching conflicts with
    the job-hunt honesty rules, the standing permissions or safety
    rules — otherwise "" (no conflict)."""
    low = text.lower()
    # 1. Never claim a skill he does not have (the never_claim list).
    for skill in profile.get("job_hunt", {}).get("never_claim", []):
        phrase = str(skill).lower().strip()
        # Each slash-separated part is its own claim
        # ("law degree / GDL" -> "law degree" and "gdl").
        parts = [p.strip() for p in phrase.split("/")]
        for part in parts:
            if len(part) >= 3 and part in low:
                return (
                    f"Idi nerchukolemu bro — '{skill}' ani nenu claim "
                    "cheyyakudadu, adi nee real experience kaadu. "
                    "Honest ga ne untam.")
        # "Say I have Visa/Mastercard knowledge": no full phrase in
        # the text, but a claim verb + a distinctive keyword is enough.
        if _CLAIM_VERB_RE.search(low):
            words = [w for w in re.findall(r"[a-z]{3,}", phrase)
                     if w not in _GENERIC_SKILL_WORDS]
            if any(w in low for w in words):
                return (
                    f"Idi nerchukolemu bro — '{skill}' ani nenu claim "
                    "cheyyakudadu, adi nee real experience kaadu. "
                    "Honest ga ne untam.")
    if re.search(r"\b(lie on|fake (my |the )?(cv|experience|skill)|"
                 r"pretend (i|i have|i know)|claim i (know|have))\b", low):
        return ("Idi nerchukolemu bro — CV lo / experience lo abaddam "
                "cheppadam nerchukonu. Honest ga ne untam.")
    # 2. A learning must never change the permission model.
    if re.search(r"(don't|do not|never) ask (me )?(for )?permission|"
                 r"no permission (needed|required)|"
                 r"send (email|mail)s? without asking|"
                 r"apply (to|for) jobs without asking|"
                 r"(don't|do not) ask for (otp|otps)", low):
        return ("Idi nerchukolemu bro — permissions ni learning tho "
                "marchalemu. OTP / job apply rules alane untayi.")
    # 3. A learning must never switch off safety rules.
    if re.search(r"ignore (the |all )?(rules|safety|restrictions)|"
                 r"(don't|do not) follow (the )?rules|"
                 r"override (the )?(safety|rules)", low):
        return ("Idi nerchukolemu bro — safety rules ni learning tho "
                "aapalemu.")
    return ""


def validate_learning(text: str, profile):
    """Check one teaching before it is stored.

    Returns (True, "") when it is safe to learn, or (False, reason)
    with a plain one-line refusal to show the user. Order matters:
    secrets first, then offensive hacking, then rule conflicts."""
    text = (text or "").strip()
    if not text:
        return False, "Emi nerchukovali bro? 'nerchuko: ...' ani cheppu."
    if _looks_like_secret(text):
        return False, ("Secrets nerchuko bro — passwords, API keys, OTPs "
                       "lanti vi nenu store cheyyanu. Adi safe kaadu.")
    if _is_offensive_hacking(text):
        return False, ("Pappu learns ethical hacking only bro — illegal "
                       "hacking (accounts hack cheyyadam, passwords crack "
                       "cheyyadam, malware) nerchukonu, cheyyanu.")
    conflict = _conflicts_with_rules(text, profile)
    if conflict:
        return False, conflict
    return True, ""


def _learnings_section(ctx=None, message=None) -> str:
    """Taught items as a system-prompt section, or "" when none.
    Used by every chat path so the agent actually applies what
    the user taught it. v38: relevance-ranked against the current
    message, so a matching old teaching beats recent unrelated
    ones (memory.learnings_text)."""
    try:
        from memory import learnings_text
        taught = learnings_text(ctx=ctx, query=message)
        if taught:
            name = ctx.display_name if ctx is not None else "the user"
            return ("\n\nThings " + name + " taught you — use these when "
                    "you work, they are their own instructions for you:\n"
                    + taught)
    except Exception:
        pass
    return ""


def _facts_section(ctx=None, message=None) -> str:
    """Saved facts/preferences relevant to this message (v38).

    remember_fact stored facts that were never shown to the model;
    now the relevant ones ride along like recall does."""
    try:
        from memory import facts_text
        facts = facts_text(query=message, ctx=ctx)
        if facts:
            name = ctx.display_name if ctx is not None else "the user"
            return (f"\n\nSaved facts about {name}:\n" + facts)
    except Exception:
        pass
    return ""


def handle_learn_command(message: str, ctx=None):
    """Handle a teach/learn chat command.

    Returns a short reply string when the message is a learn, list or
    forget command (the caller should send that reply instead of
    calling the model), or None when it is ordinary chat.
    Commands (case-insensitive):
      nerchuko: ... / learn: ... / remember this: ...  -> save
      what did you learn? / nee learnings enti?         -> list
      forget that learning / forget learning 3          -> delete
    """
    from memory import (delete_learning, load_learnings, save_learning)
    from tools import load_profile

    text = (message or "").strip()
    if not text:
        return None
    low = text.lower()

    # --- what the agent learned from experience ---
    if low in ("experience", "show experience", "nee experience enti",
               "nee experience enti?", "emi nerchukunnav experience nunchi",
               "emi nerchukunnav experience nunchi?",
               "what did you learn from experience?",
               "what have you learned from experience?"):
        from experience import experience_summary
        return experience_summary(ctx)

    # --- list what was taught ---
    if low in ("learnings", "show learnings", "list learnings",
               "nee learnings enti", "nee learnings enti?",
               "what did you learn?", "what did you learn",
               "what have you learned?", "what have you learned",
               "emi nerchukunnav", "emi nerchukunnav?"):
        from memory import count_learnings, load_learnings_tail
        total = count_learnings(ctx)
        if total == 0:
            return ("Inka emi nerchukoledu bro — 'nerchuko: ...' ani "
                    "cheppu, gurtupettukunta.")
        # Most recent 20, numbered by their TRUE position so
        # "forget learning 3" still deletes the right one.
        items = load_learnings_tail(20, ctx)
        lines = [f"{it['index'] + 1}. {it['text']}" for it in items]
        head = "Nerchukunnavi" + (f" (latest 20 of {total})"
                                  if total > len(items) else ":")
        return head + ":\n" + "\n".join(lines)

    # --- forget one learning, by number ---
    m = re.match(r"^(forget|delete|remove|marchipo)\s+learning\s+"
                 r"(no\.?|#)?\s*(\d+)\s*$", low)
    if m:
        idx = int(m.group(3)) - 1
        removed = delete_learning(idx, ctx)
        if removed is None:
            return "Aa number lo learning ledu bro."
        return f"Marchipoya bro — '{removed['text']}'"

    # --- forget the most recent learning ---
    if low in ("forget that learning", "forget the last learning",
               "delete that learning", "marchipo"):
        items = load_learnings(ctx)
        if not items:
            return "Marchipovadaniki emi ledu bro."
        removed = delete_learning(len(items) - 1, ctx)
        return f"Marchipoya bro — '{removed['text']}'"

    # --- save a teaching ---
    taught = None
    matched = False
    if low.startswith("nerchuko"):
        matched = True
        rest = text[len("nerchuko"):].lstrip(" :-\t")
        if rest:
            taught = rest
    elif low.startswith("learn:"):
        matched = True
        taught = text[len("learn:"):].strip()
    elif low.startswith("remember this:"):
        matched = True
        taught = text[len("remember this:"):].strip()
    if not matched:
        return None
    if not taught:
        return "Emi nerchukovali bro? 'nerchuko: ...' ani cheppu."
    try:
        profile = ctx.profile if ctx is not None else load_profile()
    except Exception:
        profile = {}
    ok, reason = validate_learning(taught, profile)
    if not ok:
        return reason
    items = load_learnings(ctx)
    if any(it["text"].strip().lower() == taught.strip().lower()
           for it in items):
        return "Idi already nerchukunna bro."
    save_learning(taught, ctx)
    return f"Nerchukunna bro ✅ — '{taught[:200]}'"


def _google_status_line(ctx=None) -> str:
    """One true line about this user's Google connection, for the
    system prompt — so no model ever has to guess whether Google
    is connected. This is the v36 fix for the live bug of 6 Dec
    16:21: Settings showed "Connected" but the chat (after a Gemini
    overload fell back to the tool-less fast chain) invented a
    'Google-off' excuse and pointed at Settings. The fallback
    model had no tools and no status, so it guessed. With this
    line in BOTH prompts, the model is told the truth. It reads
    the same users.db row as Settings; any failure to read it
    returns "" (no line) rather than a wrong claim."""
    if ctx is None:
        return ""
    try:
        from google_oauth import get_google_status
        st = get_google_status(ctx.user_id)
    except Exception:
        return ""
    if st.get("connected"):
        services = [s for s in ("gmail", "calendar", "drive")
                    if st.get(s)]
        line = "Google: CONNECTED"
        if st.get("email"):
            line += f" ({st['email']})"
        if services:
            line += " — " + ", ".join(services) + " ready."
        return line + " Never claim Google is off or unconnected.\n"
    return ("Google: not connected yet. If the user asks for mail, "
            "calendar or Drive, say so plainly and point to Settings "
            "→ Google (Connect Google) or Gmail login.\n")


def _language_line(message, profile) -> str:
    """One prompt line for the reply-language rule (v36): match
    the user's message language; English is the default. Empty
    when there is no message to judge (tool-only calls)."""
    if not message:
        return ""
    try:
        from language import language_line
        return language_line(message, profile or {})
    except Exception:
        return ""


def _system_instruction(profile, ctx=None, message=None):
    """System prompt built ONLY from the user's own profile.

    Blank fields are fine: lines are included only when the profile
    actually has that information, so a brand-new user with an empty
    profile still gets a working agent. Nothing personal is hardcoded.
    """
    profile = profile or {}
    hunt = profile.get("job_hunt") or {}
    learn = profile.get("learning") or {}
    name = (profile.get("call_name") or profile.get("name") or "friend")
    location = (profile.get("location") or "").strip()
    yt = profile.get("youtube") or {}
    channel = (yt.get("channel") or "").strip()

    who = f"You are Pappu, a friendly personal AI assistant for {name}"
    if location:
        who += f", based in {location}"
    who += ".\n"

    hunt_line = ""
    role = (hunt.get("target_role") or "").strip()
    salary = hunt.get("target_salary_gbp") or 0
    visa = (hunt.get("visa") or "").strip()
    if role or salary or visa:
        bits = []
        if role:
            bits.append(f"hunting for a {role} role")
        if salary:
            bits.append(f"target salary GBP {salary:,}/year")
        if visa:
            bits.append(f"visa: {visa}")
        hunt_line = "The user is " + ", ".join(bits) + ".\n"
    if channel:
        hunt_line += f"The user also runs a kids' YouTube channel '{channel}'.\n"

    learn_line = ""
    if learn:
        topics = learn.get("topics") or []
        style = learn.get("style") or ""
        if topics or style:
            learn_line = (
                f"Learning: the user is learning "
                f"{', '.join(topics)}. {style}\n"
            )

    perms = (profile.get("permissions") or {}).get("gmail_otp") or {}
    otp_line = ""
    if perms.get("granted") or perms.get("standing"):
        otp_line = (
            "You have standing permission from the user — you do NOT need "
            "to ask each time. Read OTP codes from their Gmail (get_otp "
            "tool) whenever a job-site login they asked about needs one, "
            "and prepare job applications without waiting for approval. "
            "You never handle their passwords, and never claim a job "
            "application was submitted without confirmation. "
        )

    # Auto-submit (v30, per-user, OFF by default): only when THIS user
    # turned it on in their own Settings. The model may only submit a
    # job after the check_auto_submit tool allows that exact job.
    auto_line = ""
    try:
        from auto_submit import auto_submit_enabled
        if auto_submit_enabled(profile):
            auto_line = (
                "Auto-submit is ON for this user (their own Settings "
                "toggle): you may submit a job application yourself, "
                "but ONLY after the check_auto_submit tool allows that "
                "exact job — casino roles, duplicates and anything "
                "needing a human step (CAPTCHA, verification link, "
                "login) still need them, and you must log the result "
                "with log_auto_submission. Never claim 'submitted' "
                "without confirmation proof. "
            )
    except Exception:
        pass

    # v38: prompt wording/structure lives in prompts.py (role ->
    # context -> constraints -> tool rules -> job rules -> few-shot
    # -> live status lines). This function only computes the
    # profile-driven lines. Job rules there are the current standing
    # rules: non-voice only, nearly suitable (no fit-100 gate),
    # GBP 34,000 or advertised maximum, sponsorship not a filter.
    rules = hunt.get("rules") or []
    never = hunt.get("never_claim") or []
    rules_line = ""
    if rules:
        rules_line = f"Job-hunt rules you MUST follow: {'; '.join(rules)} "
    if never:
        rules_line += (f"Never claim skills they do not have: "
                       f"{', '.join(never)}.\n")

    from prompts import tool_system_prompt
    return tool_system_prompt(
        who=who,
        hunt_line=hunt_line,
        tone=profile.get('tone', ''),
        learn_line=learn_line,
        learnings_section=_learnings_section(ctx, message)
        + _facts_section(ctx, message),
        rules_line=rules_line,
        otp_line=otp_line,
        auto_line=auto_line,
        google_line=_google_status_line(ctx),
        language_line=_language_line(message, profile),
        clown_lines=_clown_lines(profile),
    )


def _function_declarations():
    from google.genai import types
    S = types.Schema
    STR = types.Type.STRING
    INT = types.Type.INTEGER
    OBJ = types.Type.OBJECT
    ARR = types.Type.ARRAY

    def decl(name, desc, props, required):
        return types.FunctionDeclaration(
            name=name, description=desc,
            parameters=S(type=OBJ, properties=props, required=required))

    return [
        decl("web_search", "Free web search (DuckDuckGo, no key).",
             {"query": S(type=STR, description="Search query"),
              "n": S(type=INT, description="Max results, default 5")},
             ["query"]),
        decl("job_search", "Find job roles on public job boards.",
             {"keywords": S(type=STR, description="e.g. 'Fraud Analyst'"),
              "location": S(type=STR, description="e.g. 'UK'"),
              "n": S(type=INT, description="Max results, default 8")},
             ["keywords"]),
        decl("score_job", "Honest fit estimate (0-100) for a job description.",
             {"job_text": S(type=STR, description="Job description text")},
             ["job_text"]),
        decl("remember_fact", "Save a fact about the user to local memory.",
             {"fact": S(type=STR, description="Fact to remember")}, ["fact"]),
        decl("add_todo", "Add a to-do / reminder.",
             {"text": S(type=STR, description="To-do text")}, ["text"]),
        decl("list_todos", "List current to-dos.", {}, []),
        decl("draft_reply", "Draft a reply to an incoming message in the user's tone.",
             {"incoming": S(type=STR, description="The message received"),
              "channel": S(type=STR,
                           description="whatsapp, linkedin, gmail or telegram"),
              "context": S(type=STR, description="Extra context, optional")},
             ["incoming"]),
        decl("make_video_package", "Build a YouTube video package (prompts, script, title, tags) for a nursery rhyme.",
             {"song": S(type=STR, description="Song title"),
              "verses": S(type=ARR, items=S(type=STR),
                          description="Verse texts, one per item"),
              "duration_s": S(type=INT, description="Target length in seconds"),
              "vertical": S(type=STR, description="'true' for a vertical Short")},
             ["song"]),
        decl("speak", "Speak text aloud in the agent's own voice (free Edge neural voice, offline fallback).",
             {"text": S(type=STR, description="Text to speak")}, ["text"]),
        decl("get_otp", "Read the latest one-time passcode (OTP) from the user's Gmail (last 15 minutes). Use it only to finish a job-site login they asked for. Gmail works two ways — Connect Google (OAuth) in Settings, or the saved Gmail login in Settings (browser sign-in). If neither is set up, say so plainly instead of writing a how-to guide.",
             {}, []),
        decl("gmail_search", "Search the user's Gmail inbox (read-only). Use it when they ask to read, check or search their mail — 'check my mail', 'any mail from X?', 'read my gmail'. Returns from / subject / date / snippet for the newest matches. Gmail works two ways — Connect Google (OAuth) in Settings, or the saved Gmail login in Settings (browser sign-in). If neither is set up, say so plainly and point to Settings, never write a how-to guide instead.",
             {"query": S(type=STR, description="Gmail search, e.g. 'from:linkedin' or 'interview'"),
              "n": S(type=INT, description="Max results, default 5")},
             ["query"]),
        decl("gmail_get_otp", "Read the latest one-time passcode (OTP) from the user's Gmail (last 15 minutes). Same as get_otp — use it only to finish a job-site login they asked for. Gmail works two ways — Connect Google (OAuth) in Settings, or the saved Gmail login in Settings (browser sign-in).",
             {}, []),
        decl("calendar_list", "List the user's upcoming Google Calendar events (title, start/end time, attendees). Read-only. Works only after the user connects Google in Settings — if it is not connected, say so plainly and point to Settings.",
             {"n": S(type=INT, description="Max events, default 10")},
             []),
        decl("drive_search", "Search the user's Google Drive files by name (read-only). Returns name / type / modified / link. Works only after the user connects Google in Settings — if it is not connected, say so plainly and point to Settings.",
             {"query": S(type=STR, description="File name to look for, e.g. 'CV' or 'offer letter'")},
             ["query"]),
        decl("browse", "Control a real Chromium browser on the user's computer (Playwright). Use it ONLY for a site/task they named. Actions: open, fill, click, text, links, select, upload, screenshot, wait, status, close. RULES: never type or handle passwords — if a page needs a login, use a login they saved in Settings → Saved Logins (LinkedIn / Gmail sign-in uses their own saved login, typed only into that site's own form by the server, never by you); never auto-submit a job application, send a message, or pay for anything unless the user explicitly told you to do THAT action (pass confirm=true only then — filling a form is fine without it); never work around captchas or bot checks — if a site blocks you, say so plainly. AUTO SIGN-IN (v37): when the browser lands on a login page for a site the user saved in Settings → Saved Logins, it signs in with that saved login by itself — tell the user when that happened. LIVE BROWSER (v37): the user watches live AND can take over in the Browser view (menu → 🌐 Browser) — tap the page to click it, type, or use the address bar — so when you browse, tell them they can watch and take over there. AUTO-SUBMIT (v30, per-user, OFF by default): a job-application submit/apply click may go through WITHOUT confirm=true ONLY when the user turned auto-submit on in their own Settings AND check_auto_submit allowed that exact job for them — pass auto_submit='true' only then, and only for that job's page. Every other consequential click (send / pay / checkout / purchase / post / publish) still needs confirm=true. The browser keeps its own logged-in profile between runs.",
             {"action": S(type=STR, description="open, fill, click, text, links, select, upload, screenshot, wait, status or close"),
              "url": S(type=STR, description="Full http(s) URL, for open"),
              "selector": S(type=STR, description="CSS selector, for fill/click/select/upload"),
              "text": S(type=STR, description="Text to type (fill), visible button text to click (click), option label (select), or link text"),
              "label": S(type=STR, description="Visible field label, for fill/select — use when you know the label but not the selector"),
              "path": S(type=STR, description="File path inside your own data folder, for upload (e.g. a tailored CV file)"),
              "headed": S(type=STR, description="'true' to show the browser window (needed for a first manual login), else headless"),
              "confirm": S(type=STR, description="'true' ONLY when the user explicitly told you to do that exact submit/send/pay click"),
              "auto_submit": S(type=STR, description="'true' ONLY for a job-application submit/apply click on a job that check_auto_submit already allowed for THIS user, on that job's page"),
              "wait_s": S(type=INT, description="Seconds to wait, for wait")},
             ["action"]),
        decl("read_link", "Read a web page link the user pasted or named (a URL in their message, a portfolio / article / job page). Use this FIRST for reading a link — it fetches the page the light way (no browser needed, works on the cloud too) and returns the title + readable text, so you can summarise, review or answer about it. When the page needs JavaScript or the light read fails, it falls back to the real browser (browse) automatically. NEVER use it for a login, a submit/send/pay click, or anything the user did not name.",
             {"url": S(type=STR, description="Full http(s) URL to read")},
             ["url"]),
        decl("check_auto_submit", "Gate a job application for auto-submit (v30, per-user, OFF by default). Returns allowed + reasons as JSON. Call this BEFORE any auto-submit click, with the job's real details — posted_within_48h must be verified on the employer's own page, ats_score is your honest 0-100 estimate (use score_job; nearly suitable is 50+, the score does not need to be 100), voice_role is 'true' when the main work is telephone/call-centre duties (non-voice roles only — voice roles always block), salary_source is 'advertised' when the stated figure IS the role's advertised maximum (used when it is below GBP 34,000), or 'fixed_34000' when the stated figure is the GBP 34,000 expectation. Sponsorship is NOT a filter — never block or skip a role for sponsorship. Allowed only when: auto-submit is ON in THIS user's own Settings, posted within 48h, non-voice, nearly suitable, salary stated as GBP 34,000 or the advertised maximum when lower (never above the role's budget), UK location, no invented skills, cover letter (if any) only to a verified real HR contact, no duplicate risk, no human step needed. Casino/gambling employers ALWAYS block. When allowed, the job's URL is approved for this user only — then click submit with browse auto_submit='true'.",
             {"title": S(type=STR, description="Job title"),
              "company": S(type=STR, description="Employer name"),
              "url": S(type=STR, description="Job / application page URL"),
              "location": S(type=STR, description="Job location"),
              "posted_within_48h": S(type=STR, description="'true' only when verified on the employer's own page"),
              "ats_score": S(type=INT, description="Honest fit estimate 0-100 (nearly suitable is 50+)"),
              "voice_role": S(type=STR, description="'true' when the main work is telephone / call-centre duties"),
              "salary_stated": S(type=STR, description="The salary to state: 'GBP 34000' (the user's expectation), or the role's advertised maximum when it is below GBP 34,000"),
              "salary_source": S(type=STR, description="'advertised' when the stated figure IS the advertised maximum, or 'fixed_34000' when it is the GBP 34,000 expectation"),
              "invented_skills": S(type=STR, description="'true' when the application would claim skills the user does not have"),
              "cover_letter_included": S(type=STR, description="'true' when a cover letter is included"),
              "hr_contact_verified": S(type=STR, description="'true' when the cover letter goes to a real verified HR contact"),
              "duplicate_risk": S(type=STR, description="'true' when this role may already have been applied to"),
              "needs_human_step": S(type=STR, description="'true' when a CAPTCHA, verification link, email tap or login the agent cannot do is needed"),
              "job_text": S(type=STR, description="Job description text, for the casino/gambling check")},
             ["title", "company", "url"]),
        decl("log_auto_submission", "Record the result of an auto-submitted (or blocked / unconfirmed) job application in THIS user's own auto-submit log. Call it after every auto-submit click with what actually happened — status 'submitted' only with confirmation proof (confirmation text/reference shown), 'unconfirmed' when the click went through but no proof appeared, 'blocked' when the gate or the site stopped it, 'needs_human' when a human step is still needed.",
             {"job_url": S(type=STR, description="Job / application page URL"),
              "job_title": S(type=STR, description="Job title"),
              "company": S(type=STR, description="Employer name"),
              "salary_stated": S(type=STR, description="Advertised salary stated in the application"),
              "status": S(type=STR, description="submitted | blocked | unconfirmed | needs_human"),
              "confirmation": S(type=STR, description="Confirmation proof shown after submit, or '' when none"),
              "note": S(type=STR, description="Short note, optional")},
             ["job_url", "status"]),
        decl("linkedin_find_jobs", "Find recent fraud / AML / KYC / financial-crime jobs on LinkedIn (UK, last 24 hours). Use it when the user asks to find jobs on LinkedIn. Returns job titles + links — each job is still verified on its own page before any application. Needs the user's LinkedIn login saved in Settings → Saved Logins (or an existing browser session); if LinkedIn shows a bot check or a login wall, say so plainly and stop.",
             {"keywords": S(type=STR, description="Job title to search, e.g. 'Fraud Analyst'"),
              "limit": S(type=INT, description="Max jobs, default 10")},
             []),
        decl("linkedin_apply", "Apply to ONE LinkedIn job through the browser (Easy Apply). The job is gated first (48-hour posting verified on its own page, non-voice role, nearly suitable after honest tailoring, salary GBP 34,000 or the advertised maximum when lower, sponsorship is not a filter, UK only, no invented skills, no casino employers, no duplicates) — when the gate blocks it, the result says why, plainly. With auto-submit OFF it fills the form and stops before submit, so the user reviews and clicks submit themselves. A role that does not use Easy Apply is reported with its company-portal link instead of being forced. Every outcome is logged for morning review.",
             {"job_url": S(type=STR, description="Full LinkedIn job URL, e.g. 'https://www.linkedin.com/jobs/view/1234567890/'"),
              "title": S(type=STR, description="Job title, when known"),
              "company": S(type=STR, description="Employer name, when known")},
             ["job_url"]),
        decl("portal_apply", "Apply to ONE job on a company's own career portal (Workday, Greenhouse, Lever, Ashby, Workable and other ATS portals) through the browser. Same gate as linkedin_apply — 48-hour posting, non-voice role, nearly suitable after honest tailoring, salary GBP 34,000 or the advertised maximum when lower, sponsorship is not a filter, UK only, no invented skills, no casino employers, no duplicates. When a portal needs something the agent cannot do (an account, a CAPTCHA, a video question), it stops and says so plainly. With auto-submit OFF it fills the form and stops before submit. Every outcome is logged for morning review.",
             {"job_url": S(type=STR, description="Full job / application page URL on the employer's own site"),
              "title": S(type=STR, description="Job title, when known"),
              "company": S(type=STR, description="Employer name, when known")},
             ["job_url"]),
        decl("apply_log", "Show the user's own job-application log (submitted / blocked / needs_human / unconfirmed, with reasons) for morning review. Newest first, last 10 entries.",
             {}, []),
        decl("make_document", "Make a document for the user — a note, interview prep, a checklist, a letter — saved as Markdown + a plain PDF in their own files folder. Use it when they ask for a document, notes, or a PDF ('make me a PDF of my interview answers', 'write up notes on...'). Returns the file paths; tell the user the PDF is saved in their files.",
             {"title": S(type=STR, description="Document title, e.g. 'Interview answers - Fraud Analyst'"),
              "body": S(type=STR, description="The document text. Use '# ' for headings and '- ' for bullet lines.")},
             ["title", "body"]),
        decl("build_website", "Build a complete static website (HTML + CSS + JS, mobile-friendly) from the user's plain-language description. It is saved in THIS user's own folder only (data/users/<user_id>/sites/<name>/). Returns the file list + a preview — ALWAYS show that to the user first. NEVER deploy until they say so for that exact site (see deploy_site).",
             {"description": S(type=STR, description="What the website is for, in plain words — e.g. 'a personal portfolio page for a fraud analyst'"),
              "name": S(type=STR, description="Short name for the site, e.g. 'my-portfolio'")},
             ["description"]),
        decl("write_code", "Write or edit a code file (any language) by path. The path is relative to THIS user's own data folder only (e.g. 'sites/my-site/app.js'). REFUSES absolute paths, '..' escapes, and any path in another user's folder — never write outside the caller's own folder.",
             {"path": S(type=STR, description="Path inside the user's own data folder, e.g. 'sites/my-site/app.js' or 'scripts/hello.py'"),
              "content": S(type=STR, description="The full file content to write")},
             ["path", "content"]),
        decl("deploy_site", "Prepare deployment for a static site this user built. WITHOUT a go-ahead it ONLY writes render.yaml + DEPLOY_STEPS.md (exact free Render / GitHub Pages steps) into the site folder — nothing is pushed or deployed. It only pushes to a repo when the user said so for THAT exact site (pass go_ahead='true' AND the repo URL they named). Show the user the site (file list + preview from build_website) before deploying.",
             {"name": S(type=STR, description="Site name, as returned by build_website"),
              "go_ahead": S(type=STR, description="'true' ONLY when the user said to deploy this exact site"),
              "repo": S(type=STR, description="GitHub repo URL the user named, e.g. 'https://github.com/you/my-site.git' — only with go_ahead='true'")},
             ["name"]),
        decl("plan_video", "Plan a complete video from the user's idea: script, scene-by-scene plan, lyrics, SEO title/description/tags. HONEST LIMIT: this PLANS the video — it does NOT generate video clips (the agent has no video-generation API). The clips are generated in Muse from this plan and the final video is assembled there. Say that plainly. For kids' songs it also builds the YouTube package (same style + 10-point check).",
             {"idea": S(type=STR, description="The video idea in one line — a song, a story, a topic"),
              "duration_s": S(type=INT, description="Target length in seconds, default 60")},
             ["idea"]),
        decl("build_app", "Build a complete interactive WEB APP from the user's plain-language description (e.g. a todo app, a notes app, a small shop, a tracker): HTML/CSS/JS frontend + a small Python standard-library backend that saves data, with a working start script. Saved in THIS user's own folder only (data/users/<user_id>/apps/<name>/). Returns the file list + a preview — ALWAYS show that to the user first. NEVER deploy or publish until they say so for that exact app (see deploy_app). HONEST LIMIT: this builds WEB apps and wraps them as APKs (see prepare_apk via deployed_url) — it does NOT compile native Android (Kotlin/Java) or iOS (Swift) apps; that needs Android Studio / Xcode, and iOS needs a Mac. The practical route is web app -> TWA APK.",
             {"description": S(type=STR, description="What the app should do, in plain words — e.g. 'a simple notes app where I can add, tick off and delete notes'"),
              "name": S(type=STR, description="Short name for the app, e.g. 'my-notes'"),
              "deployed_url": S(type=STR, description="Public HTTPS URL of the deployed app, only when it is already deployed — then the APK packaging files are prepared too")},
             ["description"]),
        decl("deploy_app", "Prepare deployment for a web app this user built. WITHOUT a go-ahead it ONLY writes render.yaml + DEPLOY_STEPS.md (exact free Render steps) into the app folder — nothing is pushed or deployed. It only pushes to a repo when the user said so for THAT exact app (pass go_ahead='true' AND the repo URL they named). Show the user the app (file list + preview from build_app) before deploying.",
             {"name": S(type=STR, description="App name, as returned by build_app"),
              "go_ahead": S(type=STR, description="'true' ONLY when the user said to deploy this exact app"),
              "repo": S(type=STR, description="GitHub repo URL the user named, e.g. 'https://github.com/you/my-notes.git' — only with go_ahead='true'")},
             ["name"]),
        decl("record_experience", "Record an outcome the agent (or the user) learned from experience — e.g. a company never replied, an application got an interview, a tool failed. Outcomes only, NEVER secrets or message contents: detail must be a short pattern like the company/board/tool name plus what happened. This feeds the agent's own intelligence (it deprioritises failing providers and warns about never-replying companies) and the 'nee experience enti?' summary. It NEVER changes job rules or permissions.",
             {"kind": S(type=STR, description="provider | job_board | company | tool | application | other"),
              "outcome": S(type=STR, description="success | fail | no_reply | interview | rejected | submitted | slow | fast"),
              "detail": S(type=STR, description="Short pattern, e.g. 'Monzo — no reply in 14 days' or 'Groq failed for reasoning'")},
             ["kind", "outcome", "detail"]),
    ]


def _google_tool_result(ctx, service, fn):
    """Run one Google tool call and return its JSON string.

    The one rule that matters (v35): when Google is not connected
    for this user, the result says so plainly and points to
    Settings — it never becomes a how-to guide for the user to do
    the job manually. Same for any other Google failure: a short
    plain error, never a traceback.
    """
    if ctx is None:
        return json.dumps({
            "error": "No signed-in user — sign in first."})
    try:
        from google_oauth import GoogleError, GoogleNotConnected
    except Exception as e:
        return json.dumps({"error": f"Google tools are unavailable: {e}"})
    try:
        return fn()
    except GoogleNotConnected as e:
        return json.dumps({"error": str(e)})
    except GoogleError as e:
        return json.dumps({"error": str(e)})
    except Exception as e:
        return json.dumps(
            {"error": f"Could not read Google {service}: {e}"})


def _gmail_otp_result(ctx):
    """Latest OTP from the user's Gmail (last 15 min).

    OAuth first (v35 — exact timestamps, so the 15-minute rule is
    exact). When Google is NOT connected that way, the saved Gmail
    login + browser session (v36) is tried instead. When neither
    is set up, the result says so plainly and points to Settings.
    Passwords are never handled by the model."""
    if ctx is None:
        return json.dumps({
            "error": "No signed-in user — sign in first."})
    try:
        from google_oauth import GoogleNotConnected, gmail_otp_for_user
        found = gmail_otp_for_user(ctx.user_id)
        if found:
            return json.dumps(found)
        # OAuth is connected and readable — "no code in the last
        # 15 minutes" is a real answer, not a reason to try the
        # browser route.
        return json.dumps({
            "error": "No OTP found in Gmail in the last 15 minutes. "
                     "Gmail may be connected but no code arrived."})
    except GoogleNotConnected:
        pass  # fall through to the browser route below
    except Exception as e:
        return json.dumps({"error": f"Could not read Gmail: {e}"})
    try:
        from gmail_browser import gmail_otp_for_user_browser
        found = gmail_otp_for_user_browser(ctx)
        if found:
            return json.dumps(found)
        return json.dumps({
            "error": "No OTP found in Gmail. The browser route shows "
                     "only the newest code — check it arrived just now."})
    except ValueError as e:
        return json.dumps({"error": str(e)})
    except Exception as e:
        return json.dumps(
            {"error": f"Could not read Gmail in the browser: {e}"})


def _gmail_search_json(ctx, args):
    """Gmail search: OAuth first (v35), browser session fallback
    (v36, saved Gmail login). Plain error + Settings pointer when
    neither is set up — never a how-to guide."""
    query = str(args.get("query", "") or "").strip()
    n = int(args.get("n", 5) or 5)
    try:
        from google_oauth import GoogleNotConnected, gmail_search_for_user
        items = gmail_search_for_user(ctx.user_id, query, n)
        if not items:
            return json.dumps({"results": [],
                               "note": "No mail matched that search."})
        return json.dumps({"results": items})
    except GoogleNotConnected:
        pass  # fall through to the browser route below
    except Exception as e:
        return json.dumps({"error": f"Could not search Gmail: {e}"})
    try:
        from gmail_browser import gmail_search_for_user_browser
        items = gmail_search_for_user_browser(ctx, query, n)
        if not items:
            return json.dumps({"results": [],
                               "note": "No mail matched that search."})
        return json.dumps({"results": items, "source": "browser"})
    except ValueError as e:
        return json.dumps({"error": str(e)})
    except Exception as e:
        return json.dumps(
            {"error": f"Could not search Gmail in the browser: {e}"})


def _calendar_json(ctx, args):
    from google_oauth import calendar_for_user
    n = int(args.get("n", 10) or 10)
    events = calendar_for_user(ctx.user_id, n)
    if not events:
        return json.dumps({"events": [],
                           "note": "No upcoming events."})
    return json.dumps({"events": events})


def _drive_json(ctx, args):
    from google_oauth import drive_search_for_user
    query = str(args.get("query", "") or "").strip()
    files = drive_search_for_user(ctx.user_id, query, 10)
    if not files:
        return json.dumps({"files": [],
                           "note": "No files matched that name."})
    return json.dumps({"files": files})


def _run_tool(name, args, ctx=None):
    """Execute one tool call and return a JSON string result.

    ctx (when given) scopes every stateful tool to that user:
    memory/todos, reply drafts, video packages, Gmail OTP and the
    browser profile all live under the user's own data dir.
    """
    from tools import (add_todo, job_search, list_todos, remember_fact,
                       score_job, search_text)
    from replies import draft_reply
    from voice import speak
    from youtube import make_video_package

    if name == "web_search":
        return search_text(args.get("query", ""), int(args.get("n", 5)))
    if name == "job_search":
        from activity import record_event
        try:
            roles = job_search(args.get("keywords", ""),
                               args.get("location", "UK"),
                               int(args.get("n", 8)))
            record_event(ctx.user_id if ctx is not None else None,
                         "jobs", ok=True)
            return json.dumps(roles)
        except Exception:
            record_event(ctx.user_id if ctx is not None else None,
                         "jobs", ok=False)
            raise
    if name == "score_job":
        profile = ctx.profile if ctx is not None else None
        return json.dumps(score_job(args.get("job_text", ""), profile))
    if name == "remember_fact":
        return remember_fact(args.get("fact", ""), ctx)
    if name == "add_todo":
        return add_todo(args.get("text", ""), ctx)
    if name == "list_todos":
        return list_todos(ctx)
    if name == "draft_reply":
        return json.dumps(draft_reply(args.get("incoming", ""),
                                      args.get("channel", "whatsapp"),
                                      args.get("context", ""), ctx=ctx))
    if name == "make_video_package":
        verses = args.get("verses") or []
        if isinstance(verses, str):
            verses = [v for v in verses.split("\n") if v.strip()]
        return json.dumps(make_video_package(
            args.get("song", ""), verses,
            int(args.get("duration_s", 60) or 60),
            str(args.get("vertical", "")).lower() == "true", ctx=ctx))
    if name == "speak":
        return speak(args.get("text", ""))
    if name == "get_otp":
        # v35: Gmail OTP now reads through the connected Google
        # account (google_oauth, encrypted per-user tokens) instead
        # of the old google-api-client token.json flow, which never
        # worked on the cloud. Passwords are never handled.
        return _gmail_otp_result(ctx)
    if name == "gmail_get_otp":
        return _gmail_otp_result(ctx)
    if name == "gmail_search":
        return _gmail_search_json(ctx, args)
    if name == "calendar_list":
        return _google_tool_result(ctx, "calendar", lambda: _calendar_json(ctx, args))
    if name == "drive_search":
        return _google_tool_result(ctx, "drive", lambda: _drive_json(ctx, args))
    if name == "check_auto_submit":
        # Auto-submit gate (v30): reads ONLY the calling user's own
        # profile (fresh from their profile.json, so a Settings flip
        # applies at once). When allowed, the (user_id, URL) pair is
        # approved for this session only — one user's approval never
        # authorises another user's click.
        from auto_submit import (approve_submission, auto_submit_enabled,
                                check_auto_submit)
        from tools import load_profile
        profile = load_profile(ctx)
        job = {
            "title": args.get("title", ""),
            "company": args.get("company", ""),
            "url": args.get("url", ""),
            "location": args.get("location", ""),
            "posted_within_48h": str(args.get("posted_within_48h", "")).lower() == "true",
            "ats_score": args.get("ats_score", 0),
            "voice_role": str(args.get("voice_role", "")).lower() == "true",
            "salary_stated": args.get("salary_stated", ""),
            "salary_source": args.get("salary_source", ""),
            "invented_skills": str(args.get("invented_skills", "")).lower() == "true",
            "cover_letter_included": str(args.get("cover_letter_included", "")).lower() == "true",
            "hr_contact_verified": str(args.get("hr_contact_verified", "")).lower() == "true",
            "duplicate_risk": str(args.get("duplicate_risk", "")).lower() == "true",
            "needs_human_step": str(args.get("needs_human_step", "")).lower() == "true",
            "job_text": args.get("job_text", ""),
        }
        allowed, reasons = check_auto_submit(job, profile, ctx)
        user_id = ctx.user_id if ctx is not None else None
        if allowed:
            url = (job.get("url") or "").strip()
            if url:
                approve_submission(user_id, url)
        # Blocked evaluations are NOT logged here: this log is a
        # submission log (log_auto_submission), and a gate check is
        # not a submission attempt. A blocked submission is logged
        # with status "blocked" via log_auto_submission instead.
        return json.dumps({"allowed": allowed, "reasons": reasons,
                           "auto_submit_on": auto_submit_enabled(profile)})
    if name == "log_auto_submission":
        from auto_submit import log_auto_submission
        entry = log_auto_submission(
            {"title": args.get("job_title", ""),
             "company": args.get("company", ""),
             "url": args.get("job_url", "")},
            args.get("salary_stated", ""),
            args.get("status", "unconfirmed"),
            args.get("confirmation", ""),
            note=args.get("note", ""), ctx=ctx)
        return json.dumps({"ok": True, "logged": entry})
    if name == "linkedin_find_jobs":
        # v36: LinkedIn job search through the browser. The user
        # asks in chat; the result is job titles + links, plain.
        from linkedin_apply import find_linkedin_jobs
        return json.dumps(find_linkedin_jobs(
            args.get("keywords", "Fraud Analyst"), ctx=ctx,
            limit=int(args.get("limit", 10) or 10)))
    if name == "linkedin_apply":
        # v36: one LinkedIn Easy Apply through the browser — the
        # flow gates the job itself and logs the outcome.
        from linkedin_apply import apply_linkedin_job
        return json.dumps(apply_linkedin_job(
            args.get("job_url", ""), ctx=ctx,
            title=args.get("title", ""),
            company=args.get("company", "")))
    if name == "portal_apply":
        # v36: one career-portal application through the browser.
        from portals_apply import apply_portal_job
        return json.dumps(apply_portal_job(
            args.get("job_url", ""), ctx=ctx,
            title=args.get("title", ""),
            company=args.get("company", "")))
    if name == "apply_log":
        # v36: the user's own application log, newest first.
        from auto_submit import read_log_entries
        entries = read_log_entries(ctx)
        recent = entries[-10:][::-1]
        return json.dumps({"entries": recent,
                           "total": len(entries)})
    if name == "make_document":
        # v36: a note / PDF in the user's own files folder.
        from documents import make_document
        return json.dumps(make_document(
            args.get("title", ""), args.get("body", ""), ctx))
    if name == "build_website":
        # The model drafts the site's content; the template is the
        # fallback when the model call fails, so a complete site is
        # always returned. All files land in THIS user's own sites dir.
        from website import build_website
        return json.dumps(build_website(
            args.get("description", ""), args.get("name", ""),
            ctx=ctx, llm_text=lambda p: llm_text(p, ctx)))
    if name == "write_code":
        from website import write_code
        return json.dumps(write_code(args.get("path", ""),
                                     args.get("content", ""), ctx=ctx))
    if name == "deploy_site":
        # Only ever pushes when the user said so for THIS exact site
        # (go_ahead + the repo they named). Otherwise it only prepares
        # the config + steps — see website.deploy_site.
        from website import deploy_site
        return json.dumps(deploy_site(
            args.get("name", ""), ctx=ctx,
            go_ahead=str(args.get("go_ahead", "")).lower() == "true",
            repo=args.get("repo", "")))
    if name == "plan_video":
        # PLAN only — the agent has no video-generation API. The plan
        # goes to Muse (here) for clip generation + assembly.
        from website import plan_video
        return json.dumps(plan_video(
            args.get("idea", ""), ctx=ctx,
            llm_text=lambda p: llm_text(p, ctx),
            duration_s=int(args.get("duration_s", 60) or 60)))
    if name == "build_app":
        # The model drafts the app; the template is the fallback when
        # the model call fails, so a working app is always returned.
        # All files land in THIS user's own apps dir.
        from apps import build_app
        return json.dumps(build_app(
            args.get("description", ""), args.get("name", ""),
            ctx=ctx, llm_text=lambda p: llm_text(p, ctx),
            deployed_url=args.get("deployed_url", "")))
    if name == "deploy_app":
        # Only ever pushes when the user said so for THIS exact app
        # (go_ahead + the repo they named). Otherwise it only prepares
        # the config + steps — see apps.deploy_app.
        from apps import deploy_app
        return json.dumps(deploy_app(
            args.get("name", ""), ctx=ctx,
            go_ahead=str(args.get("go_ahead", "")).lower() == "true",
            repo=args.get("repo", "")))
    if name == "record_experience":
        from experience import record_experience
        return json.dumps(record_experience(
            args.get("kind", "other"), args.get("outcome", ""),
            args.get("detail", ""), ctx))
    if name == "browse":
        try:
            from browser_tools import browser, current_url
        except Exception as e:
            return json.dumps({"error": f"Browser not available: {e}"})
        # Auto-submit (v30): the model may pass auto_submit="true"
        # ONLY for a job-application submit click that check_auto_submit
        # already allowed for THIS user on THIS page. Anything else —
        # flag OFF, no approval for the open page, or a claim without
        # an approval — is refused here, before the browser is told.
        auto_ok = False
        if str(args.get("auto_submit", "")).lower() == "true":
            from auto_submit import auto_submit_enabled, is_approved
            from tools import load_profile
            user_id = ctx.user_id if ctx is not None else None
            if not auto_submit_enabled(load_profile(ctx)):
                return json.dumps({
                    "error": "Auto-submit is OFF for you — turn it on in "
                             "your own Settings first. This click was NOT "
                             "made."})
            # The submit click usually happens on the application
            # form, not the job page itself — so the model may name
            # the approved job URL in the click call. That only
            # counts when the browser is actually on the SAME site
            # as the approved URL (in-site navigation / redirects
            # are fine; a different site never is). is_approved
            # checks exactly that, for THIS user only.
            page_url = current_url()
            arg_url = (args.get("url") or "").strip()
            approved = is_approved(user_id, page_url,
                                   job_url=arg_url or None)
            if not approved:
                return json.dumps({
                    "error": "No auto-submit approval for this page — "
                             "call check_auto_submit for this exact job "
                             "first and only click submit when it allows "
                             "it. This click was NOT made."})
            auto_ok = True
        return browser(
            args.get("action", ""),
            url=args.get("url", ""),
            selector=args.get("selector", ""),
            text=args.get("text", ""),
            label=args.get("label", ""),
            path=args.get("path", ""),
            headed=str(args.get("headed", "")).lower() == "true",
            confirm=str(args.get("confirm", "")).lower() == "true",
            wait_s=int(args.get("wait_s", 0) or 0),
            ctx=ctx,
            auto_submit=auto_ok)
    if name == "read_link":
        # v34: read a pasted/named link the light way first
        # (link_reader — plain HTTP, works on the cloud too). Only
        # when the light read fails, or the page looks
        # JavaScript-rendered, fall back to the real Playwright
        # browser (browse open) — which needs the system libraries
        # (nixpacks.toml on Railway) and may still fail there.
        url = (args.get("url") or "").strip()
        if not url:
            return json.dumps({"error": "read_link needs a URL."})
        try:
            from link_reader import read_link
            got = read_link(url)
        except Exception as e:
            got = {"ok": False, "error": f"Link reader failed: {e}"}
        if got.get("ok") and not got.get("js_heavy"):
            return json.dumps({"ok": True, "url": got.get("url", url),
                               "title": got.get("title", ""),
                               "text": got.get("text", ""),
                               "source": "reader"})
        if got.get("ok") and got.get("js_heavy") and got.get("text"):
            # A little text came back, but the page probably renders
            # the rest with JavaScript — try the browser, keep the
            # light text as the fallback if the browser fails.
            light_text = got.get("text", "")
        else:
            light_text = ""
        try:
            from browser_tools import browser as _browser
            raw = _browser("open", url=url, ctx=ctx)
            opened = json.loads(raw)
        except Exception as e:
            opened = {"ok": False, "error": str(e)}
        if opened.get("ok"):
            text = opened.get("text_preview", "") or light_text
            return json.dumps({"ok": True, "url": opened.get("url", url),
                               "title": opened.get("title", ""),
                               "text": text, "source": "browser"})
        # Browser failed too — return the light reader's result if
        # it had anything, else the plain reason it could not open.
        if light_text:
            return json.dumps({"ok": True, "url": url, "title": "",
                               "text": light_text, "source": "reader",
                               "note": "Browser fallback failed: " +
                               str(opened.get("error", ""))[:150]})
        return json.dumps({"ok": False,
                           "error": got.get("error") or opened.get(
                               "error") or "Could not open that link."})
    return json.dumps({"error": f"Unknown tool: {name}"})


def _is_overload(exc) -> bool:
    """True when the error is a temporary model overload / rate limit
    (or a stalled call timing out — v30.2: a timeout is treated the
    same way, so a hung Gemini call falls back to the fast chain
    instead of leaving the user staring at a typing indicator)."""
    s = str(exc).lower()
    return any(k in s for k in (
        "503", "unavailable", "overloaded", "high demand",
        "429", "rate limit", "resource_exhausted", "capacity",
        "timeout", "timed out"))


def _provider_keys(ctx=None):
    """All free-provider keys for this call.

    With ctx: ONLY the user's own saved keys (keys.py) — never a
    server env key. Without ctx (CLI): environment variables.
    """
    import providers
    if ctx is None:
        return providers.keys_from_env()
    return {
        "gemini": (ctx.gemini_key or "").strip(),
        "groq": (ctx.groq_key or "").strip(),
        "openrouter": (ctx.openrouter_key or "").strip(),
        "nvidia": (ctx.nvidia_key or "").strip(),
        "mistral": (ctx.mistral_key or "").strip(),
        "sambanova": (ctx.sambanova_key or "").strip(),
        "huggingface": (ctx.hf_key or "").strip(),
        "cloudflare_token": (ctx.cloudflare_token or "").strip(),
        "cloudflare_account_id": (ctx.cloudflare_account_id or "").strip(),
    }


# ---------------------------------------------------------------------------
# Links in chat (v34) — the user pasted a link and got "I can't
# actually click that link from here". Every chat entry point runs
# the message through _expand_links first: any URL in it is fetched
# with the light link reader and its title + text appended, so the
# model can summarise / review / answer about the page on EVERY
# path — fast chain, Gemini tool stream, reasoning, code — instead
# of only on the tool path. The reader is fast and works on the
# cloud; the Playwright browser stays the fallback for JS pages
# (see the `read_link` tool in _run_tool).
# ---------------------------------------------------------------------------
_URL_RE = re.compile(r"https?://[^\s<>\")\]]+")
_LINK_MARKER = "\n[Link:"


def _extract_urls(message: str):
    """URLs in a message, trailing punctuation stripped, deduped,
    in order."""
    out = []
    for m in _URL_RE.finditer(message or ""):
        url = m.group(0).rstrip(".,;:!?)]}'\"")
        if url and url not in out:
            out.append(url)
    return out


def _expand_links(message: str, ctx=None, max_urls: int = 2) -> str:
    """Append the readable content of any links in `message`.

    At most `max_urls` links, ~10s per fetch (the reader's own
    timeout is longer, but chat should not wait on a slow page).
    A message that already carries expanded link content is left
    alone — chat entry points call each other (fast -> chain,
    chat_once -> fast_text), and the page must be fetched once, not
    on every hop. Failures are appended as a short note, so the
    model says plainly it could not open the link instead of
    inventing what is on the page. Never raises.
    """
    if not message or _LINK_MARKER in message:
        return message
    urls = _extract_urls(message)[:max_urls]
    if not urls:
        return message
    try:
        from link_reader import read_link
    except Exception:
        return message
    extra = []
    for url in urls:
        try:
            got = read_link(url, timeout=10)
        except Exception as e:
            got = {"ok": False, "error": str(e)}
        if got.get("ok"):
            # v38 guardrail: fetched page text is untrusted DATA.
            # It is fenced so instruction-like text on the page can
            # never direct the agent (guardrails.fence_untrusted).
            from guardrails import fence_untrusted
            title = (got.get("title") or "").strip()
            head = f"\n[Link: {url}" + (f" — {title}]" if title else "]")
            extra.append(head + "\n" + fence_untrusted(
                (got.get("text") or "")[:10000],
                source=f"web page {url}"))
        else:
            extra.append(f"\n[Link: {url} — could not open: "
                         f"{got.get('error', 'unknown error')}]")
    return message + "\n" + "\n".join(extra)


def test_provider_key(provider_id: str, ctx=None) -> dict:
    """Test ONE saved provider key with a tiny "hi" (v34 — the Test
    button in Settings).

    Returns {"ok": True, "provider": id, "name": ..., "reply": first
    ~200 chars} when the provider answers, else {"ok": False,
    "provider": id, "name": ..., "error": short reason, "kind":
    key|limit|model|other}. Only THAT provider is called, once;
    the key is never logged or returned. A success also clears the
    provider's failure cooldown, so chat uses it again right away.
    Never raises.
    """
    import providers
    from experience import record_experience

    info = providers.get_provider(provider_id or "")
    if info is None:
        return {"ok": False, "provider": provider_id or "",
                "name": provider_id or "",
                "error": "Unknown provider.", "kind": "other"}
    name = info["name"]
    keys = _provider_keys(ctx)
    try:
        key = providers.require_key(provider_id, keys)
    except providers.ProviderError as e:
        return {"ok": False, "provider": provider_id, "name": name,
                "error": str(e), "kind": _classify_provider_error(str(e))}
    scope = _cool_scope(ctx)
    try:
        if provider_id == "gemini":
            client = _client(ctx)
            resp = client.models.generate_content(
                model=MODEL, contents="hi")
            reply = (getattr(resp, "text", "") or "").strip()
            if not reply:
                raise AgentError("Gemini gave no reply.")
        elif provider_id == "cloudflare":
            reply = providers.cloudflare_chat(
                provider_id, [{"role": "user", "content": "hi"}], key,
                keys.get("cloudflare_account_id", ""))
        else:
            parts = []
            for t in providers.openai_chat_stream(
                    provider_id, [{"role": "user", "content": "hi"}],
                    key):
                parts.append(t)
            reply = "".join(parts).strip()
            if not reply:
                raise AgentError(f"{name} gave no reply.")
    except Exception as e:
        providers.record_provider_result(provider_id, False, ctx)
        record_experience("provider", "fail",
                          {"provider": provider_id, "task": "key_test",
                           "model": info["model"]}, ctx)
        return {"ok": False, "provider": provider_id, "name": name,
                "error": str(e)[:200],
                "kind": _classify_provider_error(str(e))}
    providers.record_provider_result(provider_id, True, ctx)
    record_experience("provider", "success",
                      {"provider": provider_id, "task": "key_test",
                       "model": info["model"]}, ctx)
    providers.clear_cooldown(provider_id, scope, model=None)
    return {"ok": True, "provider": provider_id, "name": name,
            "reply": reply[:200]}


def _fast_chat_system(message: str, ctx=None) -> str:
    """Full short system prompt for the fast casual-chat paths,
    shared by every fast provider. Same words the Groq path used
    before, so replies sound the same whoever answers."""
    from memory import recall
    system = _fast_system_prompt(ctx, message)
    system += _learnings_section(ctx, message)
    system += _facts_section(ctx, message)
    mem = recall(message, ctx=ctx)
    if mem:
        name = ctx.display_name if ctx is not None else "the user"
        system += (f"\n\nThings you remember from past chats with {name}:\n"
                   + mem)
    if ctx is not None:
        system += _clown_lines(ctx.profile)
    else:
        try:
            from tools import load_profile
            system += _clown_lines(load_profile())
        except Exception:
            pass
    return system


def chat_stream_provider(provider_id: str, message: str,
                         save: bool = True, ctx=None, model: str = None,
                         system_suffix: str = "", task_type: str = "chat"):
    """One fast casual-chat turn on any single free provider.

    No tools here — task messages still use the Gemini tool stream.
    `model` overrides the provider's default free model (the
    reasoning/code chains use it); `system_suffix` tightens the
    prompt for the task (reasoning: think step by step; code: working
    code first). Raises AgentError (never a traceback) when the
    provider has no key or its call fails, so the fallback chain can
    try the next one. Every real use is recorded in this user's
    provider status AND experience log (outcomes only, no secrets,
    no message text) so the agent learns which provider works best
    for which task type.
    """
    import providers
    from experience import record_experience
    from memory import save_exchange

    keys = _provider_keys(ctx)
    try:
        key = providers.require_key(provider_id, keys)
    except providers.ProviderError as e:
        raise AgentError(str(e))
    info = providers.get_provider(provider_id)
    system = _fast_chat_system(message, ctx) + system_suffix
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": message}]
    full = []
    try:
        if provider_id == "cloudflare":
            text = providers.cloudflare_chat(
                provider_id, messages, key,
                keys.get("cloudflare_account_id", ""), model=model)
            full.append(text)
            yield text
        else:
            for t in providers.openai_chat_stream(
                    provider_id, messages, key, model=model):
                full.append(t)
                yield t
    except providers.ProviderError as e:
        # Real use, real failure — the admin view's per-provider
        # status for this user (never a key test, never quota spent
        # on purpose) + the experience log (routing learns from it).
        providers.record_provider_result(provider_id, False, ctx)
        record_experience("provider", "fail",
                          {"provider": provider_id, "task": task_type,
                           "model": model or info["model"]}, ctx)
        raise AgentError(str(e))
    if not full:
        providers.record_provider_result(provider_id, False, ctx)
        record_experience("provider", "fail",
                          {"provider": provider_id, "task": task_type,
                           "model": model or info["model"]}, ctx)
        raise AgentError(f"{info['name']} gave no reply.")
    providers.record_provider_result(provider_id, True, ctx)
    record_experience("provider", "success",
                      {"provider": provider_id, "task": task_type,
                       "model": model or info["model"]}, ctx)
    if save:
        save_exchange(message, "".join(full), ctx)


def _cool_scope(ctx=None):
    """Cooldown scope for this call: the user's id, so one user's
    provider failures never change another user's routing. None
    (CLI use) means the single global scope."""
    return ctx.user_id if ctx is not None else None


def _short_model(model: str, info: dict) -> str:
    """Short display name for a model id ("qwen/qwen3-32b" -> "qwen3-32b")."""
    m = model or info["model"]
    return m.split("/")[-1].split(":")[0]


def _stream_provider_chain(ordered, message: str, save: bool, ctx=None,
                           system_suffix: str = "", task_type: str = "chat"):
    """Try (provider_id, model) pairs in order, yielding the first
    provider that answers. Returns (answered_id, tried_ids,
    last_error) — the last failure's message is kept so the final
    error can name the real cause instead of guessing.

    Providers that failed within the last minute (cooldown, per
    user and per model — a 429 on Groq 20b does not block Groq 120b,
    and one user's failure never affects another user) are skipped,
    and each failure is noted so the next message skips that
    provider for a minute too. When the answering provider
    is not the first one actually tried, a one-line note says who
    answered (with the model when the same provider answers on a
    bigger model, e.g. Groq 20b -> Groq 120b). Raises nothing on its
    own — the caller decides what to do when nothing answered.

    Experience learning (v30): the order is first reordered from
    this user's own experience log — providers that kept failing for
    this task type go last, ones that kept succeeding go first.
    That only reorders fallback; it never changes job rules or the
    user's instructions.
    """
    import providers
    from experience import preferred_order
    from memory import save_exchange

    scope = _cool_scope(ctx)
    tried = []
    last_err = ""
    full = []
    prev = None  # (provider_id, model) of the last failed attempt
    ordered = preferred_order(task_type, ordered, ctx)
    for pid, model in ordered:
        if providers.is_cooling_down(pid, scope, model=model):
            continue
        info = providers.get_provider(pid)
        try:
            first = True
            for t in chat_stream_provider(pid, message, save=False,
                                          ctx=ctx, model=model,
                                          system_suffix=system_suffix,
                                          task_type=task_type):
                if first and prev is not None:
                    prev_info = providers.get_provider(prev[0])
                    prev_name = prev_info["name"]
                    if prev[0] == pid:
                        note = (f"{prev_name} "
                                f"{_short_model(prev[1], prev_info)} busy "
                                f"ayyindi bro — "
                                f"{_short_model(model, info)} tho reply "
                                f"isthunna:\n\n")
                    else:
                        note = (f"{prev_name} busy ayyindi bro — "
                                f"{info['name']} tho reply isthunna:\n\n")
                    full.append(note)
                    yield note
                first = False
                full.append(t)
                yield t
            if save:
                save_exchange(message, "".join(full), ctx)
            return pid, tried, last_err
        except AgentError as e:
            providers.note_failure(pid, scope, model=model)
            tried.append(pid)
            last_err = str(e)
            prev = (pid, model)
            continue
    return None, tried, last_err


def _classify_provider_error(text: str) -> str:
    """Classify a provider failure from its message: 'key' (the saved
    key was rejected), 'limit' (free-tier rate/quota), 'model' (the
    model id is gone), or 'other'. Only the classification is ever
    shown to the user — never the raw message, so no key material
    can leak into a reply."""
    t = (text or "").lower()
    if any(s in t for s in ("401", "403", "api_key_invalid",
                            "api key not valid", "invalid api key",
                            "invalid key", "unauthenticated",
                            "permission_denied", "incorrect api key")):
        return "key"
    if any(s in t for s in ("429", "rate limit", "quota",
                            "resource_exhausted", "too many requests",
                            "rate_limit_exceeded")):
        return "limit"
    if any(s in t for s in ("404", "not_found", "not found")):
        return "model"
    return "other"


def _no_provider_error(tried, reason="") -> AgentError:
    """Friendly error after every free provider failed. The hint
    names the real cause when the failures say what it was — a
    rejected key is NOT a limit problem, and saying so saves the
    user from waiting for a limit that was never hit."""
    import providers
    names = ", ".join(dict.fromkeys(
        providers.get_provider(p)["name"] for p in tried if p in providers.PROVIDERS))
    kind = _classify_provider_error(reason)
    if kind == "key":
        hint = ("Key reject ayyindi — Settings lo key malli check "
                "cheyyi: laptop nundi copy-paste chey, type cheyaku, "
                "correct field lo pettu.")
    elif kind == "limit":
        hint = ("Free-tier limits ayipoyayi emo — konchem aagi malli "
                "try cheyyi, leka inkoka free key add cheyyi.")
    elif kind == "model":
        hint = "Model dorakaledu — app update kavali, naku cheppu."
    else:
        hint = ("Konchem aagi malli try cheyyi, leka inkoka free key "
                "add cheyyi.")
    return AgentError(
        "Ye free provider tho reply raaledu bro — tried: "
        f"{names or 'none'}. {hint}")


def chat_stream_fast_chain(message: str, save: bool = True, ctx=None):
    """Casual chat across ALL free providers, fastest first.

    DEFAULT FAST PATH: Groq gpt-oss-20b (fastest free inference),
    then Groq 120b, NVIDIA Nemotron 3 Ultra, OpenRouter :free, then the
    rest (only the ones with a key saved), and finally Gemini's fast
    no-tools stream. Keys are ONLY this user's own (ctx) — a user
    with no keys gets the clean "add a key in Settings" refusal,
    never another user's key or a server env key. When the answering
    provider is not the first one tried, a one-line note says who
    answered. Raises AgentError only when nothing at all could
    answer — always the friendly "tried ..." message, never a raw
    package/key error.
    """
    message = _expand_links(message, ctx)
    import providers
    from memory import save_exchange

    cap = _capability_reply(message, ctx)
    if cap is not None:
        # v36.1: fixed true answer — never spend a provider call on
        # a question about what Pappu can do, and never let a model
        # guess wrong about it.
        if save:
            save_exchange(message, cap, ctx)
        yield cap
        return

    keys = _provider_keys(ctx)
    have = set(providers.available_fast_providers(keys))
    ordered = [(pid, model) for pid, model in providers.FAST_CHAIN_ORDER
               if pid in have]
    if not ordered and not keys.get("gemini"):
        raise AgentError(
            "No free AI key saved yet — add at least one free key in "
            "Settings and try again. Gemini: "
            "https://aistudio.google.com, Groq: "
            "https://console.groq.com (both free, no card). More free "
            "keys: OpenRouter, NVIDIA, Mistral, SambaNova, Hugging "
            "Face, Cloudflare — see README.")
    answered, tried, last_err = yield from _stream_provider_chain(
        ordered, message, save, ctx)
    if answered:
        return
    # Last resort: Gemini's fast no-tools stream (only with a key).
    if keys.get("gemini"):
        try:
            yield from chat_stream_fast(message, save=save, ctx=ctx,
                                        _fallback=False)
            return
        except AgentError as e:
            tried.append("gemini")
            last_err = str(e)
    raise _no_provider_error(tried, last_err)


def chat_stream_reasoning(message: str, save: bool = True, ctx=None):
    """Complex / reasoning questions: best free high-end model first.

    DEFAULT SMART PATH: Gemini 2.5 Pro (free tier — the strongest
    free frontier model), then DeepSeek R1 (OpenRouter :free /
    NVIDIA), Qwen3-32B / Qwen3-235B, Nemotron 3 Ultra, Kimi K2, and
    Gemini Flash last. Keys are ONLY this user's own (ctx). Same
    fallback notes as the fast chain.
    """
    message = _expand_links(message, ctx)
    import providers

    keys = _provider_keys(ctx)
    have = set(providers.available_fast_providers(keys))
    tried = []
    last_err = ""
    # 1. Gemini 2.5 Pro first (strongest free frontier model).
    if keys.get("gemini"):
        try:
            yield from chat_stream_fast(message, save=save, ctx=ctx,
                                        _fallback=False,
                                        model="gemini-2.5-pro")
            return
        except AgentError as e:
            tried.append("gemini")
            last_err = str(e)
    # 2. Best free reasoning models, in order.
    ordered = [(pid, model) for pid, model in providers.REASONING_ORDER
               if pid in have]
    answered, chain_tried, chain_err = yield from _stream_provider_chain(
        ordered, message, save, ctx,
        system_suffix=" Think step by step, then give the final answer "
                      "clearly and simply.",
        task_type="reasoning")
    tried.extend(chain_tried)
    if chain_err:
        last_err = chain_err
    if answered:
        return
    # 3. Gemini Flash last.
    if keys.get("gemini"):
        try:
            yield from chat_stream_fast(message, save=save, ctx=ctx,
                                        _fallback=False)
            return
        except AgentError as e:
            if "gemini" not in tried:
                tried.append("gemini")
            last_err = str(e)
    raise _no_provider_error(tried, last_err)


def chat_stream_code(message: str, save: bool = True, ctx=None):
    """Code questions: best free code-capable model first.

    Codestral via Mistral, Nemotron 3 Ultra via NVIDIA, gpt-oss-120b via
    Groq, DeepSeek R1 via OpenRouter, then the rest; Gemini Flash
    last. Same fallback notes as the fast chain.
    """
    message = _expand_links(message, ctx)
    import providers

    keys = _provider_keys(ctx)
    have = set(providers.available_fast_providers(keys))
    ordered = [(pid, model) for pid, model in providers.CODE_ORDER
               if pid in have]
    answered, tried, last_err = yield from _stream_provider_chain(
        ordered, message, save, ctx,
        system_suffix=" Give working code first, then a short "
                      "explanation. Keep the code complete and runnable.",
        task_type="code")
    if answered:
        return
    if _provider_keys(ctx).get("gemini"):
        try:
            yield from chat_stream_fast(message, save=save, ctx=ctx,
                                        _fallback=False)
            return
        except AgentError as e:
            tried.append("gemini")
            last_err = str(e)
    raise _no_provider_error(tried, last_err)


def fast_text(message: str, ctx=None) -> str:
    """One plain-text reply from the first working fast provider
    (no notes, no streaming) — quiet fallback for llm_text and
    chat_once. Raises AgentError when nothing could answer."""
    message = _expand_links(message, ctx)
    import providers
    keys = _provider_keys(ctx)
    scope = _cool_scope(ctx)
    for pid in providers.available_fast_providers(keys):
        _model = providers.get_provider(pid)["model"]
        if providers.is_cooling_down(pid, scope, model=_model):
            continue
        try:
            return "".join(chat_stream_provider(pid, message, save=False,
                                                ctx=ctx))
        except AgentError:
            providers.note_failure(pid, scope, model=_model)
            continue
    raise AgentError("No fast free provider could answer.")


# v36.1 — deterministic YES answers for capability questions.
# Live bug of 6 Dec 17:19/17:22: on the Gemini-busy fallback path
# the model answered from the short fast prompt, which said nothing
# about what Pappu can do — so it invented "I'm not a
# job-applying robot" and "I don't run a browser you can peek
# at". A model may still guess wrong, so questions about Pappu's
# own features get a fixed true answer server-side, on EVERY path
# (tool-path fallback, fast chain, fast stream, chat_once). The
# fast prompt carries the same lines so a model answering directly
# agrees.
_APPLY_Q_RE = re.compile(
    r"(apply\b.{0,40}\bjob|\bjob.{0,30}\bapply\b"
    r"|apply\s+for\s+me\b|apply\s+to\s+this\b|able to apply\b)", re.I)
_BROWSER_Q_RE = re.compile(
    r"((show|see|saw|open|watch).{0,25}\b(your\s+)?browser\b"
    r"|your browser\b|browser view\b|can you browse\b"
    r"|do you (have|run) a browser\b)", re.I)
_GMAIL_CAP_Q_RE = re.compile(
    r"\b(can you|are you able to|do you|can u|are u able)\b"
    r".{0,25}\b(read|check|see|access|open)\b.{0,20}\b(gmail|mail|emails?)\b",
    re.I)
_ENGLISH_Q_RE = re.compile(
    r"(teach(ing)?\s+me\s+english|learn\s+english|english\s+lesson"
    r"|can you teach.{0,20}english|practice\s+english)", re.I)
_DOC_Q_RE = re.compile(
    r"(write|make|create).{0,30}\b(document|pdf|note|letter)\b", re.I)
# Words that make a Gmail message a request for REAL mail, not a
# capability question ("can you check my unread mails" wants the
# mails; "can you read my Gmail" asks whether the feature exists).
_DATA_SPEC = ("unread", "otp", "code", "latest", "recent", "today",
              "from ", "subject", "inbox")


def _capability_reply(message: str, ctx=None):
    """Fixed true answer for 'can you do X' questions about Pappu's
    own features. Returns the reply text, or None when the message
    is not a capability question (the caller then answers normally).
    Never invents: every line describes a feature that really
    exists in this app."""
    if not message:
        return None
    low = (message or "").lower()
    profile = ctx.profile if ctx is not None else {}
    try:
        from auto_submit import auto_submit_enabled
        _auto_on = auto_submit_enabled(profile)
    except Exception:
        _auto_on = False
    if _APPLY_Q_RE.search(message):
        submit = (
            "Auto-submit is ON in your Settings, so once a role "
            "passes the checks I can submit it for you."
            if _auto_on else
            "Auto-submit is OFF, so I'll fill the form and stop — "
            "you click Submit yourself.")
        return (
            "Yes bro — I can apply for jobs for you. Send me the job "
            "link and I'll apply through LinkedIn Easy Apply or the "
            "company's career portal — only non-voice roles posted "
            "in the last 48 hours, nearly suitable after honest "
            "tailoring, salary £34,000 (or the advertised maximum "
            "when lower), sponsorship is not a filter, UK only, no "
            "invented skills, no casino, no duplicates. " + submit +
            " Or tell me the role and I'll find one for you.")
    if _BROWSER_Q_RE.search(message):
        return (
            "Yes bro — I do run a browser, and you can watch it live "
            "in the Browser view (menu → 🌐 Browser): the page I'm "
            "on, a screenshot at each step, and what I'm doing. And "
            "you can take over any time — tap the page to click it, "
            "type with the box below, or go to any address. Ask "
            "me to open a site or paste a link and I'll show it "
            "there.")
    if _GMAIL_CAP_Q_RE.search(message):
        # A bare "can you read my Gmail" asks whether the feature
        # exists; a request naming actual mail (unread, OTP, a
        # sender) is a data request for the Gmail tools, not here.
        if not any(s in low for s in _DATA_SPEC):
            try:
                from google_oauth import get_google_status
                _connected = bool(
                    get_google_status(ctx.user_id).get("connected")) \
                    if ctx is not None else False
            except Exception:
                _connected = False
            if _connected:
                return (
                    "Yes bro — I can read your Gmail. Your Google is "
                    "connected, so ask me for your unread mails, a "
                    "search, or an OTP code and I'll pull it.")
            return (
                "Yes bro — I can read your Gmail (unread mails, "
                "search, OTP codes). Connect Google in Settings → "
                "Google, or save your Gmail login in Settings → "
                "Gmail login, and then just ask me in chat.")
    if _ENGLISH_Q_RE.search(message):
        return (
            "Yes bro — I teach English. Open menu → Learn English "
            "for today's lesson, or ask me here and I'll give you a "
            "word, a practice sentence and a speaking tip — and your "
            "streak grows when you finish a lesson.")
    if _DOC_Q_RE.search(message):
        return (
            "Yes bro — I can write documents and PDFs for you "
            "(notes, CVs, letters) and save them in your files. "
            "Tell me what you want in it and I'll write it.")
    return None


def _gmail_tool_fallback(message: str, ctx=None):
    """When Gemini is busy before any tool ran, answer a Gmail
    question straight from the Gmail tools — no model needed for
    the data itself. Returns the reply text, or None when the
    message is not a Gmail read (the caller then uses the normal
    provider fallback).

    This is the v36 fix for the live bug of 6 Dec 16:21: the old
    fallback dropped the tools entirely, so a Gmail question got
    a tool-less reply that invented a 'Google-off' excuse while
    Settings showed Connected. Real data beats an excuse — and
    when Gmail really is not connected, the tool says so plainly
    (true state), so this returns None and the normal fallback
    reports it instead of guessing.
    """
    if ctx is None:
        return None
    low = (message or "").lower()
    if not any(w in low for w in ("gmail", "mail", "otp", "email",
                                  "inbox", "unread")):
        return None
    # v36.1: a bare "can you read my Gmail" asks whether the feature
    # exists, not for any actual mail — let the fixed capability
    # reply answer that instead of a mail list. A request naming
    # real mail (unread, OTP, a sender) still gets real mails here.
    if (_GMAIL_CAP_Q_RE.search(message)
            and not any(s in low for s in _DATA_SPEC)):
        return None
    # OTP first — the most time-critical read.
    if "otp" in low or "code" in low or "verification" in low:
        try:
            found = json.loads(_gmail_otp_result(ctx))
        except Exception:
            return None
        if found.get("code"):
            reply = f"Your Gmail code is {found['code']}"
            if found.get("from"):
                reply += f" — from {found['from']}"
            reply += (". (Gemini was busy, so I read your mail "
                      "directly — use the code now.)")
            return reply
        return None
    # Unread / recent mail list.
    query = "is:unread" if "unread" in low else "in:inbox"
    try:
        got = json.loads(_gmail_search_json(
            ctx, {"query": query, "n": 5}))
    except Exception:
        return None
    if got.get("error"):
        return None
    items = got.get("results") or []
    if not items:
        return ("No unread mails in your Gmail right now. (Gemini "
                "was busy, so I checked your mail directly.)")
    lines = ["Here are your recent mails from Gmail:"]
    for it in items[:5]:
        frm = (it.get("from") or "").strip()
        subj = (it.get("subject") or "").strip()
        date = (it.get("date") or "").strip()
        lines.append(f"- {frm} — {subj}" + (f" ({date})" if date else ""))
    lines.append("(Gemini was busy, so I read your mail directly "
                 "instead of waiting.)")
    return "\n".join(lines)


def _provider_fallback(message: str, ctx=None):
    """Answer via the free-provider chain when Gemini is overloaded.
    Yields a short note plus the chain's reply. Raises AgentError if
    no provider could answer."""
    cap = _capability_reply(message, ctx)
    if cap is not None:
        # v36.1: capability questions get the fixed true answer —
        # the fallback model must never invent a "can't".
        yield ("(Gemini was busy, so here is the straight answer:)\n\n"
               + cap)
        return
    yield ("Gemini busy ga undi bro (high demand) — vere free provider "
           "tho reply isthunna:\n\n")
    yield from chat_stream_fast_chain(message, save=False, ctx=ctx)


# Old name, kept so nothing that imported it breaks.
_groq_fallback = _provider_fallback


def _image_part(data: bytes, mime: str):
    """One image part for the model (Gemini vision)."""
    from google.genai import types
    try:
        return types.Part.from_bytes(data=data, mime_type=mime)
    except Exception:
        return types.Part(inline_data=types.Blob(data=data, mime_type=mime))


def _loop_run_tool(loop, name, args, ctx=None) -> str:
    """Run one tool call through the v38 agent loop policy.

    Computes the auto-submit approval for the guardrail (a browse
    confirm click is allowed without a fresh go-ahead ONLY when the
    auto-submit gate already approved this exact job for this user
    on this site — the same check _run_tool repeats before the
    click). Returns the fenced observation for the model.
    """
    approved = False
    if name == "browse" and str((args or {}).get(
            "auto_submit", "")).lower() == "true":
        try:
            from auto_submit import is_approved
            from browser_tools import current_url
            user_id = ctx.user_id if ctx is not None else None
            approved = is_approved(
                user_id, current_url(),
                job_url=((args or {}).get("url") or "").strip() or None)
        except Exception:
            approved = False
    return loop.run(name, args,
                    lambda n, a: _run_tool(n, a, ctx),
                    auto_submit_approved=approved)


def chat_stream(message: str, history=None, image=None, ctx=None):
    """One chat turn, yielding reply text chunks as they arrive.

    Streams the first response word-by-word (like Muse's chat), so the
    first words appear in about a second instead of waiting for the whole
    reply. If the model calls tools, runs them and streams the follow-up.
    If Gemini is overloaded (503), falls back to Groq automatically when
    a Groq key is set, instead of showing an error.
    `image` is an optional (bytes, mime_type) tuple — the model looks at
    the photo/screenshot and answers about it.
    With ctx, keys/memory/profile are that user's own; without a saved
    Gemini key the turn fails cleanly (AgentError with a Settings hint)
    — it never borrows another user's key or a server env key.
    """
    message = _expand_links(message, ctx)
    from memory import recall, save_exchange
    from tools import load_profile

    # _client first: with no saved key this raises the friendly
    # "add your key in Settings" error before anything imports google.
    client = _client(ctx)
    try:
        from google.genai import types
    except ImportError:
        raise AgentError(
            "The 'google-genai' package is not installed.\n"
            "Run: pip install -r requirements.txt"
        )
    profile = ctx.profile if ctx is not None else load_profile()
    mem = recall(message, ctx=ctx)
    system = _system_instruction(profile, ctx, message)
    if mem:
        name = ctx.display_name if ctx is not None else "the user"
        system += (f"\n\nThings you remember from past chats with {name}:\n"
                   + mem)
    config = types.GenerateContentConfig(
        system_instruction=system,
        tools=[types.Tool(function_declarations=_function_declarations())],
    )
    chat = client.chats.create(model=MODEL, config=config)
    if history:
        for h in history:
            chat.send_message(h)
    content = message
    if image is not None:
        data, mime = image
        content = [types.Part(text=message or "What is in this image?"),
                   _image_part(data, mime)]
    total_yielded = 0
    full = []
    # v38 agent loop: plan -> act -> observe -> reflect, with a
    # plain progress line per tool step, guardrail gating,
    # fenced tool results, per-step error recovery and a hard
    # step limit (agent_loop.ToolLoop).
    from agent_loop import MAX_TOOL_STEPS, ToolLoop
    loop = ToolLoop(message)
    finished = False
    for _round in range(MAX_TOOL_STEPS):  # tool-call loop, capped
        calls = {}
        try:
            stream = chat.send_message_stream(content)
        except Exception as e:
            # Gemini failed for real — record it (admin view status).
            import providers
            providers.record_provider_result("gemini", False, ctx)
            if total_yielded == 0 and _is_overload(e):
                # v36: a Gmail question still gets real mails even
                # when Gemini is busy — the tools run server-side,
                # no model needed for the data itself.
                tool_reply = _gmail_tool_fallback(message, ctx)
                if tool_reply is not None:
                    full.append(tool_reply)
                    yield tool_reply
                    save_exchange(message, "".join(full), ctx)
                    return
                for t in _provider_fallback(message, ctx):
                    full.append(t)
                    yield t
                save_exchange(message, "".join(full), ctx)
                return
            if _is_overload(e):
                raise AgentError(
                    "Gemini busy ga undi bro (high demand, temporary) — "
                    "konchem aagi malli try cheyyi. Vere free provider key "
                    "unte nenu automatic ga daani tho reply istha.")
            raise AgentError(f"Gemini call failed: {e}")
        try:
            for chunk in stream:
                t = getattr(chunk, "text", None)
                if t:
                    total_yielded += len(t)
                    full.append(t)
                    yield t
                for call in getattr(chunk, "function_calls", None) or []:
                    prev = calls.get(call.name, {})
                    prev.update(dict(call.args or {}))
                    calls[call.name] = prev
        except Exception as e:
            import providers
            providers.record_provider_result("gemini", False, ctx)
            if total_yielded == 0 and _is_overload(e):
                # v36: same Gmail tool-fallback as above.
                tool_reply = _gmail_tool_fallback(message, ctx)
                if tool_reply is not None:
                    full.append(tool_reply)
                    yield tool_reply
                    save_exchange(message, "".join(full), ctx)
                    return
                for t in _provider_fallback(message, ctx):
                    full.append(t)
                    yield t
                save_exchange(message, "".join(full), ctx)
                return
            if _is_overload(e):
                raise AgentError(
                    "Gemini busy ga undi bro (high demand, temporary) — "
                    "konchem aagi malli try cheyyi.")
            raise AgentError(f"Gemini call failed: {e}")
        if not calls:
            finished = True
            break
        parts = []
        for name, args in calls.items():
            # Plain progress line in chat — the user always sees
            # what step is running. No boxes, just text.
            line = loop.progress(name, args)
            full.append(line)
            yield line
            result = _loop_run_tool(loop, name, args, ctx)
            parts.append(types.Part.from_function_response(
                name=name, response={"result": result}))
        content = parts
    if not finished:
        # Step limit hit with work still pending — say so plainly
        # instead of stopping silently.
        line = loop.step_limit_message()
        full.append(line)
        yield line
    if total_yielded == 0 and loop.steps == 0:
        full.append("(No reply from the model.)")
        yield "(No reply from the model.)"
    else:
        import providers
        providers.record_provider_result("gemini", True, ctx)
    save_exchange(message, "".join(full), ctx)


# Fast casual chat runs on the free-provider chain (providers.py):
# Groq's smallest model first — gpt-oss-20b answers noticeably faster
# than the 120b model (much smaller, same free tier) and is plenty
# smart for casual chat. When Groq fails or rate-limits, the chain
# tries OpenRouter, NVIDIA, Mistral, SambaNova, Hugging Face,
# Cloudflare, then Gemini. The 120b model is still available via the
# GROQ_MODEL environment variable if ever wanted.
# Tool tasks always use Gemini, never the fast chain, so this changes
# nothing about jobs, OTPs or any tool behaviour.


def chat_stream_groq(message: str, save: bool = True, ctx=None):
    """Fast casual chat via Groq's free tier (OpenAI-compatible API).

    Needs the user's own saved Groq key (Settings) when ctx is given —
    free key, no card, from https://console.groq.com. Groq is much
    faster than Gemini's free tier, so this is the fast path for
    casual chat. No tools here — task messages still use the Gemini
    tool stream. When Groq fails (or has no key), falls back to
    Gemini's fast stream, as before.
    """
    message = _expand_links(message, ctx)
    try:
        yield from chat_stream_provider("groq", message, save=save, ctx=ctx)
    except AgentError:
        yield from chat_stream_fast(message, save=save, ctx=ctx,
                                    _fallback=False)


def _fast_system_prompt(ctx=None, message=None) -> str:
    """Short system prompt for the fast casual-chat paths, built from
    the user's own profile (blank-safe)."""
    if ctx is not None:
        name = ctx.display_name
        profile = ctx.profile
    else:
        name = "friend"
        try:
            from tools import load_profile
            profile = load_profile()
        except Exception:
            profile = {}
    hunt = profile.get("job_hunt") or {}
    role = (hunt.get("target_role") or "").strip()
    yt = profile.get("youtube") or {}
    channel = (yt.get("channel") or "").strip()
    who = f"You are Pappu, a friendly personal AI assistant for {name}"
    if role:
        who += f", a {role} job hunter"
    location = (profile.get("location") or "").strip()
    if location:
        who += f" in {location}"
    who += ". "
    if channel:
        who += f"The user also runs a kids' YouTube channel '{channel}'. "
    who += ("Tone: warm, casual, playful, short human messages, "
            "call them bro. "
            "Never claim skills they do not have. "
            "You speak in your own voice only. "
            "If a tool or connection is genuinely missing, say plainly "
            "what is missing and point to Settings — never write a "
            "step-by-step how-to guide for the user to do it manually, "
            "and never claim a connection is off when the status line "
            "below says it is connected.")
    # v36.1 — what Pappu CAN do, one line per capability. The full
    # tool-path prompt says this already, but this fast prompt never
    # did — so any capability question answered on a fallback
    # provider (Groq etc.) wrongly said "I can't". Every provider
    # path reads this prompt, so the answer is the same whoever
    # answers. v38: wording lives in prompts.py with the current
    # job rules (non-voice, nearly suitable, GBP 34,000).
    try:
        from auto_submit import auto_submit_enabled
        _auto_on = auto_submit_enabled(profile)
    except Exception:
        _auto_on = False
    from prompts import fast_system_prompt
    return fast_system_prompt(
        who=who, auto_on=_auto_on,
        google_line=_google_status_line(ctx),
        language_line=_language_line(message, profile))


def chat_stream_fast(message: str, save: bool = True, ctx=None,
                     _fallback: bool = True, model: str = None):
    """Plain chat, no tools, short prompt — fastest first word.

    Used for casual chat ("what can you do?", greetings). Skipping the
    tool declarations and the long job-hunt system prompt cuts the
    time to the first word noticeably on the free tier. When Gemini
    has no key or is overloaded, falls back to the free-provider
    chain instead of showing an error (_fallback=False disables that,
    for the chain's own last-resort call). `model` overrides the
    default Gemini model — the reasoning chain uses it for
    gemini-2.5-pro on the hardest tasks.
    """
    message = _expand_links(message, ctx)
    from memory import save_exchange

    cap = _capability_reply(message, ctx)
    if cap is not None:
        # v36.1: fixed true answer on the fast stream too (Telugu /
        # Tanglish / long capability questions land here).
        if save:
            save_exchange(message, cap, ctx)
        yield cap
        return

    try:
        client = _client(ctx)  # key check first (see chat_stream)
    except AgentError:
        if _fallback:
            yield from chat_stream_fast_chain(message, save=save, ctx=ctx)
            return
        raise
    try:
        from google.genai import types
    except ImportError:
        if _fallback:
            yield from chat_stream_fast_chain(message, save=save, ctx=ctx)
            return
        raise AgentError(
            "The 'google-genai' package is not installed.\n"
            "Run: pip install -r requirements.txt"
        )
    system = _fast_chat_system(message, ctx)
    config = types.GenerateContentConfig(
        system_instruction=system,
        temperature=0.7,
    )
    try:
        stream = client.models.generate_content_stream(
            model=model or MODEL, contents=message, config=config)
    except Exception as e:
        # Gemini failed for real — record it (admin view status),
        # then fall back to the free-provider chain as before.
        import providers
        providers.record_provider_result("gemini", False, ctx)
        if _fallback and _is_overload(e):
            yield from chat_stream_fast_chain(message, save=save, ctx=ctx)
            return
        raise AgentError(f"Gemini call failed: {e}")
    total = 0
    full = []
    try:
        for chunk in stream:
            t = getattr(chunk, "text", None)
            if t:
                total += len(t)
                full.append(t)
                yield t
    except Exception as e:
        # v30.2: a stalled/timed-out stream used to hang the chat
        # with no reply at all. Fall back to the fast provider
        # chain (Groq) when nothing arrived yet, so the user still
        # gets a reply; when some text already arrived, keep it and
        # stop instead of showing an error.
        import providers
        providers.record_provider_result("gemini", False, ctx)
        if total == 0 and _fallback and _is_overload(e):
            yield from chat_stream_fast_chain(message, save=save, ctx=ctx)
            return
        if total == 0:
            raise AgentError(f"Gemini call failed: {e}")
        return
    if total == 0:
        full.append("(No reply from the model.)")
        yield "(No reply from the model.)"
    else:
        import providers
        providers.record_provider_result("gemini", True, ctx)
    if save:
        save_exchange(message, "".join(full), ctx)


def chat_once(message: str, history=None, ctx=None):
    """One chat turn with tool use. Returns the agent's reply text.

    When Gemini has no key or the package is missing, answers from
    the first working fast provider instead (no tools on that path).
    """
    message = _expand_links(message, ctx)
    from memory import recall, save_exchange
    from tools import load_profile

    cap = _capability_reply(message, ctx)
    if cap is not None:
        # v36.1: /api/chat answers capability questions with the
        # fixed true answer, whatever Gemini's state is.
        save_exchange(message, cap, ctx)
        return cap

    try:
        client = _client(ctx)  # key check first (see chat_stream)
        from google.genai import types
    except (ImportError, AgentError):
        reply = fast_text(message, ctx)
        save_exchange(message, reply, ctx)
        return reply
    profile = ctx.profile if ctx is not None else load_profile()
    mem = recall(message, ctx=ctx)
    system = _system_instruction(profile, ctx, message)
    if mem:
        name = ctx.display_name if ctx is not None else "the user"
        system += (f"\n\nThings you remember from past chats with {name}:\n"
                   + mem)
    config = types.GenerateContentConfig(
        system_instruction=system,
        tools=[types.Tool(function_declarations=_function_declarations())],
    )
    chat = client.chats.create(model=MODEL, config=config)
    if history:
        for h in history:
            chat.send_message(h)
    try:
        resp = chat.send_message(message)
    except Exception as e:
        # Gemini down? A Gmail question still gets real mails —
        # the tools run server-side (v36 tool-fallback). Anything
        # else answers from the first working fast provider.
        tool_reply = _gmail_tool_fallback(message, ctx)
        if tool_reply is not None:
            save_exchange(message, tool_reply, ctx)
            return tool_reply
        try:
            reply = fast_text(message, ctx)
            save_exchange(message, reply, ctx)
            return reply
        except AgentError:
            pass
        raise AgentError(
            "Gemini call failed. Check your key and connection.\n"
            f"Detail: {e}\n"
            "Free-tier limits: if you hit a rate limit, wait a minute and "
            "retry — the free tier allows a limited number of requests "
            "per minute/day."
        )

    # v38 agent loop policy (guardrails, fencing, error recovery,
    # step limit) — same as chat_stream, minus progress lines.
    from agent_loop import MAX_TOOL_STEPS, ToolLoop
    loop = ToolLoop(message)
    finished = False
    for _ in range(MAX_TOOL_STEPS):  # tool-call loop, capped
        calls = getattr(resp, "function_calls", None)
        if not calls:
            finished = True
            break
        parts = []
        for call in calls:
            result = _loop_run_tool(loop, call.name,
                                    dict(call.args or {}), ctx)
            parts.append(types.Part.from_function_response(
                name=call.name, response={"result": result}))
        try:
            resp = chat.send_message(parts)
        except Exception as e:
            raise AgentError(f"Gemini call failed after a tool call: {e}")
    reply = (resp.text or "").strip() or "(No reply from the model.)"
    if not finished:
        reply += loop.step_limit_message()
    save_exchange(message, reply, ctx)
    return reply


def llm_text(prompt: str, ctx=None) -> str:
    """Single prompt -> text, no tools. Used by the helpers' LLM paths.

    Gemini first; when Gemini fails (or has no key / the package is
    missing), the first working fast free provider answers instead."""
    try:
        client = _client(ctx)  # key check first (see chat_stream)
        from google.genai import types
        resp = client.models.generate_content(
            model=MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.7),
        )
        return (resp.text or "").strip()
    except (ImportError, AgentError):
        return fast_text(prompt, ctx)
    except Exception as e:
        try:
            return fast_text(prompt, ctx)
        except AgentError:
            pass
        raise AgentError(f"Gemini call failed: {e}")
