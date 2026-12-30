#!/usr/bin/env python3
"""hashes.py — the first-recorded hash of every frozen file.

    python3 80_tools/hashes.py check
    python3 80_tools/hashes.py rule PATH --note "why, in the user's words"

On Windows use `py -3` in place of `python3`.

`00_AI_context/HASHES.jsonl` is append-only and kept apart from MANIFEST.json,
because MANIFEST.json is rewritten by every reindex: a frozen file altered and
then reindexed looks clean there. Here it stays altered.

Two kinds of line:

    first    {"id", "recorded", "kind": "first", "path", "sha256", "by"}
    ruling   {"id", "recorded", "kind": "ruling", "path", "sha256", "note"}

A `first` line is written by the command that put the file in the frozen zone
(`record_first`), from the bytes it verified. A reindex never writes one. A
frozen file with none is reported as unrecorded on every scan.

A `ruling` is the user's decision on a file that no longer matches: the present
content (or, with sha256 null, the absence) is known and accepted. It covers
that content only. A later change is reported again. The first line stays.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True  # no __pycache__ in a synced folder
import _layout  # noqa: E402
from _names import HASHES, record_copies, unseen  # noqa: E402

SHA256 = re.compile(r"[0-9a-f]{64}")


class HashError(ValueError):
    """The record cannot be read, or a line cannot be added to it."""


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_checked(path, data, seen):
    """Write `data` to `path`, if it still is what was read.

    seen    the sha256 of the content that was read, or None for a new file
    A file that changed or appeared since raises HashError and is left alone.
    The comparison is the last step before the file is replaced.
    """
    path = Path(path)
    tmp = path.with_name(f".{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp, "xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if seen is None:
            try:
                os.link(tmp, path)  # unlike a rename, never replaces a file
            except FileExistsError:
                raise
            except OSError:  # a disk without hard links
                with open(path, "xb") as f:
                    f.write(data)
            return
        if not path.is_file() or sha256(path) != seen:
            raise HashError(f"{path.name} changed just now. Nothing was written. "
                            f"Read it again first")
        os.replace(tmp, path)
    except FileExistsError:
        raise HashError(f"{path.name} appeared just now. Nothing was written. "
                        f"Read it first") from None
    finally:
        tmp.unlink(missing_ok=True)


def key(rel):
    """One spelling per path: macOS and Windows may store accents differently."""
    return unicodedata.normalize("NFC", rel)


def is_payload(rel):
    """True for a frozen file that must have a first hash: not a log."""
    return rel.split("/", 1)[0] in _layout.FROZEN_ZONES \
        and "/" in rel and rel not in _layout.LOG_FILES


def load(root):
    """Every line, in file order. A damaged line is an error, never skipped."""
    path = Path(root) / HASHES
    lines = []
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return lines
    except (OSError, UnicodeDecodeError) as error:
        raise HashError(f"{HASHES} cannot be read: {error}") from None
    # split("\n"), not splitlines(): a path may hold U+2028.
    for n, raw in enumerate(text.split("\n"), 1):
        if not raw.strip():
            continue
        try:
            line = json.loads(raw)
            digest = line["sha256"]
            ok = (line["kind"] in ("first", "ruling")
                  and isinstance(line["path"], str)
                  and (SHA256.fullmatch(digest) if digest is not None
                       else line["kind"] == "ruling"))
        except (ValueError, KeyError, TypeError):
            ok = False
        if not ok:
            raise HashError(f"{HASHES} line {n} is damaged; restore the file "
                            f"from the sync client's version history")
        lines.append(line)
    return lines


def history(lines):
    """{path key: {"path", "first", "accepted", "rival"}} from the lines.

    first     the hash on the first `first` line; no later line changes it
    accepted  the hash of the last ruling (None = absence), or `first`
    rival     a different `first` hash for the same path, with no ruling after
              it: two machines each froze that path
    """
    out = {}
    for line in lines:
        entry = out.get(key(line["path"]))
        if line["kind"] == "first":
            if entry is None:
                out[key(line["path"])] = {
                    "path": line["path"], "first": line["sha256"],
                    "accepted": line["sha256"], "rival": None}
            elif line["sha256"] != entry["first"]:
                entry["rival"] = line["sha256"]
        elif entry is None:
            raise HashError(f"{HASHES}: a ruling on {line['path']} comes "
                            f"before any first hash for it")
        else:
            entry["accepted"], entry["rival"] = line["sha256"], None
    return out


def compare(lines, present):
    """Hold the record against `present`, {path: sha256} of the frozen files.

    Returns {"altered": [...], "gone": [...], "rival": [...],
    "unrecorded": [...]}. A rival is reported even if the file on disk matches
    the first line: the other machine's file was different.
    """
    known = history(lines)
    found = {key(p): (p, digest) for p, digest in present.items()}
    out = {"altered": [], "gone": [], "unrecorded": [],
           "rival": [e["path"] for e in known.values() if e["rival"]]}
    for k, (path, digest) in found.items():
        if k not in known:
            out["unrecorded"].append(path)
        elif digest not in (known[k]["first"], known[k]["accepted"]):
            out["altered"].append(path)
    for k, entry in known.items():
        if k not in found and entry["accepted"] is not None:
            out["gone"].append(entry["path"])
    return {name: sorted(paths) for name, paths in out.items()}


def _append(root, new):
    now = datetime.now(timezone.utc)
    rows = "".join(json.dumps(
        {"id": f"{now:%Y%m%dT%H%M%S%fZ}-{uuid.uuid4().hex}",
         "recorded": now.isoformat(), **line}, ensure_ascii=False) + "\n"
        for line in new)
    with open(Path(root) / HASHES, "ab+") as f:
        if f.tell():
            f.seek(-1, os.SEEK_END)
            if f.read() != b"\n":
                rows = "\n" + rows
        f.write(rows.encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())


def check_name(rel):
    """Raise HashError if the scan would pass over a frozen file called `rel`.

    Such a file could never be watched. The commands call this before they copy
    anything; `record_first` calls it again.
    """
    if unseen(rel):
        raise HashError(f"{rel}: the scan passes over temporary and hidden "
                        f"names (such as .tmp, or a leading dot), so this file "
                        f"could not be watched. Ask the user how to file it")


def record_first(root, files, by):
    """Record first hashes. For the commands that file, freeze and issue.

    files   {project-relative path: sha256 of the bytes the command verified}
    by      the command's name

    All or nothing. Each file must be in a frozen zone and on disk with exactly
    that hash. A path already recorded with the same hash is left as it is, so
    an interrupted command can be run again; with another hash it is refused.
    Returns the paths newly recorded.
    """
    _layout.check_startup(root)
    known = history(load(root))
    new = []
    for rel, digest in files.items():
        parts = rel.split("/")
        if not is_payload(rel) or "\\" in rel or {"", ".", ".."} & set(parts):
            raise HashError(f"{rel} is not a file in a frozen zone")
        check_name(rel)
        full = Path(root) / rel
        if not full.is_file():
            raise HashError(f"{rel} is not on disk")
        if sha256(full) != digest:
            raise HashError(f"{rel} is not the file that was verified")
        entry = known.get(key(rel))
        if entry is None:
            new.append({"kind": "first", "path": rel, "sha256": digest, "by": by})
        elif entry["first"] != digest:
            raise HashError(f"{rel} already has a different first hash; a "
                            f"frozen file is never replaced")
    if new:
        _append(root, new)
    return [line["path"] for line in new]


def record_ruling(root, rel, note):
    """Append the user's ruling on one altered, missing or rival frozen file.

    Refused while a conflict copy of a record exists. Other stops do not block
    it: a ruling is how two different first hashes are settled.
    """
    _layout.check_startup(root)
    copies = record_copies(root)
    if copies:
        raise HashError("; ".join(f"{copy} is a second copy of {record}"
                                  for copy, record in copies)
                        + ". The user settles that first. Nothing was written")
    if not note.strip():
        raise HashError("a ruling needs a note: what the user decided, and why")
    entry = history(load(root)).get(key(rel))
    if entry is None:
        raise HashError(f"{rel} has no first hash, so there is nothing to rule "
                        f"on; file it through the commands")
    full = Path(root) / entry["path"]
    now = sha256(full) if full.is_file() else None
    if now in (entry["first"], entry["accepted"]) and not entry["rival"]:
        raise HashError(f"{rel} is as recorded; nothing to rule on")
    _append(root, [{"kind": "ruling", "path": entry["path"], "sha256": now,
                    "note": note.strip()}])
    return now


def present(root):
    """{path: sha256} of every frozen file, read afresh from disk."""
    import update_index
    return {rec["path"]: rec["sha256"]
            for rec in update_index.walk(root) if is_payload(rec["path"])}


def main():
    ap = argparse.ArgumentParser(description="The first hashes of frozen files.")
    ap.add_argument("--root", help="project folder (default: this one)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="read every frozen file and compare")
    r = sub.add_parser("rule", help="record the user's ruling on a changed file")
    r.add_argument("path", help="project-relative path, with /")
    r.add_argument("--note", required=True, help="what the user decided")
    args = ap.parse_args()
    # A Windows console may not have every character of a file name.
    sys.stdout.reconfigure(errors="replace")
    try:
        root = _layout.find_root(args.root or __file__)
        if args.cmd == "rule":
            now = record_ruling(root, args.path, args.note)
            print(f"Ruling recorded for {args.path}: "
                  + ("its absence" if now is None else "its present content")
                  + " is accepted. The first hash is kept.")
            return 0
        found = compare(load(root), present(root))
    except (HashError, _layout.StartupError, OSError) as error:
        print(f"HASHES: {error}", file=sys.stderr)
        return 2
    for name, paths in found.items():
        for path in paths:
            print(f"{name.upper():<11}{path}")
    if not any(found.values()):
        print("Every frozen file matches its first hash or a ruling.")
    return int(any(found.values()))


if __name__ == "__main__":
    sys.exit(main())
