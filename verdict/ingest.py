"""Loading and structure-aware chunking.

Most RAG tutorials cut documents every N characters. That splits tables, separates a
heading from its content and produces chunks that make no sense on their own. Here we:

1. Read YAML-style front matter (title, effective date, status, supersedes...). That
   metadata later lets the verifier reason about *which source is newer*.
2. Split on Markdown headings so each chunk belongs to exactly one section.
3. Pack whole paragraphs into chunks of up to ``max_words``. Only paragraphs that are
   too long on their own get split by sentence, with a small overlap.
4. Merge very small sections into their next sibling, so no chunk is a lone
   sentence like "Status: Accepted." with nothing around it.
5. Store the heading breadcrumb with every chunk, so it can be put back in front of
   the text at index time (contextual chunk headers).
6. Strip hidden HTML comments and flag passages that look like prompt injection
   (see ``guard.py``).
"""

from __future__ import annotations

import re
from pathlib import Path

from .guard import scan, strip_hidden
from .types import Chunk, Document

SUPPORTED_SUFFIXES = {".md", ".markdown", ".txt", ".pdf"}
_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")


def parse_front_matter(raw: str) -> tuple[dict[str, str], str]:
    """Parse a minimal ``key: value`` front-matter block (no YAML dependency needed)."""
    m = _FRONT_MATTER.match(raw)
    if not m:
        return {}, raw
    meta: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" not in line or line.lstrip().startswith("#"):
            continue
        key, value = line.split(":", 1)
        meta[key.strip()] = value.strip().strip('"').strip("'")
    return meta, raw[m.end():]


def _read_pdf(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    return "\n\n".join((page.extract_text() or "") for page in reader.pages)


def load_document(path: Path, root: Path | None = None) -> Document:
    raw = _read_pdf(path) if path.suffix.lower() == ".pdf" else path.read_text(encoding="utf-8")
    meta, body = parse_front_matter(raw)
    body, hidden = strip_hidden(body)
    if hidden:
        meta["hidden_content_removed"] = str(hidden)
    title = meta.get("title")
    if not title:
        h1 = re.search(r"^#\s+(.+)$", body, re.M)
        title = h1.group(1).strip() if h1 else path.stem.replace("-", " ").title()
    rel = str(path.relative_to(root)) if root else path.name
    return Document(
        doc_id=meta.get("doc_id", path.stem),
        title=title,
        path=rel.replace("\\", "/"),
        text=body.strip(),
        metadata=meta,
    )


def load_documents(corpus_dir: Path) -> list[Document]:
    paths = sorted(p for p in corpus_dir.rglob("*") if p.suffix.lower() in SUPPORTED_SUFFIXES)
    docs = [load_document(p, corpus_dir) for p in paths]
    ids = [d.doc_id for d in docs]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate doc_id(s) in corpus: {sorted(dupes)}")
    return docs


def split_sections(body: str) -> list[tuple[list[str], str]]:
    """Return ``(heading_path, section_text)`` pairs in document order."""
    sections: list[tuple[list[str], str]] = []
    stack: list[tuple[int, str]] = []
    buf: list[str] = []

    def flush() -> None:
        text = "\n".join(buf).strip()
        if text:
            sections.append(([h for _, h in stack], text))
        buf.clear()

    in_code = False
    for line in body.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
        m = None if in_code else _HEADING.match(line)
        if m:
            flush()
            level = len(m.group(1))
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, m.group(2).strip()))
        else:
            buf.append(line)
    flush()
    return sections


def _words(text: str) -> int:
    return len(text.split())


def _split_long_paragraph(paragraph: str, max_words: int) -> list[str]:
    """Split one oversized paragraph on sentence boundaries; text with no sentence
    punctuation at all (logs, big tables) falls back to fixed word windows."""
    pieces, cur = [], []
    for sentence in _SENTENCE.split(paragraph):
        if cur and _words(" ".join(cur + [sentence])) > max_words:
            pieces.append(" ".join(cur))
            cur = []
        cur.append(sentence)
    if cur:
        pieces.append(" ".join(cur))
    out: list[str] = []
    for piece in pieces:
        words = piece.split()
        out.extend(" ".join(words[i : i + max_words]) for i in range(0, len(words), max_words))
    return out


def _pack(paragraphs: list[str], max_words: int, overlap_words: int) -> list[str]:
    units: list[str] = []
    for p in paragraphs:
        units.extend(_split_long_paragraph(p, max_words) if _words(p) > max_words else [p])

    chunks: list[str] = []
    cur: list[str] = []
    for unit in units:
        if cur and _words("\n\n".join(cur + [unit])) > max_words:
            chunks.append("\n\n".join(cur))
            tail = " ".join("\n\n".join(cur).split()[-overlap_words:]) if overlap_words else ""
            cur = [f"... {tail}"] if tail else []
        cur.append(unit)
    if cur:
        chunks.append("\n\n".join(cur))
    return chunks


def _merge_small(sections: list[tuple[str, str]], min_words: int, max_words: int) -> list[tuple[str, str]]:
    """Fold sections shorter than ``min_words`` into the following section (or the
    previous one, at the end of a document) as long as the result fits ``max_words``."""
    if min_words <= 0:
        return sections
    out: list[tuple[str, str]] = []
    carry: tuple[str, str] | None = None
    for name, text in sections:
        if carry:
            if _words(carry[1]) + _words(text) <= max_words:
                name, text = f"{carry[0]}; {name}", f"{carry[1]}\n\n{text}"
            else:
                out.append(carry)
            carry = None
        if _words(text) < min_words:
            carry = (name, text)
        else:
            out.append((name, text))
    if carry:
        if out and _words(out[-1][1]) + _words(carry[1]) <= max_words:
            prev = out.pop()
            carry = (f"{prev[0]}; {carry[0]}", f"{prev[1]}\n\n{carry[1]}")
        out.append(carry)
    return out


def chunk_document(doc: Document, max_words: int = 160, overlap_words: int = 30, min_words: int = 0) -> list[Chunk]:
    sections = []
    for path, text in split_sections(doc.text):
        # The H1 is almost always the document title, which the header already carries.
        crumbs = path[1:] if len(path) > 1 else []
        sections.append((" > ".join(crumbs) if crumbs else "Overview", text))

    chunks: list[Chunk] = []
    for section, text in _merge_small(sections, min_words, max_words):
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        for piece in _pack(paragraphs, max_words, overlap_words):
            meta = {k: v for k, v in doc.metadata.items() if k != "title"}
            if risks := scan(piece):
                meta["injection_risk"] = "; ".join(risks)
            chunks.append(
                Chunk(
                    chunk_id=f"{doc.doc_id}#{len(chunks)}",
                    doc_id=doc.doc_id,
                    title=doc.title,
                    section=section,
                    text=piece,
                    metadata=meta,
                    position=len(chunks),
                )
            )
    return chunks


def chunk_corpus(docs: list[Document], max_words: int = 160, overlap_words: int = 30, min_words: int = 0) -> list[Chunk]:
    return [c for d in docs for c in chunk_document(d, max_words, overlap_words, min_words)]
