"""Website builder + code writer + deploy prep + video planning
(multi-user, v30).

Per-user, by design: every file this module writes lives inside the
CALLING user's own data dir (data/users/<user_id>/). Nothing is ever
written to another user's dir or to the shared app folder.
write_code refuses any path outside the caller's own data dir.

- build_website: a complete static website (index.html, styles.css,
  app.js, mobile-friendly) from a plain-language description, saved
  under data/users/<user_id>/sites/<name>/. With an LLM callable it
  drafts the site's content from the description; without one (or
  when the model call fails) a built-in template is used, so the
  function always returns a complete site.
- write_code: write / edit a code file by path, inside the caller's
  own data dir only.
- deploy_site: PREPARES deployment (render.yaml + DEPLOY_STEPS.md
  with exact free-tier steps for Render / GitHub Pages). It only
  ever pushes to a repo when the user said so for THAT exact site
  (go_ahead=True + repo URL) and git is available — otherwise it
  prepares and stops. The agent must show the user the site (file
  list / preview) before deploying, and deploy only on their go-ahead.
- plan_video: a complete shoot-ready video plan (script, scenes,
  lyrics, SEO title/description/tags) from an idea. HONEST LIMIT:
  this PLANS the video — it does NOT generate video clips. The agent
  has no video-generation API; clips are generated in Muse (here)
  from the plan, and the final video is assembled there.

Use (all ctx-aware):
  build_website(description, name, ctx=None, llm_text=None)
  write_code(path, content, ctx=None)
  deploy_site(name, ctx=None, go_ahead=False, repo="")
  plan_video(idea, ctx=None, llm_text=None, duration_s=60)
  list_sites(ctx=None)
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

from tools import app_dir

_SITES_DIR = "sites"


# ------------------------------------------------------------------ paths
def _user_root(ctx=None) -> Path:
    """The caller's own data dir (per-user), or the legacy app dir
    for CLI-only use. Every write in this module stays under it."""
    if ctx is not None:
        return Path(ctx.data_dir)
    return app_dir()


def _safe_name(name: str) -> str:
    """Slug for a site/folder name: letters, digits, dash, underscore.
    Rejects empty names and anything that could escape the sites dir."""
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", (name or "").strip().lower())
    slug = slug.strip("-") or "site"
    return slug[:60]


def _resolve_inside(root: Path, rel: str) -> Path | None:
    """Resolve `rel` under `root`; return None when it would escape
    (absolute path, '..', or a path into another user's folder)."""
    if not rel or not isinstance(rel, str):
        return None
    p = Path(rel)
    if p.is_absolute():
        return None
    try:
        resolved = (root / p).resolve()
        resolved.relative_to(root.resolve())
    except (ValueError, RuntimeError):
        return None
    return resolved


def _title_from(description: str) -> str:
    """A short page title from the description: first sentence, or
    the first few words, title-cased and trimmed."""
    text = re.sub(r"\s+", " ", (description or "").strip())
    if not text:
        return "My Website"
    first = re.split(r"[.!?\n]", text)[0].strip()
    words = first.split()
    title = " ".join(words[:8])
    # Strip a leading "a / an / the / build / make / create" style verb.
    title = re.sub(r"^(a|an|the|build|make|create|i want|i need)\s+",
                   "", title, flags=re.I)
    title = title.strip().capitalize()
    return title or "My Website"


# ------------------------------------------------------------ site template
def _template_site(title: str, description: str) -> dict:
    """Complete small site from the built-in template (no LLM needed).
    Returns {filename: content} for index.html, styles.css, app.js."""
    desc = (description or "").strip() or title
    first_para = re.split(r"[.!?\n]", desc)[0].strip() or title
    index = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<meta name="description" content="{first_para[:150]}">
<link rel="stylesheet" href="styles.css">
</head>
<body>
<header class="site-header">
  <h1>{title}</h1>
  <p class="tagline">{first_para}</p>
  <nav><a href="#about">About</a><a href="#features">What I do</a><a href="#contact">Contact</a></nav>
</header>
<main>
  <section id="about">
    <h2>About</h2>
    <p>{desc}</p>
  </section>
  <section id="features">
    <h2>What I do</h2>
    <ul>
      <li>Built from your description — edit index.html to make it yours.</li>
      <li>Mobile-friendly: it looks right on a phone and on a laptop.</li>
      <li>Fast and free to host: plain HTML, CSS and JavaScript.</li>
    </ul>
  </section>
  <section id="contact">
    <h2>Contact</h2>
    <p>Want to work together? Send a message:</p>
    <form id="contactForm">
      <input type="text" id="name" placeholder="Your name" required>
      <input type="email" id="email" placeholder="Your email" required>
      <textarea id="message" placeholder="Your message" rows="4" required></textarea>
      <button type="submit">Send</button>
    </form>
    <p id="formNote" class="note"></p>
  </section>
</main>
<footer><p>&copy; {title} — built with Pappu.</p></footer>
<script src="app.js"></script>
</body>
</html>
"""
    css = """/* Mobile-friendly styles for the site. */
* { box-sizing: border-box; }
body { margin: 0; font-family: system-ui, -apple-system, "Segoe UI", sans-serif; color: #1f2937; background: #f8fafc; line-height: 1.6; }
.site-header { background: #0f172a; color: #f8fafc; padding: 2.5rem 1rem; text-align: center; }
.site-header h1 { margin: 0 0 .5rem; font-size: 2rem; }
.tagline { margin: 0 0 1rem; color: #cbd5e1; }
nav a { color: #7dd3fc; margin: 0 .6rem; text-decoration: none; }
nav a:hover { text-decoration: underline; }
main { max-width: 720px; margin: 0 auto; padding: 1rem; }
section { background: #fff; border-radius: 12px; padding: 1.25rem 1.5rem; margin: 1rem 0; box-shadow: 0 1px 4px rgba(0,0,0,.08); }
h2 { margin-top: 0; }
input, textarea { width: 100%; padding: .6rem; margin: .35rem 0; border: 1px solid #cbd5e1; border-radius: 8px; font: inherit; }
button { background: #0284c7; color: #fff; border: 0; border-radius: 8px; padding: .7rem 1.4rem; font: inherit; cursor: pointer; }
button:hover { background: #0369a1; }
.note { color: #059669; }
footer { text-align: center; color: #64748b; padding: 1.5rem 1rem 2rem; font-size: .9rem; }
@media (max-width: 600px) { .site-header h1 { font-size: 1.5rem; } section { padding: 1rem; } }
"""
    js = """// Contact form: no server yet — it confirms locally and keeps the
// message in the browser. Wire it to a form service when you deploy.
document.getElementById('contactForm').addEventListener('submit', function (e) {
  e.preventDefault();
  var name = document.getElementById('name').value.trim();
  document.getElementById('formNote').textContent =
    'Thanks ' + (name || 'friend') + '! Your message is noted — hook this form up to a form service to receive it by email.';
  e.target.reset();
});
"""
    return {"index.html": index, "styles.css": css, "app.js": js}


def _llm_site_files(description: str, llm_text) -> dict | None:
    """Ask the model for the three site files as JSON. Returns None on
    any failure (caller falls back to the template)."""
    prompt = (
        "Build a complete small static website from this description:\n"
        f"{description}\n\n"
        "Reply with ONLY a JSON object (no markdown, no explanation) "
        "with exactly these keys, each a complete file as a string: "
        '"index.html" (a full mobile-friendly HTML page, with '
        "<title>, <meta viewport>, linked to styles.css and app.js), "
        '"styles.css" (the site styles), "app.js" (small JavaScript, '
        "e.g. a working contact form or menu). Keep every file short "
        "and complete — no placeholders, no lorem ipsum.")
    try:
        raw = llm_text(prompt)
    except Exception:
        return None
    if not raw:
        return None
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    files = {}
    for key in ("index.html", "styles.css", "app.js"):
        val = data.get(key)
        if not isinstance(val, str) or not val.strip():
            return None
        files[key] = val
    return files


# -------------------------------------------------------------- build site
def build_website(description: str, name: str, ctx=None,
                  llm_text=None) -> dict:
    """Generate a complete static website from a plain-language
    description and save it under the CALLING user's own sites dir:
    data/users/<user_id>/sites/<name>/. Returns a summary with the
    file list, sizes and a preview of index.html — show this to the
    user BEFORE deploying anything."""
    if not (description or "").strip():
        return {"ok": False, "error": "Describe the website first — "
                "what is it for, and what should be on it?"}
    slug = _safe_name(name or _title_from(description))
    site_dir = _user_root(ctx) / _SITES_DIR / slug
    title = _title_from(description)
    files = None
    source = "template"
    if llm_text is not None:
        files = _llm_site_files(description, llm_text)
        if files:
            source = "ai"
    if files is None:
        files = _template_site(title, description)
    site_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for fname, content in files.items():
        path = site_dir / fname
        path.write_text(content, encoding="utf-8")
        written.append({"file": fname, "bytes": len(content.encode("utf-8"))})
    preview = files["index.html"][:600]
    # Activity log (counts only — the description is never recorded).
    if ctx is not None:
        try:
            from activity import record_event
            record_event(ctx.user_id, "websites", ok=True)
        except Exception:
            pass
    return {
        "ok": True,
        "name": slug,
        "title": title,
        "source": source,
        "dir": str(site_dir),
        "files": written,
        "preview": preview,
        "next": ("Show this file list + preview to the user. Deploy "
                 "only when they say so for this exact site — "
                 "deploy_site(name, go_ahead=True) after their go-ahead."),
    }


def list_sites(ctx=None) -> dict:
    """Sites this user has built (names + files). Never another
    user's sites."""
    root = _user_root(ctx) / _SITES_DIR
    sites = []
    if root.is_dir():
        for d in sorted(root.iterdir()):
            if d.is_dir():
                sites.append({
                    "name": d.name,
                    "files": sorted(p.name for p in d.iterdir()
                                    if p.is_file()),
                })
    return {"ok": True, "sites": sites}


# -------------------------------------------------------------- write code
def write_code(path: str, content: str, ctx=None) -> dict:
    """Write (or overwrite) a code file, INSIDE the calling user's own
    data dir only. `path` is relative to that dir, e.g.
    "sites/my-site/app.js" or "scripts/hello.py".

    REFUSES: absolute paths, ".." escapes, and any path that would
    land outside the user's own data dir — including another user's
    folder (data/users/<other_id>/...). Returns {"ok": False, "error"}
    on refusal, never writes.
    """
    root = _user_root(ctx)
    target = _resolve_inside(root, path)
    if target is None:
        return {"ok": False, "error": (
            "Refused — that path is outside your own data folder. "
            "Give a path inside your own folder (e.g. "
            "'sites/my-site/app.js'), never an absolute path, '..', "
            "or another user's folder.")}
    if content is None:
        return {"ok": False, "error": "Nothing to write — content is empty."}
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(str(content), encoding="utf-8")
    return {"ok": True, "path": str(target),
            "bytes": len(str(content).encode("utf-8"))}


# ------------------------------------------------------------ deploy site
_DEPLOY_STEPS_TEMPLATE = """# Deploy "{name}" — free, exact steps

The site files are in this folder already (index.html, styles.css,
app.js). Nothing has been pushed or deployed yet — follow these
steps, or ask Pappu to deploy it when you say so for this exact site.

## Option A — Render (free static site, public link)
1. Put this folder in a GitHub repo (free account at github.com):
   `git init`, `git add .`, `git commit -m "Add {name}"`,
   create the repo on GitHub, then
   `git remote add origin https://github.com/<you>/{name}.git`
   and `git push -u origin main`.
2. At dashboard.render.com: New → Static Site → pick the repo.
   Build command: (leave empty — plain static files).
   Publish directory: `.` (this folder).
3. Deploy. Your site gets a public https://{name}.onrender.com link.
   Free tier: the site sleeps after inactivity and wakes in ~1 minute.

## Option B — GitHub Pages (free, fastest for a static site)
1. Same repo push as step 1 above.
2. On GitHub: repo → Settings → Pages → Source: Deploy from a
   branch → Branch: main, folder: / (root) → Save.
3. Your site is live at https://<you>.github.io/{name}/ within a minute.

## What Pappu will NOT do without you saying so
- Push to a repo, deploy, or change anything online. Show Pappu the
  site first, then say "deploy {name}" and it will push to the repo
  you name.
"""


def deploy_site(name: str, ctx=None, go_ahead: bool = False,
                repo: str = "") -> dict:
    """Prepare (or, with an explicit go-ahead, push) a static site.

    WITHOUT go_ahead: writes render.yaml + DEPLOY_STEPS.md into the
    site dir and returns the steps. NOTHING is pushed or deployed —
    this is the only thing deploy_site does on its own.
    WITH go_ahead=True AND a repo URL the user named for this exact
    site: also tries `git init` + add + commit + push to that repo
    (only when git is available). A failed push returns a plain
    error with the manual steps — it never pretends it deployed.
    """
    slug = _safe_name(name)
    site_dir = _user_root(ctx) / _SITES_DIR / slug
    if not site_dir.is_dir() or not (site_dir / "index.html").exists():
        return {"ok": False, "error": (
            f"No site called '{slug}' yet — build it first with "
            "build_website, then deploy it.")}
    render_yaml = (
        "services:\n"
        "  - type: web\n"
        f"    name: {slug}\n"
        "    env: static\n"
        "    buildCommand: ''\n"
        "    staticPublishPath: .\n"
    )
    (site_dir / "render.yaml").write_text(render_yaml, encoding="utf-8")
    steps = _DEPLOY_STEPS_TEMPLATE.format(name=slug)
    (site_dir / "DEPLOY_STEPS.md").write_text(steps, encoding="utf-8")
    result = {
        "ok": True,
        "name": slug,
        "dir": str(site_dir),
        "prepared": ["render.yaml", "DEPLOY_STEPS.md"],
        "deployed": False,
        "steps": steps,
    }
    if not go_ahead:
        result["note"] = (
            "Prepared only — nothing pushed or deployed. Show the "
            "site to the user first; deploy only when they say so "
            f"for this exact site ('deploy {slug}').")
        return result
    # Explicit go-ahead for THIS site: push to the repo they named.
    repo = (repo or "").strip()
    if not repo:
        result["note"] = (
            "Prepared, but no repo was named — tell Pappu which "
            "GitHub repo to push this site to (e.g. "
            f"'deploy {slug} to https://github.com/you/{slug}.git').")
        return result
    if not re.match(r"^https://github\.com/[\w.-]+/[\w.-]+(\.git)?$",
                    repo):
        return {"ok": False, "error": (
            "That does not look like a GitHub repo URL — use "
            "https://github.com/<you>/<repo>.git. Nothing was pushed.")}
    if shutil.which("git") is None:
        return {"ok": False, "error": (
            "git is not installed here, so the push could not run. "
            "The config + steps are ready in the site folder — "
            "follow DEPLOY_STEPS.md, or run this on a laptop with git.")}
    try:
        def _run(*argv):
            return subprocess.run(
                list(argv), cwd=str(site_dir), capture_output=True,
                text=True, timeout=120)
        if not (site_dir / ".git").exists():
            r = _run("git", "init", "-b", "main")
            if r.returncode != 0:
                return {"ok": False, "error": f"git init failed: {r.stderr.strip()}"}
        _run("git", "add", ".")
        _run("git", "commit", "-m", f"Add {slug} site")
        r = _run("git", "remote", "get-url", "origin")
        if r.returncode != 0:
            r = _run("git", "remote", "add", "origin", repo)
            if r.returncode != 0:
                return {"ok": False, "error": f"Could not add remote: {r.stderr.strip()}"}
        r = _run("git", "push", "-u", "origin", "main")
        if r.returncode != 0:
            return {"ok": False, "error": (
                "Push failed (check the repo exists and this machine "
                f"can reach GitHub): {r.stderr.strip()[:300]}. "
                "Config + steps are ready in the site folder.")}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "git push timed out — nothing confirmed as deployed."}
    except Exception as e:
        return {"ok": False, "error": f"Deploy failed: {e}"}
    result["deployed"] = True
    result["repo"] = repo
    result["note"] = ("Pushed to the repo you named. Finish the deploy "
                      "on Render / GitHub Pages with the steps in "
                      "DEPLOY_STEPS.md — the public link appears there.")
    return result


# ------------------------------------------------------------ plan video
def plan_video(idea: str, ctx=None, llm_text=None,
               duration_s: int = 60) -> dict:
    """A complete shoot-ready video plan from an idea: script, scenes,
    lyrics, SEO title/description/tags.

    HONEST LIMIT: this is the PLAN — script, scene prompts, lyrics,
    SEO. It does NOT generate video clips: the agent has no
    video-generation API. The clips are generated in Muse (here)
    from this plan, and the final video is assembled there.

    For a kids' song / nursery rhyme idea it reuses youtube.py's
    package (same style, same 10-point check); for any other idea it
    builds a general plan. With an LLM callable the script and lyrics
    are drafted by the model; without one a structured template is
    used, so the plan is always complete.
    """
    idea = (idea or "").strip()
    if not idea:
        return {"ok": False, "error": "What is the video about? "
                "Give the idea in one line — a song, a story, a topic."}
    title = _title_from(idea)
    is_song = bool(re.search(r"\b(song|rhyme|poem|sing|lullaby)\b",
                             idea, re.I))
    script = ""
    lyrics = ""
    if llm_text is not None:
        try:
            script = (llm_text(
                "Write a short video script (about "
                f"{duration_s} seconds) for this video idea, scene by "
                f"scene with timings, in plain simple language:\n{idea}")
                or "").strip()
        except Exception:
            script = ""
        try:
            lyrics = (llm_text(
                "Write original, simple song lyrics (or a spoken script "
                "if this is not a song) for this video idea. Keep every "
                "word original — never copy a copyrighted song:\n"
                f"{idea}") or "").strip()
        except Exception:
            lyrics = ""
    if not script:
        n = max(1, round(duration_s / 10))
        parts = [
            f"0s — Hook: open on the heart of the idea — {idea}. "
            "Bright, clear, one thing on screen.",
        ]
        for i in range(1, n):
            parts.append(
                f"{i * 10}s — Scene {i + 1}: show the next beat of the "
                f"idea ({idea}), one clear action, keep the same "
                "characters and setting.")
        parts.append(
            f"{n * 10}s — Ending: like, share and subscribe symbols "
            "appear, characters wave, calm fade.")
        script = "\n".join(parts)
    if not lyrics:
        topic = re.sub(r"^(a|an|the)\s+", "", idea, flags=re.I).strip()
        lyrics = (
            f"(Verse 1)\n{topic} — here we go, sing along with me,\n"
            f"{topic} — bright and happy as can be.\n\n"
            f"(Verse 2)\n{topic} — come and play, come and see,\n"
            f"{topic} — a little song for you and me.\n\n"
            "(Ending)\nThanks for watching, see you soon,\n"
            "sing it again, morning and noon!")
    scenes = []
    n_clips = max(1, round(duration_s / 10))
    script_lines = [l for l in script.splitlines() if l.strip()]
    for i in range(n_clips):
        line = script_lines[i] if i < len(script_lines) else script_lines[-1]
        scenes.append({
            "scene": i + 1,
            "seconds": f"{i * 10}-{(i + 1) * 10}",
            "script": line,
            "visual": (f"One clear shot for scene {i + 1}: {idea}. "
                       "Same characters, same setting, bright light."),
        })
    tags = [title.lower(), "kids video", "children", "learning",
            "fun video"]
    seo_title = f"{title} | Fun Kids Video"
    seo_description = (
        f"Watch {title}!\n\n{idea}\n\n"
        "Like, Share and Subscribe for more videos!\n\n"
        f"#{title.replace(' ', '')} #KidsVideo #Children"
    )
    plan = {
        "ok": True,
        "idea": idea,
        "title": seo_title,
        "duration_s": duration_s,
        "script": script,
        "scenes": scenes,
        "lyrics": lyrics,
        "seo": {"title": seo_title, "description": seo_description,
                "tags": tags},
        "render_note": ("PLAN ONLY — this does not generate video "
                        "clips. The agent has no video-generation API. "
                        "Give this plan to Muse (here): it generates "
                        "the clips from the scene prompts and assembles "
                        "the final video. Nothing uploads until the "
                        "user says 10/10."),
    }
    # Activity log (counts only — the idea text is never recorded).
    if ctx is not None:
        try:
            from activity import record_event
            record_event(ctx.user_id, "videos", ok=True)
        except Exception:
            pass
    if is_song:
        # Kids' song: reuse the existing YouTube package (same style,
        # same 10-point checklist) alongside the general plan.
        try:
            from youtube import make_video_package
            verses = [v for v in lyrics.split("\n\n") if v.strip()]
            pkg = make_video_package(title, verses, duration_s,
                                     vertical=False, ctx=ctx)
            plan["youtube_package"] = pkg
            plan["ten_point_check"] = pkg.get("ten_point_check", [])
        except Exception:
            pass
    return plan
