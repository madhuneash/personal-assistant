from linkedin_drafts import Drafts


def make(tmp_path, subjects=()):
    asked = []
    drafts = Drafts(lambda system, user: asked.append(user) or "A short post.", tmp_path, lambda: list(subjects))
    return drafts, asked


def test_a_topic_is_drafted_and_saved(tmp_path):
    drafts, asked = make(tmp_path, ["Secret commit"])
    assert "saved a draft" in drafts.handle("Draft a LinkedIn post about learning Rust.")
    assert asked == ["Topic: learning Rust"]  # commits are only used when asked for
    assert [p.read_text() for p in tmp_path.glob("*.txt")] == ["A short post.\n"]


def test_recent_work_uses_commit_subjects(tmp_path):
    drafts, asked = make(tmp_path, ["Add voice notes"])
    drafts.handle("Write a linked in post about my recent work")
    assert "- Add voice notes" in asked[0]


def test_no_commits_writes_nothing(tmp_path):
    drafts, asked = make(tmp_path)
    assert "no recent commits" in drafts.handle("Draft a LinkedIn post about my recent work")
    assert asked == [] and list(tmp_path.glob("*")) == []


def test_topic_asked_for(tmp_path):
    drafts, asked = make(tmp_path)
    assert drafts.handle("Draft a LinkedIn post") == "What should the post be about?"
    drafts.handle("Teamwork")
    assert asked == ["Topic: Teamwork"]
    assert drafts.handle("What is LinkedIn?") is None
