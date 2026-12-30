#!/usr/bin/env python3
"""update_index.py — scan the project, and regenerate INDEX.md and MANIFEST.json.

    python3 80_tools/update_index.py --diff     # scan; change nothing
    python3 80_tools/update_index.py            # regenerate INDEX + MANIFEST
    python3 80_tools/update_index.py --rehash   # read every file again
    python3 80_tools/update_index.py /path/to/project [--diff]

On Windows use `py -3` in place of `python3`.

Exit codes: 0 clean (or regenerated), 1 the scan found something, 2 stopped —
nothing was written.

What stops it
-------------
Checked first in both modes, and by the commands before a release
(`find_stops`). Each is a sign that two machines wrote at once, and only the
user can say which history is right:

- a sync-conflict copy of either LOG.jsonl, or of HASHES.jsonl;
- two competing freezes of one revision of one document: two folders for the
  same number, a file with no first hash named as a conflict copy of a recorded
  one beside it, or two different first hashes for one file in the revision.

A revision holding several files (PDF, source, returns) is normal. So are two
documents that each have an R03. A freeze interrupted before it recorded any
hash is not a conflict: its files are UNRECORDED and it can be run again.

Revision labels
---------------
A revision folder is `R` and the number, from 1, in at least two digits: R01,
R02, R100. Nothing may follow the number: R01A is not a revision of its own.
`revision_number` holds the rule, and `freeze` refuses any other label before
it makes a folder. The scan reports a folder that breaks it (BAD REVISION). If
another folder has the same number, as R01 beside R01A, it stops, because
R01-LAPTOP beside R01 is what a sync conflict looks like.

What it reports on every scan, reindexed or not
-----------------------------------------------
- ALTERED: a frozen file that differs from its first-recorded hash
  (HASHES.jsonl), until the user rules on it (`hashes.py rule`). GONE: one that
  is no longer there. RIVAL: one with two different first hashes, as after two
  copies of the record were joined.
- UNRECORDED: a frozen file with no first hash. It did not come in through a
  command. The scan never records it itself.
- PENDING: a command was interrupted. TWO SPELLINGS: one party or document in
  two folders.
- Schema folders or files that are missing. `10_contract/` and `40_revisions/`
  are made on first need, so their absence is normal.
- Top-level folders the template does not know. Reported, not counted as a
  difference: the user may have made one on purpose.
- Files waiting in `_inbox/`, suspected conflict copies, and names OneDrive or
  SharePoint will refuse to sync.

What it compares with the last index
------------------------------------
NEW, CHANGED and MISSING files, by content. Frozen zones come first; the logs
in them may change, not vanish. A changed draft has its own section: it was
edited outside a session, so read it before writing it. A hash is reused only
while size and mtime both match, so a routine scan reads few files. `--rehash`
reads them all, and also catches an edit that kept both.

INDEX.md has one line per file, grouped by top-level folder. Edit the
descriptions there; they survive regeneration. A folder with ROLLUP_MIN or more
media files is one line with a count; the manifest still lists every file.

`90_temp/` and `_to_delete/` are not scanned.
"""

import argparse
import json
import os
import platform
import re
import sys
from datetime import datetime, timezone

sys.dont_write_bytecode = True  # no __pycache__ in a synced folder
import _layout  # noqa: E402
import hashes  # noqa: E402
from _names import (PENDING, document_names, identity,  # noqa: E402
                    party_names, record_copies, skipped, skipped_dir)
from _layout import (BASIS, CONTEXT, EXCHANGE, FROZEN_ZONES,  # noqa: E402
                     INBOX, LOG_FILES, REVISIONS, TEMP, TO_DELETE, TOOLS,
                     WORKING)

SKIP_TOP = {TO_DELETE, TEMP}
# Generated files leave themselves out, or the next scan is never clean.
INDEX = f"{CONTEXT}/INDEX.md"
MANIFEST = f"{CONTEXT}/MANIFEST.json"
SKIP_PATHS = {INDEX, MANIFEST, PENDING}

FROZEN_DIRS = tuple(z + "/" for z in FROZEN_ZONES)
DRAFT_DIR = f"{WORKING}/drafts/"
INBOX_DIR = f"{INBOX}/"

# Media: files no session reads as text and no index line describes usefully
# one by one. A folder holding ROLLUP_MIN or more of them is listed once, with
# a count by extension, in INDEX.md and in --diff. Office documents and PDFs
# are never media — each of those is something a session opens and cites.
MEDIA_EXT = {
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".heic", ".heif", ".tif", ".tiff",
    ".svg", ".webp", ".raw", ".cr2", ".nef",
    ".mp4", ".mov", ".avi", ".mkv", ".m4v", ".mp3", ".wav", ".m4a",
    ".dwg", ".dxf", ".dgn", ".ifc", ".rvt", ".nwd", ".nwc", ".skp", ".3dm",
    ".zip", ".7z", ".rar", ".tar", ".gz",
}
ROLLUP_MIN = 10

# The schema (README). Checked by name because the manifest cannot see them:
# it records files, and an empty directory holds none.
REQUIRED_DIRS = (
    CONTEXT, f"{CONTEXT}/datasets", f"{CONTEXT}/documents",
    f"{CONTEXT}/cases", f"{CONTEXT}/registers",
    BASIS,
    EXCHANGE, f"{EXCHANGE}/received", f"{EXCHANGE}/issued",
    WORKING, f"{WORKING}/drafts", f"{WORKING}/analysis",
    f"{WORKING}/library", f"{WORKING}/_extracted",
    TOOLS, TEMP, INBOX, TO_DELETE,
)
REQUIRED_FILES = (
    "README.md", f"{CONTEXT}/PROJECT.md", f"{CONTEXT}/STATE.md",
    f"{CONTEXT}/WORKLOG.md", hashes.HASHES, f"{EXCHANGE}/LOG.jsonl",
)
KNOWN_TOP = {CONTEXT, WORKING, TOOLS, TEMP, INBOX, TO_DELETE, *FROZEN_ZONES}


def frozen(rel):
    return rel.startswith(FROZEN_DIRS)


def frozen_change_alarm(rel):
    return frozen(rel) and rel not in LOG_FILES


def draft(rel):
    return rel.startswith(DRAFT_DIR)


def media(rel):
    return os.path.splitext(rel)[1].lower() in MEDIA_EXT


def rollups(paths):
    """Folders whose media files are listed as one line: {folder/: [paths]}.

    A folder qualifies when it holds ROLLUP_MIN or more media files directly
    (sub-folders count on their own). Its non-media files are still listed one
    by one — a README.txt or a CSV of EXIF data beside 300 photos is worth a
    line of its own.
    """
    by_dir = {}
    for rel in paths:
        if not media(rel):
            continue
        folder = rel.rsplit("/", 1)[0] + "/" if "/" in rel else ""
        by_dir.setdefault(folder, []).append(rel)
    return {d: sorted(v) for d, v in by_dir.items() if len(v) >= ROLLUP_MIN}


def rollup_label(folder, members):
    counts = {}
    for rel in members:
        ext = os.path.splitext(rel)[1].lower()
        counts[ext] = counts.get(ext, 0) + 1
    by_ext = ", ".join(f"{ext} ×{n}" for ext, n in
                       sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))
    return f"{folder} — {len(members)} media files ({by_ext})"


def condensed(paths):
    """Paths with rolled-up media replaced by one folder entry each.

    Returns [(display, is_folder)] in path order, so a --diff section that
    would list 142 photos lists the folder once, with the count.
    """
    groups = rollups(paths)
    hidden = {p for members in groups.values() for p in members}
    out, seen = [], set()
    for rel in sorted(paths):
        if rel in hidden:
            folder = rel.rsplit("/", 1)[0] + "/"
            if folder not in seen:
                seen.add(folder)
                out.append((rollup_label(folder, groups[folder]), True))
        else:
            out.append((rel, False))
    return out


def report_inbox(paths):
    """Anything sitting unfiled is worth saying out loud, every time."""
    waiting = sorted(p for p in paths if p.startswith(INBOX_DIR))
    if not waiting:
        return
    print(f"\n{len(waiting)} file(s) in {INBOX_DIR} awaiting filing:")
    lines = condensed(waiting)
    for label, _ in lines[:20]:
        print(f"  INBOX     {label}")
    if len(lines) > 20:
        print(f"  … and {len(lines) - 20} more")


def walk(root, baseline=None):
    """One record per file, with its hash.

    `baseline` ({path: record} of the last manifest) lets a hash be reused
    where size and mtime both match; without it every file is read.
    """
    baseline = baseline or {}
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        top = dirpath == os.fspath(root)
        dirnames[:] = sorted(d for d in dirnames
                             if not skipped_dir(d)
                             and not (top and d in SKIP_TOP))
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if skipped(fn) or rel in SKIP_PATHS or not os.path.isfile(full):
                continue
            st = os.stat(full)
            rec = {"path": rel, "size": st.st_size, "mtime_ns": st.st_mtime_ns}
            prev = baseline.get(rel, {})
            same = all(prev.get(k) == rec[k] for k in ("size", "mtime_ns"))
            rec["sha256"] = (prev["sha256"] if same and "sha256" in prev
                             else hashes.sha256(full))
            out.append(rec)
    return out


def load_manifest(root):
    p = os.path.join(root, MANIFEST)
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            manifest = json.load(f)
        baseline_files(manifest)
    except (ValueError, KeyError, TypeError):
        raise ValueError(f"{MANIFEST} is damaged. Tell the user, then rebuild "
                         f"it with --rehash") from None
    return manifest


def baseline_files(manifest):
    return {f["path"]: f for f in manifest["files"]} if manifest else {}


# --------------------------------------------------------------------------
# what stops a scan
# --------------------------------------------------------------------------

# Loose on purpose: it finds folders that claim a number, rightly or not.
REVISION_DIR = re.compile(r"^R0*(\d+)(?!\d)(.*)$", re.I)


def revision_number(label):
    """The number of a revision label: R01 is 1. ValueError for anything else.

    The one rule for the scan and for `freeze`; see "Revision labels" above.
    """
    m = re.fullmatch(r"R([0-9]{2,})", label)
    number = int(m.group(1)) if m else 0
    if not number or label != f"R{number:02d}":
        raise ValueError(f"{label!r} is not a revision label: use R and the "
                         f"number in at least two digits, such as R01, with "
                         f"nothing after it")
    return number


def bad_revisions(root):
    """Folders that claim a revision number under a label that is not one."""
    out = []
    base = os.path.join(root, REVISIONS)
    for slug in sorted(os.listdir(base)) if os.path.isdir(base) else ():
        folder = os.path.join(base, slug)
        for entry in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
            if REVISION_DIR.match(entry) and os.path.isdir(os.path.join(folder, entry)):
                try:
                    revision_number(entry)
                except ValueError:
                    out.append(f"{REVISIONS}/{slug}/{entry}/")
    return out


def copy_of(name, others):
    """The file in `others` that `name` looks like a conflict copy of."""
    stem, ext = os.path.splitext(name)
    for other in others:
        base, other_ext = os.path.splitext(other)
        if other != name and ext.casefold() == other_ext.casefold() \
                and re.match(re.escape(base) + r"(-|\s*\(|\s+-?\s*(copy|conflict|\d+$))",
                             stem, re.I):
            return other
    return None


def competing_freezes(root, known):
    """Findings for revisions that two machines each froze.

    `known` is hashes.history(). A file is another machine's copy only if it
    has no first hash and the file it is named after has one. A recorded file
    belongs to the revision whatever it is called (`MS_R03-annex.pdf` beside
    `MS_R03.pdf`). If neither is recorded, a freeze was interrupted; it must be
    possible to run it again, so that is not a conflict.
    """
    out = []
    base = os.path.join(root, REVISIONS)
    if not os.path.isdir(base):
        return out
    # Two spellings of one slug are one document (identity), which a
    # case-sensitive disk can hold as two folders.
    documents = {}
    for slug in sorted(os.listdir(base)):
        if os.path.isdir(os.path.join(base, slug)):
            documents.setdefault(identity(slug), []).append(slug)
    for slugs in documents.values():
        by_number = {}
        for slug in slugs:
            for entry in sorted(os.listdir(os.path.join(base, slug))):
                m = REVISION_DIR.match(entry)
                if m and os.path.isdir(os.path.join(base, slug, entry)):
                    by_number.setdefault(int(m.group(1)), []).append(
                        f"{slug}/{entry}")
        for number, folders in sorted(by_number.items()):
            where = f"{REVISIONS}/{slugs[0]}"
            if len(folders) > 1:
                out.append(f"{where}: {len(folders)} folders for revision "
                           f"R{number:02d} ({', '.join(folders)})")
            for folder in folders:
                rev = os.path.join(base, *folder.split("/"))
                for dirpath, dirnames, filenames in os.walk(rev):
                    if dirpath == rev and "returns" in dirnames:
                        dirnames.remove("returns")
                    rel = os.path.relpath(dirpath, root).replace(os.sep, "/")
                    recorded = [fn for fn in sorted(filenames)
                                if hashes.key(f"{rel}/{fn}") in known]
                    for fn in sorted(filenames):
                        if skipped(fn) or fn in recorded:
                            continue
                        other = copy_of(fn, recorded)
                        if other:
                            out.append(f"{rel}/{fn}: looks like another "
                                       f"machine's copy of {other}")
    for entry in known.values():
        parts = entry["path"].split("/")
        if entry["rival"] and parts[0] == REVISIONS and "returns" not in parts:
            out.append(f"{entry['path']}: two different first hashes")
    return out


def find_stops(root):
    """Reasons no index may be written and nothing released. [] if none.

    The commands call this before they copy anything. Each reason is one line.
    """
    out = [f"SYNC CONFLICT  {copy} is a second copy of {record}"
           for copy, record in record_copies(root)]
    try:
        known = hashes.history(hashes.load(root))
    except hashes.HashError as error:
        out.append(f"HASH RECORD  {error}")
        known = {}
    out += [f"COMPETING FREEZE  {reason}"
            for reason in competing_freezes(root, known)]
    return out


def print_stops(stops):
    print("STOP — two histories exist and only the user can say which is right. "
          "Nothing was written. Do not merge, rename or move these yourself:")
    for line in stops:
        print(f"  {line}")


# Names SharePoint/OneDrive refuse to sync. Characters first, then the
# reserved device names inherited from DOS, then structural rules.
BAD_CHARS = set('"*:<>?/\\|')
RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", "LPT0", "COM0"} | {
    f"{p}{i}" for p in ("COM", "LPT") for i in range(1, 10)
}
# OneDrive's limit is 400 characters for the entire item URL, which includes
# the sync root we cannot see from here. Warn early enough to leave headroom.
MAX_REL_PATH = 300

CONFLICT_PATTERNS = [
    (re.compile(r"conflicted copy", re.I), "Dropbox conflict copy"),
    (re.compile(r"\(conflicted\)", re.I), "sync conflict copy"),
]


def conflict_reason(rel, device):
    """Name looks like a sync-conflict copy rather than a real input.

    OneDrive names a conflict copy `<stem>-<ComputerName>.<ext>`, so the
    machine name is the reliable signal; the rest are other clients' habits.
    A numbered duplicate is reported too, more quietly — it is usually a
    re-upload of the same document, and occasionally a legitimate name.
    """
    stem = os.path.splitext(os.path.basename(rel))[0]
    for pat, label in CONFLICT_PATTERNS:
        if pat.search(stem):
            return label
    if device and re.search(rf"-{re.escape(device)}(\s*\(\d+\))?$", stem, re.I):
        return f"OneDrive conflict copy (device '{device}')"
    if re.search(r"\s\(\d+\)$", stem):
        return "possible duplicate copy"
    return None


def name_problem(rel):
    """Name or path SharePoint/OneDrive will refuse to sync."""
    if len(rel) > MAX_REL_PATH:
        return f"path is {len(rel)} chars — near OneDrive's 400-char URL limit"
    for part in rel.split("/"):
        bad = sorted(BAD_CHARS & set(part))
        if bad:
            return f"illegal character(s) {' '.join(bad)} in '{part}'"
        if part != part.strip() or part.endswith("."):
            return f"leading/trailing space or trailing dot in '{part}'"
        if os.path.splitext(part)[0].upper() in RESERVED_NAMES:
            return f"'{part}' is a reserved device name"
        if "_vti_" in part.lower():
            return f"'_vti_' is reserved by SharePoint in '{part}'"
    return None


def warnings_for(paths, device):
    conflicts, names = [], []
    for rel in sorted(paths):
        reason = conflict_reason(rel, device)
        if reason:
            conflicts.append((rel, reason))
        problem = name_problem(rel)
        if problem:
            names.append((rel, problem))
    return conflicts, names


def print_warnings(conflicts, names):
    if conflicts:
        print("\nSuspected sync-conflict copies — do NOT ingest into a "
              "frozen zone "
              "until you have decided which copy is real:")
        for rel, reason in conflicts:
            print(f"  CONFLICT? {rel}  ({reason})")
    if names:
        print("\nNames OneDrive/SharePoint will refuse to sync:")
        for rel, problem in names:
            print(f"  BAD NAME  {rel}  ({problem})")
    if conflicts or names:
        print("\nWarnings do not affect the exit code — they are yours to "
              "resolve, not the session's.")


def split_names(root):
    """Parties and documents that are one name in two spellings, compared over
    the same folders as the commands compare them."""
    out = []
    for found in (party_names(root), document_names(root)):
        names = {}
        for where, name in found:
            names.setdefault(identity(name), {}).setdefault(name, []).append(where)
        out += ["; ".join(f"{name} in {', '.join(w + '/' for w in where)}"
                          for name, where in sorted(spellings.items()))
                for spellings in names.values() if len(spellings) > 1]
    return out


def report_pending(root):
    if not os.path.exists(os.path.join(root, PENDING)):
        return 0
    print("PENDING — a command was interrupted. Tell the user, then run "
          "`cowork.py resume`. Do not finish it by hand.\n")
    return 1


def unknown_top(root):
    return sorted(d for d in os.listdir(root)
                  if os.path.isdir(os.path.join(root, d))
                  and not d.startswith(".") and d not in KNOWN_TOP)


def standing_findings(root, files):
    """Print what is true whatever the last index says. Returns the count.

    These do not go away when the project is reindexed.
    """
    lines = []
    for d in REQUIRED_DIRS:
        if not os.path.isdir(os.path.join(root, d)):
            lines.append(f"  MISSING DIR   {d}/")
    for f in REQUIRED_FILES:
        if not os.path.isfile(os.path.join(root, f)):
            lines.append(f"  MISSING FILE  {f}")
    if lines:
        print("SCHEMA — recreate a missing folder empty; restore a missing file "
              "from the sync client's version history:")
        print("\n".join(lines) + "\n")

    found = hashes.compare(hashes.load(root), {
        f["path"]: f["sha256"] for f in files if hashes.is_payload(f["path"])})
    if found["altered"] or found["gone"] or found["rival"]:
        print("FROZEN FILE NOT AS FIRST RECORDED — stop and raise this with the "
              "user. Reported until they rule on it (hashes.py rule):")
        for p in found["altered"]:
            print(f"  ALTERED  {p}")
        for p in found["gone"]:
            print(f"  GONE     {p}")
        for p in found["rival"]:
            print(f"  RIVAL    {p}  (two different first hashes: another "
                  f"machine filed other content under this name)")
        print()
    if found["unrecorded"]:
        print("UNRECORDED — in a frozen zone with no first hash, so not filed "
              "by a command. Ask the user where each came from:")
        for label, _ in condensed(found["unrecorded"]):
            print(f"  UNRECORDED  {label}")
        print()

    revisions = bad_revisions(root)
    for d in revisions:
        print(f"BAD REVISION  {d} is not a revision label (R01, R02, …). "
              f"Tell the user; do not rename it.")

    spellings = split_names(root)
    for line in spellings:
        print(f"TWO SPELLINGS  {line}. One name in two folders. Tell the user; "
              f"do not merge them.")

    for d in unknown_top(root):
        print(f"UNKNOWN FOLDER  {d}/ is not part of the template. Tell the user.")
    return len(lines) + len(revisions) + len(spellings) + sum(map(len, found.values()))


def diff(root, args):
    findings = 0
    try:
        _layout.check_startup(root)
    except _layout.StartupError as error:
        print(f"{error.word} — {error}\n")
        findings += 1
    findings += report_pending(root)
    manifest = load_manifest(root)
    old = baseline_files(manifest)
    files = walk(root, None if args.rehash else old)
    findings += standing_findings(root, files)
    if manifest is None:
        print("No MANIFEST.json baseline — run without --diff to create one.")
        return 1
    new = {f["path"]: f for f in files}
    added = sorted(set(new) - set(old))
    missing = sorted(set(old) - set(new))
    changed = sorted(p for p in set(old) & set(new)
                     if old[p].get("sha256") != new[p]["sha256"])

    frozen_changed = [p for p in changed if frozen_change_alarm(p)]
    frozen_missing = [p for p in missing if frozen(p)]
    if frozen_changed or frozen_missing:
        print("FROZEN ZONE MOVED since the last index — stop and raise this "
              "with the user:")
        for p in frozen_changed:
            print(f"  CHANGED  {p}")
        for p in frozen_missing:
            print(f"  MISSING  {p}")
        print()

    draft_changed = [p for p in changed if draft(p)]
    if draft_changed:
        print("DRAFT EDITED since the last index, outside a session — read it "
              "before writing it:")
        for p in draft_changed:
            print(f"  CHANGED  {p}")
        print()

    for label, _ in condensed(added):
        print(f"NEW      {label}")
    for label, _ in condensed(
            [p for p in changed if not frozen_change_alarm(p) and not draft(p)]):
        print(f"CHANGED  {label}")
    for label, _ in condensed([p for p in missing if not frozen(p)]):
        print(f"MISSING  {label}")
    moved = len(added) + len(changed) + len(missing)
    if moved:
        print(f"\n{len(added)} new, {len(changed)} changed, "
              f"{len(missing)} missing since the last index.")
    if not moved and not findings:
        print(f"Clean — {len(new)} files match the manifest "
              f"(baseline {manifest.get('generated', '?')}).")
    report_inbox(new)
    print_warnings(*warnings_for(new, args.device))
    return 1 if moved or findings else 0


ROLLUP_TEXT = re.compile(r"^\d+ media files \([^)]*\)(?:\s*—\s*(.*))?$")


def load_descriptions(root):
    """Parse existing INDEX.md lines of the form `- `path` — description`.

    A rolled-up folder line carries a generated count before the description
    (`- `photos/` — 142 media files (.jpg ×142) — site walk, 12 Aug`); the
    count is regenerated every time and must not be read back as the
    description, or it would be appended to itself on every run.
    """
    p = os.path.join(root, "00_AI_context", "INDEX.md")
    desc = {}
    if not os.path.exists(p):
        return desc
    pat = re.compile(r"^- `([^`]+)`(?: — (.*))?$")
    with open(p, encoding="utf-8") as f:
        for line in f:
            m = pat.match(line.rstrip("\n"))
            if not (m and m.group(2)):
                continue
            path, text = m.group(1), m.group(2).strip()
            if path.endswith("/"):
                r = ROLLUP_TEXT.match(text)
                if r:
                    text = (r.group(1) or "").strip()
            if text:
                desc[path] = text
    return desc


def find_name(root):
    """The first heading of PROJECT.md, else the folder name."""
    try:
        with open(os.path.join(root, CONTEXT, "PROJECT.md"), encoding="utf-8") as f:
            m = re.match(r"^#\s*(?:PROJECT\.md\s*[—–-]\s*)?(.+?)\s*$",
                         f.readline().strip())
    except OSError:
        m = None
    return m.group(1) if m else os.path.basename(root)


def write_atomic(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def regenerate(root, args):
    name = find_name(root)
    old = {} if args.rehash else baseline_files(load_manifest(root))
    files = present = walk(root, old)
    if args.saved:
        if not old:
            return 0  # no baseline to update, and the next scan says so
        # Only this file. Whatever else differs, the next scan must still report.
        kept = {**old, **{f["path"]: f for f in files if f["path"] == args.saved}}
        files = [kept.pop(f["path"]) for f in files if f["path"] in kept]
        files += kept.values()
    desc = load_descriptions(root)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    rolled = rollups(f["path"] for f in files)
    hidden = {p for members in rolled.values() for p in members}
    groups, emitted = {}, set()
    for fi in files:
        top = fi["path"].split("/")[0] if "/" in fi["path"] else "(root)"
        if fi["path"] in hidden:
            folder = fi["path"].rsplit("/", 1)[0] + "/"
            if folder in emitted:
                continue
            emitted.add(folder)
            groups.setdefault(top, []).append(
                {"path": folder, "rollup": rollup_label(folder, rolled[folder])})
        else:
            groups.setdefault(top, []).append(fi)

    lines = [
        f"# INDEX — {name}",
        "",
        f"Generated {ts} by `{TOOLS}/update_index.py`. "
        f"{len(files)} files. Edit the one-line descriptions freely — they are "
        "preserved across regenerations.",
        "",
    ]
    order = sorted(groups, key=lambda k: ("" if k == "(root)" else k))
    for g in order:
        lines.append(f"## {g}")
        lines.append("")
        for fi in groups[g]:
            d = desc.get(fi["path"], "")
            if "rollup" in fi:
                # one line for the folder: `folder/` — n media files (…) — desc
                lines.append(f"- `{fi['path']}` — "
                             f"{fi['rollup'].split(' — ', 1)[1]}"
                             + (f" — {d}" if d else " — "))
            else:
                lines.append(f"- `{fi['path']}`" + (f" — {d}" if d else " — "))
        lines.append("")
    # The manifest last: it is the baseline, so it may only say "indexed" once
    # the index is there.
    write_atomic(os.path.join(root, INDEX), "\n".join(lines))
    write_atomic(os.path.join(root, MANIFEST), json.dumps(
        {"generated": ts, "project": name, "files": files}, indent=1))
    print(f"INDEX.md and MANIFEST.json regenerated — {len(files)} files"
          + (f"; {len(rolled)} media folder(s) rolled up in INDEX.md"
             if rolled else "") + ".")
    if not args.within_command:
        report_pending(root)
    standing_findings(root, present)
    paths = {f["path"] for f in present}
    report_inbox(paths)
    print_warnings(*warnings_for(paths, args.device))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Scan the project, or regenerate INDEX.md and MANIFEST.json.")
    ap.add_argument("root", nargs="?", help="project folder (default: this one)")
    ap.add_argument("--diff", action="store_true",
                    help="scan and change nothing; exit 1 if anything is found")
    ap.add_argument("--rehash", action="store_true",
                    help="read every file instead of trusting size and mtime")
    ap.add_argument("--device", default=platform.node().split(".")[0],
                    help="computer name used to spot OneDrive conflict copies "
                         "(default: this machine's)")
    ap.add_argument("--within-command", action="store_true",
                    help=argparse.SUPPRESS)  # cowork.py's own reindex
    ap.add_argument("--saved", default="", metavar="PATH",
                    help=argparse.SUPPRESS)  # the file `cowork.py save` wrote
    args = ap.parse_args(argv)
    # A Windows console may not have every character of a file name.
    sys.stdout.reconfigure(errors="replace")
    try:
        root = str(_layout.find_root(args.root or __file__))
        stops = find_stops(root)
        if stops:
            print_stops(stops)
            return 2
        if args.diff:
            return diff(root, args)
        _layout.check_startup(root)
        return regenerate(root, args)
    except _layout.StartupError as error:
        print(f"{error.word} — {error}", file=sys.stderr)
    except (OSError, ValueError) as error:
        print(f"STOPPED — {error}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
