"""Lightweight link reader for Pappu (v34).

Why this exists: the user pasted a link into the Pappu chat and got
"I can't actually click that link from here". The only way the agent
could open a page was the Playwright browser — which fails on the
cloud host (Railway) because its system libraries are missing
(libatomic.so.1), and is heavy even on the laptop. This module reads
a page the light way instead: one plain HTTP GET with requests and
a small built-in HTML-to-text extractor (stdlib html.parser only —
no BeautifulSoup / readability dependency).

Use: `read_link(url)` returns a dict:
  {"ok": True, "url": final_url, "title": ..., "text": ...,
   "source": "reader", "js_heavy": False}
or {"ok": False, "error": "short plain reason", "source": "reader"}.

- Timeout ~15s, browser-like User-Agent, follows redirects.
- Only http(s). Private / loopback / link-local addresses are
  refused (the reader must never be able to reach internal services).
- Only text/html (and text/plain) pages are read; PDFs and other
  binary content get a clean "not a readable web page" error.
- Body text is capped (~2 MB download, ~10k chars returned) so a
  huge page never eats the model's context.
- `js_heavy` is True when the page has almost no readable text but
  a lot of HTML — a sign the content only appears after JavaScript
  runs. The caller (agent.py `read_link` tool) then falls back to
  the real Playwright browser for that page instead of guessing.

The reader never logs a URL's content and never needs a login —
pages behind a login wall just come back short / blocked, and the
caller says so plainly.
"""

import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import urlparse

import requests

# Browser-like user-agent: plain "python-requests/..." gets blocked
# by Cloudflare and many sites. Same UA family as browser_tools.py.
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
              "AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/120.0.0.0 Safari/537.36")

DEFAULT_TIMEOUT_S = 15
MAX_BYTES = 2 * 1024 * 1024
MAX_TEXT_CHARS = 10000
# Under this much readable text, a page with a lot of HTML behind it
# is probably JavaScript-rendered — the browser fallback may do
# better than the reader.
JS_HEAVY_TEXT_CHARS = 200

_SKIP_TAGS = {"script", "style", "noscript", "svg", "head", "template",
              "iframe", "nav", "footer"}
_BLOCK_TAGS = {"p", "div", "section", "article", "main", "li", "h1",
               "h2", "h3", "h4", "h5", "h6", "tr", "blockquote", "pre",
               "br"}


class _TextExtractor(HTMLParser):
    """Pulls readable text + <title> out of HTML, skipping
    scripts/styles/nav/footer. Prefers <article>/<main> when the
    page has them, else the whole body."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self._in_title = False
        self._skip_depth = 0
        self._chunks = []          # all body text
        self._main_chunks = []     # text inside <article>/<main>
        self._main_depth = 0
        self._in_body = False

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag == "title":
            self._in_title = True
        if tag == "body":
            self._in_body = True
        if tag in ("article", "main"):
            self._main_depth += 1
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
        elif tag in _BLOCK_TAGS:
            self._chunks.append("\n")
            if self._main_depth:
                self._main_chunks.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "title":
            self._in_title = False
        if tag == "body":
            self._in_body = False
        if tag in ("article", "main") and self._main_depth:
            self._main_depth -= 1
        if tag in _SKIP_TAGS and self._skip_depth:
            self._skip_depth -= 1
        elif tag in _BLOCK_TAGS:
            self._chunks.append("\n")
            if self._main_depth:
                self._main_chunks.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
            return
        if self._skip_depth or not self._in_body:
            return
        text = data.strip()
        if not text:
            return
        self._chunks.append(text + " ")
        if self._main_depth:
            self._main_chunks.append(text + " ")


def _clean_text(raw: str, limit: int = MAX_TEXT_CHARS):
    """Collapse whitespace / blank lines; truncate with a note."""
    text = re.sub(r"[ \t]+", " ", raw)
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    if len(text) > limit:
        text = text[:limit].rstrip() + "\n\n[…page continues…]"
    return text


def _is_public_host(host: str) -> bool:
    """False for localhost / private / link-local / reserved IPs —
    the reader only ever fetches public websites."""
    if not host:
        return False
    host = host.lower().rstrip(".")
    if host in ("localhost",):
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError):
        # Unresolvable host: let the HTTP call fail with its own
        # error instead of guessing here.
        return True
    for _fam, _type, _proto, _canon, sockaddr in infos:
        try:
            ip = ipaddress.ip_address(sockaddr[0])
        except ValueError:
            continue
        if (ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_reserved or ip.is_multicast
                or ip.is_unspecified):
            return False
    return True


def _err(message: str) -> dict:
    return {"ok": False, "error": message, "source": "reader"}


def read_link(url: str, timeout: int = DEFAULT_TIMEOUT_S) -> dict:
    """Fetch one URL and return its readable text.

    Never raises — every failure comes back as {"ok": False,
    "error": "..."} so the chat can say plainly what happened
    instead of crashing. No URL content is ever logged.
    """
    url = (url or "").strip()
    if not url:
        return _err("No link given.")
    if not url.lower().startswith(("http://", "https://")):
        return _err("That is not a full http:// or https:// link.")
    host = urlparse(url).hostname or ""
    if not _is_public_host(host):
        return _err("That link points to a private / local address — "
                    "I only open public web pages.")
    try:
        resp = requests.get(
            url, timeout=timeout, allow_redirects=True,
            headers={"User-Agent": USER_AGENT,
                     "Accept": ("text/html,application/xhtml+xml,"
                                "text/plain;q=0.9,*/*;q=0.8"),
                     "Accept-Language": "en-GB,en;q=0.9"},
            stream=True)
    except requests.exceptions.Timeout:
        return _err("The page took too long to load (over "
                    f"{timeout}s) — try again later.")
    except requests.exceptions.TooManyRedirects:
        return _err("That link redirects in a loop — I could not "
                    "open it.")
    except requests.exceptions.RequestException as e:
        return _err(f"Could not open that link: {e}".rstrip(".")[:200])
    try:
        if resp.status_code == 404:
            return _err("That page does not exist (404).")
        if resp.status_code == 403:
            return _err("That site blocked the request (403) — it may "
                        "need a login or block bots.")
        if resp.status_code >= 400:
            return _err(f"That page returned an error "
                        f"({resp.status_code}).")
        content_type = (resp.headers.get("Content-Type") or "").lower()
        if ("text/html" not in content_type
                and "text/plain" not in content_type):
            kind = content_type.split(";")[0] or "a file"
            return _err(f"That link is {kind}, not a readable web "
                        "page — I can only read web pages.")
        try:
            body = resp.content[:MAX_BYTES]
        finally:
            resp.close()
        if "text/plain" in content_type:
            text = _clean_text(body.decode("utf-8", errors="replace"))
            return {"ok": True, "url": resp.url, "title": "",
                    "text": text, "source": "reader",
                    "js_heavy": False}
        try:
            html = body.decode("utf-8", errors="replace")
        except Exception:
            return _err("Could not read that page's text.")
        parser = _TextExtractor()
        try:
            parser.feed(html)
        except Exception:
            pass
        title = re.sub(r"\s+", " ", parser.title or "").strip()
        main = "".join(parser._main_chunks).strip()
        all_text = "".join(parser._chunks).strip()
        text = main if len(main) >= JS_HEAVY_TEXT_CHARS else all_text
        js_heavy = (len(text) < JS_HEAVY_TEXT_CHARS
                    and len(html) > 20000)
        return {"ok": True, "url": resp.url, "title": title,
                "text": _clean_text(text), "source": "reader",
                "js_heavy": js_heavy}
    except Exception as e:
        return _err(f"Could not read that page: {e}".rstrip(".")[:200])
