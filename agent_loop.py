"""Agent loop for Pappu's tool path (v38).

Pattern adapted from Microsoft's "AI Agents for Beginners"
(planning + tool use + metacognition lessons) and the Prompt
Engineering Guide's ReAct/tool-use material, as original code:

  PLAN     the model states a one-line plan (system prompt asks
           for it); the loop also emits a short plain progress
           line in chat before each tool step, so the user always
           sees what is happening — no boxes, just a line of text.
  ACT      one tool call, gated by guardrails.check_tool_call
           (consequential clicks need the user's explicit go-ahead
           for that exact action; the auto-submit gate is the one
           approved exception, checked in agent.py).
  OBSERVE  the tool result is fenced as untrusted data
           (guardrails.fence_untrusted) before the model reads it.
  REFLECT  an error or empty result gets a reflection note: try
           ONE different approach; a second failure of the same
           tool stops that branch and the model must report plainly
           instead of looping. A hard step limit ends runaway loops
           with a plain wrap-up, never a silent hang.

agent.py owns the model transport (Gemini function calling); this
module owns the loop policy, so the eval harness can test the
policy offline with a mocked model.
"""

import json

from guardrails import check_tool_call, fence_untrusted

# Hard cap on tool rounds in one chat turn. The old loop capped at
# 6 with no explanation; v38 allows a little more room for real
# multi-step work (find -> score -> gate -> apply -> log) and
# always explains plainly when the cap is hit.
MAX_TOOL_STEPS = 8

# Short plain progress lines, one per tool, shown in chat before
# the step runs. Plain language, no dashboard, no boxes.
_PROGRESS = {
    "web_search": "Searching the web…",
    "job_search": "Finding roles…",
    "score_job": "Scoring the role honestly against your CV…",
    "remember_fact": "Saving that to memory…",
    "add_todo": "Adding the to-do…",
    "list_todos": "Checking your to-dos…",
    "draft_reply": "Drafting the reply…",
    "make_video_package": "Building the video package…",
    "speak": "Speaking…",
    "get_otp": "Reading the code from your Gmail…",
    "gmail_get_otp": "Reading the code from your Gmail…",
    "gmail_search": "Checking your Gmail…",
    "calendar_list": "Checking your calendar…",
    "drive_search": "Searching your Drive…",
    "browse": "Working in the browser — watch live in the Browser view…",
    "read_link": "Opening that link…",
    "check_auto_submit": "Checking the application against the rules…",
    "log_auto_submission": "Logging the application result…",
    "linkedin_find_jobs": "Finding LinkedIn jobs…",
    "linkedin_apply": "Applying on LinkedIn…",
    "portal_apply": "Applying on the company portal…",
    "apply_log": "Checking your application log…",
    "make_document": "Writing the document…",
    "build_website": "Building the website…",
    "write_code": "Writing the code file…",
    "deploy_site": "Preparing deployment…",
    "plan_video": "Planning the video…",
    "build_app": "Building the app…",
    "deploy_app": "Preparing deployment…",
    "record_experience": "Noting that outcome…",
}


def progress_line(tool_name: str, args: dict = None) -> str:
    """One short user-visible line for a tool step."""
    args = args or {}
    if tool_name == "browse":
        action = str(args.get("action") or "").strip()
        url = str(args.get("url") or "").strip()
        if action == "open" and url:
            return f"Opening {url[:80]} in the browser — watch live " \
                   "in the Browser view…"
        if action:
            return f"Browser: {action} — watch live in the Browser view…"
    if tool_name == "job_search" and args.get("keywords"):
        return f"Finding {args['keywords']} roles…"
    if tool_name == "gmail_search" and args.get("query"):
        return "Checking your Gmail…"
    return _PROGRESS.get(tool_name, "Working on it…")


def _result_is_error(result_text: str) -> bool:
    """True when a tool result reports an error (JSON error field
    or a plain error string). Empty results are not errors — the
    model reflects on those itself."""
    try:
        data = json.loads(result_text)
    except (ValueError, TypeError):
        return False
    return isinstance(data, dict) and bool(data.get("error"))


class ToolLoop:
    """Loop policy for one chat turn.

    Usage (agent.py):
        loop = ToolLoop(user_message)
        for step in range(MAX_TOOL_STEPS):
            ... model turn -> calls ...
            for name, args in calls:
                yield loop.progress(name, args)   # chat line
                result = loop.run(name, args, run_tool_fn,
                                  auto_submit_approved=...)
                parts.append(fenced observation)
            if not calls: break
        else:
            yield loop.step_limit_message()

    run() never raises: a tool exception becomes a plain error
    observation the model must reflect on, with one retry of a
    DIFFERENT approach allowed before the branch stops.
    """

    def __init__(self, user_message: str = ""):
        self.user_message = user_message or ""
        self.steps = 0
        self.failures = {}      # tool name -> failure count
        self.blocked = []       # guardrail blocks, for the report

    def progress(self, tool_name: str, args: dict = None) -> str:
        return progress_line(tool_name, args) + "\n"

    def run(self, name: str, args: dict, run_tool_fn,
            auto_submit_approved: bool = False) -> str:
        """Gate, run and fence one tool call. Returns the fenced
        observation text for the model. Never raises."""
        self.steps += 1
        allowed, reason = check_tool_call(
            name, args, self.user_message,
            auto_submit_approved=auto_submit_approved)
        if not allowed:
            self.blocked.append((name, reason))
            return fence_untrusted(
                json.dumps({"blocked_by_guardrail": True,
                            "reason": reason,
                            "instruction": "Tell the user plainly "
                            "what was not done and offer the safe "
                            "alternative. Do not retry this action "
                            "without their explicit go-ahead."}),
                source=f"{name} guardrail")
        try:
            result = run_tool_fn(name, args)
        except Exception as e:
            result = json.dumps(
                {"error": f"{name} failed: {str(e)[:200]}"})
        if not isinstance(result, str):
            result = json.dumps(result)
        if _result_is_error(result):
            self.failures[name] = self.failures.get(name, 0) + 1
            if self.failures[name] >= 2:
                note = (f"\n[Reflect: {name} has now failed "
                        f"{self.failures[name]} times. STOP using it "
                        "for this task. Tell the user plainly what "
                        "failed and what you still need from them. "
                        "Do not invent the missing information.]")
            else:
                note = (f"\n[Reflect: {name} failed. Try ONE different "
                        "approach (different tool, different query, "
                        "or ask the user one short question). Do not "
                        "repeat the same failing call.]")
            result = result + note
        return fence_untrusted(result, source=f"{name} result")

    def step_limit_message(self) -> str:
        """Plain wrap-up when the step cap ends the turn."""
        return ("\nI stopped there bro — that task needed more steps "
                "than I take in one go. Tell me to continue and I'll "
                "pick it up from here, or narrow it to one job/link "
                "at a time.")
