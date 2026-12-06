import cards
from linkedin_drafts import Drafts


def test_page_escapes_text_and_embeds_badges(tmp_path):
    badge = tmp_path / "a.png"
    badge.write_bytes(b"png")
    source = cards.page("<script>", [badge], "circuit")
    assert "&lt;script&gt;" in source and "<script>" not in source
    assert "data:image/png;base64,cG5n" in source and "default-src 'none'" in source


def test_make_needs_badges_and_ignores_other_files(tmp_path):
    (tmp_path / "notes.txt").write_bytes(b"x")
    drafts = Drafts(None, tmp_path, make_card=lambda h, t, folder: cards.make(h, t, tmp_path, folder))
    assert "badge images first" in drafts.handle("Make a LinkedIn card")


def test_spoken_card_uses_a_short_headline(tmp_path):
    made = []
    drafts = Drafts(lambda s, u: '"Cloud Skills Unlocked."', tmp_path, make_card=lambda h, t, folder: made.append(h))
    assert "saved a picture card" in drafts.handle("Create a sci-fi LinkedIn card about my cloud certificate.")
    drafts.handle("Make a LinkedIn graphic")
    assert made == ["Cloud Skills Unlocked", "New certification"]
    assert cards.match("Draft a LinkedIn post about cards") is None


def test_pdfs_are_converted_first(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"%PDF")
    pages = []
    cards.make("Hi", "circuit", tmp_path, tmp_path / "out", render=lambda s, t: pages.append(s),
               convert=lambda source, target: target.write_bytes(b"png"))
    assert "data:image/png;base64,cG5n" in pages[0]
