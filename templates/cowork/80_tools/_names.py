"""_names.py — names the scan passes over, and names that mean a sync conflict.

Also the one rule for when two folder names are the same name.

Shared by `update_index.py`, which scans, `hashes.py`, which must refuse what
the scan would not see, and `cowork.py`, which files.
"""

import os
import unicodedata

from _layout import (CONTEXT, CONTRACT, EXCHANGE, LOG_FILES, REVISIONS,
                     WORKING)

HASHES = f"{CONTEXT}/HASHES.jsonl"
# Present only while a command is unfinished; see cowork.py.
PENDING = f"{CONTEXT}/PENDING.json"

SKIP_FILES = {".DS_Store", "Icon\r", "desktop.ini", "Thumbs.db"}
# Office leaves owner-lock files (~$name.docx) and save-temps (~WRL0001.tmp)
# behind; LibreOffice leaves .~lock.name#. None of them are project content.
# Any other name starting with ~ is somebody's file and is scanned.
SKIP_PREFIXES = ("~$", "~WRL", ".")
SKIP_SUFFIXES = (".tmp", ".laccdb", ".partial", ".crdownload")


def identity(name):
    """What a party, document slug or case ID is compared by.

    NFC, then casefold: `Skylark` and `skylark` are one folder on macOS and
    Windows. Names are stored and shown as first written. log.identity is the
    same rule.
    """
    return unicodedata.normalize("NFC", name).casefold()


def existing(name, names):
    """The spelling already in `names` for `name`, or None. ValueError if two
    spellings of it are there, which a case-sensitive disk allows."""
    found = sorted(n for n in names if identity(n) == identity(name))
    if len(found) > 1:
        raise ValueError(f"two spellings of one name: {', '.join(found)}. The "
                         f"user decides which one is right")
    return found[0] if found else None


def _folders(root, parent):
    path = os.path.join(root, parent)
    if not os.path.isdir(path):
        return []
    return [(parent, d) for d in sorted(os.listdir(path))
            if os.path.isdir(os.path.join(path, d)) and not d.startswith(".")]


def party_names(root):
    """[(where, name)] of every party folder. The commands and the scan both
    compare over these."""
    return [found for parent in (f"{EXCHANGE}/received", f"{EXCHANGE}/issued",
                                 CONTRACT) for found in _folders(root, parent)]


def document_names(root):
    """[(where, slug)] of every document: control file, draft or revisions."""
    where = f"{CONTEXT}/documents"
    path = os.path.join(root, where)
    files = sorted(os.listdir(path)) if os.path.isdir(path) else []
    return [(where, fn[:-3]) for fn in files
            if fn.endswith(".md") and fn != "_TEMPLATE.md" and not fn.startswith(".")] \
        + _folders(root, f"{WORKING}/drafts") + _folders(root, REVISIONS)


def skipped(fn):
    return (fn in SKIP_FILES or fn.startswith(SKIP_PREFIXES)
            or fn.lower().endswith(SKIP_SUFFIXES))


def skipped_dir(name):
    return name.startswith(".") or name == "__pycache__"


def unseen(rel):
    """True if the scan passes over this frozen file because of a name in it."""
    *folders, name = rel.split("/")
    return skipped(name) or any(map(skipped_dir, folders))


def record_copies(root):
    """Conflict copies of an append-only record, by project-relative path.

    The other machine's name is not known here, so anything beside the record
    that is named after it counts: LOG-LAPTOP.jsonl, LOG (1).jsonl, and a copy
    made by hand, Copy of LOG.jsonl. Only the record's own folder is read; a
    received file may be called anything.
    """
    out = []
    for record in (*(p for p in LOG_FILES if p.endswith(".jsonl")), HASHES):
        folder, name = record.rsplit("/", 1)
        stem = name.split(".")[0].casefold()
        try:
            entries = os.listdir(os.path.join(root, folder))
        except FileNotFoundError:
            continue
        for fn in sorted(entries):
            low = fn.casefold()
            if fn != name and low.startswith((stem, f"copy of {stem}")) \
                    and ".jsonl" in low \
                    and not low.endswith(SKIP_SUFFIXES):
                out.append((f"{folder}/{fn}", record))
    return out
