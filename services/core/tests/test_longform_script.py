"""The book model and the script dialect (ADR-026)."""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from voxforge_core.longform.book import (
    MAX_PARAGRAPH_CHARS,
    NARRATOR,
    Book,
    Chapter,
    Paragraph,
    make_book,
    split_long,
)
from voxforge_core.longform.script import ScriptError, parse, render

EXAMPLE = """---
title: The Lighthouse
author: A. Writer
---

# Chapter One

The lamp had not been lit
for thirty years.

@Mara: Then who lit it last night?

@tom(whisper, slower): Nobody we would want to meet.

# Chapter Two

\\@ is a symbol, and #1 is a number.
"""


class TestParse:
    def test_the_example(self) -> None:
        book = parse(EXAMPLE)
        assert (book.title, book.author) == ("The Lighthouse", "A. Writer")
        assert [c.title for c in book.chapters] == ["Chapter One", "Chapter Two"]
        one = book.chapters[0].paragraphs
        assert one[0] == Paragraph("The lamp had not been lit for thirty years.")
        assert one[1] == Paragraph("Then who lit it last night?", "mara")
        assert one[2] == Paragraph(
            "Nobody we would want to meet.", "tom", "whisper, slower"
        )
        assert (
            book.chapters[1].paragraphs[0].text == "@ is a symbol, and #1 is a number."
        )
        assert book.speakers == [NARRATOR, "mara", "tom"]

    def test_text_before_any_chapter_is_an_untitled_chapter(self) -> None:
        book = parse("Just a story.\n\nIn two paragraphs.")
        assert book.title == "Untitled"
        assert book.chapters == (
            Chapter("", (Paragraph("Just a story."), Paragraph("In two paragraphs."))),
        )

    def test_crlf_and_a_bare_hash_heading(self) -> None:
        book = parse("Intro.\r\n\r\n#\r\n\r\nAfter.\r\n")
        assert [c.title for c in book.chapters] == ["", ""]

    def test_an_empty_note_is_no_note(self) -> None:
        assert parse("@ann(): Hi.").chapters[0].paragraphs[0].note is None

    def test_a_hash_without_a_space_is_text(self) -> None:
        assert parse("#hashtag here").chapters[0].paragraphs[0].text == "#hashtag here"

    @pytest.mark.parametrize(
        ("script", "line", "fragment"),
        [
            ("Fine.\n\n@ not a tag", 3, "needs '@name:'"),
            ("@bob:   ", 1, "nothing to say"),
            ("---\ntitle: X\n", 1, "never closed"),
            ("---\nnarrator: X\n---\n", 2, "only 'title:' and 'author:'"),
            ("@name-that-is-far-too-long-for-a-speaker-x: hi", 1, "needs '@name:'"),
        ],
    )
    def test_errors_name_their_line(
        self, script: str, line: int, fragment: str
    ) -> None:
        with pytest.raises(ScriptError) as caught:
            parse(script)
        assert caught.value.line == line
        assert fragment in str(caught.value)


class TestRender:
    def test_is_canonical(self) -> None:
        once = render(parse(EXAMPLE))
        assert render(parse(once)) == once
        assert "@mara: Then who" in once
        assert "\\@ is a symbol" in once

    def test_narrator_with_a_note_is_tagged(self) -> None:
        book = make_book(
            "T", "", [("C", [Paragraph("Quiet now.", NARRATOR, "whisper")])]
        )
        assert "@narrator(whisper): Quiet now." in render(book)

    @pytest.mark.parametrize("text", ["#1 hit", "@home", "\\path", "--- dashes"])
    def test_special_starts_are_escaped(self, text: str) -> None:
        book = make_book("T", "", [("C", [Paragraph(text)])])
        assert parse(render(book)) == book


_words = st.text(
    alphabet=st.characters(
        blacklist_categories=("Cs", "Cc"),
        blacklist_characters="\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029",
    ),
    min_size=1,
    max_size=60,
)
_names = st.from_regex(r"[a-z0-9][a-z0-9_-]{0,31}", fullmatch=True)
_notes = st.none() | _words
_paragraphs = st.builds(Paragraph, _words, st.one_of(st.just(NARRATOR), _names), _notes)


@settings(max_examples=200, deadline=None)
@given(
    title=_words,
    author=st.one_of(st.just(""), _words),
    chapters=st.lists(
        st.tuples(st.one_of(st.just(""), _words), st.lists(_paragraphs, max_size=4)),
        max_size=4,
    ),
)
def test_parse_inverts_render(
    title: str, author: str, chapters: list[tuple[str, list[Paragraph]]]
) -> None:
    book = make_book(title, author, chapters)
    assert parse(render(book)) == book


class TestMakeBook:
    def test_normalises_and_drops_empties(self) -> None:
        book = make_book(
            " My\n Book ",
            "",
            [("", [Paragraph("  ")]), (" Two ", [Paragraph("a\n b")])],
        )
        assert book == Book("My Book", "", (Chapter("Two", (Paragraph("a b"),)),))

    def test_long_paragraphs_split_at_sentences_keeping_speaker(self) -> None:
        sentence = "This sentence is about fifty characters in length. "
        book = make_book("T", "", [("C", [Paragraph(sentence * 60, "ann", "calm")])])
        pieces = book.chapters[0].paragraphs
        assert len(pieces) > 1
        assert all(len(p.text) <= MAX_PARAGRAPH_CHARS for p in pieces)
        assert {(p.speaker, p.note) for p in pieces} == {("ann", "calm")}
        assert " ".join(p.text for p in pieces) == (sentence * 60).strip()

    def test_a_sentence_longer_than_the_limit_is_cut_at_a_space(self) -> None:
        pieces = split_long("word " * 500, limit=100)
        assert all(0 < len(p) <= 100 for p in pieces)
        assert " ".join(pieces).split() == ["word"] * 500

    def test_one_unbroken_token_is_cut_at_the_limit(self) -> None:
        assert split_long("x" * 250, limit=100) == ["x" * 100, "x" * 100, "x" * 50]
