"""_names.py — names the scan passes over, and names that mean a sync conflict.

Shared by `update_index.py`, which scans, and `hashes.py`, which must refuse
what the scan would not see.
"""

import os

from _layout import CONTEXT, LOG_FILES

HASHES = f"{CONTEXT}/HASHES.jsonl"

SKIP_FILES = {".DS_Store", "Icon\r", "desktop.ini", "Thumbs.db"}
# Office leaves owner-lock files (~$name.docx) and save-temps (~WRL0001.tmp)
# behind; LibreOffice leaves .~lock.name#. None of them are project content.
# Any other name starting with ~ is somebody's file and is scanned.
SKIP_PREFIXES = ("~$", "~WRL", ".")
SKIP_SUFFIXES = (".tmp", ".laccdb", ".partial", ".crdownload")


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
