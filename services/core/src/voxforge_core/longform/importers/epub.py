"""EPUB 2 and 3, read with the standard library (ADR-026).

An EPUB is a zip: ``META-INF/container.xml`` names the package document
(OPF), whose spine lists the content documents in reading order. Chapter
titles come from the table of contents: the EPUB 3 ``nav`` document, else the
EPUB 2 NCX.

**A chapter starts at each content document the table of contents names.**
Documents it does not name continue the chapter before them, because
publishers split long chapters across files. Documents before the first named
one (cover, title page, copyright) are skipped, and the import says how many.

XML is parsed with ``defusedxml``: an EPUB is untrusted input, and entity
expansion or external entities are refused rather than resolved.

Reading is bounded: member count and sizes are checked before anything is
decompressed, so a zip bomb is refused rather than inflated.
"""

from __future__ import annotations

import io
import posixpath
import zipfile
from html.parser import HTMLParser
from urllib.parse import unquote
from xml.etree import ElementTree

from defusedxml import ElementTree as SafeElementTree
from defusedxml.common import DefusedXmlException

from voxforge_core.longform.book import Paragraph, make_book, normalise_text
from voxforge_core.longform.importers import Imported, ImportRefused
from voxforge_core.longform.importers.xhtml import blocks_of

__all__ = ["read_epub"]

_MAX_MEMBERS = 10_000
_MAX_MEMBER_BYTES = 64 * 1024 * 1024
_MAX_TOTAL_BYTES = 512 * 1024 * 1024
#: Font obfuscation, which every reading system undoes and which hides no text.
_FONT_OBFUSCATION = frozenset(
    {"http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC"}
)
_OPF = "{http://www.idpf.org/2007/opf}"
_DC = "{http://purl.org/dc/elements/1.1/}"
_NCX = "{http://www.daisy.org/z3986/2005/ncx/}"
_ENC = "{http://www.w3.org/2001/04/xmlenc#}"
_COVER_TYPES = {"image/jpeg": ".jpg", "image/png": ".png"}


class _Archive:
    """The zip, read within limits."""

    def __init__(self, data: bytes, name: str) -> None:
        try:
            self.zip = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            raise ImportRefused(f"{name} is not a valid EPUB (not a zip)") from None
        infos = self.zip.infolist()
        if len(infos) > _MAX_MEMBERS:
            raise ImportRefused(f"{name} has {len(infos)} files inside; too many")
        if sum(info.file_size for info in infos) > _MAX_TOTAL_BYTES:
            raise ImportRefused(f"{name} unpacks to over 512 MB; refusing")
        self.names = {info.filename for info in infos}
        self.name = name

    def read(self, member: str) -> bytes:
        if member not in self.names:
            raise ImportRefused(f"{self.name} is missing {member}")
        if self.zip.getinfo(member).file_size > _MAX_MEMBER_BYTES:
            raise ImportRefused(f"{self.name}: {member} is too large")
        try:
            return self.zip.read(member)
        except (zipfile.BadZipFile, OSError, ValueError) as error:
            raise ImportRefused(
                f"{self.name}: cannot read {member} ({error})"
            ) from None

    def xml(self, member: str) -> ElementTree.Element:
        try:
            element: ElementTree.Element = SafeElementTree.fromstring(self.read(member))
            return element
        except (ElementTree.ParseError, DefusedXmlException) as error:
            raise ImportRefused(
                f"{self.name}: {member} is malformed ({error})"
            ) from None


def _refuse_drm(archive: _Archive) -> None:
    if "META-INF/rights.xml" in archive.names:
        raise ImportRefused(f"{archive.name} is DRM-protected; VoxForge cannot read it")
    if "META-INF/encryption.xml" not in archive.names:
        return
    root = archive.xml("META-INF/encryption.xml")
    for method in root.iter(f"{_ENC}EncryptionMethod"):
        if method.get("Algorithm") not in _FONT_OBFUSCATION:
            raise ImportRefused(
                f"{archive.name} is DRM-protected; VoxForge cannot read it"
            )


def _resolve(base: str, href: str) -> str:
    path = unquote(href.split("#", 1)[0])
    return (
        posixpath.normpath(posixpath.join(base, path))
        if base
        else posixpath.normpath(path)
    )


class _NavReader(HTMLParser):
    """The links in an EPUB 3 ``nav epub:type="toc"``, in order."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.entries: list[tuple[str, str]] = []
        self._depth = 0
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "nav":
            kinds = (values.get("epub:type") or "").split()
            if self._depth or "toc" in kinds:
                self._depth += 1
        elif tag == "a" and self._depth and values.get("href"):
            self._href, self._text = values["href"], []

    def handle_endtag(self, tag: str) -> None:
        if tag == "nav" and self._depth:
            self._depth -= 1
        elif tag == "a" and self._href is not None:
            self.entries.append((self._href, normalise_text("".join(self._text))))
            self._href = None

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._text.append(data)


def _titles(
    archive: _Archive,
    base: str,
    manifest: dict[str, tuple[str, str, str]],
    ncx_id: str | None,
) -> dict[str, str]:
    """Content document → its chapter title, the first entry naming it."""
    entries: list[tuple[str, str]] = []
    nav = next((item for item in manifest.values() if "nav" in item[2].split()), None)
    if nav is not None:
        reader = _NavReader()
        reader.feed(archive.read(nav[0]).decode("utf-8", "replace"))
        nav_base = posixpath.dirname(nav[0])
        entries = [(_resolve(nav_base, href), text) for href, text in reader.entries]
    elif ncx_id and ncx_id in manifest:
        ncx = manifest[ncx_id][0]
        root = archive.xml(ncx)
        ncx_base = posixpath.dirname(ncx)
        for point in root.iter(f"{_NCX}navPoint"):
            label = point.find(f"{_NCX}navLabel/{_NCX}text")
            content = point.find(f"{_NCX}content")
            if content is not None and content.get("src"):
                text = normalise_text(label.text or "") if label is not None else ""
                entries.append((_resolve(ncx_base, content.get("src", "")), text))
    titles: dict[str, str] = {}
    for path, text in entries:
        titles.setdefault(path, text)
    return titles


def _cover(
    archive: _Archive,
    opf: ElementTree.Element,
    manifest: dict[str, tuple[str, str, str]],
) -> tuple[bytes | None, str | None]:
    item = next((i for i in manifest.values() if "cover-image" in i[2].split()), None)
    if item is None:
        meta = next(
            (m for m in opf.iter(f"{_OPF}meta") if m.get("name") == "cover"), None
        )
        item = manifest.get(meta.get("content", "")) if meta is not None else None
    if item is None or item[1] not in _COVER_TYPES or item[0] not in archive.names:
        return None, None
    return archive.read(item[0]), _COVER_TYPES[item[1]]


def read_epub(data: bytes, name: str) -> Imported:
    """Import an EPUB's bytes. ``name`` is used in messages and as a title."""
    archive = _Archive(data, name)
    _refuse_drm(archive)
    container = archive.xml("META-INF/container.xml")
    rootfile = next(
        (
            r
            for r in container.iter()
            if r.tag.endswith("rootfile") and r.get("full-path")
        ),
        None,
    )
    if rootfile is None:
        raise ImportRefused(f"{name}: container.xml names no package document")
    opf_path = rootfile.get("full-path", "")
    opf = archive.xml(opf_path)
    base = posixpath.dirname(opf_path)

    manifest = {
        item.get("id", ""): (
            _resolve(base, item.get("href", "")),
            item.get("media-type", ""),
            item.get("properties", ""),
        )
        for item in opf.iter(f"{_OPF}item")
    }
    spine = opf.find(f"{_OPF}spine")
    if spine is None:
        raise ImportRefused(f"{name}: the package document has no spine")
    titles = _titles(archive, base, manifest, spine.get("toc"))

    chapters: list[tuple[str, list[Paragraph]]] = []
    skipped = 0
    for ref in spine.iter(f"{_OPF}itemref"):
        item = manifest.get(ref.get("idref", ""))
        if item is None or ref.get("linear") == "no" or "nav" in item[2].split():
            continue
        blocks = blocks_of(archive.read(item[0]).decode("utf-8", "replace"))
        if item[0] in titles or not titles:
            fallback = next((b.text for b in blocks if b.heading), "")
            title = titles.get(item[0]) or fallback or f"Chapter {len(chapters) + 1}"
            chapters.append((title, []))
            # The heading that repeats the title would be read twice.
            if (
                blocks
                and blocks[0].heading
                and blocks[0].text.casefold() == title.casefold()
            ):
                blocks = blocks[1:]
        elif not chapters:
            skipped += 1
            continue
        chapters[-1][1].extend(Paragraph(block.text) for block in blocks)

    title_element = opf.find(f".//{_DC}title")
    creator = opf.find(f".//{_DC}creator")
    book = make_book(
        (title_element.text or "") if title_element is not None else name,
        (creator.text or "") if creator is not None else "",
        chapters,
    )
    cover, suffix = _cover(archive, opf, manifest)
    notes = (
        [f"skipped {skipped} page(s) before the first chapter in the contents"]
        if skipped
        else []
    )
    return Imported(book, "epub", cover, suffix, notes)
