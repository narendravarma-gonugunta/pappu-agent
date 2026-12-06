"""Documents for Pappu (multi-user) — v36.

The user asked that the app work like Muse: one of the things he
has seen Muse do is make documents — notes and PDFs he can keep.
This module is that option, in the app: `make_document` writes a
note as Markdown + a plain PDF, in the calling user's own files
folder (data/users/<user_id>/files/). The PDF writer is pure
standard library (no reportlab, no new dependency): A4 pages,
Helvetica, wrapped lines, page numbers. It makes simple readable
documents — interview notes, checklists, letters — not designed
layouts. Both files are the user's own; nothing is shared between
users and nothing leaves the server unless the user downloads it.
"""

import re
from pathlib import Path

_PAGE_W, _PAGE_H = 595.0, 842.0  # A4 in points
_MARGIN = 56.0
_TITLE_SIZE, _BODY_SIZE = 16.0, 11.0
_LINE_H = 15.0


def _esc_pdf(text: str) -> str:
    return (text.replace("\\", "\\\\")
                .replace("(", "\\(").replace(")", "\\)"))


def _wrap(text: str, size: float, max_w: float) -> list:
    """Greedy word wrap. Width estimate: Helvetica averages about
    half the point size per character."""
    char_w = size * 0.5
    max_chars = max(10, int(max_w / char_w))
    words = (text or "").split()
    if not words:
        return [""]
    lines, cur = [], words[0]
    for w in words[1:]:
        if len(cur) + 1 + len(w) <= max_chars:
            cur += " " + w
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    return lines


def _pdf_bytes(title: str, body: str) -> bytes:
    """Minimal valid PDF: title page line + wrapped body text,
    A4, one or more pages with page numbers."""
    max_w = _PAGE_W - 2 * _MARGIN
    items = [("title", title)]
    for raw in (body or "").splitlines():
        line = raw.strip()
        if line.startswith("# "):
            items.append(("head", line[2:].strip()))
        elif line.startswith("- ") or line.startswith("* "):
            for w in _wrap("• " + line[2:].strip(), _BODY_SIZE, max_w):
                items.append(("body", w))
        elif line == "":
            items.append(("gap", ""))
        else:
            for w in _wrap(line, _BODY_SIZE, max_w):
                items.append(("body", w))
    pages = []
    cur, y = [], _PAGE_H - _MARGIN
    for kind, text in items:
        need = (_TITLE_SIZE + 10 if kind == "title" else
                _BODY_SIZE + 6 if kind == "head" else
                _LINE_H if kind == "body" else 8)
        if y - need < _MARGIN:
            pages.append(cur)
            cur, y = [], _PAGE_H - _MARGIN
        cur.append((kind, text, y))
        y -= need
    if cur or not pages:
        pages.append(cur)
    # Build the PDF objects: catalog(1) pages(2) font(3), then
    # one content + one page object per page.
    objects = []
    content_ids = []
    n = 3
    for page_items in pages:
        n += 1
        content_ids.append(n)
    page_ids = []
    for _ in pages:
        n += 1
        page_ids.append(n)
    out = [b"%PDF-1.4\n"]
    offsets = {}

    def _obj(num, body_bytes):
        offsets[num] = sum(len(b) for b in out)
        out.append(f"{num} 0 obj\n".encode())
        out.append(body_bytes)
        out.append(b"endobj\n")

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    _obj(1, b"<< /Type /Catalog /Pages 2 0 R >>\n")
    _obj(2, f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>\n".encode())
    _obj(3, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\n")
    for i, page_items in enumerate(pages):
        lines = ["BT"]
        for kind, text, y in page_items:
            size = _TITLE_SIZE if kind == "title" else _BODY_SIZE
            x = _MARGIN
            if kind == "head":
                size = 13.0
            # Tm sets an ABSOLUTE position (Td is relative and
            # would drift down the page line by line).
            lines.append(
                f"/F1 {size} Tf 1 0 0 1 {x:.1f} {y:.1f} Tm "
                f"({_esc_pdf(text)}) Tj")
        lines.append(
            f"/F1 9 Tf 1 0 0 1 {_MARGIN:.1f} 30 Tm "
            f"(Page {i + 1} of {len(pages)}) Tj")
        lines.append("ET")
        stream = "\n".join(lines).encode("latin-1", "replace")
        _obj(content_ids[i],
             f"<< /Length {len(stream)} >>\nstream\n".encode()
             + stream + b"\nendstream\n")
        _obj(page_ids[i],
             f"<< /Type /Page /Parent 2 0 R "
             f"/MediaBox [0 0 {_PAGE_W:.0f} {_PAGE_H:.0f}] "
             f"/Resources << /Font << /F1 3 0 R >> >> "
             f"/Contents {content_ids[i]} 0 R >>\n".encode())
    xref_pos = sum(len(b) for b in out)
    total = max(offsets) + 1
    out.append(f"xref\n0 {total}\n".encode())
    out.append(b"0000000000 65535 f \n")
    for num in range(1, total):
        out.append(f"{offsets.get(num, 0):010d} 00000 n \n".encode())
    out.append(f"trailer\n<< /Size {total} /Root 1 0 R >>\n"
               f"startxref\n{xref_pos}\n%%EOF\n".encode())
    return b"".join(out)


def _slug(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (title or "note").lower()).strip("-")
    return slug or "note"


def make_document(title: str, body: str, ctx=None) -> dict:
    """Write a document for the calling user: Markdown + PDF in
    their own files/ folder. Returns {"ok": True, "files": [...]}
    or {"ok": False, "error": ...}. Titles/bodies are capped;
    nothing is written outside the user's own folder."""
    title = (title or "").strip()[:120] or "Note"
    body = (body or "").strip()[:20000]
    if ctx is not None:
        folder = Path(ctx.data_dir) / "files"
    else:
        from tools import app_dir
        folder = app_dir() / "files"
    folder.mkdir(parents=True, exist_ok=True)
    slug = _slug(title)
    md_path = folder / f"{slug}.md"
    pdf_path = folder / f"{slug}.pdf"
    md_path.write_text(f"# {title}\n\n{body}\n", encoding="utf-8")
    pdf_path.write_bytes(_pdf_bytes(title, body))
    return {"ok": True, "title": title,
            "files": [str(md_path), str(pdf_path)],
            "note": ("Saved in your files — open the PDF to read or "
                     "share it, the .md to edit it.")}
