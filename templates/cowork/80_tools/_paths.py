"""_paths.py — will a path fit, on every machine the project is used on?

`bin/new_project.py` asks before it creates a project; the filing commands ask
`check_filing` before they move anything. The folder may be short here and long
on the other machine, so the other machine's folder is kept in the project
stamp (`SYNC_ROOTS`, one per line) and counted too.

The limits are the strictest of the programs that must open the file. Excel
refuses a full path over 218 characters, well before Windows (259) or
OneDrive (400) do. Lengths are counted as Windows counts them, in UTF-16 units.
"""

import json
from pathlib import Path

import _layout

OFFICE_LIMIT = 218
WINDOWS_LIMIT = 259
OFFICE_LOCK = len("~$")     # Office writes ~$name beside an open file

# What creation reserves for names nobody has chosen yet.
SLUG = "s" * 24             # a document slug or a party name
FILE = "f" * 56 + ".docx"   # an incoming file's own name
OWN = "f" * 42 + ".docx"    # a document we name ourselves
DATE = "2000-01-01"
RESERVED = (
    f"{_layout.REVISIONS}/{SLUG}/R01/returns/{FILE}",
    f"{_layout.REVISIONS}/{SLUG}/reviews/{DATE}/1/{OWN}",
    f"{_layout.EXCHANGE}/received/{SLUG}/{FILE}",
    f"{_layout.EXCHANGE}/issued/{SLUG}/{DATE}-2/{OWN}",
    f"{_layout.WORKING}/drafts/{SLUG}/{FILE}",
)


class PathTooLong(Exception):
    """A file would not fit. Raised before anything is moved."""


def units(text):
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def excess(parent, folder, rel):
    """Characters over the limit for `rel` in `parent/folder`; 0 if it fits.

    Counts the file itself and, for a frozen file, its extracted text copy.
    """
    base = units(str(parent).rstrip("/\\")) + 1 + units(folder) + 1
    over = [base + units(rel) + OFFICE_LOCK - OFFICE_LIMIT]
    if rel.split("/", 1)[0] in _layout.FROZEN_ZONES:
        mirror = f"{_layout.WORKING}/_extracted/{rel}.md"
        over.append(base + units(mirror) - WINDOWS_LIMIT)
    return max(0, *over)


def creation_excess(parents, folder):
    """The worst excess over all parent folders, for the reserved names."""
    return max(excess(p, folder, rel) for p in parents for rel in RESERVED)


def check_filing(root, rel):
    """Raise PathTooLong if project-relative `rel` would not fit anywhere the
    project is used. Call before moving or copying a file to `rel`."""
    root = Path(root).resolve()
    stamp = json.loads((root / _layout.CONTEXT / "TEMPLATE.json")
                       .read_text(encoding="utf-8"))
    others = stamp["mapping"].get("SYNC_ROOTS", "").splitlines()
    for parent in [str(root.parent), *others]:
        over = excess(parent, root.name, rel)
        if over:
            raise PathTooLong(
                f"{rel} would be {over} character(s) too long under {parent}. "
                f"Nothing was moved. Use a shorter party or document label, or "
                f"ask the user about a shorter file name; a label of up to "
                f"{len(SLUG)} characters is what the project was sized for.")
