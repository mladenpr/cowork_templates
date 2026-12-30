#!/usr/bin/env python3
"""worklog.py — add to the worklog, query it, and rewrite the current state.

    worklog.py add "Skylark's price accepted" --body "By the user, by phone."
    worklog.py add "Price withdrawn" --corrects "Skylark's price accepted"
    worklog.py headings [--since 2026-01-01] [WORD ...]
    worklog.py show WORD [WORD ...]
    worklog.py state
    worklog.py state --write 90_temp/state.md --over VERSION

Run as `python3 80_tools/worklog.py ...`, on Windows `py -3 ...`.

WORKLOG.md only grows; an entry is never changed. The heading names the decision
or event, because sessions search the headings and never read the file whole. A
later entry that changes an earlier one says so with --corrects, and `show`
always prints it with the entry it corrects.

STATE.md is the opposite: one screen, rewritten. `state` prints it with its
version. Writing it needs the version that was read, so a session that was left
open cannot write over what another machine has written since.
"""

import argparse
import hashlib
import os
import re
import sys
from datetime import date
from pathlib import Path

sys.dont_write_bytecode = True  # no __pycache__ in a synced folder
import _layout  # noqa: E402
import hashes  # noqa: E402
import update_index  # noqa: E402
from _names import identity  # noqa: E402

WORKLOG = f"{_layout.CONTEXT}/WORKLOG.md"
STATE = f"{_layout.CONTEXT}/STATE.md"
ENTRY = re.compile(r"^## (\d{4}-\d{2}-\d{2}) — (.+?)\s*$")
CORRECTS = "Corrects: "
STATE_LIMIT = 4 * 1024
# Headings that say nothing to somebody searching.
EMPTY_WORDS = {"session", "update", "updates", "note", "notes", "work", "log",
               "worklog", "entry", "progress", "misc", "various", "changes",
               "today", "summary", "general", "done", "status", "the", "a", "of"}


class Entry:
    def __init__(self, day, heading):
        self.day, self.heading, self.lines = day, heading, []

    @property
    def title(self):
        return f"{self.day} — {self.heading}"

    @property
    def corrects(self):
        return [line[len(CORRECTS):].strip() for line in self.lines
                if line.startswith(CORRECTS)]

    def text(self):
        return "\n".join([f"## {self.title}", *self.lines]).rstrip()


def entries(root):
    out = []
    for line in (root / WORKLOG).read_text(encoding="utf-8").splitlines():
        m = ENTRY.match(line)
        if m:
            out.append(Entry(*m.groups()))
        elif out:
            out[-1].lines.append(line)
    return out


def matches(text, words):
    text = identity(text)
    return all(identity(w) in text for w in words)


def ready(root):
    _layout.check_startup(root)
    stops = update_index.find_stops(root)
    if stops:
        raise ValueError("two histories exist and only the user can say which "
                         "is right:\n  " + "\n  ".join(stops))


def add(root, args):
    ready(root)
    heading = " ".join(args.heading.split()).lstrip("# ")
    words = set(re.findall(r"\w+", identity(heading)))
    if not words - EMPTY_WORDS or all(w.isdigit() for w in words - EMPTY_WORDS):
        raise ValueError(f"{args.heading!r} does not name a decision or an "
                         f"event. Say what was decided or what happened")
    body = args.body
    if args.file:
        body = sys.stdin.read() if args.file == "-" else \
            Path(args.file).read_text(encoding="utf-8")
    if any(ENTRY.match(line) or line.startswith(CORRECTS)
           for line in body.splitlines()):
        raise ValueError("the text holds a line that would be read as an entry "
                         "or a correction of its own")
    known = entries(root)
    entry = Entry(date.today().isoformat(), heading)
    if any(identity(e.title) == identity(entry.title) for e in known):
        raise ValueError(f"there is an entry {entry.title!r} already. Name what "
                         f"is different about this one")
    if args.corrects:
        found = [e for e in known if identity(args.corrects) in identity(e.title)]
        if len(found) != 1:
            raise ValueError(f"--corrects fits {len(found)} headings; give one "
                             f"exactly: " + "; ".join(e.title for e in found[:5]))
        entry.lines.append(CORRECTS + found[0].title)
    entry.lines += ["", *body.strip().splitlines()] if body.strip() else []
    path = root / WORKLOG
    old = path.read_bytes()
    gap = b"\n" if old.endswith(b"\n") else b"\n\n"
    with open(path, "ab") as f:
        f.write(gap + (entry.text() + "\n").encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
    print(f"Added: {entry.title}")


def headings(root, args):
    for e in entries(root):
        if e.day >= args.since and matches(e.title, args.word):
            print(e.title + (f"  (corrects: {'; '.join(e.corrects)})"
                             if e.corrects else ""))


def show(root, args):
    known = entries(root)
    chosen = {e.title for e in known if matches(e.text(), args.word)}
    if not chosen:
        print("No entry matches. That does not mean it was never decided.")
        return
    direct = set(chosen)
    for e in known:  # in file order, so a correction of a correction follows
        if chosen & set(e.corrects):
            chosen.add(e.title)
    corrected = {title for e in known for title in e.corrects}
    for e in known:
        if e.title in chosen:
            if e.title in corrected:
                print("[corrected by a later entry below]")
            elif e.title not in direct:
                print("[a later correction]")
            print(e.text() + "\n")


def state(root, args):
    path = root / STATE
    if not args.write:
        data = path.read_bytes()
        print(f"version {hashlib.sha256(data).hexdigest()[:16]}\n")
        print(data.decode("utf-8"))
        return
    ready(root)
    seen = hashes.sha256(path) if path.exists() else None
    found = (seen or "")[:16]
    if args.over != found:
        raise ValueError(f"{STATE} is now version {found}, not the "
                         f"{args.over or '(none given)'} you read. Nothing was "
                         f"written. Read it again first")
    text = sys.stdin.read() if args.write == "-" else \
        (root / args.write if (root / args.write).is_file() else Path(args.write)
         ).read_text(encoding="utf-8")
    size = len(text.encode("utf-8"))
    if not text.strip() or size > STATE_LIMIT:
        raise ValueError(f"the state must be one screen: 1 to {STATE_LIMIT} "
                         f"bytes, not {size}. History goes in the worklog")
    # Standard input may have kept us waiting: `seen` is compared again there.
    hashes.write_checked(path, (text.rstrip() + "\n").encode("utf-8"), seen)
    print(f"Written. version {hashes.sha256(path)[:16]}")


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", help="project folder (default: this one)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("add", help="add an entry dated today")
    p.set_defaults(run=add)
    p.add_argument("heading", help="the decision or event, in plain words")
    p.add_argument("--body", default="")
    p.add_argument("--file", help="read the text from a file, or - for input")
    p.add_argument("--corrects", default="", help="heading of the entry it changes")
    p = sub.add_parser("headings", help="list the headings")
    p.set_defaults(run=headings)
    p.add_argument("word", nargs="*", help="only headings holding every word")
    p.add_argument("--since", default="", metavar="DATE")
    p = sub.add_parser("show", help="entries holding every word, with later "
                                    "corrections")
    p.set_defaults(run=show)
    p.add_argument("word", nargs="+")
    p = sub.add_parser("state", help="print or rewrite STATE.md")
    p.set_defaults(run=state)
    p.add_argument("--write", metavar="FILE", help="new content, or - for input")
    p.add_argument("--over", default="", metavar="VERSION")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        # A Windows console may not have every character of a name.
        sys.stdout.reconfigure(errors="replace")
    try:
        args.run(_layout.find_root(args.root or __file__), args)
    except (_layout.StartupError, ValueError, OSError) as error:
        print(f"REFUSED: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
