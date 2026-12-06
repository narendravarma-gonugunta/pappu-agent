"""YouTube helper for the user's kids nursery-rhyme channel.

What it does: builds a complete video package — original lyrics/script,
scene-by-scene generation prompts, title, description, tags and thumbnail
ideas — in the style locked in the user's own profile (characters,
setting, singing, less-AI rules). A blank profile still works: the
style block just comes out empty and the package is generic.

HONEST LIMIT: this does NOT render video. Actual video rendering needs a
video-generation service, which is NOT free or unlimited. This agent
prepares everything so a video tool can render it, and checks the result
against his 10-point checklist.
"""

from tools import load_profile

TAGS_BASE = ["kids songs", "nursery rhymes", "children songs",
             "toddler songs", "preschool songs", "baby songs",
             "kids rhymes", "nursery rhyme"]

# His 10-point check — if even one is wrong, do NOT upload.
TEN_POINT_CHECK = [
    "One yellow subtitle line only, word-by-word, correct spelling?",
    "Channel logo spelled right, bottom-right, from 0s to end?",
    "Johny's face the same in every scene, correct outfit (pyjamas at night)?",
    "Papa's face the same, red-yellow check shirt, sleeves folded?",
    "5 fingers, no distortion, no extra characters?",
    "All words spelled right (e.g. 'traveller', 'blue')?",
    "Correct format and length (16:9, or 9:16 vertical for Shorts)?",
    "Child voice, sung not read, not robotic, not an adult singer?",
    "No extra characters or objects that don't belong?",
    "Ending has Like / Share / Subscribe, after the song?",
]


def _style_block(profile):
    """Style block from the user's own youtube profile section.
    Blank-safe: missing keys just leave that part out."""
    yt = (profile or {}).get("youtube") or {}
    chars = yt.get("characters") or {}
    char_bits = [f"{k} — {v}" for k, v in chars.items() if v]
    parts = []
    if yt.get("style"):
        parts.append(f"Style: {yt['style']}")
    if char_bits:
        parts.append("Characters: " + " ".join(char_bits))
    if yt.get("setting"):
        parts.append(f"Setting: {yt['setting']}")
    if yt.get("singing"):
        parts.append(f"Singing: {yt['singing']}")
    rules = yt.get("less_ai_rules") or []
    if rules:
        parts.append(f"Less-AI rules: {'; '.join(rules)}")
    return " ".join(parts)


def make_video_package(song: str, verses: list, duration_s: int = 60,
                       vertical: bool = False, ctx=None) -> dict:
    """Build a full video package for one nursery rhyme.

    song: title, e.g. 'Twinkle Twinkle Little Star'
    verses: list of verse texts (strings). Keep lyrics ORIGINAL or
            traditional public-domain rhymes only — never copyrighted songs.
    """
    profile = ctx.profile if ctx is not None else load_profile()
    style = _style_block(profile)
    channel = ((profile.get("youtube") or {}).get("channel") or "").strip()
    aspect = "9:16 vertical, 720x1280" if vertical else "16:9, 1920x1080"
    n_clips = max(1, round(duration_s / 10))
    clips = []
    for i in range(n_clips):
        verse = verses[i % len(verses)] if verses else ""
        clips.append({
            "clip": i + 1,
            "seconds": f"{i * 10}-{(i + 1) * 10}",
            "lyrics": verse,
            "prompt": (
                f"Clip {i + 1} of {n_clips}, 10 seconds, {aspect}. {style} "
                f"Scene: {verse} — act out every lyric line exactly as it is "
                f"sung. One clear child voice sings ONLY these words once, "
                f"no extra words, no repeats. Mouth matches every word. "
                f"Burn one yellow subtitle line with black outline at the "
                f"bottom, word-by-word. "
                + (f"Logo '{channel}' small, bottom-right, from 0 seconds. "
                   if channel else "")
                + "No intro, song starts at 0s."
            ),
        })

    tags = [song, song.replace(" ", "").lower()] + TAGS_BASE
    if channel:
        tags.append(channel)
    title = f"{song} | Funny Kids Song" + (f" | {channel}" if channel else "")
    description = (
        f"Watch and sing along to {song}!\n\n"
        f"Sing along, learn and have fun"
        + (f" with {channel}" if channel else "")
        + " — nursery rhymes and kids songs made for little ones.\n\n"
        f"Like, Share and Subscribe for more nursery rhymes!\n\n"
        f"#{song.replace(' ', '')} #KidsSongs #NurseryRhymes\n\n"
        f"Keywords: {', '.join(tags)}"
    )
    thumbnail = (
        f"Main character's face BIG and clear, laughing; "
        f"big bold yellow text '{song.upper()}' at the top; bright "
        f"yellow background; one clear moment from the song."
    )
    return {
        "song": song,
        "format": aspect,
        "duration_s": duration_s,
        "clips": clips,
        "title": title,
        "description": description,
        "tags": tags,
        "thumbnail_idea": thumbnail,
        "ending": ("Last clip: Like / Share / Subscribe symbols appear "
                   "after the song ends, characters wave, calm fade."),
        "ten_point_check": TEN_POINT_CHECK,
        "upload_rule": ("Do NOT upload until the user says 10/10, or "
                        "they explicitly order the upload. Check every clip "
                        "against the 10-point checklist first."),
        "render_note": ("This package is prompts + script + SEO, NOT a "
                        "rendered video. Rendering needs a video-generation "
                        "service, which is not free or unlimited."),
    }


def short_from_video(title: str, duration_s: int = 39) -> dict:
    """Plan a vertical Short cut from a landscape video."""
    return {
        "title": f"{title} #Shorts | Funny Kids Song",
        "format": "9:16 vertical, 720x1280, blurred-pad (do NOT crop — "
                  "keep the full landscape frame visible in the middle band)",
        "duration_s": duration_s,
        "tags": TAGS_BASE,
        "note": "No caption track — burned-in yellow subtitles only.",
    }
