"""_control.py — what the commands read from the files people write.

These are ordinary Markdown files. Only a few parts are read, by heading:

- PROJECT.md, "Internal only": files that must never leave.
- documents/<slug>.md, "Shell and examples used", "Outline", "Requirements".
- datasets/<name>.md, "Terms to check for".

Lines starting with > are guidance and are never read. Everything else in these
parts is a safeguard written by hand, so a part that is missing, or a line in it
that cannot be understood, stops the command and is named. Nothing is skipped:
a safeguard must not pass because a heading was renamed or a dash forgotten.
"""

import re
from pathlib import Path

from _layout import CONTEXT
from _names import existing, identity

DOCUMENTS = f"{CONTEXT}/documents"
DATASETS = f"{CONTEXT}/datasets"
CASES = f"{CONTEXT}/cases"
PROJECT = f"{CONTEXT}/PROJECT.md"
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*$")
TICKED = re.compile(r"`([^`]+)`")


class ControlError(ValueError):
    """A context file does not say what a command needs to know."""


def read(root, rel):
    try:
        return (Path(root) / rel).read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ControlError(f"{rel} does not exist") from None


def section(text, title, rel="the file"):
    """Lines under the heading starting with `title`, without guidance; None if
    there is no such heading. Two of them are an error: one would be ignored."""
    if sum(bool(m and identity(m.group(2)).startswith(identity(title)))
           for m in map(HEADING.match, text.splitlines())) > 1:
        raise ControlError(f'{rel}: two headings "{title}"; put all under one')
    out, level = None, 0
    for line in text.splitlines():
        m = HEADING.match(line)
        if out is None:
            if m and identity(m.group(2)).startswith(identity(title)):
                out, level = [], len(m.group(1))
        elif m and len(m.group(1)) <= level:
            break
        elif not line.lstrip().startswith(">"):
            out.append(line)
    return out


def entries(root, rel, title, why):
    """The bullets under a heading. Any other line there is an error."""
    lines = section(read(root, rel), title, rel)
    if lines is None:
        raise ControlError(f'{rel} has no heading "{title}", so {why}. Restore '
                           f"the heading")
    out = []
    for line in filter(str.strip, lines):
        m = re.match(r"^\s*[-*]\s+(.*\S)", line)
        if not m:
            raise ControlError(f'{rel}, "{title}": this line cannot be read: '
                               f'"{line.strip()}". Start each entry with "- ", '
                               f'and a remark with ">"')
        out.append(m.group(1))
    if len(out) > 1 and any(is_none(item) for item in out):
        raise ControlError(f'{rel}, "{title}": it says "none" and also lists '
                           f"something")
    return out


def is_none(item):
    return identity(item.strip("`")).rstrip(".") == "none"


def table(root, rel, title, columns):
    """[{column (lower case): cell}] of the one table under a heading.

    A missing heading or column, a row that does not fit, and any line outside
    the table are errors.
    """
    lines = section(read(root, rel), title, rel)
    if lines is None:
        raise ControlError(f'{rel} has no heading "{title}". Restore it')
    rows = []
    for line in filter(str.strip, lines):
        if not line.strip().startswith("|"):
            raise ControlError(f'{rel}, "{title}": this line is not part of the '
                               f'table: "{line.strip()}". Start a remark with ">"')
        inner = re.sub(r"(?<!\\)\|$", "", line.strip()[1:].rstrip())
        rows.append([c.strip().replace("\\|", "|")
                     for c in re.split(r"(?<!\\)\|", inner)])
    head = [identity(c) for c in rows[0]] if rows else []
    for column in columns:
        if head.count(column) != 1:
            raise ControlError(f'{rel}, "{title}": the table needs one column '
                               f'"{column.capitalize()}"')
    out = []
    for row in rows[1:]:
        if all(re.fullmatch(r":?-+:?", c) for c in row) or not any(row):
            continue
        if len(row) != len(head):
            raise ControlError(f'{rel}, "{title}": this row has {len(row)} cells '
                               f'and the table {len(head)} columns: '
                               f'"{" | ".join(row)}"')
        out.append(dict(zip(head, row)))
    return out


def file_for(root, folder, name, what):
    """`folder/<name>.md` in its existing spelling, or None."""
    base = Path(root) / folder
    names = [p.stem for p in base.glob("*.md") if p.name != "_TEMPLATE.md"]
    found = existing(name, names)
    return f"{folder}/{found}.md" if found else None


# --------------------------------------------------------------------------
# the internal-only list
# --------------------------------------------------------------------------

def internal_only(root):
    """The patterns listed in PROJECT.md. [] only if nothing is written there."""
    out = []
    for item in entries(root, PROJECT, "Internal only",
                        "the files that must not leave are not known"):
        named = [t for t in TICKED.findall(item) if t.strip(" ./\\")]
        if not named and not is_none(item):
            raise ControlError(f'{PROJECT}, "Internal only": "{item}" names no '
                               f"file. Put the path or file name in backticks, or "
                               f'start a remark with ">"')
        out += named
    return out


def _wild(pattern):
    """Only * and ? are special. [v2] in a file name is just that."""
    return "".join(".*" if c == "*" else "." if c == "?" else re.escape(c)
                   for c in pattern)


def is_internal(name, rel, patterns):
    """The pattern that keeps a file in, or None.

    A pattern is a project path or a file name, and may hold * and ?. The file
    name of a listed path counts on its own, so a copy elsewhere is caught,
    unless it is all wildcard, such as private/*.
    """
    rel, name = identity(rel), identity(name)
    for pattern in patterns:
        p = identity(pattern.strip().replace("\\", "/"))
        p = re.sub(r"^(\./)+", "", p).strip("/")
        last = p.rsplit("/", 1)[-1]
        if re.fullmatch(_wild(p) + "(/.*)?", rel, re.S):
            return pattern
        if ("/" not in p or re.search(r"\w", last.rsplit(".", 1)[0])) \
                and re.fullmatch(_wild(last), name, re.S):
            return pattern
    return None


# --------------------------------------------------------------------------
# a document's control file
# --------------------------------------------------------------------------

def document_file(root, slug):
    rel = file_for(root, DOCUMENTS, slug, "document")
    if rel is None:
        raise ControlError(f"{DOCUMENTS}/{slug}.md does not exist. Make it with "
                           f"`cowork.py start {slug}`")
    return rel


USED = "Shell and examples used"


def context_files(root, slug):
    """The dataset files of the shells and examples a document uses."""
    rel = document_file(root, slug)
    items = entries(root, rel, USED, "it is not known whose terms to check for")
    if not items:
        raise ControlError(f'{rel}: under "{USED}", list each one, or write '
                           f'"- none"')
    out = []
    for item in items:
        if is_none(item):
            continue
        named = [t for t in TICKED.findall(item) if t.startswith(DATASETS + "/")]
        if not named:
            raise ControlError(f'{rel}: "{item}" names no context file in '
                               f"{DATASETS}/")
        out += named
    return out


TERMS = "Terms to check for"


def terms(root, dataset):
    """The terms to check for in one dataset file. [] only if it says none."""
    items = entries(root, dataset, TERMS, "it is not known what to check for")
    if not items:
        raise ControlError(f'{dataset}: nothing is listed under "{TERMS}". List '
                           f"the names, places, numbers and references of the job "
                           f'it came from, or "- none" if the user says there '
                           f"are none")
    found = [] if is_none(items[0]) else [i.strip("`").strip() for i in items]
    for term in found:
        if not re.search(r"\w", term):
            raise ControlError(f'{dataset}, "{TERMS}": "{term}" is not a term')
    return found


def says_terms(root, dataset):
    """False for a dataset file that is no example: nothing written there."""
    return any(map(str.strip, section(read(root, dataset), TERMS) or []))


def outline(root, slug):
    """[(heading, protected)] of a document's sections."""
    rel, out = document_file(root, slug), []
    for row in table(root, rel, "Outline", ("heading", "status")):
        heading, status = row["heading"], identity(row["status"])
        guarded = bool(re.search(r"locked|user[- _]?edited", status))
        if not heading or not (guarded or re.match(
                r"(planned|drafted|revised)\b", status)):
            raise ControlError(f'{rel}, "Outline": the row "{heading}" has the '
                               f'status "{row["status"]}". It needs a heading and '
                               f"one of: planned, drafted, revised, user-edited, "
                               f"locked")
        out.append((heading, guarded))
    return out


def protected(root, slug):
    """Headings of passages that are locked or user-edited."""
    return [heading for heading, guarded in outline(root, slug) if guarded]


def open_requirements(root, slug):
    """Every requirement not marked drafted, done or n/a."""
    rows = table(root, document_file(root, slug), "Requirements",
                 ("requirement", "status"))
    return [" ".join(filter(None, (r.get("ref"), r["requirement"]))) for r in rows
            if not re.match(r"(drafted|done|n/a)\b", identity(r["status"]))]


# --------------------------------------------------------------------------
# passages of a draft
# --------------------------------------------------------------------------

def numbered_heading(text):
    """A heading in one spelling, with its number: "1.2) Scope" is "1.2 scope"."""
    text = " ".join(identity(re.sub(r"[*_`]", "", text)).split())
    m = re.match(r"((?:\d+[.)]?)+)\s+(.*)", text)
    return f"{m.group(1).rstrip('.)')} {m.group(2)}" if m else text


def plain_heading(text):
    """A heading without its number or Markdown marks."""
    return re.sub(r"^\d[\d.)]*\s+", "", numbered_heading(text))


def which(wanted, headings):
    """Position of the one heading meant by `wanted`, or None.

    The full heading counts first. Without its number, or with another one, it
    counts only if a single heading could be meant.
    """
    for spelling in (numbered_heading, plain_heading):
        found = [n for n, h in enumerate(headings) if spelling(h) == spelling(wanted)]
        if found:
            return found[0] if len(found) == 1 else None
    return None


def passage(lines, heading):
    """The text from `heading` to the next heading of its level or higher.

    None if it is not certain which passage is meant, or there is none.
    """
    heads = [(n, m) for n, m in enumerate(map(HEADING.match, lines)) if m]
    at = which(heading, [m.group(2) for _, m in heads])
    if at is None:
        return None
    first, m = heads[at]
    last = next((n for n, other in heads[at + 1:]
                 if len(other.group(1)) <= len(m.group(1))), len(lines))
    return [t for t in (" ".join(line.split()) for line in lines[first:last]) if t]
