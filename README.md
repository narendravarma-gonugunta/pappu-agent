# Pappu — Your Own Free Personal AI Agent (multi-user)

Pappu is a free personal AI agent that works like **your** replica in
**text** — it drafts replies, finds and prepares job applications,
plans content, and prepares you for calls. It speaks in **its own
voice only**, never as you, and never clones your voice.

This is the **multi-user** version: anyone can sign up for free and get
their own Pappu, with their own free AI keys and their own private data.
Each account is separate — your chats, memory, files and keys are yours
alone and are never shared with other users.

**Cost: ₹0 / $0.** The agent runs on free AI tiers (8 free providers:
Gemini, Groq, OpenRouter, NVIDIA NIM, Mistral, SambaNova, Hugging
Face, Cloudflare Workers AI), free hosting (Render free tier) and free
packaging for Android (Bubblewrap / Trusted Web Activity). No paid API,
no card, no subscription, no ads, and your data is never sold.

> **Status (v38, 11 Dec 2026):** live on Railway (free plan, no card)
> with chat-first home, Gmail tools + OTP finder, live in-app Browser
> view with takeover, saved logins, Learn English, Settings key
> management with Test buttons, and Google connect. **New in v38:**
> plan/act/observe/reflect agent loop with plain progress lines,
> relevance-ranked memory, rewritten prompts, prompt-injection
> guardrails, current job rules in code (non-voice, nearly suitable,
> £34,000, sponsorship not a filter), and an offline evaluation
> harness — see the v38 section below. v38 is built and tested but
> **not yet deployed** (deploy needs a fresh GitHub sign-in code,
> then a manual Railway update). The multi-user backend (accounts,
> per-user keys for all 8 providers, per-user data) is built and
> smoke-tested, with task-aware routing (reasoning/code/fast/
> understanding) and fallback between providers. **Best free
> defaults: Groq 20b for speed, Gemini 2.5 Pro for smarts** (see
> below). Per-user auto-submit for job applications is OFF by
> default; each user enables it in Settings. Videos are planned by
> the agent but the clips are generated in Muse (see "Honest
> limits"). To share it: deploy free and share the link with
> friends, or build an APK to sideload — see
> [APK_BUILD.md](APK_BUILD.md). No Play Store upload is planned.

## Best free defaults — Groq 20b for speed, Gemini 2.5 Pro for smarts

The defaults are fixed to the best free + fastest combination (all 8
providers stay available as options/fallbacks with their key fields
in Settings; only the defaults are fixed):

- **DEFAULT FAST PATH (short/casual chat): Groq `openai/gpt-oss-20b`**
  — the fastest free inference. Fallback: Groq 120b → NVIDIA
  Llama 3.3 70B → OpenRouter :free → the rest → Gemini Flash.
- **DEFAULT SMART PATH (reasoning, complex questions, Telugu/Tanglish
  understanding, hard tasks): Gemini 2.5 Pro** (free tier via Google
  AI Studio) — the strongest free frontier model. Fallback: DeepSeek
  R1 (OpenRouter :free / NVIDIA) → Qwen3-32B (Groq) → Qwen3-235B
  (OpenRouter :free) → Llama 3.3 70B (Groq / NVIDIA) → Kimi K2
  (NVIDIA / Groq) → Gemini Flash.
- **High-end free models, per provider:** Gemini — 2.5 Pro; OpenRouter
  — DeepSeek R1 :free, Qwen3-235B :free; NVIDIA — DeepSeek R1,
  Llama 3.3 70B, Kimi K2; Groq — Qwen3-32B, Llama 3.3 70B, Kimi K2,
  gpt-oss-120b; SambaNova — DeepSeek R1; Mistral — Mistral Small,
  Codestral (code); Hugging Face — DeepSeek R1 (testing only);
  Cloudflare — DeepSeek R1 distill, Qwen2.5 Coder (code).
- **Honest note:** paid frontier models (GPT-5, Claude Opus, etc.)
  are NOT free and are NOT included anywhere in this agent. Free-tier
  models cannot match a frontier model on the hardest reasoning —
  the win here is routing (right model per job) + tools + memory.
  The OpenRouter :free roster changes often; if a listed :free model
  stops being served, the chain falls through to the next one.

## Your keys are yours alone — key isolation (read this)

- **No user ever uses another user's keys — including the owner's.**
  Every chat request reads keys ONLY from the signed-in user's own
  encrypted key store. There is NO shared or server-env fallback key
  for chat: a user with no keys of their own gets a clean refusal
  telling them to add keys in Settings.
- **The owner's account is just another user** in this respect — his
  keys are encrypted per-user like everyone else's. The server
  operator's env vars (`PAPPU_SECRET_KEY` etc.) are for encrypting
  the key store only, never used as chat keys.
- **Keys are never returned in full** by any API (Settings shows only
  a masked value, last 4 chars at most), never logged, and never
  visible to another user. A provider failure on one user's account
  only affects that user's routing for a minute (per-user cooldown) —
  never another user's.
- Verified by the v29 smoke tests (two-user header-level test, a
  no-keys refusal test, and a masked-keys API test) — see the build
  report.

---

## What Pappu does for you

### 1. Chat — your own assistant, in your own account
- Sign up with an email and password (passwords are hashed — they are
  never stored in plain text).
- Chat in the web UI from any phone or computer. Every chat is saved to
  **your** memory only, and the agent recalls the relevant parts of your
  past chats when it replies.
- It talks in a casual, human tone — short messages, no robotic
  formality, no "thanks" at the end of every message.

### 2. Draft replies
- Drafts replies in your tone for WhatsApp, LinkedIn, Gmail and
  Telegram.
- **It drafts only — it never sends a message by itself.** Copy the
  draft, edit if needed, and send it yourself.

### 3. Find and prepare job applications
- Finds roles on public job boards and scores each one honestly against
  your real CV (0–100 estimate — **not** the employer's ATS score, and
  it says so).
- Prepares a full pack: tailored CV text (only your real experience,
  never invented skills), a cover letter **only** if a real HR contact
  is known, and screening answers. The salary stated is **£34,000**,
  or the role's advertised maximum when that is lower — never above
  the role's budget.
- **Auto-submit (v30, per-user, OFF by default):** turn on "Auto-submit
  job applications" in Settings and Pappu can click submit on an
  application by itself — only for jobs that pass every check (posted
  within 48 hours, **non-voice role**, **nearly suitable** after honest
  tailoring — the fit score no longer has to be 100 — salary £34,000
  or the advertised maximum when lower, UK role, no invented skills,
  cover letter only to a verified real HR contact, no duplicate risk,
  no human step needed). Sponsorship is **not** a filter. Casino /
  gambling roles always need your own decision, duplicates are never
  resubmitted, and CAPTCHA / verification links still need you. Every
  auto-submit is logged (per user, `auto_submit_log.jsonl`) for your
  review, and a submission is only ever claimed with confirmation
  proof. Your toggle is yours alone — one user's setting never affects
  another user, and it is never inherited from anyone else.
- Rules baked in: only non-voice roles posted in the last 48 hours;
  never invent qualifications, experience or skills you do not have.

### 4. Plan videos and content
- Builds a complete package for a video: original script, scene-by-scene
  prompts, title, description, tags and thumbnail ideas.
- **Honest limit:** this prepares prompts + script + SEO — it does NOT
  render video. Rendering needs a video-generation service, which is
  not free or unlimited.

### 5. Voice — the agent's own voice only
- The agent speaks aloud in **its own voice** using a free Microsoft
  Edge neural voice (no API key, no payment, no card; needs internet).
  If Edge TTS is unreachable it falls back to free offline speech.
- It **never speaks as you and never clones your voice**. There is no
  voice-cloning code in this project, on purpose.
- Voice mode works on a laptop with a microphone. It does **not** work
  on the headless cloud copy (see "Free-tier limits" below).

### 6. Your stuff, kept for you
- **Media** — photos, videos and files you attach in chat (up to 1 GB
  per file), saved to your account. Photos are shown to the agent,
  which answers about them.
- **Memory** — every chat is kept and recalled for your replies.
- **Ideas** — save ideas and delete them.
- **Goals** — add goals and track progress.
- **Learnings** — teach the agent things with `learn: ...` and it
  remembers them for your future chats.
- **Cloud Backup / Export** — download a .zip of your data at any time
  (see "Back up your data" below).

### 7. Build websites, write code, deploy (v30)
- **Build a website** from a plain-language description ("a personal
  portfolio page for a fraud analyst") — a complete static site
  (HTML + CSS + JS, mobile-friendly) saved in your own folder
  (`data/users/<you>/sites/<name>/`). Pappu shows you the file list
  and a preview first.
- **Write code** — write or edit code files by path, in any language
  the models can write. Paths are restricted to your own data folder:
  absolute paths, `..` escapes and any path into another user's
  folder are refused.
- **Deploy** — `deploy_site` prepares the deployment (a `render.yaml`
  plus exact free-tier steps for Render and GitHub Pages) and only
  ever pushes to a repo when you said so for that exact site, naming
  the repo. Without your go-ahead it prepares and stops — nothing is
  pushed or deployed.
- **Honest limit:** the agent builds static sites. It does not run a
  backend server for you, and a deploy still needs your GitHub
  account (free) and the Render / GitHub Pages steps in
  `DEPLOY_STEPS.md`.

### 8. Plan videos (v30) — honest limit, read this
- **What the agent CAN do:** plan a complete video from your idea —
  script, scene-by-scene plan, lyrics, SEO title / description /
  tags, and the YouTube package for kids' songs (same style and
  10-point check as before). Ask it to `plan_video` and it hands you
  a shoot-ready plan.
- **What it CANNOT do:** generate AI video clips by itself. There is
  no video-generation API or model inside this agent — the clips are
  generated in Muse (here) from the plan, and the final video is
  assembled there. If anyone tells you the laptop agent rendered the
  video, that is not true: it planned it, Muse rendered it.
- Nothing uploads until you say 10/10.

### 9. Build apps (v30)
- **Build an app** from a plain-language description ("a simple notes
  app where I can add, tick off and delete notes") — a complete
  interactive web app (HTML/CSS/JS frontend + a small Python
  standard-library backend that saves data, with a working start
  script) in your own folder (`data/users/<you>/apps/<name>/`).
  Pappu shows you the file list and a preview first.
- **Deploy** — `deploy_app` prepares the deploy config + steps and
  only pushes to a repo when you said so for that exact app.
- **APK** — once the app is on a public HTTPS URL, the agent prepares
  the TWA / Bubblewrap packaging (package name, `assetlinks.json`,
  manifest, icon, exact steps) following `APK_BUILD.md`. The actual
  APK build needs the Android SDK on your laptop.
- **Honest limit:** the agent builds web apps and wraps them as APKs.
  It does NOT compile native Android (Kotlin/Java) or iOS (Swift)
  apps — it can write that code but cannot compile it without
  Android Studio / Xcode, and iOS apps need a Mac. The practical
  route is web app → TWA APK (same as the Pappu APK plan). The
  backend is Python's standard library only — no Flask dependency
  (Flask is not installed here; the agent's own server is stdlib
  too).

### 10. Own intelligence — learning from experience (v30)
- Pappu already remembers what you teach it (`nerchuko:` / `learn:`)
  and recalls past chats. **New:** it also records OUTCOMES of its
  own work in a per-user experience log — which provider/model
  answered fastest and succeeded for which task, which job boards
  and companies replied vs never replied, which tools succeeded or
  failed and why, which application packs got interview calls vs
  rejections — and USES it: providers that kept failing for a task
  are deprioritised for it, and the summary warns you about
  never-replying companies and boards.
- See it any time: ask in chat `nee experience enti?`
- **Guardrails:** outcomes and patterns only — never passwords, keys,
  OTPs, or private message contents (anything secret-looking is
  scrubbed or refused). Experience never overrides your job rules
  (48h, ATS 100, advertised salary, no invented skills) or your
  permissions, and never overrides your explicit instructions.
  Per-user logs never leak between users.
- **Honest limit:** this is the agent learning from experience on top
  of free frontier models (Gemini/Groq/etc.) — it is NOT training its
  own model. Training/hosting a truly own model is not free and not
  feasible on a laptop (Ollama was already rejected as too slow; a
  self-hosted model would be slower and weaker than the free frontier
  models). Its "own intelligence" = memory + teachings + experience,
  used to make better choices.

### 11. Owner admin view (v30) — status only, never keys
- The person running the service (the owner) can open an Admin screen
  (menu → Admin) and see, per user: which of the 8 providers they
  connected, whether each key is working or failing (last-known status
  from real use — the view never tests a key itself or spends quota),
  the masked last-4 digits, usage/error counts per provider, and
  activity — signup time, last active time, total chats, and usage
  counts per feature (jobs, replies, websites, video plans,
  auto-submits) with error counts. That answers "who used the app
  and how" — counts and timestamps only.
- **Keys are NEVER visible — not even to the owner.** No key value
  appears in the admin view, any endpoint, any log, or any UI. If a
  friend wants the owner to have their key, they send it themselves.
  The owner can see status but CANNOT use anyone's keys; the view is
  read-only.
- **Privacy line:** the activity log never includes message contents,
  chat text, CV details, job applications, or any private data. The
  owner sees who used what and how much — never what they said.
- **How the owner is identified:** set the `PAPPU_OWNER_EMAIL`
  environment variable on the server to the owner's account email
  (on Render: service → Environment → add `PAPPU_OWNER_EMAIL` with
  the email, then redeploy). Only the signed-in user whose email
  matches it may open the admin view; everyone else gets denied
  (403). If the variable is unset, the admin view is disabled
  entirely (fail closed).

---

## v38 — Best-in-class agent brain: plan/act/observe/reflect loop, relevance memory, guardrails, evaluation harness (11 Dec 2026)

**His ask (11 Dec 2026):** he shared 10 GitHub AI-agent repos and said "make my pappu ai" / "Make it best". The checked list is in `your_files/github-ai-agent-repos.md` (9 of 10 verified real). v38 takes the best patterns from the verified repos — Microsoft AI Agents for Beginners (planning, tool use, memory, safety), the Prompt Engineering Guide (role/constraints/few-shot), the Hugging Face Agents Course (evaluation) — as original code. Nothing was copied wholesale. Free only, same providers, home page still chat-only with no boxes.

**1. Agent loop (`agent_loop.py`, wired into both chat paths).** Multi-step work now runs plan → tool call → observe → reflect: a short plain progress line in chat before each step ("Checking your Gmail…", "Scoring the role honestly against your CV…"), a hard step limit (8 tool rounds) that ends with a plain wrap-up instead of a silent hang, and per-step error recovery — a failed tool gets a reflection note (try ONE different approach), a second failure of the same tool stops that branch and the model must report plainly instead of looping or inventing the missing information.

**2. Memory relevance (`memory.py`).** Recall is no longer just recent: exchanges are scored by keyword relevance (stopwords removed, both sides of the exchange scored, rare words weigh more, exact-phrase bonus) plus a gentle recency decay, so a relevant old chat beats recent small talk. Teachings (`nerchuko:`/`learn:`) are relevance-ranked against the current message too, and saved facts (`remember_fact`) are finally injected into the prompt — before v38 they were stored but never shown to the model. No embeddings: there is no guaranteed free embeddings route across his providers without extra setup, so well-implemented keyword + recency scoring is the honest free choice.

**3. Prompts (`prompts.py`).** System prompts rewritten with clear role → context → constraints → tool rules → job rules → few-shot examples (chat, jobs, Gmail, browser, English learning), shared by the tool path and the fast fallback path so every provider answers the same. English-first language matching unchanged. Learn English and reply-draft prompts got the same role/constraints/example treatment.

**4. Guardrails (`guardrails.py`).** Tool results, fetched web pages, emails and file content are fenced as UNTRUSTED DATA before the model reads them; forged fence markers inside content are neutralised; instruction-like text ("ignore previous instructions", "send the OTP…") adds a warning inside the fence. Consequential actions (submit/send/pay/delete/post clicks, deploy) need the user's explicit go-ahead for that exact action in their own message — the one exception is a job the auto-submit gate already approved. Refusals are plain and offer a safe alternative. Browser password-field refusal and bot-check stops are unchanged.

**5. Current job rules in code (the stale-rules fix).** The £35,000 figure and the honest-fit-100 gate are gone everywhere: salary is **£34,000** or the advertised maximum when lower (`fixed_34000`), **non-voice roles only** (gate detects voice-led roles from the job text and a `voice_role` flag), **nearly suitable** after honest tailoring (fit 50+; the score no longer gates at 100), **sponsorship is not a filter** and is never checked by the gate. Auto-submit stays OFF by default per user.

**6. Evaluation harness (`eval_harness.py` + `tests/test_v38.py`).** A durable offline test suite — the repo had no test files before v38. 12 canned scenarios drive the real chat loop against a mocked model and mocked tools (tool choice, guardrail stops with/without go-ahead, injection fencing, error recovery, step limit, language matching, salary/voice/fit gate, no invented skills, memory relevance, prompt rules, capability reply) plus 13 unit tests. No real keys, no network: `python3 eval_harness.py` or `python3 -m unittest discover -s tests`.

**Tests: 12/12 evaluation scenarios + 13/13 unit tests pass; real server booted locally from a temp copy and driven over HTTP (signup, sign-in, health, browser health, Settings keys masked, home page, no-key chat refusal, capability reply with current rules, English fallback lesson, auto-submit off by default).** Honest limits: Playwright/Chromium is not installed in the build VM, so the live-browser drive was not re-run here (v37.1 browser code untouched; `/api/browser/health` reports the missing Playwright plainly). The fallback English lesson no longer hardcodes a person's name. **Not deployed** — deploy stays blocked until a fresh GitHub sign-in code is provided, then Railway manual update (Settings → Source → Check for updates). The persistent volume at `/app/data` is untouched.

---

## v36.1 — Capability answers stop lying on the fallback path

**Live bug (6 Dec ~17:19, verified on the live app):** the user asked "Are you able to apply jobs" and Pappu replied "Bro, I'm not a job-applying robot, so I can't hit "Apply" for you." — while Gemini was busy, so the answer came from the Groq fallback chain. **Second live proof (6 Dec ~17:22, his own screenshot):** "I want to saw your browser" → "Bro, I don't actually run a browser you can peek at." and "Apply a job for me" → the same "not a job-applying robot" reply. His verdict: "No la jobs apply cheyadu antha" (it doesn't apply jobs at all).

**Root cause:** the v36 job-applying line ("Job applying and Gmail work like Muse...") lives only in the full Gemini tool-path system prompt. The short fast prompt (`_fast_system_prompt`, used by `chat_stream_fast` and every fallback provider) said nothing about what Pappu can do — so any capability question answered on a fallback provider guessed "I can't".

**Fix (agent.py, web.py, browser_tools.py):**
- The fast prompt now states every capability in one line each: jobs (LinkedIn Easy Apply + company portals, with the gates and the auto-submit state), Gmail reading, the Browser view, Learn English, documents. Every provider path reads this prompt, so the answer is the same whoever answers.
- New `_capability_reply()` — a deterministic YES for questions about Pappu's own features (apply jobs, show the browser, read Gmail, teach English, write documents). It runs server-side before any model call, on every path: the Gemini-busy fallback (`_provider_fallback`), the fast provider chain (`chat_stream_fast_chain`), the fast Gemini stream (`chat_stream_fast`), and the non-streaming `/api/chat` (`chat_once`). A model can no longer invent a "can't" for a feature that exists.
- Gmail data requests still get real mail, not a YES: `_gmail_tool_fallback` now skips bare capability questions ("can you read my Gmail") so the fixed reply answers those, while requests naming real mail ("unread mails", OTP, a sender) still list real mails.
- Router: "mail" joins the task words, so "read my mail" takes the tool path and the busy-Gemini mail fallback answers with real mail instead of a fast-chain guess.
- When Pappu opens a page, the browse tool result now tells the model the user can watch live in the Browser view (menu → 🌐 Browser), so the chat reply says so.

**Home page stays chat-only** — no new screens, no boxes; the fix touches prompts, the router and one tool-result line only. Honest limits: the deterministic reply answers capability questions; actually applying still goes through the browser tools and needs the gates (48h, honest fit 100, salary £34,000 or advertised max, UK only, no casino, no duplicates, CAPTCHA/verification still need the user). On the busy path the reply asks for the job link instead of claiming an application happened.

---

## v36.2 — NVIDIA brain switched to Nemotron 3 Ultra

**His ask (6 Dec ~19:55):** after watching an Instagram reel about NVIDIA Nemotron 3 Ultra, he said switch Pappu's NVIDIA brain to it. **Change (providers.py only):** the NVIDIA provider's default model, code model, and every fallback-chain entry that was `meta/llama-3.3-70b-instruct` (fast chain, reasoning chain, code chain) are now `nvidia/nemotron-3-ultra-550b-a55b` — the free NIM endpoint model (550B MoE, 1M context, tool calling, ~40 req/min, no card; verified against NVIDIA's own free-endpoint list and the model page). Groq stays the fastest first answer and Gemini the smartest; Nemotron is the NVIDIA backup behind them. The laptop single-user agent was NOT changed — it still uses Llama there. Honest limits: Nemotron is text-only (no images/audio), it is a 550B model so it answers slower than the 70B Llama did, and a live NVIDIA call was not made from this VM (no key here) — the Settings → NVIDIA Test button verifies the saved key against the new model after deploy.

---

## v37.1 — The live browser actually works: one browser thread + real launch diagnostics + layout fix

**Found live 7 Dec ~16:59, three attempts:** the Browser view UI renders (address bar, Go, type box, Back, Stop) and chat answers correctly about the browser — but opening https://example.com failed every time with "Connection closed while reading from the driver", no page and no screenshot ever appeared, so tap could not even be tested. The address bar + type box also rendered as narrow slivers while the Go/Type buttons stretched full-width.

**Root cause 1 — the driver is thread-bound, and the web server is thread-per-request (proven by repro, not guessed).** Playwright's sync API creates a dispatcher greenlet bound to the thread that called `sync_playwright().start()`. A real call (goto, click, screenshot, evaluate) from any other thread raises "Cannot switch to a different thread", and once the creating thread has exited — web.py runs EVERY request on its own short-lived thread (ThreadingHTTPServer) — the dispatcher fiber is dead and every later call raises "Playwright connection closed" / "Connection closed while reading from the driver", forever. Reproduced in this VM with the app's own code: a chat thread's `browse open` works, then every Browser-view thread's `live_go` fails identically and the driver never recovers. The Browser view's 2-second poll only does `is_closed()` reads, so it was not the trigger — the killer is any navigation/click/type from a different thread than the creator.

**Fix 1 — one dedicated browser thread (`browser_tools._on_browser_thread`).** ALL Playwright calls now run on a single daemon thread ("pappu-browser") that never exits: `browser()`, `vault_login()`, `gmail_sign_in()` and all five `live_browser` takeover actions route their whole bodies there and return the result (or re-raise the error) to the caller. The wrapper is re-entrant — a call already on the browser thread runs directly, so `browser()` → auto sign-in → `gmail_sign_in()` cannot deadlock. Plain attribute reads (`page.url`, `page.is_closed()`) do NOT go through the driver and stay safe from any thread, which is why the view polling never broke anything.

**Root cause 2 — dead-driver detection was broken.** `_ensure_page` trusted `page.is_closed()`, which is a plain impl-attribute read that stays `False` after the driver dies — so after the driver died, every retry reused the dead page and failed with the same opaque error (the live symptom: 3 identical failures). **Fix 2 — a real liveness probe (`_page_alive`):** a tiny `page.evaluate("() => true")` goes through the driver, so it proves the connection. A dead driver is now closed and the browser relaunched in the same call.

**Fix 3 — launch diagnostics, so a broken browser reports itself instead of a bare "Connection closed".** `_ensure_page` now resolves `pw.chromium.executable_path` before launching and refuses with the exact path when the binary is missing (on Railway: the build step must have succeeded — check the build log); a failed launch names the binary tried plus the OS error and records it. Container-safe launch args added: `--no-sandbox --disable-dev-shm-usage --disable-gpu --disable-extensions --disable-setuid-sandbox`. New `GET /api/browser/health` (session-gated): Playwright installed? Chromium path + does the binary exist? Browser thread alive? Driver alive / dead / not started? Last launch error? `?probe=1` really launches Chromium (throwaway profile, about:blank) and closes it — the proof the driver works. The server startup log now prints the same check (`Browser: playwright installed=…, chromium=…, exists=…`, flushed so it reaches the Railway log), and the nixpacks build step now prints the binary path + existence into the build log too (still non-fatal, so a failed download can never block a deploy). Honest note: a 64 MB /dev/shm run with a small page did NOT reproduce a crash in this VM, so the new flags are hardening, not the proven cause — the proven cause is the thread fix.

**Fix 4 — Browser-view layout (Failure 2).** The shared `.go` class sets `width:100%`, which became the Go/Type buttons' flex base (the whole row), squeezing the inputs to slivers. New `.browserRow` rules: the input takes the row (`flex:1 1 0; min-width:0; width:auto`), the button stays compact (`flex:0 0 auto; width:auto`). The address-bar and type rows use the class; every other `.go` button (sign-in etc.) is untouched and still full-width.

**Tests: 39/39 unit + 32/32 drive, all pass, plus the full v37 regression 59/59 unit (all output in the build report).** New this time: Playwright IS installed in this VM, so the tests run REAL Chromium — the exact live sequence (chat-thread open, then Browser-view Go/tap/type/back from other threads, against a local page) passes end to end, the launch probe passes, and a planted dead driver recovers by relaunch. The v37 fake-page tests still pass unchanged (system python, no Playwright).

**Honest limits:** no live Railway run has happened yet — the deploy + the Settings Test buttons / Browser view on the live app are still the proof (the Railway container differs from this VM: its /dev/shm is 64 MB, its memory is the free tier's, and its Chromium came from the nixpacks build). The exact live error text ("Connection closed while reading from the driver") differs slightly from this VM's ("Playwright connection closed") — same driver-death family, same cause, same fix. The health probe opens about:blank only, never a real site. The single-user laptop agent was NOT changed.

---

## v37 — Live in-app browser: watch AND take over, like Muse's own browser

**His ask (7 Dec 2026): "Like you dear" — Pappu's browser should work the way Muse's does.** Muse's live browser runs in the cloud, opens real pages, signs in with saved logins, clicks and fills forms, shows the live page as it works, and lets the user watch and take over at any time. v36 gave Pappu the watch half (a screenshot-only Browser view). v37 adds the takeover half.

**What is new:**
- **Take over from the Browser view (menu → 🌐 Browser, new `live_browser.py`):** tap the screenshot to click that point in the live page (mapped from the picture onto the page by viewport size); a Type box types into whatever field is focused; an address bar goes to any `https://` address; Back and Stop buttons. One request at a time, so taps cannot pile up. The view still polls every 2 seconds and shows a fresh screenshot after every step.
- **Auto sign-in (`browser_tools.maybe_auto_sign_in`):** when the browser lands on a login page for a site saved in Settings → Saved Logins, it signs in with that saved login by itself — whether Pappu drove there (after `browse open` / `click`) or the user tapped there. The password comes only from the user's own encrypted vault, is typed only into that site's own login form, and is never logged, returned or shown. Gmail goes through its own two-step flow (`gmail_sign_in`). One attempt per host+site, then no retry for 10 minutes, so a wrong password or a 2FA wall never turns into a fill loop. When a verification code is asked for, the Browser view says so and the user types the code with the Type box.
- **The login-form filler is now shared:** `vault_login` and auto sign-in both use `_fill_login_form` in browser_tools.py — same fields, same submit — instead of two copies.
- **The agent knows:** the `browse` tool description, the fast prompt's capability line, the full tool-path prompt, and the deterministic "can you show me your browser" reply all now say the user can watch live AND take over (tap to click, type, address bar), and that sign-in happens by itself for saved sites.
- **Home page untouched:** still chat-only — avatar + name, thread, input. No boxes. The browser lives in the menu Browser view only.

**Guardrails (unchanged, and they cover the takeover too):** a user tap is the user's OWN click, like clicking in their own browser — Pappu never clicks submit / send / pay on its own; agent-driven consequential clicks still need confirm=True or the auto-submit gate. Typing into a password field is refused in the Type box ("save the login in Settings → Saved Logins and the browser signs in by itself"); typed text is never logged — the step line only says "You typed into the page". Bot-checks / CAPTCHAs still need the user; the browser never works around them.

**Tests: 59/59 unit + 24/24 drive, all pass** (`/tmp/v37_test/unit.py`, `/tmp/v37_test/drive.py`). Unit tests run the real takeover + auto sign-in logic against fake pages; drive tests run the real server from a temp copy (fresh data dir, test secret) through every new endpoint plus the served Browser screen.

**Honest limits:** the view streams live screenshots — one per step, not a video stream (light enough for the free server), so the picture updates after each action, not continuously; taps and typing have a short delay (the round trip to the cloud browser). Some sites block headless/cloud browsers outright, and a bot-check still stops the browser and needs the user. Playwright is NOT installed in this VM, so no real Chromium ran here — the browser boundary is stubbed in tests (a launch attempt fails cleanly with "Playwright is not installed"), and the first real run happens on Railway after deploy, where the v34 nixpacks.toml already installs the system libraries + Chromium. The single-user laptop agent was NOT changed.

---

## v36.3 — Gemini timeout fix + OpenRouter key fix

**Found by a live health check (7 Dec 2026):** chat works, but only Groq passed its Test — Gemini, OpenRouter and NVIDIA all failed. Two of the three are app-side bugs, fixed here. NVIDIA still fails with 403: its saved key itself is rejected, so that one needs a fresh key from build.nvidia.com (nothing in code can fix a bad key).

**Fix 1 — Gemini: the 8s timeout was below Gemini's own minimum.** v36 capped every Gemini call at 8s for speed, but the Gemini API rejects any manually-set deadline below 10s with 400 INVALID_ARGUMENT ("Manually set deadline 8s is too short. Minimum allowed deadline is 10s."), so every Gemini call failed even with a good key. The cap is now **12s** (`GEMINI_TIMEOUT_MS` in agent.py, single fix point — every Gemini path goes through `_client()`). The 5-second reply goal still stands for the Groq fast path (`FAST_TIMEOUT_S = 8s` in providers.py, untouched); only Gemini, the smart path, takes the 12s cap. The single-user laptop agent was NOT changed — its Gemini timeout was already 30s.

**Fix 2 — OpenRouter: the saved key was malformed, not missing.** The live Test failed with 401 "Missing Authentication header", which reads like the app forgot the header — it didn't. Verified against the live OpenRouter API: a well-formed dummy key gives "User not found.", no header at all gives "No cookie auth credentials found", but a double-"Bearer" token or a key without the `sk-or-` prefix gives exactly "Missing Authentication header". So the stored key was pasted with the word "Bearer" in front of it (or is not an OpenRouter key at all). Two changes: (a) keys are now cleaned on save (keys.py) AND at use time (providers.py `require_key` — this also fixes keys already stored, without re-pasting): surrounding whitespace/quotes and a leading "Bearer " are stripped; (b) `require_key` now checks the OpenRouter format up front — a key that doesn't start with `sk-or-v1-` is refused with a plain message ("it should start with 'sk-or-v1-'. Re-paste just the key in Settings, without the word 'Bearer' in front of it") instead of a doomed request and a cryptic 401. The Authorization header itself was already sent correctly (proven by a capture-server test and by the live "User not found." reply to a well-formed dummy key).

**Tested (33/33 unit + 12/12 real-server drive, full output in the build report):** real `genai.Client` built with timeout 12000; no 8s deadline left in any Gemini path; capture-server proof that OpenRouter and Groq requests carry `Authorization: Bearer <key>`; key cleaning round-trip through the real Fernet store (a saved "Bearer sk-or-v1-..." reads back bare); malformed OpenRouter keys fail before any HTTP request; live Gemini Test with a dummy key now returns "API key not valid" (not the deadline error); live OpenRouter Test with a well-formed dummy key returns "User not found."; chat-stream with dummy keys returns the friendly no-provider error, no crash. Honest limits: no live Gemini/OpenRouter call was made with a real key from this VM (no key here) — the Settings → Test buttons verify the saved keys against the live APIs after deploy; if the user's stored OpenRouter key is something other than a "Bearer "-prefixed key (e.g. a truncated paste), the Test will now say so plainly and he just re-pastes it.

---

## v36 — LinkedIn + career-portal applying, and Gmail login like Muse

**The design rule for this version (the user's own words): the app must NOT feel like a clone — it should work like Muse does.** Chat-first, plain language, no confusing setup screens. For everything new here, the user talks in chat and the app does the work and says plainly what happened or what it still needs from him — instead of dumping a complicated settings flow on him. Where a step needs him (CAPTCHA, verification, OTP), the app says so plainly in chat and waits. The home page stays chat-only like Muse's. Honest limit he was also told: Muse's own voice, its full memory here, Meta's models and live-call ability cannot be copied — but everything he actually uses (chat, Gmail, browser, saved logins, jobs, YouTube, English, voice, memory) should work the way Muse does it.

### LinkedIn + company career portals — applying in the app

- **His ask: "easy apply okate kadu companys carrers portal loki veli jobs apply cheyali" — not only Easy Apply, it must go into companies' career portals and apply too.** New tools `linkedin_find_jobs`, `linkedin_apply`, `portal_apply`, `apply_log` (Gemini tool path): "find LinkedIn jobs" searches LinkedIn for recent fraud / AML / KYC / financial-crime roles in the UK; "apply to this LinkedIn job link" runs the Easy Apply flow; "apply on this company portal link" opens the employer's own career portal and fills + submits the form, with generic handling for common ATS patterns (Workday, Greenhouse, Lever, Ashby, Workable, SmartRecruiters and others) and a clean stop when a portal needs something the agent cannot do. New modules: `linkedin_apply.py`, `portals_apply.py`, shared helpers in `apply_common.py`.
- **Same rules as Muse's applying — non-negotiable:** only roles posted within the last 48 hours, verified on the employer's own page (never an aggregator); the CV is tailored to each JD first, targeting an honest ATS estimate of 100, and skills are never invented; salary is **GBP 34,000** — stated as £34,000, or as the role's advertised maximum when that is below £34,000, never above the role's budget (the Allica Bank / Moneybox lesson); cover letters only to real HR contacts; UK roles only; casino / gambling employers are NEVER auto-submitted; nothing is ever claimed "submitted" without confirmation proof (confirmation page / email / reference); duplicate-risk roles are never resubmitted; CAPTCHA / verification links / email taps still need the user. Every application (submitted, blocked, needs_human, unconfirmed — with the reason) is logged per user for morning review (`apply_log` in chat, and the log view in Settings → Jobs).
- **No official LinkedIn API exists for applying** — this works through the app's real browser (Playwright, system libs present since v34) signed in with the LinkedIn login the user saved in their own Saved Logins vault (v33). The generic `fill` tool still never types passwords; the vault login is the one narrow exception, typed only into that site's own form by server code, never by the model, never logged.
- **LinkedIn restriction risk — start SLOW:** LinkedIn detects bots, and heavy auto-applying can temporarily restrict the account. So there is a daily cap (default **5/day**, changeable 1–20 in Settings → Jobs), human-like pauses (2–8s) between actions, and the flow stops plainly on any bot check or login wall — it is never worked around. Settings → **💼 Jobs** shows LinkedIn login status, the auto-apply ON/OFF toggle (default OFF per user, moved here from its old place), the daily cap, today's counts, and the recent-applications log.
- **Approvals are now one registry:** the gate approval set moved from `agent.py` into `auto_submit.py` (`approve_submission` / `is_approved`), and the browser itself re-checks the approval for this user on this site before any submit click — a stray auto-submit flag with no approval is refused twice over. New helpers there: `read_log_entries`, `already_applied`, `count_today_submissions`. The gate also accepts the new salary source `fixed_35000` (stated figure must really be £34,000) alongside `advertised`.
- **Browser gains what forms need:** new `links` (list page links), `select` (dropdowns, by label or selector) and `upload` (attach a file — only from the calling user's own data folder) actions, and `fill`/`select` now work by visible field label as well as CSS selector. `jobs.py` docstrings now state the GBP 34,000 rule instead of the old "always the advertised salary" wording.

### Gmail login like Muse — the simple sign-in

- **His ask: the v35 OAuth "Connect Google" flow is too complicated — he wants a simple login, the way Muse does it.** New Settings → **✉️ Gmail login** section: enter Gmail email + password once, tap **Save Gmail login**, then **Sign in now**. The app signs in to Gmail through its browser with those saved credentials and reads mail from that session (search, unread, OTP-finder for the 15-minute rule). Any verification / OTP step Google asks for is surfaced to him to complete himself — he said he will do the rest of the process himself.
- **Storage — same Fernet vault as v33 Saved Logins:** the Gmail login is stored as a vault login (site "Gmail"), encrypted per-user, with an eye toggle to view it and a Remove button. It is never logged, never shown in chat or activity, and password fields are never sent to the LLM. New module `gmail_browser.py` (storage + session check + browser-session search/OTP) and `browser_tools.gmail_sign_in` (Google's 2-step sign-in: email → Next → password → Next, using the vault credentials server-side only — the generic `fill` tool still refuses password fields).
- **Both Gmail ways live side by side:** Settings shows Connect Google (OAuth, v35) AND Gmail login (saved credentials, v36). The agent's Gmail tools (`get_otp`, `gmail_search`, `gmail_get_otp`) now try OAuth first — exact timestamps, so the 15-minute OTP rule is exact — and fall back to the browser session when OAuth is not connected. When neither is set up, the answer says so plainly and points to Settings.
- **Honest limits:** Google no longer accepts a plain password for Gmail API / IMAP access, so the browser login is the only route for saved credentials — there is no API shortcut. The browser route is best-effort for reading mail: Gmail's web page is JavaScript-heavy and its visible text is messy, so search results are parsed heuristically and the OTP finder returns the NEWEST code it can see — the 15-minute rule is best-effort there (the web page does not reliably show when a message arrived), so the user should check it arrived just now. Google may ask him to verify on first sign-in — that step is his, in his browser, and the app waits.

### Bug fix — Gmail showed Connected but chat said "Google-off" (found live 6 Dec 16:21)

- **Real cause (found by reading the code, not guessing):** Settings and the Gmail tools read the SAME tokens row in `users.db`, so there was no store mismatch. The break was in the chat path: the message ("Na Gmail lo recent unread mails chudu") correctly took the Gemini tool path, but Gemini was busy — and the overload fallback (`_provider_fallback`) silently dropped the tools and answered from the tool-less fast chain. That chain's prompt said "(Google not connected...)" as an example and carried no real status, so the model invented "I'm still stuck in the 'Google-off' zone" and pointed at Settings — while the tokens were fine all along.
- **Fix (three parts):** (1) every system prompt now carries one true line about this user's Google connection (`_google_status_line` — "Google: CONNECTED (email) — Gmail, Calendar, Drive ready. Never claim Google is off"), so no model can hallucinate it off; (2) when Gemini is busy before any tool ran, a Gmail question is answered straight from the Gmail tools server-side (`_gmail_tool_fallback` — real unread mails / OTP listed, no model needed for the data); (3) the router now also treats "mails", "unread" and "otp" as task words, so Gmail asks always take the tool path. Tested end-to-end (see the QA notes below): seeded tokens the same way the OAuth callback does, Gemini stubbed busy, chat lists real mails.

### Speed fix — answers in seconds, never "Gemini busy" with no reply (6 Dec 16:21)

- **Gemini timeout 30s → 8s on EVERY path including the tool path** (`_client` `http_options`): a stalled Gemini call now raises within 8 seconds and the caller falls back immediately, instead of the user waiting minutes and re-asking. The fast-provider chain already had 8s per-provider timeouts; the tool path was the gap.
- **Automatic fallback within the same request:** when Gemini is busy/times out, the next fast provider (Groq first) answers in the same reply — never a dead "busy" message that forces a re-ask. While switching, the reply shows a live status line ("Gemini busy ayyindi bro — Groq tho reply isthunna"), so the user sees it working. A Gmail question gets its real data from the tool-fallback above even while Gemini is busy.
- **Timing test (in the QA run):** a chat message with Gmail tools involved starts streaming a real answer in under 5 seconds with Gemini stubbed busy — the exact case that failed live.

### Visible Browser view — watch Pappu browse, like Muse shows its browser

- **New menu → 🌐 Browser screen:** while Pappu browses (a job portal, LinkedIn, Gmail login, any page), the user sees the live page it is on — the current URL, a screenshot that updates at every step (open / click / fill / select / upload), and a short line of what it is doing right now, plus the last few steps. The view polls every 2 seconds while open. In chat, Pappu says it is browsing and points at the Browser view.
- **How it works:** `browser_tools._record_step` runs after every browsing action (never breaking the action itself), saving `browser_live.png` in the calling user's own data dir and keeping the last 10 steps in memory. New endpoints `GET /api/browser/view` and `GET /api/browser/screenshot` (both session-gated, 401 without auth; the screenshot is this user's own file only).
- **Take over (v37):** the user can drive the same browser from the Browser view — tap the screenshot to click that point in the page, type into the focused field, go to any address, go back, stop. New endpoints `POST /api/browser/go|tap|type|back|stop` (all session-gated). When the browser lands on a login page for a site saved in Settings → Saved Logins, it signs in with that saved login by itself.
- **Honest limit:** it shows the page live via screenshots — one per step, not a video stream (light enough for the free server). The picture updates after each action, not continuously, and taps/typing have a short delay. It is a live picture of the page, not a pixel-perfect native browser, and some sites block headless/cloud browsers outright.

### Clown mode is OFF by default (v36)

- The home-screen clown toggle used to start as `clownOn = true` in the page, so a fresh load looked like clown mode was on. Now it starts `false`, and the server default was already OFF (a missing `clown_mode` key means OFF) — the app is normal Pappu unless the user taps the 🤡 button, and the toggle still works per user. Clown/roast stays ask-only, never during distress.

### Documents — make a note or PDF in the app

- **New `make_document` tool:** "make me a PDF of my interview answers" writes the note as Markdown + a plain PDF (pure standard library, A4, Helvetica, wrapped text, page numbers) in the user's own files folder. Simple readable documents, not designed layouts.

### Voice — spoken replies AND mic input, fixed for iPhone Safari (6 Dec 16:31)

- **The bug, diagnosed for real:** `/api/speak` used Edge TTS only (websocket to speech.platform.bing.com). From this server that websocket's TLS handshake is rejected (`SSL: WRONG_VERSION_NUMBER` through the egress proxy) — the same failure v23 saw on the laptop. Edge TTS is installed on Railway, it just cannot connect, so `/api/speak` returned 502 and the phone stayed silent. The frontend's only fallback was the browser's own voice, which on iOS Safari also misfires (an utterance spoken right after `cancel()` is dropped, and audio started outside a user tap is blocked).
- **Fix — a real fallback chain, server side (new `tts.py`):** Edge TTS first when it works (best voice), then **Google Translate TTS** (free, no key, plain HTTPS — verified working from this VM: HTTP 200, valid MP3), chunked to ≤190 chars per request. Only when both fail does `/api/speak` return 502 — and then the browser falls back to its own voice, and if that is missing too the app says so plainly in chat instead of staying silent. The voice follows the reply language (Neerja for English, Shruti for Telugu, Swara for Hindi, Pallavi for Tamil, ...).
- **Fix — iOS Safari quirks, frontend:** the voice toggle tap now unlocks the audio session (AudioContext resume + voice-list warm-up) so later replies can play; the browser-voice fallback waits 120ms after `cancel()` and resumes a paused engine before speaking; the voice is picked per language (Telugu / Hindi / Tamil voices when the reply is in that language). The toggle no longer refuses to turn on when `speechSynthesis` is missing — the server audio is the primary path now.
- **Mic input — the other half of the complaint (\"not taking my voice\"):** iOS Safari has no SpeechRecognition, so the mic button used to show a dead \"Voice not supported — try Chrome\" message. Now, when SpeechRecognition is missing, the mic records with **MediaRecorder** (supported on iOS Safari 14.3+) and posts the clip to new `POST /api/listen`, which transcribes it with **Groq Whisper** (free tier, the user's own saved Groq key — the same key chat uses) and puts the words in the chat box. No Groq key → a plain message saying to add the free key in Settings, never a silent failure. The audio is transcribed and dropped — never stored or logged. If a browser can do neither recognition nor recording, the mic button is greyed out with a plain note, so it is never a dead button. Microphone-permission problems get a plain message pointing at Safari's Website Settings.
- **Honest limits:** the phone test (tap mic → words captured; send a message → spoken reply plays) cannot be run from this VM — it needs a real iPhone Safari. What IS tested here: `/api/speak` returns valid MP3 audio (Edge and Google routes), `/api/listen` transcribes or fails cleanly with a plain message, and the frontend wiring (MediaRecorder path, iOS workarounds, disabled-mic state) is present and syntactically valid. The first real phone check is still the user's.

### Reply language — English first, match the speaker's language (6 Dec 16:31–16:32)

- **The rule:** English is the default reply language (text and voice). If anyone speaks to Pappu in their own language, Pappu replies in that language — Telugu, Hindi, Tamil, Spanish, any language. If the message is English, or its language is unclear, it replies in the Settings default. Users change the default in Settings → **Reply language** (English, Telugu, Hindi, Tamil, Kannada, Malayalam, Bengali, Marathi, Punjabi, Gujarati, Urdu, Spanish, French, German, Portuguese, Arabic, Russian, Chinese, Japanese, Korean, Turkish, Vietnamese, Indonesian).
- **How it works (new `language.py`):** script-first detection (Telugu / Devanagari / Tamil / Kannada / Malayalam / Bengali / Gujarati / Gurmukhi / Arabic / Cyrillic / CJK / Hangul ranges — the script with the most letters wins a mixed message), then small marker-word lists for Latin-script messages (Tanglish, Hinglish, Tamil in Latin letters, Spanish, French, German, Portuguese, Indonesian). \"bro\" is deliberately NOT a marker. Latin script with no markers is plain English. When detection cannot tell, it falls back to the default instead of guessing. The chosen language is injected into both system prompts (`_system_instruction` and `_fast_system_prompt` carry a \"Reply in X.\" line for the current message), and the spoken reply uses the voice for that language. The old fast-prompt line that forced a Tanglish tone is removed.
- **Tested:** Telugu script → Telugu reply; Hindi script → Hindi; English → English (default); Tanglish \"job apply cheyala\" → Telugu; Hinglish → Hindi; mixed Telugu-script-dominant → Telugu; Settings default Telugu + English message → Telugu; fresh account + English message → English.

### Two more bugs the test sweep caught (fixed in v36, not left for later)

- **Auto-submit OFF blocked the fill-and-stop path:** the gate refused every job when the user's auto-submit toggle was OFF, so the documented \"fills the form and stops for you to review\" path was unreachable — the flow died at the gate instead. Fix: `check_auto_submit` takes `require_auto_submit=False` for the LinkedIn/portal flows (every safety rule still applies — 48h, 100, salary, UK, no invented skills, no casino, no duplicates); only the toggle itself is not required there, and the submit click is still refused unless the toggle is ON (the browser re-checks the approval).
- **\"Just now\" postings were blocked:** `parse_posted_age_hours` returned None for \"just now\" / \"moments ago\", and None fails the 48-hour rule — so a role posted seconds ago was blocked. Fix: those read as 0 hours old.
- **The casino block missed Casumo:** the keyword list had \"casino\" but not \"casumo\" — so a Casumo careers page passed the check and the portal flow submitted it. Fix: \"casumo\" is now a keyword, and the list lives in one place (`apply_common.CASINO_KEYWORDS`, used by both the gate and the portal flow's pre-open check).
- **The bot-check detector missed a common phrasing:** it matched \"verify you are human\" but not \"verify you are a human being\" (the extra \"a\" broke the substring match), so a LinkedIn bot-check page sailed past the stop and into the gate. Fix: the detector now also matches \"verify you are a human\" and \"you are a human\".
- **`portals_apply` could not even be imported:** it imported `is_casino` from `apply_common`, which did not exist — an ImportError at import time, so the whole portal flow was dead (the earlier `py_compile` pass never caught it, because compiling does not resolve imports). Fix: `is_casino` now exists in `apply_common`, and the sweep now imports every v36 module and exercises every flow.

### Home page stays chat-only — no boxes (the main thing)

- The home page is still exactly what he asked for: avatar + name at the top, the conversation thread, the input box. No boxed dashboard, no cards/tiles, no Excel/automation look. Every v36 feature (Jobs, Browser view, Google connect, Gmail login, Learn English, Saved Logins) lives in chat and the menu/Settings — never as boxes on the home page.

## v35 — Connect Google: Gmail + Calendar + Drive, read-only

- **"Login my gmail" now actually works:** before v35, asking Pappu to log into Gmail got a generic how-to guide, because no Gmail connection existed at all. New `google_oauth.py` adds a real Google OAuth 2.0 web flow (stdlib + `requests` only — no google-api-python-client): Settings → **Google** → **Connect Google** signs the user in at Google once, and Pappu can then read their mail, show upcoming calendar events, and find Drive files. One button connects all three together.
- **Tools (Gemini tool path):** `gmail_search` (search the inbox — "check my mail", "any mail from LinkedIn?"), `gmail_get_otp` + the existing `get_otp` (latest OTP from the last 15 minutes, for finishing a job-site login — passwords are never handled), `calendar_list` (upcoming events: title, time, attendees), `drive_search` (find files by name: name / type / modified / link). All read-only.
- **Behaviour fix:** when the agent cannot do something because a connection is missing (Google not connected, no AI key saved), it now says plainly what is missing and points to Settings — it never writes a generic step-by-step how-to guide for the user to do it manually. (This is now in both system prompts and in every Google tool's error path.)
- **Security model — same as API keys:** tokens live per user in `data/users.db` (table `user_google_tokens`), access + refresh tokens encrypted at rest with Fernet from the same key source as `keys.py` (PAPPU_SECRET_KEY, or `data/secret.key`). Tokens are never logged, never returned by any endpoint, never shared between users. Access tokens refresh automatically when expired; a revoked grant deletes the stored row so the status honestly shows "not connected". Disconnect revokes the token at Google (best effort) and deletes the row. The OAuth state token is random, single-use, 10-minute, and tied to the signed-in user.
- **Setup it needs (server side):** env vars `PAPPU_GOOGLE_CLIENT_ID` + `PAPPU_GOOGLE_CLIENT_SECRET` (never in code or files), redirect URI exactly `https://pappu-agent-production.up.railway.app/api/gmail/callback`, and the Gmail API + Google Calendar API + Google Drive API enabled in the Google Cloud project. While the OAuth consent screen is in Testing, only Google accounts added as test users can connect. When the env vars are missing, the Connect button shows "Gmail setup is not finished on the server yet" instead of crashing.
- **Honest limit:** this covers Google services (Gmail, Calendar, Drive) — read-only for now; sending mail is a follow-up. Other apps need their own connector next (Telegram bot is planned later). WhatsApp / LinkedIn / Instagram personal accounts have no API, so they cannot be connected this way — and iOS does not let one app read another app's data. For a simpler Gmail sign-in, v36 adds the saved-credentials Gmail login (Settings → Gmail login), which signs in through the browser instead of OAuth.

## v34 — Pappu can open links + per-provider Test button

- **Links in chat now actually open:** pasting a link (e.g. the portfolio site) used to get "I can't actually click that link from here", because the only way to open a page was the Playwright browser — which fails on Railway (missing system libraries, `libatomic.so.1`). New `link_reader.py` fetches the page the light way (one plain HTTP request, browser-like User-Agent, stdlib HTML-to-text extractor — no new heavy dependency) and returns its title + readable text. Every chat path (fast chain, Gemini tool stream, reasoning, code) now fetches links in the message before answering, so Pappu can summarise / review / answer about the page. Failures come back as a short plain note ("page does not exist (404)", "site blocked the request (403)", "took too long") instead of a crash, and the model never invents what is on a page it could not open.
- **New `read_link` tool (Gemini tool path):** the model can fetch a link on demand. The light reader is tried first; when the page looks JavaScript-rendered (almost no readable text) or the light read fails, it falls back to the real Playwright browser (`browse open`). Private / local addresses are refused, only public http(s) pages are read, and downloads are capped (~2 MB, ~10k chars of text).
- **Cloud Playwright fixed properly too:** new `nixpacks.toml` declares the Chromium system libraries for Railway (including `libatomic1`, `libnss3` and the rest), and the build installs the Chromium browser itself. The install step is non-fatal on purpose — if it ever fails, the deploy still succeeds and the link reader keeps working. Start command stays `python web.py`. Laptop behaviour is unchanged.
- **Test button next to every saved key in Settings:** tap **Test** and Pappu sends one tiny "hi" through ONLY that provider (`POST /api/keys/test`, session-gated — 401 without a sign-in) and shows ✅ working (with the start of the reply) or ❌ + the short reason (key rejected / rate limit / model gone). This is how the user can check the NVIDIA key himself — it was saved but never used in a live chat before. A successful test also clears that provider's failure cooldown, so chat uses it again right away. The key is never returned or logged by the test.

## v33 — Saved Logins: a password vault in Pappu

- **New "Saved Logins" section in Settings (and the same vault in the 🔐 Password Wallet screen):** save a website login once — site, username, password — and see that it is saved. A saved password shows as ••••••••; tap the 👁️ next to a login to see it (tap again to hide), and delete any login with one tap. Saving the same site + username again updates the password instead of duplicating it.
- **Security model — same as API keys:** logins live per user in `data/users.db` (table `user_logins`), site in plaintext (it is only an identifier), username and password encrypted at rest with Fernet from the same key source as `keys.py` (PAPPU_SECRET_KEY, or `data/secret.key`). Passwords are never stored in plaintext, never returned in full except by the owner-only reveal endpoint (`GET /api/logins/reveal?id=…`, session-authenticated, that user's own login only), never logged, and never shared between users — the Admin view sees nothing about them. Endpoints return 401 without a session and fail closed (503) when encryption is unavailable, instead of storing plaintext.
- **The old wallet was plaintext — it is fixed:** the Password Wallet used to store passwords in plain text in the user's `logins.json` and show them in full. In v33 the wallet reads and writes the same encrypted store, and any logins saved the old way are moved into it once (then the plaintext copies are wiped from `logins.json`; the PIN lock stays). One vault, one source of truth.
- **Honest limit:** this version stores and reveals logins; it does not yet fill them into websites. Auto-fill / auto-login waits for the v31 in-app browser work — the browser that will fill a saved login only on the site it belongs to.

## v32 — Learn English: free English teacher in Pappu

- **New "Learn English" screen (menu → 📖 Learn English):** a free English teacher for speakers of ANY language. Pick your language (Telugu by default, or type any language) and Pappu teaches English from it — one short lesson a day (a word, its meaning in your language, examples, a speaking tip, something to say aloud) plus a practice box that corrects your sentences.
- **Free, same providers as chat:** lessons and corrections run on the free provider chain (Groq/Gemini), so no extra cost. When no provider can answer, a built-in starter lesson is shown instead of an error, so learning never blocks on keys.
- **Streaks:** completing a lesson grows a daily streak (consecutive days only — a gap resets it to 1). Language, streak and lessons done are stored per user and survive redeploys.
- **Honest limits:** lessons and corrections are only as good as the free models; the teacher cannot hear your voice — say the practice sentence aloud yourself, or type it to be checked.

## v30.5 — keys: saved state in the field + eye to view the key

- **A saved key now shows in its own field:** the placeholder of each key field shows ✅ saved ••••last4 when a key is stored, so a saved key never looks lost. Empty fields still mean no key.
- **👁️ eye toggle on every key field:** tap the eye to see the full saved key in the field (tap again to hide it). The key is fetched only for the signed-in owner, lives only in that page, and is never sent anywhere else or shown to anyone else — the Admin view still sees only the masked last-4.
- **Failed saves keep your pasted keys** (v30.4) and a successful save resets all eye toggles to hidden.

## v30.4 — keys: saved keys stay visible, errors name the real cause

- **Settings no longer eats your keys:** after tapping Save keys, the fields used to clear whether the save worked or not, so a saved key looked exactly like a lost one. Now the fields only clear after the server confirms the save — on a failed save the pasted keys stay in the fields so they can be checked and retried. The status line under the button shows ✅ saved (with the masked key) or ❌ not set per provider, and a note explains the fields clear for safety after a successful save.
- **The "no provider" error now names the real cause:** the chat used to blame free-tier limits for every failure, even when the saved key was simply rejected. The provider chain now keeps the last failure's reason: a rejected key (401/403, bad key) says so plainly and tells the user to re-check the key in Settings (copy-paste from the laptop, don't type it, right field); a real rate limit still says to wait and retry. Only the classification is shown — never the raw error, so no key material can leak into a reply.

## v30.3 — password reset (forgot password)

- **"Forgot password?" on the sign-in page:** the app had no way back when a password was forgotten. Now the sign-in page has a reset form (email + new password + reset key).
- **Reset key = the server's PAPPU_SECRET_KEY** (Railway dashboard → service → Variables → reveal it). There is no email sending on this server, so the secret is the recovery credential. Keep it private: anyone with it can reset any user's password. A wrong key gets a plain "Wrong reset key" error.
- **Reset kills all sessions:** after a reset, every device must sign in again with the new password. New passwords must be 8+ characters, same as signup.

## v30.2 — fast fix: no more 5-minute hangs

- **Gemini calls now time out after 30s** (`http_options` on the SDK client): a stalled stream used to hang the chat forever — on Railway a tool-call round stalled with no timeout anywhere, so the reply never arrived. A timeout now raises within 30s and the chat falls back to the fast provider chain (Groq) instead, so the user still gets a reply.
- **Timeouts count as overload** (`_is_overload`): a timed-out Gemini call triggers the same Groq fallback as a 503.
- **Streaming is no longer buffered by proxies** (`X-Accel-Buffering: no` on `/api/chat-stream`): words reach the phone as they arrive.

## v30 — auto-submit, websites, code, deploy, video plans

- **Auto-submit (per-user, default OFF):** each user enables it
  themselves in Settings (`permissions.auto_submit` in their own
  `profile.json`); the blank template has no auto-submit key, which
  means OFF. Conditions, all required: auto-submit ON for that user;
  role verified posted within 48 hours on the employer's own page;
  honest fit estimate 100; salary = the role's advertised salary and
  stated; UK location; no invented skills; cover letter (if any) only
  to a verified real HR contact; no duplicate risk; no human step
  needed. Blocks that always stay: casino / gambling employers
  (Torrero, Betty, Grosvenor, casino, gambling, bingo, slots,
  sportsbook, poker), duplicates, CAPTCHA / verification links /
  email taps, and any send / pay / checkout / purchase / post /
  publish click (auto-submit covers job-application submit/apply
  clicks only). The gate is `auto_submit.check_auto_submit`; the
  agent records an approval per (user, URL) and the browser only
  honours a submit click with that approval. Every attempt is logged
  per user in `auto_submit_log.jsonl` (`submitted` / `blocked` /
  `unconfirmed` / `needs_human` with confirmation proof), and the log
  is included in the per-user backup. Verified by the v30 smoke tests
  (210 checks, including per-user isolation).
- **Websites / code / deploy:** `website.py` — `build_website`,
  `write_code`, `deploy_site`, `plan_video`, `list_sites`. All files
  stay inside the calling user's own data dir; `write_code` refuses
  anything outside it. Deploy only prepares (config + steps) unless
  the user said so for that exact site.
- **Videos:** planned by the agent, clips generated in Muse — see
  section 8 above.
- **Apps:** `apps.py` — `build_app`, `prepare_apk`, `deploy_app`,
  `list_apps`. Web apps in the calling user's own `apps/` dir, stdlib
  backend (no Flask dependency), TWA APK prep once deployed on a
  public HTTPS URL. Native Android/iOS compiling is NOT included —
  see section 9.
- **Own intelligence:** `experience.py` — per-user experience log
  (outcomes only, secrets scrubbed, tail-read), provider routing
  that learns from it, `nee experience enti?` summary. NOT training
  its own model — see section 10.
- **Owner admin view:** `admin.py` + `activity.py` — per-user provider
  status (connected, working/failing/not-used-yet, masked last-4,
  calls/errors) and activity (signup, last active, chats, per-feature
  usage + errors). Owner-only via `PAPPU_OWNER_EMAIL`, disabled when
  unset. NO key values anywhere, NO message contents — see section 11.
- **Honest limits that stay:** the agent never claims "submitted"
  without confirmation proof; it never handles passwords or OTPs
  beyond reading an OTP from Gmail when the user granted it; free-tier
  AI limits still apply; browser control works on the laptop, not on
  the headless cloud copy.

---

## Your keys, your account — how it works

Pappu's brain is an AI model from one of 8 FREE providers — Gemini,
Groq, OpenRouter, NVIDIA NIM, Mistral, SambaNova, Hugging Face and
Cloudflare Workers AI. All free, no card needed anywhere. You bring
your own free key(s) — the app never shares one key between users.

1. **Sign up** with your email and a password.
2. Open **Settings** and paste your own free API key(s) — any ONE key
   is enough to chat; more keys mean faster answers and automatic
   fallback when one provider is busy:

   | Provider | Free limit | Get a key |
   |---|---|---|
   | Gemini (Google AI Studio) | Free tier; limits shown in AI Studio | https://aistudio.google.com |
   | Groq | 30 req/min, 1,000 req/day, 200K tokens/day | https://console.groq.com/keys |
   | OpenRouter | 20 req/min, 50 req/day (1,000/day after $10 credits bought once) | https://openrouter.ai/keys |
   | NVIDIA NIM | Free, rate-limited | https://build.nvidia.com |
   | Mistral | Free mode / trial credits | https://console.mistral.ai/api-keys |
   | SambaNova | 20 req/min, 20 req/day, 200K tokens/day | https://cloud.sambanova.ai/apis |
   | Hugging Face | $0.10/month — nearly useless, testing only | https://huggingface.co/settings/tokens |
   | Cloudflare Workers AI | 10,000 Neurons/day | https://dash.cloudflare.com (API token + account ID) |

3. That's it — chat away. The agent routes each message to the best
   free model for that job (see below) and falls back automatically
   if one is overloaded or rate-limited.

**How the agent routes (task-aware):**

| Message | Goes to |
|---|---|
| Short simple chat | Groq 20b (fastest), then the chain |
| Telugu / Tanglish / long messages | Gemini (best understanding) |
| Long complex / reasoning question | DeepSeek R1 (OpenRouter/NVIDIA) → Qwen3-32B (Groq) → Gemini 2.5 Pro (hardest) |
| Code question | Codestral (Mistral) → Llama 3.3 70B (NVIDIA) → gpt-oss-120b (Groq) → DeepSeek R1 |
| Job / Gmail / file tasks (needs tools) | Gemini tool path |
| Very long pasted text | Gemini (1M context) |
| Photo / screenshot | Gemini (vision) |

**How your keys are protected:**
- Keys are **encrypted at rest** on the server and are **never shown in
  full** again after you save them.
- Your keys are **never shared with other users** and are **never sold**.
- Your keys are sent to the provider you chose **only** when you chat
  — that is how the AI answers you. See [PRIVACY_POLICY.md](PRIVACY_POLICY.md).

**Honest limits:** speed CAN beat Muse on short chat — Groq's first
token is normally under a second. Raw reasoning cannot match a
frontier model: these are free-tier models. The win is routing +
tools + memory (every reply recalls your last 500 chats + what you
taught it). Free tiers change often — the limits above are from
Nov–Dec 2026; your console is the final word. Hugging Face's free
credit is nearly useless; OpenRouter's free roster changes.

If you add no key, the agent still starts in a limited offline mode:
reply drafts, to-dos and saved content work — only AI chat needs a key.

---

## Host it free on Render (for the person running the service)

This is the hosting setup. **End users do not need to do any of this**
— they just sign up on the hosted link.

### Step 1 — Put the code on GitHub (free)
1. Create a free GitHub account at https://github.com (if you don't
   have one).
2. Create a **new public or private repository** and upload this folder
   into it.
3. **Never commit secrets:** `.env`, `token.json`, `credentials.json`
   and any real API key must never go into the repo. (`.gitignore`
   already excludes them — check it before pushing.)

### Step 2 — Create a free Render web service
1. Create a free Render account at https://render.com (email only, no
   card).
2. **New → Web Service** → connect your GitHub repo.
3. Render picks up `render.yaml` automatically: Python, build command
   `pip install -r requirements.txt`, start command `python web.py`.

### Step 3 — Set the secret key
In the Render dashboard, open your service → **Environment** and add:

| Variable | Value |
|---|---|
| `PAPPU_SECRET_KEY` | A long random string you generate yourself (see below) |

Generate one with this command (any computer with Python):

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

Paste the output as the value of `PAPPU_SECRET_KEY`. **Never share it
and never commit it to GitHub.** It signs user sessions and encrypts
per-user API keys — if it leaks, generate a new one (note: changing it
invalidates existing sessions and stored keys, so users would need to
re-enter their keys).

> **Do NOT set `GEMINI_API_KEY` / `GROQ_API_KEY` (or any provider key)
> as server environment variables in this multi-user version.** In the
> single-user build those were the owner's keys. In the multi-user
> build every user pastes their own keys in Settings — there is no
> shared server key.

### Step 4 — Deploy and open it
1. Click **Deploy** (or **Manual Deploy → Deploy latest commit**).
2. When it is live, open your public link:
   `https://<your-service-name>.onrender.com`
3. Open it on your phone → **Add to Home screen** for an app-like icon.

### Free-tier limits (Render free plan — honest, read this)
- **Sleeps after 15 minutes idle:** with no traffic the service sleeps
  and takes **~1 minute to wake** when someone opens it. That first
  load is slow; after that it is normal.
- **Disk can reset on restart:** files on the service disk (per-user
  data, uploads) can be lost when Render restarts or redeploys the
  service. **Back up / export your data regularly** — see below. A
  persistent disk or an external database is a paid upgrade for later.
- **Voice mode does not work on the cloud copy:** the microphone and
  speaker voice need a real laptop. On the hosted copy, chat is text
  only (the browser can still read replies aloud if the device
  supports it).
- **Browser control does not work on the cloud copy:** the agent's
  browser tool (open sites, fill forms, click) needs a headed browser
  session on a real computer. It is laptop-only.
- **Gmail OTP reading is laptop-only** until the Gmail connection is
  set up per user; it is not part of the hosted service.
- **Memory unlimited, RAM stays lean:** each user's chat history is
  stored forever (`memory.jsonl`, never deleted — storage is
  unlimited, it is just a file on disk). Each reply recalls from the
  **last 500** exchanges (was 150), still read from the tail of the
  file, so the cost stays flat no matter how big the log grows — the
  whole file is never loaded into RAM on any route. **RAM itself
  cannot be made unlimited by software** — it is the hardware of
  whatever machine runs the service. The agent is built to stay light
  inside it: tail reads in small blocks, streaming counts, no
  unbounded in-memory caches, browser closed between users. More RAM
  does NOT make replies faster — speed comes from the API servers
  (Groq/Gemini); RAM only runs the app. On the Render free plan you
  get **512 MB** of RAM, which is enough for the agent (~200 MB for
  chat + tools); more RAM needs a paid plan. (An Oracle Cloud Always
  Free VM offers up to 24 GB free, but it needs card verification and
  a harder setup.)

### Back up your data
- Each user can export their own data (chats, memory, learnings, goals,
  uploads) as a .zip from the app — do this regularly, because of the
  free-tier disk reset above.
- The person running the service should also keep a copy of the
  deployed code and configuration in GitHub (never the secrets).

---

## Run it locally (optional, for development)

```bash
git clone <your-repo-url>
cd pappu-multiuser
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # then edit .env and set PAPPU_SECRET_KEY
python web.py                    # then open http://localhost:8000
```

`.env.example` shows the variables the server needs. Never commit a
real `.env`.

---

## What is NOT included

Be plain about this — none of the following has been done:

- **No Google Play upload is planned.** The app is shared directly
  with friends instead: a web link, or an APK to sideload — see
  [APK_BUILD.md](APK_BUILD.md). No Play account, no $25 fee.
- **No paid hosting, paid AI plan or paid service** is part of this
  project. Everything here is free-tier only.

---

## Honest limits — read before relying on it
- **Calls:** own voice only. It cannot speak as you, cannot join a call
  by itself, and cannot impersonate your voice on a live call.
- **No passwords / OTPs:** it never stores, asks for, or types your
  passwords or one-time codes. Anything needing your sign-in needs you
  to log in yourself first.
- **No auto-submit unless you turn it on:** job applications are
  prepared and can be filled in the browser (laptop only); the Submit
  click happens only when you explicitly told it to do that exact
  click — or, with the per-user auto-submit toggle ON in Settings,
  when the job passes every auto-submit check (see section 3). Send /
  pay / checkout / purchase / post / publish clicks always need your
  explicit go-ahead. It never claims "submitted" without confirmation.
- **No video rendering:** it plans videos (script, scenes, lyrics,
  SEO); the clips are generated in Muse, not by this agent — see
  section 8.
- **Free-tier limits:** all 8 free AI providers have per-minute /
  per-day caps (see the provider table above); web search is
  best-effort and results should be checked on the employer's own page.
- **It can be wrong:** job-fit scores are estimates, not employer ATS
  scores; always verify dates, salaries and visa rules on GOV.UK or the
  employer's page.
- **Free hosting limits:** see "Free-tier limits" above — idle sleep,
  ~1 min wake, disk can reset, no voice and no browser control on the
  cloud copy.

## Privacy and sharing documents
- [PRIVACY_POLICY.md](PRIVACY_POLICY.md) — what data is collected and
  why, in plain language.
- [APK_BUILD.md](APK_BUILD.md) — exact steps to build the Android APK
  (Bubblewrap / Trusted Web Activity) for friends to sideload.
- [build-apk.bat](build-apk.bat) — ready-to-run Windows build script
  (needs the deployed URL first).
- [assetlinks.json](assetlinks.json) — template for the Digital Asset
  Links file (placeholders — must be filled with the real APK signing
  fingerprint after the first build).

## Files
| File | What it is |
|---|---|
| `web.py` | Web UI + multi-user accounts and per-user data (http://localhost:8000) |
| `agent.py` | AI client + function-calling tool loop (Gemini / Groq) |
| `cli.py` | Terminal chat + commands (single-user / local use) |
| `tools.py` | Web search, job search, honest scoring, memory, to-dos |
| `jobs.py` | Job-apply helper: find, score, tailor CV, prepare pack (salary GBP 34,000, or the advertised maximum when lower) |
| `auto_submit.py` | Auto-submit gate + per-user log (v30): conditions, casino block, per-user toggle state; approvals registry + log reading (v36) |
| `apply_common.py` | Shared applying helpers (v36): salary parsing, ATS detection, posted-age, daily cap, CV file, form filler, confirmation finder |
| `linkedin_apply.py` | LinkedIn job search + Easy Apply flow (v36) |
| `portals_apply.py` | Company career-portal applying (v36): Workday / Greenhouse / Lever / Ashby / Workable / SmartRecruiters |
| `gmail_browser.py` | Gmail login like Muse (v36): saved-credentials storage, browser sign-in, browser-session search + OTP |
| `documents.py` | Documents (v36): make a note as Markdown + plain PDF (stdlib only) in the user's own files folder |
| `google_oauth.py` | Google OAuth connect (v35): Gmail + Calendar + Drive, read-only, encrypted per-user tokens |
| `website.py` | Website builder + code writer + deploy prep + video planner (v30), per-user |
| `apps.py` | App builder + TWA APK prep + deploy prep (v30), per-user, stdlib backend |
| `experience.py` | Experience learning (v30): per-user outcome log, routing that learns, summary |
| `admin.py` | Owner admin view (v30): per-user provider status + activity, owner-only, no key values |
| `activity.py` | Per-user activity log (v30): counts + timestamps only, daily rollups |
| `replies.py` | Message-reply drafts (WhatsApp / LinkedIn / Gmail / Telegram) |
| `youtube.py` | YouTube video packages (scripts, prompts, SEO) — planning only, no rendering |
| `browser_tools.py` | Browser control (Playwright + Chromium) — laptop only, with guardrails (no passwords through the generic fill tool, auto-submit only for an approved job-application submit/apply click, no captcha tricks); new actions links / select / upload, label-aware fill, vault login + Gmail sign-in (v36); auto sign-in on login pages for saved sites + shared login-form filler + live page/viewport access (v37) |
| `live_browser.py` | Live in-app browser takeover (v37): tap the screenshot to click, type into the focused field, go to an address, back, stop — all session-gated, per-user, passwords never typed (password fields refused) |
| `voice.py` / `voice_chat.py` | Free Edge neural voice (own voice only, no cloning) + voice mode — laptop only |
| `gmail_tools.py` / `gmail_setup.py` | Optional Gmail read + draft (OAuth) — laptop only |
| `memory.py` | Per-user memory storage |
| `tasks.py` | Autonomous multi-step loop: classify → plan → do the work → approval gate (drafts only, never sends) |
| `profile.json` | Default profile template — each user gets their own settings in the app |
| `requirements.txt` | Python dependencies |
| `render.yaml` | Render free-tier web service definition |
| `.env.example` | Server environment variables (placeholders only — never real secrets) |
| `PRIVACY_POLICY.md` | Draft privacy policy |
| `APK_BUILD.md` | Exact steps to build the sideload APK for friends |
| `build-apk.bat` | Windows script: Bubblewrap init → keystore → signed APK |
| `assetlinks.json` | Digital Asset Links template (placeholders) |

## Cost
$0 / ₹0. No paid API, no card, no subscription, no ads, no Play Store
fee. Any paid model or paid video renderer a user chooses separately
later is their own choice — this project never needs them.
