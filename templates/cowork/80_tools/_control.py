"""_control.py — what the commands read from the files people write.

These are ordinary Markdown files. Only a few parts are read, by heading:

- PROJECT.md, "Internal only": files that must never leave.
- documents/<slug>.md, "Shell and examples used", "Outline", "Requirements".
- datasets/<name>.md, "Terms to check for".

Lines starting with > are guidance and are never read. A part that is missing
or empty is an error, not an empty answer: a safeguard must not pass because a
heading was renamed.
"""

import fnmatch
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


def section(text, title):
    """Lines under the first heading starting with `title`, without guidance;
    None if there is no such heading."""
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


def bullets(lines):
    found = (re.match(r"^\s*[-*]\s+(.*\S)", line) for line in lines)
    return [m.group(1) for m in found if m]


def table(lines):
    """[{column (lower case): cell}] of the first table in `lines`."""
    rows = []
    for line in lines:
        if line.strip().startswith("|"):
            cells = re.split(r"(?<!\\)\|", line.strip().strip("|"))
            rows.append([c.strip().replace("\\|", "|") for c in cells])
        elif rows:
            break
    if len(rows) < 2:
        return []
    head = [identity(c) for c in rows[0]]
    return [dict(zip(head, r)) for r in rows[1:]
            if any(r) and not all(re.fullmatch(r":?-*:?", c) for c in r)]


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
    """(patterns, lines that name no file). From PROJECT.md."""
    lines = section(read(root, PROJECT), "Internal only")
    if lines is None:
        raise ControlError(f'{PROJECT} has no heading "Internal only", so the '
                           f"files that must not leave are not known. Restore "
                           f"the heading; leave it empty if there are none")
    patterns, unread = [], []
    for item in bullets(lines):
        named = TICKED.findall(item)
        patterns += named
        if not named:
            unread.append(item)
    return patterns, unread


def is_internal(name, rel, patterns):
    """The pattern that keeps a file in, or None.

    A pattern is a project path or a file name, and may hold * and ?. The file
    name of a listed path counts on its own, so a copy elsewhere is caught.
    """
    for pattern in patterns:
        p = identity(pattern.strip("/"))
        if (fnmatch.fnmatchcase(identity(rel), p)
                or identity(rel).startswith(p + "/")
                or fnmatch.fnmatchcase(identity(name), p.rsplit("/", 1)[-1])):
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
    lines = section(read(root, rel), USED)
    items = bullets(lines or [])
    if not items:
        raise ControlError(f'{rel}: under "{USED}", list each one, or write '
                           f'"- none"')
    out = []
    for item in items:
        if identity(item).rstrip(".") == "none":
            continue
        named = [t for t in TICKED.findall(item) if t.startswith(DATASETS + "/")]
        if not named:
            raise ControlError(f'{rel}: "{item}" names no context file in '
                               f"{DATASETS}/")
        out += named
    return out


def terms(root, dataset):
    """The terms to check for in one dataset file. [] only if it says none."""
    lines = section(read(root, dataset), "Terms to check for")
    items = [i.strip("`") for i in bullets(lines or [])]
    if not items:
        raise ControlError(f'{dataset}: nothing is listed under "Terms to check '
                           f'for". List the names, places, numbers and '
                           f'references of the job it came from, or "- none" if '
                           f"the user says there are none")
    return [] if [identity(i).rstrip(".") for i in items] == ["none"] else items


def protected(root, slug):
    """Headings of passages that are locked or user-edited."""
    lines = section(read(root, document_file(root, slug)), "Outline")
    return [row.get("heading", "") for row in table(lines or [])
            if re.search(r"locked|user-edited", row.get("status", ""), re.I)
            and row.get("heading")]


def open_requirements(root, slug):
    lines = section(read(root, document_file(root, slug)), "Requirements")
    return [row.get("requirement") or row.get("ref", "") for row in table(lines or [])
            if identity(row.get("status", "")) == "open"]


# --------------------------------------------------------------------------
# passages of a draft
# --------------------------------------------------------------------------

def plain_heading(text):
    """A heading without its number or Markdown marks."""
    text = re.sub(r"[*_`]", "", text)
    return " ".join(identity(re.sub(r"^\s*(\d+[.)]?)+\s*", "", text)).split())


def passage(lines, heading):
    """The text from `heading` to the next heading of its level or higher.

    None if it is not there exactly once.
    """
    wanted, found = plain_heading(heading), []
    current, level = None, 0
    for line in lines:
        m = HEADING.match(line)
        if m and current is not None and len(m.group(1)) <= level:
            current = None
        if m and current is None and plain_heading(m.group(2)) == wanted:
            current, level = [], len(m.group(1))
            found.append(current)
        if current is not None:
            current.append(" ".join(line.split()))
    return [t for t in found[0] if t] if len(found) == 1 else None
