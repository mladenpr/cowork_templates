"""_control.py — what the commands read from the files people write.

These are ordinary Markdown files. Only five parts are read. Each has one exact
heading and one exact shape of line:

    PROJECT.md            ## Internal only
                          - `path or file name`
    datasets/<name>.md    ### Terms to check for
                          - `term`
    documents/<slug>.md   ## Shell and examples used
                          - `path` — shell — `00_AI_context/datasets/x.md`
                          ## Requirements, ## Outline
                          the table of the template, with its columns

"- none" alone means that there are none. A line starting with > is a remark.
Anything else stops the command, which names the line. These are safeguards
written by hand: nothing is guessed at, and nothing is passed over.
"""

import re
import unicodedata
from pathlib import Path

import extract_text
from _layout import CONTEXT
from _names import existing, identity

DOCUMENTS = f"{CONTEXT}/documents"
DATASETS = f"{CONTEXT}/datasets"
CASES = f"{CONTEXT}/cases"
PROJECT = f"{CONTEXT}/PROJECT.md"
# Closing marks need a space before them: "C#" is a heading of its own.
HEADING = re.compile(r"^(#{1,6})\s+(.*?)(?:\s+#+)?\s*$")
# The first line of a code block, also within a list.
FENCE = re.compile(r"\s*(?:(?:[-*+]|\d+[.)])\s+)*(`{3,}(?=[^`]*$)|~{3,})")


class ControlError(ValueError):
    """A context file does not say what a command needs to know."""


def read(root, rel):
    try:
        return (Path(root) / rel).read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ControlError(f"{rel} does not exist") from None


def span(text, heading, rel):
    """(first, last) line numbers of the part under `heading`, or None.

    Only the exact heading counts. One that differs in case, level or
    spacing, or a second one, is an error. Only the title of the document, a
    level 1 heading on its first line, is never a part.
    """
    title, lines = heading.lstrip("# "), text.splitlines()
    marks = [(n, m) for n, m in enumerate(map(HEADING.match, lines)) if m]
    like = [n for n, m in enumerate(HEADING.match(line.strip()) for line in lines)
            if m and (n or len(m.group(1)) > 1)
            and identity(same_heading(m.group(2)).strip(" :.")) == identity(title)]
    if len(like) > 1:
        raise ControlError(f'{rel}: two headings "{title}"; put all under one')
    if not like:
        return None
    if lines[like[0]].rstrip() != heading:
        raise ControlError(f'{rel}: write the heading "{lines[like[0]]}" exactly '
                           f'as "{heading}"')
    level = len(heading) - len(heading.lstrip("#"))
    return like[0] + 1, next((n for n, m in marks if n > like[0]
                              and len(m.group(1)) <= level), len(lines))


def written(root, rel, heading):
    """The lines under `heading` that are neither blank nor remarks, or None."""
    text = read(root, rel)
    found = span(text, heading, rel)
    return found and [line.rstrip() for line in text.splitlines()[slice(*found)]
                      if line.strip() and not line.startswith(">")]


def needed(root, rel, heading):
    lines = written(root, rel, heading)
    if lines is None:
        raise ControlError(f'{rel} has no heading "{heading}". Restore it')
    return lines


def items(root, rel, heading, shape, example):
    """The groups of `shape` for each line under a heading. [] for "- none"."""
    lines = needed(root, rel, heading)
    if lines == ["- none"]:
        return []
    out = []
    for line in lines:
        m = shape.fullmatch(line)
        if not m:
            raise ControlError(f'{rel}, "{heading.lstrip("# ")}": this line cannot '
                               f'be read: "{line}". Write each one as {example}, or '
                               f'"- none" alone; start a remark with ">"')
        out.append(m.groups())
    return out


def table(root, rel, heading, columns):
    """[{column: cell}] of the template's table. Anything else is an error."""
    title, rows = heading.lstrip("# "), []
    for line in needed(root, rel, heading):
        cells = [c.strip().replace("\\|", "|")
                 for c in re.split(r"(?<!\\)\|", line)]
        if len(cells) != len(columns) + 2 or cells[0] or cells[-1]:
            raise ControlError(f'{rel}, "{title}": this line does not fit the table '
                               f'with the columns {", ".join(columns)}: "{line}". '
                               f'Start a remark with ">"')
        rows.append(tuple(cells[1:-1]))
    if rows[:1] != [columns] or len(rows) < 2 \
            or not all(re.fullmatch(r":?-+:?", c) for c in rows[1]):
        raise ControlError(f'{rel}, "{title}": the table must begin with the '
                           f'columns {", ".join(columns)}, as in the template')
    return [dict(zip(columns, row)) for row in rows[2:]]


def file_for(root, folder, name, what):
    """`folder/<name>.md` in its existing spelling, or None."""
    base = Path(root) / folder
    names = [p.stem for p in base.glob("*.md") if p.name != "_TEMPLATE.md"]
    found = existing(name, names)
    return f"{folder}/{found}.md" if found else None


# --------------------------------------------------------------------------
# the internal-only list
# --------------------------------------------------------------------------

INTERNAL = "## Internal only"
TICKED = re.compile(r"- `([^`]*[^`\s][^`]*)`")


def internal_only(root):
    """The patterns listed in PROJECT.md. [] only if nothing is written there."""
    found = [p for p, in items(root, PROJECT, INTERNAL, TICKED,
                               "- `path or file name`")]
    for pattern in found:
        if not re.search(r"\w", pattern):
            raise ControlError(f'{PROJECT}, "Internal only": `{pattern}` names no '
                               f"file")
    return found


def _wild(pattern):
    """Only * and ? are special. [v2] in a file name is just that."""
    return "".join(".*" if c == "*" else "." if c == "?" else re.escape(c)
                   for c in pattern)


def is_internal(rel, patterns):
    """The pattern that keeps a file in, or None.

    A pattern is a project path or a file name, and may hold * and ?. The file
    name of a listed path counts on its own, so a copy elsewhere is caught,
    unless it is all wildcard, such as private/*.
    """
    rel = identity(rel).replace("\\", "/")
    name = rel.rsplit("/", 1)[-1]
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


USED = "## Shell and examples used"
USE = re.compile(r"- `([^`]+)` — (shell|example) — `" + DATASETS + r"/([^`/]+)\.md`")
TERMS = "### Terms to check for"
OUTLINE = "## Outline"
GUARDED = ("user-edited", "locked")
REQUIREMENTS = "## Requirements"


def use_line(rel, role, dataset):
    return f"- `{rel}` — {role} — `{dataset}`"


def used(root, rel):
    """[(path, role, dataset name)] of the shells and examples."""
    return items(root, rel, USED, USE, use_line("path", "shell", f"{DATASETS}/x.md"))


def context_files(root, slug):
    """The dataset files of the shells and examples a document uses."""
    rel = document_file(root, slug)
    if not needed(root, rel, USED):
        raise ControlError(f'{rel}: under "{USED}", list each one, or write '
                           f'"- none"')
    out = []
    for _, _, name in used(root, rel):
        found = file_for(root, DATASETS, name, "context file")
        if found is None:
            raise ControlError(f"{rel}: {DATASETS}/{name}.md does not exist")
        out.append(found)
    return out


def with_used(text, rel, lines):
    """The control file `text` with `lines` added to the shells and examples.
    The list was read before, so it is neither missing nor empty."""
    if not lines:
        return text
    found, whole = span(text, USED, rel), text.splitlines()
    body = [b.rstrip() for b in whole[slice(*found)] if b.strip()]
    remarks = [b for b in body if b.startswith(">")]
    named = [b for b in body if b not in remarks and b != "- none"]
    named += [new for new in lines if new not in named]
    whole[slice(*found)] = ["", *remarks, "", *named, ""]
    return "\n".join(whole) + "\n"


def terms(root, dataset):
    """The terms to check for in one dataset file. [] only if it says none."""
    if not needed(root, dataset, TERMS):
        raise ControlError(f'{dataset}: nothing is listed under "{TERMS}". List '
                           f"the names, places, numbers and references of the job "
                           f'it came from, or "- none" if the user says there '
                           f"are none")
    found = [t for t, in items(root, dataset, TERMS, TICKED, "- `term`")]
    for term in found:
        if not re.search(r"\w", term):
            raise ControlError(f'{dataset}, "{TERMS}": `{term}` is not a term')
    return found


def says_terms(root, dataset):
    """False for a dataset file that is no example: nothing is written there."""
    return bool(written(root, dataset, TERMS))


def outline(root, slug):
    """[(heading, status)] of a document's sections."""
    rel, out = document_file(root, slug), []
    for row in table(root, rel, OUTLINE, ("Heading", "Status", "Notes")):
        heading, status = same_heading(row["Heading"]), row["Status"]
        if not heading or status not in ("planned", "drafted", "revised",
                                         "user-edited", "locked"):
            raise ControlError(f'{rel}, "Outline": the row "{heading}" has the '
                               f'status "{status}". It needs a heading and one of: '
                               f"planned, drafted, revised, user-edited, locked")
        if heading in [h for h, _ in out]:
            raise ControlError(f'{rel}, "Outline": "{heading}" is there twice')
        out.append((heading, status))
    return out


def protected(root, slug):
    """Headings of passages that are locked or user-edited."""
    return [heading for heading, status in outline(root, slug)
            if status in GUARDED]


def open_requirements(root, slug):
    rel, out = document_file(root, slug), []
    for row in table(root, rel, REQUIREMENTS, (
            "Ref", "Source", "Requirement", "Where answered", "Status")):
        name = f"{row['Ref']} {row['Requirement']}".strip()
        if not name or row["Status"] not in ("open", "drafted", "done", "n/a"):
            raise ControlError(f'{rel}, "Requirements": the row "{name}" has the '
                               f'status "{row["Status"]}". It needs one of: open, '
                               f"drafted, done, n/a")
        if row["Status"] == "open":
            out.append(name)
    return out


# --------------------------------------------------------------------------
# passages of a draft
# --------------------------------------------------------------------------

def same_heading(text):
    """A heading as it is compared: complete, with its number. Only the width of
    a space and the encoding of accents do not count."""
    return unicodedata.normalize("NFC", " ".join(text.split()))


def passages(lines, headings, suffix):
    """{heading: [passage, ...]} for the `headings` of the outline.

    A passage runs to the next heading of the outline. Any other line that looks
    like a heading, such as "# 4 bolts", is part of the passage it stands in, and
    in Markdown so is any line of a code block. The lines of a text file are kept
    as they are: indentation and blank lines have a meaning there.
    """
    at, fence, most, out = [], "", 0, {}
    for n, line in enumerate(lines):
        line = line.expandtabs(4)
        mark = FENCE.match(line) if suffix == ".md" else None
        if fence:
            # Indented by four or more, it is text of the block. In a list that is
            # counted from the text of the item.
            if line.strip().startswith(fence) and not line.strip().strip(fence[0]) \
                    and len(line) - len(line.lstrip()) <= most:
                fence = ""
        elif mark:
            fence, most = mark.group(1), max(3, mark.start(1))
            if line[:mark.start(1)].strip():  # the item begins on this very line
                most = mark.start(1) + 3
        else:
            m = HEADING.match(line)
            if m and same_heading(m.group(2)) in headings:
                at.append((n, same_heading(m.group(2))))
    for (n, heading), (end, _) in zip(at, at[1:] + [(len(lines), "")]):
        part = lines[n:end] if suffix in extract_text.TEXT_EXT else [
            " ".join(line.split()) for line in lines[n:end] if line.strip()]
        while not part[-1].strip():
            part.pop()
        out.setdefault(heading, []).append(part)
    return out
