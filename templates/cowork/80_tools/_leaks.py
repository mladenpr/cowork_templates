"""_leaks.py — is another job's name in what goes out?

`inspect` turns a file into searchable text: body, headers and footers, notes,
comments, deleted text still in the file, hidden sheets, link targets, picture
descriptions and properties. Parts nobody changed since the shell was copied are
read like the rest. What cannot be read, such as a picture, is returned by name
and is never passed over silently.

`find` looks for terms without regard to case, spacing or accents' encoding,
and also inside longer words: a false alarm costs one question, a missed name
cannot be recalled.
"""

import io
import re
import unicodedata
import zipfile
from xml.etree import ElementTree as ET

import extract_text

OFFICE = (extract_text.WORD_EXT | extract_text.EXCEL_EXT | extract_text.PPT_EXT)
ATTRIBUTES = {"descr", "title", "name", "target", "author", "tooltip",
              "displayname", "alt", "string"}
# Of no interest to a reader and full of numbers that match numeric terms.
PLUMBING = re.compile(r"(^|/)(styles|theme\d*|settings|webSettings|fontTable|"
                      r"numbering|calcChain|tableStyles|presProps|viewProps|"
                      r"\[Content_Types\])\.xml$")
MAX_DEPTH = 3


class Content:
    """What one outgoing file holds."""

    def __init__(self):
        self.parts = []      # (where, text)
        self.unread = []     # what could not be inspected
        self.members = []    # (name, bytes) of files packed inside


def clean(text):
    """Comparable text: no invisible characters, one space for any gap."""
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub("[\u00ad\u200b-\u200f\u2060\ufeff]", "", text)
    return re.sub(r"\s+", " ", text)


def xml_text(root):
    """All text, with runs of one paragraph joined: Word splits words freely."""
    out = []

    def visit(el, inside):
        name = el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""
        for key, value in el.attrib.items():
            if key.rsplit("}", 1)[-1].casefold() in ATTRIBUTES:
                extras.append(value)
        paragraph = name in ("p", "si")
        # In a sheet, t="s" means the value is a position in another list.
        if el.text and not (name == "v" and shared[-1]):
            out.append(el.text)
        if name == "c":
            shared.append(el.get("t") == "s")
        for child in el:
            visit(child, inside or paragraph)
            if child.tail:
                out.append(child.tail)
        if name == "c":
            shared.pop()
        if paragraph or not inside or name in ("br", "tab", "cr"):
            out.append("\n")

    extras, shared = [], [False]
    visit(root, False)
    return "".join(out) + "\n" + "\n".join(extras)


def inspect_zip(content, data, where, depth, office):
    pictures = 0
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename
            try:
                part = zf.read(info)
            except (RuntimeError, zipfile.BadZipFile, NotImplementedError) as error:
                content.unread.append(f"{where}: {name} ({error})")
                continue
            if not office:
                content.members.append((name, part))
                inspect_bytes(content, name, part, f"{where}: {name}", depth + 1)
            elif name.endswith((".xml", ".rels", ".vml")):
                if PLUMBING.search(name):
                    continue
                try:
                    text = xml_text(ET.fromstring(part))
                except (ET.ParseError, RecursionError):
                    text = re.sub(r"<[^>]*>", "", part.decode("utf-8", "replace"))
                    content.unread.append(f"{where}: {name} is damaged; read roughly")
                content.parts.append((f"{where}: {name}", text))
            elif "/embeddings/" in name:
                content.members.append((name.rsplit("/", 1)[-1], part))
                inspect_bytes(content, name, part, f"{where}: {name}", depth + 1)
            elif "printerSettings" not in name:
                pictures += 1
    if pictures:
        content.unread.append(f"{where}: {pictures} picture(s) or other object(s)")


def solid(value):
    """A PDF value itself; it may be stored directly or as a reference."""
    return value.get_object() if hasattr(value, "get_object") else value


def has_picture(holder, depth=0):
    """Pictures of a page or form, also inside the forms it uses."""
    resources = solid(holder.get("/Resources")) or {}
    for item in (solid(resources.get("/XObject")) or {}).values():
        item = solid(item)
        if item.get("/Subtype") == "/Image" or (
                depth < 5 and has_picture(item, depth + 1)):
            return True
    return False


def inspect_pdf(content, data, where):
    reader_cls = extract_text.load_pypdf()
    if reader_cls is None:
        content.unread.append(f"{where}: the whole PDF (pypdf is not installed)")
        return
    reader = reader_cls(io.BytesIO(data))
    if getattr(reader, "is_encrypted", False) and not reader.decrypt(""):
        content.unread.append(f"{where}: the whole PDF (encrypted)")
        return
    content.parts.append((f"{where}: properties", "\n".join(
        str(v) for v in (reader.metadata or {}).values())))
    empty, pictures = [], []
    for n, page in enumerate(reader.pages, 1):
        text = page.extract_text() or ""
        # A line break may split a word, with or without a hyphen.
        content.parts.append((f"{where}: page {n}",
                              text + "\n\n" + re.sub(r"-?\n", "", text)))
        if len(text.strip()) < extract_text.TEXTLESS_PAGE_CHARS:
            empty.append(n)
        try:
            if has_picture(page):
                pictures.append(n)
            for note in solid(page.get("/Annots")) or []:
                note = solid(note)
                link = (solid(note.get("/A")) or {}).get("/URI", "")
                content.parts.append((f"{where}: note or form field on page {n}",
                                      f"{note.get('/Contents', '')}\n{link}\n"
                                      f"{note.get('/V', '')}"))
        except Exception as error:  # pypdf raises many kinds on odd files
            content.unread.append(f"{where}: objects on page {n} ({error})")
    if empty:
        content.unread.append(f"{where}: page(s) {extract_text.page_ranges(empty)} "
                              f"have almost no text and may be scans")
    if pictures:
        content.unread.append(f"{where}: pictures on page(s) "
                              f"{extract_text.page_ranges(pictures)}")
    try:
        attached = dict(reader.attachments)
    except Exception:
        attached = {}
    if attached:
        content.unread.append(f"{where}: attached file(s) {', '.join(attached)}")


def inspect_bytes(content, name, data, where, depth=0):
    ext = "." + name.rsplit(".", 1)[-1].casefold() if "." in name else ""
    if depth > MAX_DEPTH:
        content.unread.append(f"{where}: packed too deeply")
        return
    try:
        if ext in extract_text.PDF_EXT:
            return inspect_pdf(content, data, where)
        if zipfile.is_zipfile(io.BytesIO(data)):
            return inspect_zip(content, data, where, depth, ext in OFFICE)
    except Exception as error:  # a file that cannot be read is reported, whatever it is
        content.unread.append(f"{where}: {type(error).__name__}: {error}")
    if ext in extract_text.TEXT_EXT:
        encoding = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8"
        text = data.decode(encoding, "replace")
        content.parts.append((where, text))
        if "\ufffd" in text:
            content.parts.append((where, data.decode("latin-1")))
        return
    # Old Office files, mails and drawings: uncompressed text can still be
    # found, but not finding it proves nothing.
    content.parts.append((where, data.decode("latin-1")))
    content.parts.append((where, data.decode("utf-16-le", "ignore")))
    if not any(u.startswith(where) for u in content.unread):
        content.unread.append(f"{where}: the whole file ({ext or 'no extension'})")


def inspect(name, data):
    content = Content()
    content.parts.append((f"{name}: file name", name))
    inspect_bytes(content, name, data, name)
    return content


def find(terms, content):
    """[(term, where)], one per place, for terms in the content."""
    hits = []
    parts = [(where, clean(text)) for where, text in content.parts]
    for term in terms:
        words = clean(term).split()
        if not words:
            continue
        pattern = re.compile(r"\s*".join(map(re.escape, words)))
        seen = dict.fromkeys(where for where, text in parts if pattern.search(text))
        hits += [(term, where) for where in seen]
    return hits
