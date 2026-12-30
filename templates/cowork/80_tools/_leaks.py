"""_leaks.py — is another job's name in what goes out?

`inspect` turns a file into searchable text: body, headers and footers, notes,
comments, deleted text still in the file, hidden sheets, link targets, picture
descriptions and properties. Parts nobody changed since the shell was copied are
read like the rest. What cannot be read, such as a picture, is returned by name
and is never passed over silently. Only layout is left out: bare numbers and
colours in formatting attributes, cell positions and the program's own IDs.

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

ODF = {".odt", ".ods", ".odp", ".odg", ".ott", ".ots", ".otp"}
OFFICE = (extract_text.WORD_EXT | extract_text.EXCEL_EXT | extract_text.PPT_EXT
          | ODF)
# Attributes read whatever they hold.
ATTRIBUTES = {"descr", "title", "name", "target", "author", "tooltip",
              "displayname", "displaytext", "value", "alt", "string", "instr", "v"}
# Elements whose `val` is text somebody wrote, also when it is only a number.
WRITTEN = {"alias", "tag", "lvltext", "docvar", "name", "default", "result",
           "listentry", "helptext", "statustext"}
# Any other attribute is read if it has a letter in it, except these, which can
# only hold a cell position or an ID that the program made itself.
STRUCTURE = re.compile(r"r|s|t|id|ref|sqref|spans|rsid\w*|paraid|textid|embed|link")
COLOUR = re.compile(r"#?[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?")
PARAGRAPHS = {"p", "h", "si", "is", "text"}
STANDARD = re.compile(r"openxmlformats|microsoft|w3\.org|purl\.org|oasis|"
                      r"openoffice|^$")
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
        if name and el.tag[0] == "{":
            space = el.tag[1:].split("}")[0]
            if not STANDARD.search(space):
                spaces[space] = True
        for key, value in el.attrib.items():
            key = key.rsplit("}", 1)[-1].casefold()
            if key in ATTRIBUTES or (key == "val" and name.casefold() in WRITTEN) or (
                    not STRUCTURE.fullmatch(key) and not COLOUR.fullmatch(value)
                    and any(map(str.isalpha, value))):
                extras.append(value)
        paragraph = name in PARAGRAPHS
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

    extras, shared, spaces = [], [False], {}
    visit(root, False)
    return "".join(out) + "\n" + "\n".join(extras) + "\n" + "\n".join(spaces)


def parse(part):
    """The XML with its comments, which the usual parser drops."""
    return ET.fromstring(part, ET.XMLParser(target=ET.TreeBuilder(
        insert_comments=True, insert_pis=True)))


def inspect_zip(content, data, where, depth, office):
    pictures = 0
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        office = office or zf.namelist()[:1] == ["mimetype"]
        remarks = [zf.comment, *(info.comment for info in zf.infolist())]
        content.parts.append((f"{where}: names of the files inside", "\n".join(
            zf.namelist() + [r.decode("utf-8", "replace") for r in remarks])))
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
            elif name.casefold().endswith((".xml", ".rels", ".vml", ".rdf")):
                try:
                    text = xml_text(parse(part))
                except (ET.ParseError, RecursionError):
                    text = re.sub(r"<[^>]*>", "", part.decode("utf-8", "replace"))
                    content.unread.append(f"{where}: {name} is damaged; read roughly")
                content.parts.append((f"{where}: {name}", text))
            elif "/embeddings/" in name:
                content.members.append((name.rsplit("/", 1)[-1], part))
                inspect_bytes(content, name, part, f"{where}: {name}", depth + 1)
            elif name == "mimetype":
                content.parts.append((f"{where}: {name}", part.decode("latin-1")))
            else:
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


def pdf_strings(reader):
    """Every piece of text in a PDF that is not on a page: properties,
    bookmarks, notes, links, form fields, picture descriptions, layer names."""
    out, seen, todo = [], set(), [reader.trailer]
    while todo:
        item = todo.pop()
        if hasattr(item, "idnum"):
            if (item.idnum, item.generation) in seen:
                continue
            seen.add((item.idnum, item.generation))
            item = item.get_object()
        if isinstance(item, dict):
            todo += item.values()
            if item.get("/Type") == "/Metadata" and hasattr(item, "get_data"):
                out.append(xml_text(parse(item.get_data())))
        elif isinstance(item, list):
            todo += item
        elif isinstance(item, bytes):
            out.append(item.decode("latin-1"))
        elif isinstance(item, str):
            out.append(str(item))
    return out


def inspect_pdf(content, data, where):
    reader_cls = extract_text.load_pypdf()
    if reader_cls is None:
        content.unread.append(f"{where}: the whole PDF (pypdf is not installed)")
        return
    reader = reader_cls(io.BytesIO(data))
    if getattr(reader, "is_encrypted", False) and not reader.decrypt(""):
        content.unread.append(f"{where}: the whole PDF (encrypted)")
        return
    try:
        text = "\n".join(pdf_strings(reader))
        content.parts.append((f"{where}: properties, bookmarks, notes and form "
                              f"fields", text))
    except Exception as error:  # pypdf raises many kinds on odd files
        content.unread.append(f"{where}: properties, bookmarks, notes and form "
                              f"fields ({error})")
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
    except Exception as error:
        attached = {f"unknown ({error})": b""}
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
        if "\0" in text:
            for wide in ("utf-16-le", "utf-16-be"):
                content.parts.append((where, data.decode(wide, "replace")))
            content.unread.append(f"{where}: its encoding is not certain")
        if ext == ".xml":
            try:
                content.parts.append((where, xml_text(parse(data))))
            except (ET.ParseError, RecursionError):
                content.unread.append(f"{where}: damaged; read roughly")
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
