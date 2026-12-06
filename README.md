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

> **Status (v30):** the multi-user backend (accounts, per-user keys for
> all 8 providers, per-user data) is built and smoke-tested, with
> task-aware routing (reasoning/code/fast/understanding) and fallback
> between providers. **Best free defaults: Groq 20b for speed, Gemini
> 2.5 Pro for smarts** (see below). **New in v30:** per-user auto-submit
> for job applications (OFF by default, each user enables it in
> Settings), a website builder + code writer + deploy prep, and a
> video planner. Videos are planned by the agent but the clips are
> generated in Muse (see "Honest limits"). This README describes the
> design and how to share it: deploy it free on Render and share the
> link with friends, or build an APK to sideload — see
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
  is known, and screening answers. The salary stated is always the
  role's **advertised** salary (top of the range when a range is
  given) — never a fixed expectation figure.
- **Auto-submit (v30, per-user, OFF by default):** turn on "Auto-submit
  job applications" in Settings and Pappu can click submit on an
  application by itself — only for jobs that pass every check (posted
  within 48 hours, honest fit 100, advertised salary stated, UK role,
  no invented skills, cover letter only to a verified real HR contact,
  no duplicate risk, no human step needed). Casino / gambling roles
  always need your own decision, duplicates are never resubmitted,
  and CAPTCHA / verification links still need you. Every auto-submit
  is logged (per user, `auto_submit_log.jsonl`) for your review, and
  a submission is only ever claimed with confirmation proof. Your
  toggle is yours alone — one user's setting never affects another
  user, and it is never inherited from anyone else.
- Rules baked in: only roles posted in the last 48 hours; never invent
  qualifications, experience or skills you do not have.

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

## v35 — Connect Google: Gmail + Calendar + Drive, read-only

- **"Login my gmail" now actually works:** before v35, asking Pappu to log into Gmail got a generic how-to guide, because no Gmail connection existed at all. New `google_oauth.py` adds a real Google OAuth 2.0 web flow (stdlib + `requests` only — no google-api-python-client): Settings → **Google** → **Connect Google** signs the user in at Google once, and Pappu can then read their mail, show upcoming calendar events, and find Drive files. One button connects all three together.
- **Tools (Gemini tool path):** `gmail_search` (search the inbox — "check my mail", "any mail from LinkedIn?"), `gmail_get_otp` + the existing `get_otp` (latest OTP from the last 15 minutes, for finishing a job-site login — passwords are never handled), `calendar_list` (upcoming events: title, time, attendees), `drive_search` (find files by name: name / type / modified / link). All read-only.
- **Behaviour fix:** when the agent cannot do something because a connection is missing (Google not connected, no AI key saved), it now says plainly what is missing and points to Settings — it never writes a generic step-by-step how-to guide for the user to do it manually. (This is now in both system prompts and in every Google tool's error path.)
- **Security model — same as API keys:** tokens live per user in `data/users.db` (table `user_google_tokens`), access + refresh tokens encrypted at rest with Fernet from the same key source as `keys.py` (PAPPU_SECRET_KEY, or `data/secret.key`). Tokens are never logged, never returned by any endpoint, never shared between users. Access tokens refresh automatically when expired; a revoked grant deletes the stored row so the status honestly shows "not connected". Disconnect revokes the token at Google (best effort) and deletes the row. The OAuth state token is random, single-use, 10-minute, and tied to the signed-in user.
- **Setup it needs (server side):** env vars `PAPPU_GOOGLE_CLIENT_ID` + `PAPPU_GOOGLE_CLIENT_SECRET` (never in code or files), redirect URI exactly `https://pappu-agent-production.up.railway.app/api/gmail/callback`, and the Gmail API + Google Calendar API + Google Drive API enabled in the Google Cloud project. While the OAuth consent screen is in Testing, only Google accounts added as test users can connect. When the env vars are missing, the Connect button shows "Gmail setup is not finished on the server yet" instead of crashing.
- **Honest limit:** this covers Google services (Gmail, Calendar, Drive) — read-only for now; sending mail is a follow-up. Other apps need their own connector next (Telegram bot is planned as v36). WhatsApp / LinkedIn / Instagram personal accounts have no API, so they cannot be connected this way — and iOS does not let one app read another app's data.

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
| `jobs.py` | Job-apply helper: find, score, tailor CV, prepare pack (advertised salary, never a fixed figure) |
| `auto_submit.py` | Auto-submit gate + per-user log (v30): conditions, casino block, per-user toggle state |
| `website.py` | Website builder + code writer + deploy prep + video planner (v30), per-user |
| `apps.py` | App builder + TWA APK prep + deploy prep (v30), per-user, stdlib backend |
| `experience.py` | Experience learning (v30): per-user outcome log, routing that learns, summary |
| `admin.py` | Owner admin view (v30): per-user provider status + activity, owner-only, no key values |
| `activity.py` | Per-user activity log (v30): counts + timestamps only, daily rollups |
| `replies.py` | Message-reply drafts (WhatsApp / LinkedIn / Gmail / Telegram) |
| `youtube.py` | YouTube video packages (scripts, prompts, SEO) — planning only, no rendering |
| `browser_tools.py` | Browser control (Playwright + Chromium) — laptop only, with guardrails (no passwords, auto-submit only for an approved job-application submit/apply click, no captcha tricks) |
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
