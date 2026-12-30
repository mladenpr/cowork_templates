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
STRUCTURE = re.compile(r"r|s|t|id|ref|sqref|spans|rsid\w*|paraid|textid|embed|link|"
                       r"contenttype|partname|ignorable|schemalocation")
COLOUR = re.compile(r"#?[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?")
# The addresses that the formats themselves are defined by.
STOCK = re.compile(
    r"(https?://(schemas\.openxmlformats\.org|schemas\.microsoft\.com|www\.w3\.org|"
    r"purl\.(oclc\.)?org|docs\.oasis-open\.org|openoffice\.org|"
    r"(www\.)?documentfoundation\.org)/|"
    r"urn:(schemas-microsoft-com|oasis|org:documentfoundation):)\S*|", re.I)
# Elements that every new file has, with the name the program gives them.
THEME = {"theme", "clrScheme", "fontScheme", "fmtScheme"}
PARAGRAPHS = {"p", "h", "si", "is", "text"}
XML = (".xml", ".rels", ".vml", ".rdf")
# Text that may hold a whole file: mails, flat Office and OpenDocument files.
ENCODED = re.compile(rb"base64|binary-?data|bindata", re.I)
INLINE = re.compile(rb"\bBI[\s\0/%].*?[\s\0\])>]ID[\s\0]", re.S)  # a picture within a PDF page
MAX_DEPTH = 3


class Content:
    """What one outgoing file holds."""

    def __init__(self):
        self.parts = []      # (where, text)
        self.unread = []     # what could not be inspected
        self.members = []    # (where, name, bytes) of every file inside


def clean(text):
    """Comparable text: no invisible characters, one space for any gap."""
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub("[\u00ad\u200b-\u200f\u2060\ufeff]", "", text)
    return re.sub(r"\s+", " ", text)


def unwrapped(text):
    """Without the line breaks and indentation between two elements."""
    return "" if "\n" in text and not text.strip() else text


def xml_text(root, names=()):
    """All text, with runs of one paragraph joined: Word splits words freely.

    names    the parts of the package; a link to one of them is no text
    """
    out, extras, shared, spaces = [], [], [False], {}

    def visit(el, inside):
        if not isinstance(el.tag, str):  # a remark lies between, not in, the text
            extras.append(el.text or "")
            return
        name = el.tag.rsplit("}", 1)[-1]
        if el.tag[0] == "{":
            space = el.tag[1:].split("}")[0]
            if not STOCK.fullmatch(space):
                spaces[space] = True
        for key, value in el.attrib.items():
            key = key.rsplit("}", 1)[-1].casefold()
            if key == "target":
                told = not any(("/" + n).endswith("/" + value.lstrip("./"))
                               for n in names)
            elif name in THEME and value in ("Office", "Office Theme"):
                told = False
            else:
                told = key in ATTRIBUTES or (
                    key == "val" and name.casefold() in WRITTEN) or (
                    not STRUCTURE.fullmatch(key) and not COLOUR.fullmatch(value)
                    and not STOCK.fullmatch(value) and any(map(str.isalpha, value)))
            if told:
                extras.append(value)
        paragraph = name in PARAGRAPHS
        # In a sheet, t="s" means the value is a position in another list.
        if el.text and not (name == "v" and shared[-1]):
            out.append(unwrapped(el.text))
        if name == "c":
            shared.append(el.get("t") == "s")
        for child in el:
            visit(child, inside or paragraph)
            if child.tail:
                out.append(unwrapped(child.tail))
        if name == "c":
            shared.pop()
        if paragraph or not inside or name in ("br", "tab", "cr"):
            out.append("\n")

    visit(root, False)
    return "".join(out) + "\n" + "\n".join(extras) + "\n" + "\n".join(spaces)


def parse(part):
    """The XML with its comments, which the usual parser drops."""
    return ET.fromstring(part, ET.XMLParser(target=ET.TreeBuilder(
        insert_comments=True, insert_pis=True)))


def inspect_zip(content, data, where, depth, office):
    others = []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        office = office or zf.namelist()[:1] == ["mimetype"]
        remarks = [zf.comment, *(info.comment for info in zf.infolist())]
        # "word/" is a name the format gives, not one that somebody wrote.
        named = [re.sub("^(word|xl|ppt)/", "", n) if office else n
                 for n in zf.namelist()]
        content.parts.append((f"{where}: names of the files inside", "\n".join(
            named + [r.decode("utf-8", "replace") for r in remarks])))
        for info in zf.infolist():
            if info.is_dir():
                continue
            name, place = info.filename, f"{where}: {info.filename}"
            try:
                part = zf.read(info)
            except (RuntimeError, zipfile.BadZipFile, NotImplementedError) as error:
                content.unread.append(f"{place} ({error})")
                content.members.append((place, name, b""))  # its name still counts
                continue
            content.members.append((place, name, part))
            if office and name.casefold().endswith(XML):
                try:
                    text = xml_text(parse(part), zf.namelist())
                except (ET.ParseError, RecursionError):
                    text = re.sub(r"<[^>]*>", "", part.decode("utf-8", "replace"))
                    content.unread.append(f"{place} is damaged; read roughly")
                content.parts.append((place, text))
                encoded(content, part, place)
            elif not office or "/embeddings/" in name or zipfile.is_zipfile(
                    io.BytesIO(part)):
                inspect_bytes(content, name, part, place, depth + 1)
            elif name != "mimetype":
                others.append(name.rsplit("/", 1)[-1])
    if others:
        content.unread.append(f"{where}: {len(others)} picture(s) or other "
                              f"object(s): {', '.join(others)}")


def solid(value):
    """A PDF value itself; it may be stored directly or as a reference."""
    return value.get_object() if hasattr(value, "get_object") else value


def pdf_object(item, texts, files, others):
    """Sort one object of a PDF: into texts, files, or what cannot be read."""
    if isinstance(item, bytes):
        texts.append(item.decode("latin-1"))
    elif isinstance(item, str):
        texts.append(str(item))
    if not isinstance(item, dict):
        return
    kind = item.get("/Subtype")
    if kind == "/Image" or item.get("/Type") in ("/3D", "/Sound"):
        others.append("a picture" if kind == "/Image" else "a model or sound")
        # As JPEG alone, the bytes are those of the file it was made from.
        if solid(item.get("/Filter")) in ("/DCTDecode", ["/DCTDecode"]):
            files.append(("", bytes(getattr(item, "_data", b""))))
    for stream in map(solid, (solid(item.get("/EF")) or {}).values()):
        name = str(solid(item.get("/UF")) or solid(item.get("/F")) or "unnamed")
        try:
            files.append((name, stream.get_data()))
        except Exception:  # its name still counts
            files.append((name, None))
    if hasattr(item, "get_data"):
        if item.get("/Type") == "/Metadata":
            texts.append(xml_text(parse(item.get_data())))
        elif (kind == "/Form" or "/PatternType" in item) and INLINE.search(item.get_data()):
            others.append("a picture")


def pdf_objects(reader):
    """(texts, files, others) of a PDF beside its pages. One damaged object does
    not hide the rest.

    texts    properties, bookmarks, notes, links, form fields, picture
             descriptions, layer names
    files    (name, bytes) of attached files, and of pictures kept as JPEG
    others   what is there and cannot be read or compared
    """
    texts, files, others, seen, todo = [], [], [], set(), [reader.trailer]
    while todo:
        item = todo.pop()
        try:
            if hasattr(item, "idnum"):
                if (item.idnum, item.generation) in seen:
                    continue
                seen.add((item.idnum, item.generation))
                item = item.get_object()
            if isinstance(item, (dict, list)):
                todo += item.values() if isinstance(item, dict) else item
            pdf_object(item, texts, files, others)
        except Exception as error:  # pypdf raises many kinds on odd files
            others.append(f"a damaged object ({type(error).__name__})")
    return texts, files, others


def inspect_pdf(content, data, where, depth):
    reader_cls = extract_text.load_pypdf()
    if reader_cls is None:
        content.unread.append(f"{where}: the whole PDF (pypdf is not installed)")
        return
    reader = reader_cls(io.BytesIO(data))
    if getattr(reader, "is_encrypted", False) and not reader.decrypt(""):
        content.unread.append(f"{where}: the whole PDF (encrypted)")
        return
    texts, files, others = pdf_objects(reader)
    content.parts.append((f"{where}: properties, bookmarks, notes and form fields",
                          "\n".join(texts)))
    # One attachment is often listed under two names.
    for name, part in dict.fromkeys(files):
        place = f"{where}: {name or 'picture'}"
        content.members.append((place, name, part or b""))
        if name:
            content.parts.append((f"{place}: file name", name))
        if part is None:
            content.unread.append(f"{place}: cannot be read")
        elif name:
            inspect_bytes(content, name, part, place, depth + 1)
    empty = []
    for n, page in enumerate(reader.pages, 1):
        text = page.extract_text() or ""
        # A line break may split a word, with or without a hyphen.
        content.parts.append((f"{where}: page {n}",
                              text + "\n\n" + re.sub(r"-?\n", "", text)))
        if len(text.strip()) < extract_text.TEXTLESS_PAGE_CHARS:
            empty.append(n)
        contents = page.get_contents()  # false as a condition, also if it holds text
        if contents is not None and INLINE.search(contents.get_data()):
            others.append("a picture")
    if empty:
        content.unread.append(f"{where}: page(s) {extract_text.page_ranges(empty)} "
                              f"have almost no text and may be scans")
    for what in dict.fromkeys(others):
        content.unread.append(f"{where}: {what} ({others.count(what)} in the PDF)")


def encoded(content, data, where):
    if ENCODED.search(data.replace(b"\0", b"")):  # UTF-16 too
        content.unread.append(f"{where}: may hold files or pictures as encoded text")


def inspect_bytes(content, name, data, where, depth=0):
    ext = "." + name.rsplit(".", 1)[-1].casefold() if "." in name else ""
    if depth > MAX_DEPTH:
        content.unread.append(f"{where}: packed too deeply")
        return
    try:
        if ext in extract_text.PDF_EXT or data.startswith(b"%PDF-"):
            return inspect_pdf(content, data, where, depth)
        if zipfile.is_zipfile(io.BytesIO(data)):
            return inspect_zip(content, data, where, depth, ext in OFFICE)
    except Exception as error:  # a file that cannot be read is reported, whatever it is
        content.unread.append(f"{where}: {type(error).__name__}: {error}")
    if ext in extract_text.TEXT_EXT:
        encoded(content, data, where)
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
