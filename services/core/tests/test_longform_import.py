"""Importing EPUB, PDF, Markdown and scripts (ADR-026)."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from longform_support import PNG, make_epub, make_pdf

from voxforge_core.longform.book import Paragraph
from voxforge_core.longform.importers import (
    ImportRefused,
    import_book,
    import_bytes,
)
from voxforge_core.longform.importers.markdown import strip_inline
from voxforge_core.longform.importers.xhtml import Block, blocks_of


def texts(chapter: object) -> list[str]:
    return [p.text for p in chapter.paragraphs]  # type: ignore[attr-defined]


class TestXhtml:
    def test_blocks_inline_and_skipped_content(self) -> None:
        markup = (
            "<h1>Title</h1><p>One <b>bold</b><br/>line.</p>"
            "<script>x()</script><p>Two<sup>3</sup>.</p>"
            '<aside epub:type="footnote"><p>A note.</p></aside>'
            '<span epub:type="pagebreak" title="12">12</span><p>Three &amp; four</p>'
            '<p>Image <img alt="a cat"/> here</p>'
        )
        assert blocks_of(markup) == [
            Block("Title", heading=True),
            Block("One bold"),
            Block("line."),
            Block("Two."),
            Block("Three & four"),
            Block("Image here"),
        ]

    def test_unclosed_skipped_elements_do_not_swallow_the_rest(self) -> None:
        assert blocks_of("<aside><p>note</aside><p>kept</p>") == [Block("kept")]


class TestEpub:
    def test_epub3_chapters_from_nav_and_title_not_read_twice(self) -> None:
        data = make_epub(
            [
                ("cover.xhtml", "<p>Cover page</p>"),
                ("c1.xhtml", "<h1>The Start</h1><p>First.</p>"),
                ("c1b.xhtml", "<p>Still chapter one.</p>"),
                ("c2.xhtml", "<h1>Later</h1><p>Second.</p>"),
            ],
            toc=[("c1.xhtml", "The Start"), ("c2.xhtml", "Later")],
            cover=True,
        )
        imported = import_bytes(data, "book.epub")
        book = imported.book
        assert (book.title, book.author) == ("A Test Book", "A. Writer")
        assert [c.title for c in book.chapters] == ["The Start", "Later"]
        assert texts(book.chapters[0]) == ["First.", "Still chapter one."]
        assert texts(book.chapters[1]) == ["Second."]
        assert (imported.kind, imported.cover, imported.cover_suffix) == (
            "epub",
            PNG,
            ".png",
        )
        assert imported.notes == [
            "skipped 1 page(s) before the first chapter in the contents"
        ]

    def test_epub2_ncx_and_meta_cover(self) -> None:
        data = make_epub(
            [("a.xhtml", "<p>Alpha.</p>"), ("b.xhtml", "<p>Beta.</p>")],
            toc=[("a.xhtml", "A"), ("b.xhtml", "B")],
            version=2,
            cover=True,
        )
        imported = import_bytes(data, "old.epub")
        assert [c.title for c in imported.book.chapters] == ["A", "B"]
        assert imported.cover == PNG

    def test_no_toc_titles_each_document_by_its_heading(self) -> None:
        data = make_epub(
            [("a.xhtml", "<h2>Heading A</h2><p>x.</p>"), ("b.xhtml", "<p>y.</p>")],
            toc=[],
        )
        book = import_bytes(data, "b.epub").book
        assert [c.title for c in book.chapters] == ["Heading A", "Chapter 2"]

    def test_drm_is_refused(self) -> None:
        encryption = (
            b'<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
            b'xmlns:enc="http://www.w3.org/2001/04/xmlenc#"><enc:EncryptedData>'
            b'<enc:EncryptionMethod Algorithm="http://www.w3.org/2001/04/xmlenc#aes128-cbc"/>'
            b"</enc:EncryptedData></encryption>"
        )
        data = make_epub(
            [("a.xhtml", "<p>x</p>")], extra={"META-INF/encryption.xml": encryption}
        )
        with pytest.raises(ImportRefused, match="DRM"):
            import_bytes(data, "locked.epub")

    def test_font_obfuscation_alone_is_not_drm(self) -> None:
        encryption = (
            b'<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
            b'xmlns:enc="http://www.w3.org/2001/04/xmlenc#"><enc:EncryptedData>'
            b'<enc:EncryptionMethod Algorithm="http://www.idpf.org/2008/embedding"/>'
            b"</enc:EncryptedData></encryption>"
        )
        data = make_epub(
            [("a.xhtml", "<p>x</p>")], extra={"META-INF/encryption.xml": encryption}
        )
        assert import_bytes(data, "fonts.epub").book.paragraph_count == 1

    @pytest.mark.parametrize(
        ("data", "fragment"),
        [
            (b"not a zip", "not a zip"),
            (b"PK\x05\x06" + b"\0" * 18, "missing META-INF/container.xml"),
        ],
    )
    def test_broken_archives_are_refused(self, data: bytes, fragment: str) -> None:
        with pytest.raises(ImportRefused, match=fragment):
            import_bytes(data, "bad.epub")

    def test_malformed_package_document(self) -> None:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr(
                "META-INF/container.xml",
                '<container><rootfiles><rootfile full-path="x.opf"/>'
                "</rootfiles></container>",
            )
            archive.writestr("x.opf", "<package><unclosed>")
        with pytest.raises(ImportRefused, match="malformed"):
            import_bytes(buffer.getvalue(), "bad.epub")


class TestPdf:
    def test_outline_furniture_and_hyphens(self) -> None:
        data = make_pdf(
            [
                [
                    "The Book",
                    "Chapter One",
                    "A long opening line of the text that runs on and",
                    "ends with a hyph-",
                    "enated word.",
                    "1",
                ],
                ["The Book", "Chapter Two", "Short.", "2"],
                ["The Book", "More of chapter two goes on.", "3"],
                ["The Book", "And the end.", "4"],
            ],
            outline=[("Chapter One", 0), ("Chapter Two", 1)],
            title="A PDF",
            author="Ann",
        )
        imported = import_bytes(data, "book.pdf")
        book = imported.book
        assert (book.title, book.author, imported.kind) == ("A PDF", "Ann", "pdf")
        assert [c.title for c in book.chapters] == ["Chapter One", "Chapter Two"]
        assert texts(book.chapters[0]) == [
            "A long opening line of the text that runs on and "
            "ends with a hyphenated word."
        ]
        assert "The Book" not in " ".join(texts(book.chapters[1]))
        assert imported.notes == []

    def test_no_outline_is_one_chapter_and_says_so(self) -> None:
        imported = import_bytes(
            make_pdf([["Some text in a file, long enough to count."]]), "notes.pdf"
        )
        assert imported.book.title == "notes"
        assert len(imported.book.chapters) == 1
        assert "no outline" in imported.notes[0]

    def test_a_scan_is_refused(self) -> None:
        with pytest.raises(ImportRefused, match="no text layer"):
            import_bytes(make_pdf([[], [], []]), "scan.pdf")

    def test_blank_pages_are_counted(self) -> None:
        imported = import_bytes(make_pdf([["Enough text on this page."], []]), "x.pdf")
        assert "1 page(s) had no text" in imported.notes[0]

    def test_garbage_is_refused(self) -> None:
        with pytest.raises(ImportRefused, match="cannot be read as a PDF"):
            import_bytes(b"%PDF-1.4 nonsense", "bad.pdf")


class TestMarkdown:
    def test_single_top_heading_is_the_title(self) -> None:
        source = (
            "# My Story\n\nPreface text.\n\n## Part One\n\nIt *began* with a "
            "[link](http://x).\n\n```\ncode()\n```\n\n### Aside\n\n"
            "- item one\n- item two\n\n    indented code\n    more code\n\n"
            "## Part Two\n\n> Quoted ![pic](a.png) words.\n"
        )
        imported = import_bytes(source.encode(), "story.md")
        book = imported.book
        assert book.title == "My Story"
        assert [c.title for c in book.chapters] == ["", "Part One", "Part Two"]
        assert texts(book.chapters[0]) == ["Preface text."]
        assert texts(book.chapters[1]) == [
            "It began with a link.",
            "Aside",
            "item one",
            "item two",
        ]
        assert texts(book.chapters[2]) == ["Quoted words."]
        assert imported.notes == ["skipped 2 code block(s)"]

    def test_front_matter_and_repeated_top_headings(self) -> None:
        source = '---\ntitle: "Real Title"\nauthor: Bo\n---\n# A\n\nx.\n\n# B\n\ny.\n'
        book = import_bytes(source.encode(), "f.md").book
        assert (book.title, book.author) == ("Real Title", "Bo")
        assert [c.title for c in book.chapters] == ["A", "B"]

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("**strong** and __also__", "strong and also"),
            ("*em* _em_ snake_case_name", "em em snake_case_name"),
            ("`code` ~~gone~~ <br/>", "code gone "),
            ("[ref][1] \\*literal\\*", "ref *literal*"),
        ],
    )
    def test_inline(self, text: str, expected: str) -> None:
        assert strip_inline(text) == expected


class TestDispatch:
    def test_scripts_and_text(self, tmp_path: Path) -> None:
        path = tmp_path / "tale.txt"
        path.write_text("@ann: Hello.\n\nNarration.", encoding="utf-8")
        imported = import_book(path)
        assert imported.kind == "script"
        assert imported.book.title == "tale"
        assert imported.book.chapters[0].paragraphs[0] == Paragraph("Hello.", "ann")

    def test_a_script_error_is_a_refusal_with_the_line(self) -> None:
        with pytest.raises(ImportRefused, match=r"x\.voxscript: line 1"):
            import_bytes(b"@ bad", "x.voxscript")

    def test_latin1_text(self) -> None:
        assert (
            import_bytes("Café.".encode("latin-1"), "a.txt")
            .book.chapters[0]
            .paragraphs[0]
            .text
            == "Café."
        )

    @pytest.mark.parametrize(
        ("data", "name", "fragment"),
        [
            (b"x", "a.docx", "not '.docx'"),
            (b"", "a.txt", "no text to read"),
        ],
    )
    def test_refusals(self, data: bytes, name: str, fragment: str) -> None:
        with pytest.raises(ImportRefused, match=fragment):
            import_bytes(data, name)

    def test_the_size_limit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import voxforge_core.longform.importers as importers

        monkeypatch.setattr(importers, "MAX_IMPORT_BYTES", 4 * 2**20)
        with pytest.raises(ImportRefused, match="over 4 MB"):
            import_bytes(b"x" * (4 * 2**20 + 1), "big.txt")

    def test_a_missing_file(self, tmp_path: Path) -> None:
        with pytest.raises(ImportRefused, match="not a file"):
            import_book(tmp_path / "none.epub")
