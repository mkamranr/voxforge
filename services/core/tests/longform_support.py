"""Small EPUBs and PDFs, built at test time so none is committed."""

from __future__ import annotations

import io
import struct
import zipfile
import zlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from voxforge_core.media.probe import MediaProbe, VideoStream

__all__ = ["PNG", "StubMedia", "make_epub", "make_pdf"]

_CONTAINER = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>"""


def _png(width: int = 8, height: int = 8) -> bytes:
    """A real, solid-colour RGB PNG, chunk lengths and CRCs computed."""

    def chunk(kind: bytes, body: bytes) -> bytes:
        crc = zlib.crc32(kind + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    pixel = bytes((0x20, 0x60, 0xC0))
    rows = b"".join(bytes(1) + pixel * width for _ in range(height))
    return (
        bytes((0x89,))
        + b"PNG"
        + bytes((13, 10, 26, 10))
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


#: A small cover image that ffmpeg, not only lenient readers, accepts.
PNG = _png()


def make_epub(
    documents: Sequence[tuple[str, str]],
    *,
    toc: Sequence[tuple[str, str]] | None = None,
    version: int = 3,
    title: str = "A Test Book",
    author: str = "A. Writer",
    cover: bool = False,
    extra: dict[str, bytes] | None = None,
) -> bytes:
    """An EPUB of ``documents`` (file name, XHTML body), in spine order.

    ``toc`` lists (file name, title); ``None`` makes one entry per document,
    titled from its file name. EPUB 3 gets a ``nav`` document, EPUB 2 an NCX.
    """
    entries = (
        list(toc) if toc is not None else [(n, n.split(".")[0]) for n, _ in documents]
    )
    items = [
        f'<item id="d{i}" href="text/{name}" media-type="application/xhtml+xml"/>'
        for i, (name, _) in enumerate(documents)
    ]
    spine = "".join(f'<itemref idref="d{i}"/>' for i in range(len(documents)))
    if version == 3:
        items.append(
            '<item id="nav" href="nav.xhtml" '
            'media-type="application/xhtml+xml" properties="nav"/>'
        )
        spine_attr = ""
    else:
        items.append(
            '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
        )
        spine_attr = ' toc="ncx"'
    meta = ""
    if cover:
        items.append(
            '<item id="cover" href="cover.png" media-type="image/png" '
            + ('properties="cover-image"/>' if version == 3 else "/>")
        )
        meta = '<meta name="cover" content="cover"/>' if version == 2 else ""
    opf = f"""<?xml version="1.0"?>
<package xmlns="http://www.idpf.org/2007/opf" version="{version}.0">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>{title}</dc:title><dc:creator>{author}</dc:creator>{meta}
  </metadata>
  <manifest>{"".join(items)}</manifest>
  <spine{spine_attr}>{spine}</spine>
</package>"""

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr("META-INF/container.xml", _CONTAINER)
        archive.writestr("OEBPS/content.opf", opf)
        for name, body in documents:
            archive.writestr(
                f"OEBPS/text/{name}",
                f'<html xmlns="http://www.w3.org/1999/xhtml" '
                f'xmlns:epub="http://www.idpf.org/2007/ops"><head><title>x</title>'
                f"</head><body>{body}</body></html>",
            )
        if version == 3:
            links = "".join(f'<li><a href="text/{n}">{t}</a></li>' for n, t in entries)
            archive.writestr(
                "OEBPS/nav.xhtml",
                '<html xmlns="http://www.w3.org/1999/xhtml" '
                'xmlns:epub="http://www.idpf.org/2007/ops"><body>'
                f'<nav epub:type="toc"><ol>{links}</ol></nav></body></html>',
            )
        else:
            points = "".join(
                f'<navPoint id="p{i}"><navLabel><text>{t}</text></navLabel>'
                f'<content src="text/{n}"/></navPoint>'
                for i, (n, t) in enumerate(entries)
            )
            archive.writestr(
                "OEBPS/toc.ncx",
                '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
                f"<navMap>{points}</navMap></ncx>",
            )
        if cover:
            archive.writestr("OEBPS/cover.png", PNG)
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(
    pages: Sequence[Sequence[str]],
    *,
    outline: Sequence[tuple[str, int]] = (),
    title: str | None = None,
    author: str | None = None,
) -> bytes:
    """A PDF with one text line per entry in each page, Helvetica 11 pt.

    An empty page list entry makes a page with no text, like a scan.
    """
    from pypdf import PdfWriter
    from pypdf.generic import (
        DecodedStreamObject,
        DictionaryObject,
        NameObject,
    )

    writer = PdfWriter()
    font = writer._add_object(  # the public API has no font helper
        DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
    )
    for lines in pages:
        page = writer.add_blank_page(width=612, height=792)
        operations = ["BT", "/F1 11 Tf", "14 TL", "72 740 Td"]
        for line in lines:
            operations += [f"({_escape(line)}) Tj", "T*"]
        operations.append("ET")
        stream = DecodedStreamObject()
        stream.set_data("\n".join(operations).encode("latin-1"))
        page[NameObject("/Contents")] = writer._add_object(stream)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
    for name, page_number in outline:
        writer.add_outline_item(title=name, page_number=page_number)
    metadata = {}
    if title:
        metadata["/Title"] = title
    if author:
        metadata["/Author"] = author
    if metadata:
        writer.add_metadata(metadata)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


@dataclass
class StubMedia:
    """Records each .m4b it is asked for and writes a placeholder."""

    encoded: list[dict[str, object]] = field(default_factory=list)
    retimed: list[Path] = field(default_factory=list)
    #: Whether the written file is found to carry its cover.
    cover_kept: bool = True

    def probe(self, source: Path) -> MediaProbe:
        video = (VideoStream(1, "png", 8, 8, None),) if self.cover_kept else ()
        return MediaProbe(duration_s=1.0, audio=(), video=video)

    def retime(
        self, source: Path, destination: Path, *, speed: float, sample_rate_hz: int
    ) -> None:  # pragma: no cover - the fake engine speaks at the book's rate
        self.retimed.append(source)

    def encode_audiobook(
        self,
        chapter_list: Path,
        metadata: Path,
        destination: Path,
        *,
        cover: Path | None = None,
        should_stop: object = None,
    ) -> None:
        self.encoded.append(
            {
                "list": chapter_list.read_text("utf-8"),
                "metadata": metadata.read_text("utf-8"),
                "cover": cover,
            }
        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"m4b")
