"""Fetch one link safely and reduce it to readable text: web pages, PDFs, office documents, text files.

Documents are converted on this PC by the `anydoc` library that Hermes already ships.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

MAX_BYTES = 2_000_000  # web pages and text files: longer ones are cut
MAX_DOC_BYTES = 10_000_000  # documents: longer ones are refused, a cut file cannot be parsed
MAX_CHARS = 20_000  # keeps one file well inside the model's context
CUT_NOTE = "\n[cut here: only the start of this file was read]"
MAX_REDIRECTS = 5

HTML_TYPES = ("text/html", "application/xhtml+xml")
TEXT_TYPES = ("application/json", "application/ld+json", "application/xml", "application/yaml",
              "application/x-yaml", "application/toml", "application/x-ndjson")  # plus every text/* type
DOC_TYPES = {  # content type -> anydoc format
    "application/pdf": "pdf",
    "application/msword": "doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.ms-powerpoint": "ppt",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "application/vnd.oasis.opendocument.text": "odt",
    "application/vnd.oasis.opendocument.spreadsheet": "ods",
    "application/vnd.oasis.opendocument.presentation": "odp",
    "application/rtf": "rtf",
    "text/rtf": "rtf",
    "application/epub+zip": "epub",
}
TEXT_ENDINGS = (".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".xml", ".yaml", ".yml", ".toml",
                ".log", ".rst", ".ini")
VAGUE_TYPES = ("", "application/octet-stream", "binary/octet-stream", "application/zip")

_SKIP = {"script", "style", "noscript", "template", "svg", "nav", "header", "footer", "aside", "form", "iframe"}
_BLOCK = {"p", "div", "br", "li", "tr", "section", "article", "main", "h1", "h2", "h3", "h4", "h5", "h6",
          "table", "ul", "ol", "pre", "blockquote"}


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.title, self.skip, self.in_title = [], "", [], False

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self.skip.append(tag)
        elif tag == "title":
            self.in_title = True
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.skip:
            del self.skip[len(self.skip) - 1 - self.skip[::-1].index(tag):]
        elif tag == "title":
            self.in_title = False
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif not self.skip:
            self.parts.append(data)


def html_to_text(html: str) -> tuple[str, str]:
    """Return (title, readable text)."""
    parser = _Text()
    parser.feed(html)
    parser.close()
    lines = (re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in "".join(parser.parts).split("\n"))
    return parser.title.strip(), "\n".join(line for line in lines if line)


def convert_document(data: bytes, fmt: str) -> str:
    """Convert with anydoc. `ocr="reject"` means the document is never uploaded anywhere."""
    import anydoc

    try:
        return anydoc.to_markdown_bytes(data, fmt, ocr="reject")
    except anydoc.NeedsOcrError:
        raise ValueError("The document has scanned pages, and local OCR is not set up") from None
    except anydoc.EncryptedError:
        raise ValueError("The document is password protected") from None


def _kind(content_type: str, url: str) -> tuple[str, str]:
    """Return ("html" | "text" | "doc" | "", document format). Falls back to the file ending."""
    if content_type in DOC_TYPES:
        return "doc", DOC_TYPES[content_type]
    if content_type in HTML_TYPES:
        return "html", ""
    if content_type.startswith("text/") or content_type in TEXT_TYPES:
        return "text", ""
    if content_type in VAGUE_TYPES:
        path = urlsplit(url).path.lower()
        ending = path.rsplit(".", 1)[-1] if "." in path else ""
        if ending in DOC_TYPES.values():
            return "doc", ending
        if path.endswith(TEXT_ENDINGS):
            return "text", ""
    return "", ""


def _failed(url: str, why: str) -> dict:
    return {"url": url, "title": "", "content": "", "raw_content": "", "error": why}


def read_page(client, url: str, is_safe, convert=convert_document) -> dict:
    """`client` must not follow redirects itself; every hop is checked with `is_safe` here."""
    current = url
    try:
        for _ in range(MAX_REDIRECTS + 1):
            if urlsplit(current).scheme not in ("http", "https") or not is_safe(current):
                return _failed(url, "Blocked: not a public web address")
            with client.stream("GET", current) as r:
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    current = urljoin(current, r.headers["location"])
                    continue
                if r.status_code >= 400:
                    return _failed(url, f"The site answered HTTP {r.status_code}")
                content_type = r.headers.get("content-type", "").split(";")[0].strip().lower()
                kind, fmt = _kind(content_type, current)
                if not kind:
                    return _failed(url, f"Unsupported file type ({content_type or 'unknown'})")
                limit = MAX_DOC_BYTES if kind == "doc" else MAX_BYTES
                body = bytearray()
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > limit:
                        break
                if kind == "doc" and len(body) > limit:
                    return _failed(url, f"The document is larger than {limit // 1_000_000} MB")
                data, charset = bytes(body[:limit]), r.charset_encoding or "utf-8"
            title = ""
            if kind == "doc":
                try:
                    content = convert(data, fmt).strip()
                except ValueError as e:
                    return _failed(url, str(e))
            else:
                try:
                    text = data.decode(charset, "replace")
                except LookupError:
                    text = data.decode("utf-8", "replace")
                if kind == "html":
                    title, content = html_to_text(text)
                else:
                    content = text.strip()
            if len(content) > MAX_CHARS:
                content = content[:MAX_CHARS - len(CUT_NOTE)] + CUT_NOTE
            if not content:
                return _failed(url, "No readable text (the page may need JavaScript)")
            return {"url": current, "title": title, "content": content, "raw_content": content,
                    "metadata": {"sourceURL": url}}
        return _failed(url, "Too many redirects")
    except Exception as e:  # one bad file must not fail the batch
        return _failed(url, f"Could not read it ({type(e).__name__})")
