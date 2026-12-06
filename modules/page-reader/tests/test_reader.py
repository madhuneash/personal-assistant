import httpx

from reader import CUT_NOTE, MAX_CHARS, MAX_DOC_BYTES, html_to_text, read_page


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)


def serve(content_type, content=b"data"):
    return client(lambda r: httpx.Response(200, headers={"content-type": content_type}, content=content))


def public(url):
    return "internal" not in url


def test_keeps_text_and_drops_scripts_and_menus():
    title, text = html_to_text(
        "<title>T</title><nav>Menu</nav><script>evil()</script><main><h1>Head</h1><p>A &amp; B</p></main>")
    assert title == "T" and text == "Head\nA & B"


def test_long_files_are_cut_and_say_so():
    out = read_page(serve("text/plain", b"x" * (MAX_CHARS + 50)), "https://example.com", public)
    assert len(out["content"]) == MAX_CHARS and out["content"].endswith(CUT_NOTE)


def test_text_formats():
    for kind in ("text/markdown", "text/csv", "application/json", "application/xml"):
        assert read_page(serve(kind, b"a,b"), "https://example.com/f", public)["content"] == "a,b"
    out = read_page(serve("application/octet-stream", b"# T"), "https://example.com/notes.md", public)
    assert out["content"] == "# T"


def test_documents_go_to_the_converter_with_their_format():
    seen = []

    def convert(data, fmt):
        seen.append(fmt)
        return "converted"

    read_page(serve("application/pdf"), "https://example.com/a", public, convert)
    out = read_page(serve("application/octet-stream"), "https://example.com/b.DOCX?x=1", public, convert)
    assert seen == ["pdf", "docx"] and out["content"] == "converted"


def test_oversized_and_unreadable_documents_are_refused():
    def convert(data, fmt):
        raise ValueError("The document is password protected")

    big = serve("application/pdf", b"x" * (MAX_DOC_BYTES + 1))
    assert "larger than" in read_page(big, "https://example.com/a.pdf", public, convert)["error"]
    out = read_page(serve("application/pdf"), "https://example.com/a.pdf", public, convert)
    assert "password" in out["error"]


def test_redirect_to_a_private_address_is_refused_before_fetching():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://internal.local/secret"})

    out = read_page(client(handler), "https://example.com", public)
    assert "Blocked" in out["error"] and seen == ["https://example.com"]


def test_non_web_schemes_binaries_and_errors_are_refused():
    assert "Blocked" in read_page(serve("text/plain"), "file:///etc/passwd", public)["error"]
    assert "Unsupported" in read_page(serve("image/png"), "https://example.com/a.png", public)["error"]
    gone = client(lambda r: httpx.Response(404))
    assert "404" in read_page(gone, "https://example.com", public)["error"]
