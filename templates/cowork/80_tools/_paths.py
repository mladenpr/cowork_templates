"""_paths.py — will a path fit, on every machine the project is used on?

`bin/new_project.py` asks before it creates a project; the filing commands ask
`check_filing` before they move anything. The folder may be short here and long
on the other machine, so the other machine's folder is kept in the project
stamp (`SYNC_ROOTS`, one per line) and counted too.

The limits are the strictest of the programs that must open the file. For a
project that is also used on Windows that is Excel, which refuses a full path
over 218 characters there, well before Windows itself (259). On a Mac, Word,
Excel and PowerPoint open longer paths (tried up to 400, version 16.118), so a
project that only Macs use has the limit of OneDrive: 400. OneDrive counts the
path in the cloud, which is usually shorter than the one counted here.

The stamp says which it is (`WINDOWS`, "yes" or "no"). A project from before
0.1.1 does not say, and keeps the Windows limits. Lengths are counted as
Windows counts them, in UTF-16 units.
"""

import json
import re
from pathlib import Path

import _layout

OFFICE_LIMIT = 218
WINDOWS_LIMIT = 259
MAC_LIMIT = 400             # OneDrive
NAME_LIMIT = 255            # one name, on any disk and in OneDrive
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


def is_windows(folder):
    """True for a folder written the Windows way: C:\\..., or \\\\server\\..."""
    return bool(re.match(r"[A-Za-z]:|\\\\", folder))


def excess(parent, folder, rel, windows=True):
    """Characters over the limit for `rel` in `parent/folder`; 0 if it fits.

    Counts the file itself, its name alone with the `.md` of a text copy, and,
    for a frozen file, the whole path of that copy.
    """
    base = units(str(parent).rstrip("/\\")) + 1 + units(folder) + 1
    over = [base + units(rel) + OFFICE_LOCK
            - (OFFICE_LIMIT if windows else MAC_LIMIT),
            units(rel.rsplit("/", 1)[-1] + ".md") - NAME_LIMIT]
    if rel.split("/", 1)[0] in _layout.FROZEN_ZONES:
        mirror = f"{_layout.WORKING}/_extracted/{rel}.md"
        over.append(base + units(mirror)
                    - (WINDOWS_LIMIT if windows else MAC_LIMIT))
    return max(0, *over)


def creation_excess(parents, folder, windows=True):
    """The worst excess over all parent folders, for the reserved names."""
    return max(excess(p, folder, rel, windows)
               for p in parents for rel in RESERVED)


def check_filing(root, rel):
    """Raise PathTooLong if project-relative `rel` would not fit anywhere the
    project is used. Call before moving or copying a file to `rel`."""
    root = Path(root).resolve()
    stamp = json.loads((root / _layout.CONTEXT / "TEMPLATE.json")
                       .read_text(encoding="utf-8"))
    others = stamp["mapping"].get("SYNC_ROOTS", "").splitlines()
    windows = stamp["mapping"].get("WINDOWS") != "no"
    for parent in [str(root.parent), *others]:
        over = excess(parent, root.name, rel, windows)
        if over:
            raise PathTooLong(
                f"{rel} would be {over} character(s) too long under {parent}. "
                f"Nothing was moved. Use a shorter party or document label, or "
                f"ask the user about a shorter file name; a label of up to "
                f"{len(SLUG)} characters is what the project was sized for.")
