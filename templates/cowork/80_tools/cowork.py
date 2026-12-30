#!/usr/bin/env python3
"""cowork.py — file, start, save, freeze and issue, each as one step.

    cowork.py ingest _inbox/offer.pdf --party Skylark --subject "Pump offer"
    cowork.py start pump-report --title "Pump report" --shell 20_basis/shell.docx
    cowork.py show pump-report
    cowork.py save pump-report 90_temp/new.docx --over VERSION
    cowork.py freeze pump-report --note "Skylark's comments taken in"
    cowork.py issue pump-report --to Skylark --purpose formal --rev R02 \\
        --file pump.pdf
    cowork.py not-sent ROW --source "the user, today: it never went"
    cowork.py resume | abandon

Run as `python3 80_tools/cowork.py ...`, on Windows `py -3 ...`. Each command
has its own --help.

Exit codes: 0 done; 1 something was found that the user must rule on; 2 refused
or failed; 3 a list to show the user, and nothing done yet.

Interrupted commands
--------------------
Files are first copied to 90_temp/ and verified there. Then
`00_AI_context/PENDING.json` is written, the files are moved into place, their
first hashes and the log row are recorded, and the marker is taken away. A
failure before the marker leaves the frozen folders untouched. After it, the
scan says PENDING and no other command runs. `resume`, or the same command
again, finishes that work and never makes a second revision, release or row.
`abandon` gives it up, as long as nothing has been recorded.

Issuing
-------
`issue` without --approve does nothing but show what would go out, with a code.
The code stands for exactly that: files and their content, recipient, purpose,
revision, remarks, and what is already in the log. Show the user the list. Once
they agree, run the same command with --approve CODE. If anything differs by
then, the code no longer fits, nothing goes out, and the new list is shown.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True  # no __pycache__ in a synced folder
import _control  # noqa: E402
import _layout  # noqa: E402
import _leaks  # noqa: E402
import _paths  # noqa: E402
import extract_text  # noqa: E402
import hashes  # noqa: E402
import log  # noqa: E402
import update_index  # noqa: E402
from _layout import (BASIS, CONTEXT, CONTRACT, EXCHANGE, FROZEN_ZONES,  # noqa: E402
                     INBOX, REVISIONS, TEMP, TO_DELETE, TOOLS, WORKING)
from _names import PENDING, SKIP_FILES, existing, identity  # noqa: E402

DONE, FOUND, REFUSED, SHOWN = 0, 1, 2, 3
DRAFTS = f"{WORKING}/drafts"
# Left behind by the system or by Office. Never part of what was sent.
JUNK_PREFIXES = ("~$", "~WRL", ".~lock.", "._")


class Refused(ValueError):
    """The command will not go on. Nothing was filed unless it says so."""


# --------------------------------------------------------------------------
# small pieces
# --------------------------------------------------------------------------

def sha(data):
    return hashlib.sha256(data).hexdigest()


def version(path):
    """What `show` prints and `save --over` takes: which content this is."""
    return hashes.sha256(path)[:16]


def today():
    return date.today().isoformat()


def junk(name):
    return name in SKIP_FILES or name.startswith(JUNK_PREFIXES)


def subfolders(path):
    return [p.name for p in Path(path).iterdir() if p.is_dir()] \
        if Path(path).is_dir() else []


def label(value, what):
    """A party, slug or folder name that can be a folder on every machine."""
    value = value.strip()
    problem = update_index.name_problem(value) if value else "it is empty"
    if problem or "/" in value or value.startswith("."):
        raise Refused(f"{value!r} cannot be a {what}: "
                      f"{problem or 'it must be one plain folder name'}")
    return value


def party_label(root, name):
    """The party's folder name as first written, wherever it was first used."""
    name = label(name, "party name")
    known = set()
    for parent in (f"{EXCHANGE}/received", f"{EXCHANGE}/issued", CONTRACT):
        known.update(subfolders(root / parent))
    return existing(name, known) or name


def case_id(root, name):
    if not name:
        return ""
    rel = _control.file_for(root, _control.CASES, name, "case")
    if rel is None:
        raise Refused(f"there is no case {name}: make {_control.CASES}/{name}.md "
                      f"from _TEMPLATE.md first")
    return Path(rel).stem


def slug_of(root, name):
    """The slug as first written: control file, draft folder or revisions."""
    name = label(name, "document slug")
    known = {p.stem for p in (root / _control.DOCUMENTS).glob("*.md")
             if p.name != "_TEMPLATE.md"}
    known.update(subfolders(root / DRAFTS), subfolders(root / REVISIONS))
    return existing(name, known) or name


def relative(root, path):
    """Project-relative spelling of `path`, or None if it is outside."""
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


def not_open(path):
    """Refuse a file that Office has open: its content may be half written."""
    for lock in (f"~${path.name}", f"~${path.name[2:]}", f".~lock.{path.name}#"):
        if (path.parent / lock).exists():
            raise Refused(f"{path.name} is open in another program ({lock}). "
                          f"Ask the user to close it")


def files_in(folder):
    """Files under `folder`, without what the system leaves behind."""
    out = []
    for path in sorted(folder.rglob("*")):
        if path.is_symlink():
            raise Refused(f"{path} is a link, not a file")
        if path.is_file() and not junk(path.name):
            out.append(path)
    return out


def revisions(root, slug):
    """{number: folder name} of a document's kept revisions."""
    return {update_index.revision_number(d): d
            for d in subfolders(root / REVISIONS / slug)
            if update_index.REVISION_DIR.match(d)}


def ready(root):
    """The checks before any command writes."""
    _layout.check_startup(root)
    stops = update_index.find_stops(root)
    stops += [f for f in log.check(root) if f.startswith("COMPETING FREEZE")]
    if stops:
        raise Refused("two histories exist and only the user can say which is "
                      "right:\n  " + "\n  ".join(stops))


def check_dest(root, rel):
    """Everything that can be wrong with a frozen path, before any copy."""
    problem = update_index.name_problem(rel)
    if problem:
        raise Refused(f"{rel}: {problem}. Ask the user; a received file is not "
                      f"renamed without them")
    hashes.check_name(rel)
    _paths.check_filing(root, rel)
    parent = root / rel
    while parent != root:
        parent = parent.parent
        if parent.is_symlink():
            raise Refused(f"{parent} is a link; a frozen folder must be real")


# --------------------------------------------------------------------------
# filing: stage, mark, place, record
# --------------------------------------------------------------------------

def read_pending(root):
    path = root / PENDING
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise Refused(f"{PENDING} is damaged. Tell the user; restore it from "
                      f"the sync client's version history") from None


def request_of(args):
    return {k: v for k, v in sorted(vars(args).items()) if k not in ("run", "root")}


def resumed(root, args):
    """True if `args` is the interrupted command, which is now finished."""
    plan = read_pending(root)
    if plan is None:
        return False
    if plan["request"] != request_of(args):
        raise Refused(f"an interrupted `{plan['command']}` comes first: "
                      f"`cowork.py resume` finishes it, `cowork.py abandon` "
                      f"gives it up")
    print(f"Finishing the interrupted {plan['command']}.")
    finish(root, plan)
    return True


def stage(root, files):
    """Copy [(source, destination)] to 90_temp/ and verify. Returns records.

    A file already at its destination (put there by hand) is only hashed.
    """
    folder = root / TEMP / f"filing-{uuid.uuid4().hex[:12]}"
    records, seen = [], {}
    for n, (source, rel) in enumerate(files):
        other = seen.setdefault(identity(rel), source)
        if other != source:
            raise Refused(f"two files would both be {rel}: {other} and {source}")
        in_place = (root / rel).exists() and os.path.samefile(source, root / rel)
        if (root / rel).exists() and not in_place:
            raise Refused(f"{rel} exists already. A frozen file is never "
                          f"replaced; give the new one its own --folder")
        not_open(source)
        staged = ""
        if in_place:
            digest = hashes.sha256(source)
        else:
            folder.mkdir(parents=True, exist_ok=True)
            copy = folder / f"{n}.part"
            shutil.copy2(source, copy)
            digest = hashes.sha256(copy)
            if hashes.sha256(source) != digest:
                raise Refused(f"{source} changed while it was being copied")
            staged = copy.relative_to(root).as_posix()
        records.append({"source": str(source), "staged": staged, "path": rel,
                        "sha256": digest})
    return records


def trial_row(root, row):
    """Let the log judge the row before anything is filed."""
    if row is None:
        return
    kind, f = row["kind"], dict(row["fields"])
    _, direction, purpose = log.KINDS[kind]
    blank = dict.fromkeys(("party", "case_id", "thread", "rev", "type", "ref",
                           "document_date", "received_date", "date", "action",
                           "due", "note", "answers", "supersedes"), "")
    full = log.event(kind, **{**blank, "backfilled": False, **f}, dir=direction,
                     purpose=purpose, event="issued" if kind == "issue" else
                     purpose or kind, status="current" if kind in
                     ("issue", "receipt") else "recorded")
    if direction == "in":
        full["date"] = full["received_date"]
    views = log.state(log.load(root) + [full])
    clash = log.competing_freezes(views.values())
    if clash:
        raise Refused("; ".join(clash))


def file_away(root, args, records, row, by):
    """Mark the work as pending, then do it."""
    trial_row(root, row)
    plan = {"id": uuid.uuid4().hex[:12], "command": args.command, "by": by,
            "started": datetime.now(timezone.utc).isoformat(),
            "request": request_of(args), "files": records, "row": row}
    update_index.write_atomic(str(root / PENDING),
                              json.dumps(plan, indent=1, ensure_ascii=False) + "\n")
    return finish(root, plan)


def place(root, record):
    """Move one verified file to its frozen path. Safe to repeat."""
    dest = root / record["path"]
    if dest.exists():
        if hashes.sha256(dest) != record["sha256"]:
            raise Refused(f"{record['path']} is there with other content. "
                          f"Nothing was overwritten")
        return
    copy = root / record["staged"] if record["staged"] else None
    if copy is None or not copy.is_file() or hashes.sha256(copy) != record["sha256"]:
        source = Path(record["source"])
        if copy is None or not source.is_file() \
                or hashes.sha256(source) != record["sha256"]:
            raise Refused(f"{record['path']}: the file that was to be filed is "
                          f"no longer there unchanged. `cowork.py abandon` gives "
                          f"this up")
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, copy)
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.rename(copy, dest)


def logged(root, plan):
    """The row this plan already wrote, if any: its files are its own."""
    if plan["row"] is None:
        return None
    paths = [r["path"] for r in plan["files"]]
    for row in log.load(root):
        if row["kind"] == plan["row"]["kind"] and row["files"] == paths:
            return row
    return None


def finish(root, plan):
    """Do whatever of the plan is not done yet. Returns the log row or None."""
    for record in plan["files"]:
        place(root, record)
    hashes.record_first(root, {r["path"]: r["sha256"] for r in plan["files"]},
                        plan["by"])
    row = logged(root, plan)
    if row is None and plan["row"] is not None:
        row = log.record(root, plan["row"]["kind"], **plan["row"]["fields"])
    clear_inbox(root, plan)
    retire_marker(root, plan)
    print(f"Filed {len(plan['files'])} file(s):")
    for record in plan["files"]:
        print(f"  {record['path']}")
    if row:
        print(f"Log row {row['id']} ({row['event']}).")
    refresh(root)
    return row


def free_path(path):
    n, out = 1, path
    while out.exists():
        n += 1
        out = path.with_name(f"{path.stem}-{n}{path.suffix}")
    return out


def clear_inbox(root, plan):
    """Move filed originals from _inbox/ to _to_delete/. The user empties it."""
    for record in plan["files"]:
        source = Path(record["source"])
        rel = relative(root, source)
        if rel and rel.startswith(INBOX + "/") and source.is_file():
            if hashes.sha256(source) != record["sha256"]:
                print(f"Left in place, changed since it was filed: {rel}")
                continue
            target = free_path(root / TO_DELETE / "filed" / rel[len(INBOX) + 1:])
            target.parent.mkdir(parents=True, exist_ok=True)
            os.rename(source, target)


def retire_marker(root, plan):
    folder = root / TEMP / "finished"
    folder.mkdir(parents=True, exist_ok=True)
    os.replace(root / PENDING, folder / f"{plan['id']}.json")


def refresh(root):
    """Text layer and index. The filing is complete without them, so a failure
    is reported and the command to repeat is named."""
    sys.stdout.flush()
    for tool in ("extract_text.py", "update_index.py"):
        done = subprocess.run([sys.executable, str(root / TOOLS / tool), str(root)])
        if done.returncode:
            raise Refused(f"the files are filed and recorded, but {tool} failed. "
                          f"Run {TOOLS}/{tool} again")


# --------------------------------------------------------------------------
# ingest
# --------------------------------------------------------------------------

def sources(root, given):
    """[(file, path below the target folder)] for files and whole folders."""
    out = []
    for name in given:
        path = Path(name).expanduser()
        if not path.is_absolute():
            path = root / name if (root / name).exists() else Path.cwd() / name
        if path.is_symlink() or not path.exists():
            raise Refused(f"{name}: no such file or folder")
        if path.is_dir():
            found = files_in(path)
            if not found:
                raise Refused(f"{name} holds no files")
            out += [(p, f"{path.name}/{p.relative_to(path).as_posix()}") for p in found]
        else:
            out.append((path, path.name))
    return out


def filed_before(known, base, digest):
    """Where the same content was filed from the same source, or None."""
    def source(rel):
        parts = rel.split("/")
        if parts[0] == BASIS:
            return BASIS
        if parts[0] == EXCHANGE and parts[1] == "received":
            return identity(parts[2])
        return identity(parts[1]) if parts[0] == CONTRACT else rel
    for entry in known.values():
        if digest in (entry["first"], entry["accepted"]) \
                and source(entry["path"]) == source(base + "/x"):
            return entry["path"]
    return None


def ingest(root, args):
    if resumed(root, args):
        return DONE
    kind, fields, slug = "receipt", {}, ""
    if args.basis:
        if args.party or args.subject or args.received or args.case:
            raise Refused(f"{BASIS}/ is for material no party sent, and gets no "
                          f"log row. A file from a party goes under received/, "
                          f"whatever it is used for")
        party, base, row = "", BASIS, None
    else:
        if not args.party or not args.subject:
            raise Refused("--party and --subject are needed: who sent it, and "
                          "what it is about")
        party = party_label(root, args.party)
        base = f"{EXCHANGE}/received/{party}"
        if args.contract:
            base = f"{CONTRACT}/{party}"
        elif args.return_on:
            slug, rev = slug_of(root, args.return_on[0]), args.return_on[1]
            update_index.revision_number(rev)
            if not (root / REVISIONS / slug / rev).is_dir():
                raise Refused(f"{slug} has no kept revision {rev}")
            kind, base = "return", f"{REVISIONS}/{slug}/{rev}/returns"
            fields["rev"] = rev
        elif args.already_sent:
            kind, base = "issue", issue_folder(root, party, args.already_sent)
            if not args.backfilled or not args.doc:
                raise Refused("--already-sent records a document that went out "
                              "before it was filed here: add --backfilled and "
                              "--doc. To send something now, use `issue`")
            if args.received:
                raise Refused("--received is for what arrived")
        row = {"kind": kind, "fields": fields}
    for part in filter(None, (args.folder or "").split("/")):
        base += "/" + label(part, "folder name")

    found = sources(root, args.path)
    files = [(p, f"{base}/{rest}") for p, rest in found]
    known = hashes.history(hashes.load(root))
    for source, rel in files:
        here = relative(root, source)
        if here and here.split("/", 1)[0] in FROZEN_ZONES and here != rel:
            raise Refused(f"{here} is already in a frozen folder and would be "
                          f"filed twice, as {rel}. Link it in the context files "
                          f"instead; if it was put there by mistake, ask the user")
        if here and here.split("/", 1)[0] in (CONTEXT, TOOLS):
            raise Refused(f"{here} belongs to the project's own records")
        check_dest(root, rel)
        if source.stat().st_size and kind != "issue":
            before = filed_before(known, base, hashes.sha256(source))
            if before and before != rel:
                raise Refused(f"{source.name} is already filed as {before}. Leave "
                              f"it out, and link that file where it is used")
        reason = update_index.conflict_reason(source.name, args.device)
        if reason:
            print(f"Note: {source.name}: {reason}. Check that it is the right one.")

    if row:
        fields.update(
            party=party, subject=args.subject, doc=slug or args.doc or args.subject,
            files=[rel for _, rel in files], case_id=case_id(root, args.case),
            thread=args.thread, type=args.type, ref=args.ref, note=args.note,
            document_date=args.document_date, action=args.action, due=args.due,
            answers=args.answers, supersedes=args.supersedes,
            backfilled=args.backfilled)
        if kind == "issue":
            fields.update(date=args.already_sent, rev=args.rev)
            newer = [v for v in log.state(log.load(root)).values()
                     if v["kind"] == "issue" and v["status"] != "not sent"
                     and log.series(v) == log.series(fields)
                     and v["date"] > args.already_sent]
            if newer:
                raise Refused(f"{fields['doc']} has a later issue in the log "
                              f"({newer[0]['date']}). Filed now, this older one "
                              f"would be shown as current. Ask the user")
        else:
            fields["received_date"] = args.received
            fields.setdefault("rev", args.rev)
        trial_row(root, row)
    file_away(root, args, stage(root, files), row, "ingest")
    if row and kind != "issue" and not args.received:
        print("The date received is not known and is left blank.")
    print(f"Next: describe it in {_control.DATASETS}/, one file for the set.")
    return DONE


# --------------------------------------------------------------------------
# drafts: start, show, save
# --------------------------------------------------------------------------

def leak_report(root, slug, contents):
    """(hits, notes) for [Content] against the shells and examples used."""
    used = _control.context_files(root, slug)
    wanted = []
    for dataset in used:
        wanted += _control.terms(root, dataset)
    hits = [h for c in contents for h in _leaks.find(dict.fromkeys(wanted), c)]
    notes = []
    for path in sorted((root / _control.DATASETS).glob("*.md")):
        rel = f"{_control.DATASETS}/{path.name}"
        if path.name == "_TEMPLATE.md" or rel in used:
            continue
        try:
            other = _control.terms(root, rel)
        except _control.ControlError:
            continue  # not an example or a shell
        notes += [f"{term!r} in {where}, from {rel}, which this document does "
                  f"not list as used" for c in contents
                  for term, where in _leaks.find(other, c)]
    return hits, notes


def print_leaks(hits, notes, contents):
    for term, where in hits:
        print(f"  FOUND  {term!r} in {where}")
    for note in notes:
        print(f"  ALSO   {note}")
    for unread in (u for c in contents for u in c.unread):
        print(f"  NOT INSPECTED  {unread}")
    if not hits:
        print("  No listed term was found in what could be read.")


def draft_files(root, slug):
    folder = root / DRAFTS / slug
    return files_in(folder) if folder.is_dir() else []


def check_draft(root, slug):
    contents = [_leaks.inspect(p.relative_to(root / DRAFTS / slug).as_posix(),
                               p.read_bytes()) for p in draft_files(root, slug)]
    hits, notes = leak_report(root, slug, contents)
    print("Other jobs' terms in the draft:")
    print_leaks(hits, notes, contents)
    return bool(hits)


def context_of(root, rel):
    """The one dataset file that describes a shell or example."""
    found = [f"{_control.DATASETS}/{p.name}"
             for p in sorted((root / _control.DATASETS).glob("*.md"))
             if p.name != "_TEMPLATE.md" and rel in p.read_text(encoding="utf-8")]
    if len(found) != 1:
        raise Refused(f"{rel} must be named in exactly one file in "
                      f"{_control.DATASETS}/, with its terms to check for; "
                      f"found {len(found)}. Write that first")
    return found[0]


def add_used(text, entries):
    """The control file with `entries` under the shells-and-examples heading."""
    lines, out, done = text.splitlines(), [], False
    i = 0
    while i < len(lines):
        out.append(lines[i])
        m = _control.HEADING.match(lines[i])
        i += 1
        if done or not m or identity(m.group(2)) != identity(_control.USED):
            continue
        done, body = True, []
        while i < len(lines) and not _control.HEADING.match(lines[i]):
            body.append(lines[i])
            i += 1
        while body and not body[-1].strip():
            body.pop()
        body = [b for b in body if identity(b.strip()).rstrip(".") != "- none"
                or not entries]
        new = [e for e in entries if e not in body]
        if not _control.bullets(b for b in body if not b.lstrip().startswith(">")) \
                and not new:
            new = ["- none"]
        if new and body and not body[-1].startswith("-"):
            body.append("")
        out += body + new + [""]
    if not done:
        raise Refused(f'the control file has no heading "{_control.USED}"')
    return "\n".join(out) + "\n"


def start(root, args):
    if read_pending(root):
        raise Refused("an interrupted command comes first: `cowork.py resume`")
    slug = slug_of(root, args.slug)
    known = hashes.history(hashes.load(root))
    entries = []
    for role, given in [("shell", args.shell)] * bool(args.shell) \
            + [("example", e) for e in args.example]:
        rel = relative(root, root / given)
        recorded = known.get(hashes.key(rel or ""))
        if not recorded or not (root / rel).is_file() or hashes.sha256(root / rel) \
                not in (recorded["first"], recorded["accepted"]):
            raise Refused(f"{given} is not a filed file as first recorded. File "
                          f"a shell or example with `ingest --basis`")
        context = context_of(root, rel)
        _control.terms(root, context)
        entries.append(f"- `{rel}` — {role} — `{context}`")

    control = root / _control.DOCUMENTS / f"{slug}.md"
    new = not control.exists()
    if new:
        text = _control.read(root, f"{_control.DOCUMENTS}/_TEMPLATE.md")
        text = text.replace("<slug>", slug).replace(
            "<Document title>", args.title or slug)
    else:
        text = control.read_text(encoding="utf-8")
    text = add_used(text, entries)
    target = None
    if args.shell:
        target = root / DRAFTS / slug / label(
            args.save_as or slug + Path(args.shell).suffix, "file name")
        if draft_files(root, slug):
            raise Refused(f"{DRAFTS}/{slug}/ already holds a draft. Nothing was "
                          f"written over it")
        _paths.check_filing(root, relative(root, target))
    update_index.write_atomic(str(control), text)
    (root / DRAFTS / slug).mkdir(parents=True, exist_ok=True)
    if target:
        shutil.copyfile(root / args.shell, target)
        print(f"Draft: {relative(root, target)}, copied from {args.shell}")
    print(f"Control file: {_control.DOCUMENTS}/{slug}.md"
          + (" (new)" if new else ""))
    found = check_draft(root, slug)
    if found:
        print("Take these out before anything else is written. A draft goes to "
              "nobody while they are in it, unless the user allows a term.")
    return FOUND if found else DONE


def show(root, args):
    slug = slug_of(root, args.slug)
    print(f"{slug}")
    control = _control.document_file(root, slug)
    print(f"Control file  {control}  version {version(root / control)}")
    for path in draft_files(root, slug):
        print(f"Draft         {relative(root, path)}  version {version(path)}")
    for heading in _control.protected(root, slug):
        print(f"Protected     {heading}")
    kept = revisions(root, slug)
    print("Revisions     " + (", ".join(kept[n] for n in sorted(kept)) or "none"))
    for view in log.state(log.load(root)).values():
        if view["kind"] in ("issue", "review") and identity(view["doc"]) == identity(slug):
            print(f"{view['event'].capitalize():<13} {view['date']} to "
                  f"{view['party']} {view['rev']} {view['status']}  row {view['id']}")
    return FOUND if check_draft(root, slug) else DONE


def text_lines(path):
    """The text of a file as heading and paragraph lines."""
    res = extract_text.extract_file(str(path), max_rows=10 ** 9)
    if set(res.flags) & {"not-extractable", "not-extracted", "extract-error",
                         "encrypted", "rights-managed-or-encrypted",
                         "not-a-valid-office-file"}:
        return None
    return res.body


NOT_FOUND = "not found exactly once in the present draft"


def in_one_file(heading, paths):
    """True if exactly one of `paths` holds the passage, exactly once."""
    return sum(_control.passage(text_lines(p) or [], heading) is not None
               for p in paths) == 1


def changed_passages(headings, old, new):
    """Protected passages that differ, or cannot be compared: [(heading, why)]."""
    before, after = text_lines(old), text_lines(new)
    if before is None or after is None:
        return [(h, "the text cannot be read, so it cannot be compared")
                for h in headings]
    out = []
    for heading in headings:
        a, b = (_control.passage(lines, heading) for lines in (before, after))
        if a is None:
            out.append((heading, NOT_FOUND))
        elif a != b:
            out.append((heading, "changed" if b is not None else "gone"))
    return out


def save(root, args):
    if read_pending(root):
        raise Refused("an interrupted command comes first: `cowork.py resume`")
    slug = slug_of(root, args.slug)
    source = Path(args.path).expanduser()
    if not source.is_absolute() and (root / source).is_file():
        source = root / source
    if not source.is_file():
        raise Refused(f"{args.path}: no such file")
    control = root / _control.document_file(root, slug)
    drafts = draft_files(root, slug)
    if args.control:
        target = control
    elif args.save_as:
        target = root / DRAFTS / slug / label(args.save_as, "file name")
    elif len(drafts) == 1:
        target = drafts[0]
    else:
        raise Refused("say which file with --as; the draft folder holds "
                      f"{len(drafts)}")
    if target.exists():
        found = version(target)
        if not args.over:
            raise Refused(f"{relative(root, target)} exists. Read it, then give "
                          f"--over with the version you read")
        if args.over != found:
            raise Refused(f"{relative(root, target)} is now version {found}, not "
                          f"the {args.over} you read. Someone changed it since. "
                          f"Nothing was written. Read it again and put your "
                          f"changes into that")
        not_open(target)
        headings = [] if args.control else _control.protected(root, slug)
        allowed = {_control.plain_heading(h) for h in args.allow_change}
        touched = [(h, why) for h, why in
                   (changed_passages(headings, target, source) if headings else [])
                   if _control.plain_heading(h) not in allowed]
        # With several draft files a passage is in one of them only.
        touched = [(h, why) for h, why in touched if not (
            why == NOT_FOUND and in_one_file(h, [d for d in drafts if d != target]))]
        if touched:
            print("Protected passages would change. Nothing was written:")
            for heading, why in touched:
                print(f"  {heading}: {why}")
            print("Only if the user names the passage: --allow-change \"HEADING\"")
            return FOUND
    elif args.over:
        raise Refused(f"{relative(root, target)} is gone, though you read it. "
                      f"Nothing was written. Ask the user")
    else:
        _paths.check_filing(root, relative(root, target))
    target.parent.mkdir(parents=True, exist_ok=True)
    copy = target.with_name(f".{uuid.uuid4().hex}.tmp")
    shutil.copyfile(source, copy)
    if args.over and version(target) != args.over:
        copy.unlink()
        raise Refused(f"{relative(root, target)} changed just now. Nothing was "
                      f"written")
    os.replace(copy, target)
    print(f"Saved {relative(root, target)}  version {version(target)}")
    return DONE


# --------------------------------------------------------------------------
# freeze
# --------------------------------------------------------------------------

def freeze(root, args):
    if resumed(root, args):
        return DONE
    slug = slug_of(root, args.slug)
    folder = root / DRAFTS / slug
    drafts = draft_files(root, slug)
    if not drafts:
        raise Refused(f"{DRAFTS}/{slug}/ holds no draft")
    kept = revisions(root, slug)
    last = max(kept, default=0)
    rev = args.rev or f"R{last + 1:02d}"
    number = update_index.revision_number(rev)
    if kept and number != last + 1:
        raise Refused(f"the last kept revision is {kept[last]}, so this one is "
                      f"R{last + 1:02d}, not {rev}. Numbers are never reused or "
                      f"skipped")
    names = [p.relative_to(folder).as_posix() for p in drafts]
    if any(identity(n.split("/")[0]) == "returns" for n in names):
        raise Refused(f"rename the draft's own folder \"returns\": that name is "
                      f"for what comes back on a revision")
    base = f"{REVISIONS}/{slug}/{rev}"
    files = [(p, f"{base}/{n}") for p, n in zip(drafts, names)]
    for _, rel in files:
        check_dest(root, rel)

    if last:
        old = root / REVISIONS / slug / kept[last]
        before = {p.relative_to(old).as_posix(): hashes.sha256(p)
                  for p in files_in(old)
                  if p.relative_to(old).parts[0] != "returns"}
        now = {n: hashes.sha256(p) for p, n in zip(drafts, names)}
        if before == now:
            raise Refused(f"the draft is the same as {kept[last]}. Nothing to "
                          f"freeze")
        print(f"Against {kept[last]}:")
        for name in sorted(before.keys() | now.keys()):
            if before.get(name) != now.get(name):
                word = ("new" if name not in before else
                        "gone" if name not in now else "changed")
                print(f"  {word:<8} {name}")
        control = _control.file_for(root, _control.DOCUMENTS, slug, "document")
        headings = _control.protected(root, slug) if control else []
        for path, name in zip(drafts, names):
            if headings and name in before and before[name] != now[name]:
                for heading, why in changed_passages(headings, old / name, path):
                    print(f"  protected passage {heading!r}: {why} since {kept[last]}")
    else:
        print("The first revision: there is nothing to compare it with.")

    fields = dict(doc=slug, subject=args.note or args.subject or slug, rev=rev,
                  files=[rel for _, rel in files], date=today(),
                  case_id=case_id(root, args.case), note=args.note)
    row = {"kind": "freeze", "fields": fields}
    trial_row(root, row)
    file_away(root, args, stage(root, files), row, "freeze")
    print(f"{slug} {rev} is kept. The draft stays where it is.")
    return DONE


# --------------------------------------------------------------------------
# issue
# --------------------------------------------------------------------------

def issue_folder(root, party, day):
    """A folder of its own for each issue: names repeat between issues."""
    base, n = f"{EXCHANGE}/issued/{party}/{day}", 1
    while (root / (base if n == 1 else f"{base}-{n}")).exists():
        n += 1
    return base if n == 1 else f"{base}-{n}"


def review_folder(root, slug, day):
    base, n = f"{REVISIONS}/{slug}/reviews/{day}", 2
    if not (root / base).exists():
        return base
    while (root / f"{base}/{n}").exists():
        n += 1
    return f"{base}/{n}"


def outgoing(root, args, slug):
    """[(path, project-relative path)] of the requested files, each checked."""
    kept = revisions(root, slug)
    folder = None
    if args.rev:
        number = update_index.revision_number(args.rev)
        if number not in kept:
            raise Refused(f"{slug} has no kept revision {args.rev}")
        folder = root / REVISIONS / slug / args.rev
        if number != max(kept):
            print(f"Note: {args.rev} is not the latest revision; "
                  f"{kept[max(kept)]} is.")
    elif args.purpose == "formal" and kept:
        raise Refused(f"{slug} has kept revisions, so a formal issue is made from "
                      f"one: add --rev. If the draft is newer than "
                      f"{kept[max(kept)]}, ask the user to freeze it first")
    known = hashes.history(hashes.load(root))
    out, names = [], {}
    for given in args.file:
        path = Path(given)
        if folder and not path.is_absolute() and (folder / path).is_file():
            path = folder / path
        elif not path.is_absolute():
            path = root / path
        if path.is_dir():
            raise Refused(f"{given} is a folder. Name each file: a folder may "
                          f"hold more than was asked for")
        if path.is_symlink() or not path.is_file():
            raise Refused(f"{given}: no such file")
        rel = relative(root, path)
        zone = rel.split("/", 1)[0] if rel else ""
        if zone not in (WORKING, *FROZEN_ZONES) \
                or rel.startswith(f"{WORKING}/_extracted/"):
            raise Refused(f"{given} cannot go out from there. What goes out is a "
                          f"draft or a filed file of this project")
        if folder and not rel.startswith(f"{REVISIONS}/{slug}/{args.rev}/"):
            raise Refused(f"{rel} is not part of {slug} {args.rev}. Freeze it "
                          f"with the revision, or issue without --rev")
        if zone in FROZEN_ZONES:
            entry = known.get(hashes.key(rel))
            if entry is None or entry["rival"] or hashes.sha256(path) not in (
                    entry["first"], entry["accepted"]):
                raise Refused(f"{rel} is not as first recorded, or was never "
                              f"recorded. Raise it with the user")
        not_open(path)
        other = names.setdefault(identity(path.name), rel)
        if other != rel or rel in [r for _, r in out]:
            raise Refused(f"{path.name} is asked for twice ({other}, {rel})")
        out.append((path, rel))
    return out


def internal_hits(root, items):
    """Refusals for files on the internal-only list, by name or by content.

    items: [(name, project path, data, Content)].
    """
    patterns, unread = _control.internal_only(root)
    listed = {}
    if patterns:
        for folder, dirs, files in os.walk(root):
            top = Path(folder) == root
            dirs[:] = [d for d in dirs if not d.startswith(".")
                       and not (top and d in (TEMP, TOOLS))]
            for fn in files:
                path = Path(folder) / fn
                rel = path.relative_to(root).as_posix()
                if not junk(fn) and _control.is_internal(fn, rel, patterns):
                    listed[hashes.sha256(path)] = rel
    out = []
    for name, rel, data, content in items:
        for inner, where, body in [(name, rel, data)] + [
                (m.rsplit("/", 1)[-1], f"{rel}: {m}", d) for m, d in content.members]:
            pattern = _control.is_internal(inner, where, patterns)
            if pattern:
                out.append(f"{where} is internal only ({pattern})")
            elif body and sha(body) in listed:
                out.append(f"{where} has the content of {listed[sha(body)]}, "
                           f"which is internal only")
    return out, unread


def approval(args, slug, party, items, unread, history):
    """The code for exactly this release."""
    wanted = {k: v for k, v in request_of(args).items()
              if k not in ("approve", "file", "slug", "to")}
    facts = [wanted, slug, party, [(rel, sha(data)) for _, rel, data, _ in items],
             unread, history, today()]
    return sha(json.dumps(facts, sort_keys=True, default=str).encode())[:12]


def issue(root, args):
    if resumed(root, args):
        return DONE
    slug = Path(_control.document_file(root, slug_of(root, args.slug))).stem
    party = party_label(root, args.to)
    formal = args.purpose == "formal"
    if args.allow and not args.note:
        raise Refused("--allow needs --note: what the user ruled, and why")
    if args.answers and not formal:
        raise Refused("only a formal issue answers a letter in the log")
    wanted = outgoing(root, args, slug)
    base = (issue_folder(root, party, today()) if formal
            else review_folder(root, slug, today()))
    files = [(path, f"{base}/{path.name}") for path, _ in wanted]
    for _, rel in files:
        check_dest(root, rel)

    # When it is for real, what is checked is the very copy that will go out.
    records = stage(root, files) if args.approve else None
    items = []
    for n, (path, rel) in enumerate(wanted):
        data = (root / records[n]["staged"] if records else path).read_bytes()
        items.append((path.name, rel, data, _leaks.inspect(path.name, data)))
        if records and sha(data) != records[n]["sha256"]:
            raise Refused(f"{rel} changed while it was being copied")
    contents = [content for *_, content in items]

    internal, unlisted = internal_hits(root, items)
    if internal:
        raise Refused("this does not go out:\n  " + "\n  ".join(internal))
    hits, notes = leak_report(root, slug, contents)
    allowed = {identity(t) for t in args.allow}
    blocking = [h for h in hits if identity(h[0]) not in allowed]
    unread = [u for c in contents for u in c.unread]

    rows = log.load(root)
    series = [v for v in log.state(rows).values()
              if v["kind"] in ("issue", "review")
              and identity(v["doc"]) == identity(slug)
              and identity(v["party"]) == identity(party)]
    history = [[v["id"], v["status"]] for v in series]
    code = approval(args, slug, party, items, unread, history)

    title = args.subject or document_title(root, slug)
    note = "; ".join(filter(None, [
        args.note,
        "leak check, allowed by the user: " + ", ".join(args.allow) if args.allow else "",
        "not inspected: " + ", ".join(unread) if unread else ""]))
    fields = dict(doc=slug, subject=title, party=party, rev=args.rev or "",
                  files=[rel for _, rel in files], date=today(),
                  case_id=case_id(root, args.case), thread=args.thread,
                  type=args.type, ref=args.ref, action=args.action, due=args.due,
                  answers=args.answers, note=note)
    row = {"kind": "issue" if formal else "review", "fields": fields}
    trial_row(root, row)

    if args.approve == code and not blocking:
        file_away(root, args, records, row, "issue")
        print(f"{slug} is issued to {party}: handed over for the user to send. If it never goes: "
              f"`cowork.py not-sent`." if formal else
              f"{slug} is released for review to {party}. The issued revision is "
              f"unchanged.")
        return DONE

    if args.approve:
        print("NOTHING WENT OUT. The approval does not fit what would go out now: "
              "a file, the recipient, the purpose, a remark or the log has "
              "changed since, or it has gone out already. This is a new "
              "request:\n")
    print(f"{'FORMAL ISSUE' if formal else 'RELEASE FOR REVIEW'} of {slug}"
          f"{' ' + args.rev if args.rev else ' (draft, no kept revision)'}: {title}")
    new = party not in subfolders(root / EXCHANGE / "received") \
        and party not in subfolders(root / EXCHANGE / "issued")
    print(f"To: {party}" + ("  (first time in this project)" if new else ""))
    print("Exactly these files:")
    for name, rel, data, _ in items:
        print(f"  {name}  {len(data)} bytes  sha256 {sha(data)[:16]}  from {rel}")
    folders = {path.parent for path, _ in wanted}
    chosen = {path.resolve() for path, _ in wanted}
    for path in sorted(p for f in folders for p in f.iterdir()):
        if path.is_file() and not junk(path.name) and path.resolve() not in chosen:
            print(f"  not included: {relative(root, path)}")
    current = [v for v in series if v["kind"] == "issue" and v["status"] == "current"
               and identity(v["case_id"]) == identity(fields["case_id"])]
    if formal:
        print(f"Replaces: {current[-1]['date']} {current[-1]['rev']} (row "
              f"{current[-1]['id']})" if current else "Replaces: nothing; the first issue")
    print("Other jobs' terms:")
    print_leaks(blocking, notes, contents)
    for term, where in hits:
        if identity(term) in allowed:
            print(f"  allowed by the user: {term!r} in {where}")
    for item in unlisted:
        print(f"Under \"Internal only\", this names no file and was not applied: {item}")
    for need in _control.open_requirements(root, slug):
        print(f"Requirement still open: {need}")
    if blocking:
        print("\nStopped until the user rules. Take the term out of the draft, or, "
              "if the user allows it here: --allow \"TERM\" --note \"their reason\".")
        return FOUND
    print(f"\nNothing has gone out. Show the user this list. If they agree, run "
          f"the same command with --approve {code}")
    return SHOWN


def document_title(root, slug):
    first = _control.read(root, f"{_control.DOCUMENTS}/{slug}.md").split("\n", 1)[0]
    return first.lstrip("# ").split(" — ")[0].strip() or slug


# --------------------------------------------------------------------------
# corrections and interrupted work
# --------------------------------------------------------------------------

def not_sent(root, args):
    if read_pending(root):
        raise Refused("an interrupted command comes first: `cowork.py resume`")
    if not args.source.strip():
        raise Refused("--source must say who told you, and when")
    views = log.state(log.load(root))
    found = [v for rid, v in views.items() if rid.startswith(args.row)]
    if len(found) != 1:
        raise Refused(f"{args.row} fits {len(found)} rows. Find the issue with "
                      f"`log.py query --kind issue`")
    target = found[0]
    if target["kind"] != "issue":
        raise Refused(f"{target['id']} is a {target['event']} row, not an issue")
    again = target["status"] == "not sent"
    log.not_sent(root, target["id"], args.source)
    print(("Already corrected: " if again else "Corrected: ")
          + f"{target['doc']} {target['rev']} of {target['date']} to "
            f"{target['party']} was not sent. The row and the files stay.")
    current = [v for v in log.state(log.load(root)).values()
               if v["kind"] == "issue" and v["status"] == "current"
               and log.series(v) == log.series(target)]
    print(f"Current now: {current[-1]['rev']} of {current[-1]['date']}, row "
          f"{current[-1]['id']}" if current else "Current now: none")
    refresh(root)
    return DONE


def resume(root, args):
    plan = read_pending(root)
    if plan is None:
        print("Nothing is pending.")
        return DONE
    print(f"Finishing the {plan['command']} started {plan['started']}.")
    finish(root, plan)
    return DONE


def abandon(root, args):
    plan = read_pending(root)
    if plan is None:
        print("Nothing is pending.")
        return DONE
    known = hashes.history(hashes.load(root))
    if logged(root, plan) or any(hashes.key(r["path"]) in known for r in plan["files"]):
        raise Refused("its files are already recorded as frozen, so it can only be "
                      "finished: `cowork.py resume`")
    for record in plan["files"]:
        path = root / record["path"]
        if record["staged"] and path.is_file() \
                and hashes.sha256(path) == record["sha256"]:
            target = free_path(root / TO_DELETE / f"abandoned-{plan['id']}" / path.name)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.rename(path, target)
            print(f"Moved {record['path']} to {relative(root, target)}")
    # An empty revision folder would claim its number.
    for folder in sorted({(root / r["path"]).parent for r in plan["files"]
                          if r["staged"]}, key=lambda p: -len(p.parts)):
        while folder.is_dir() and not any(folder.iterdir()) \
                and len(folder.relative_to(root).parts) > 2:
            folder.rmdir()
            folder = folder.parent
    retire_marker(root, plan)
    print(f"The {plan['command']} was given up. Nothing was recorded.")
    refresh(root)
    return DONE


# --------------------------------------------------------------------------
# command line
# --------------------------------------------------------------------------

def parser():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", help="project folder (default: this one)")
    sub = ap.add_subparsers(dest="command", required=True)

    def row_options(p):
        for name, text in (("--case", "case ID, from 00_AI_context/cases/"),
                           ("--thread", "topic or negotiation"),
                           ("--type", "letter, drawing, quotation, report, ..."),
                           ("--ref", "the document's own number or label"),
                           ("--due", "date an open action is due, YYYY-MM-DD"),
                           ("--answers", "row ID this answers"),
                           ("--note", "remark for the log")):
            p.add_argument(name, default="", help=text)
        p.add_argument("--action", default="", choices=["", "open", "closed"],
                       help="open: a reply is owed")

    p = sub.add_parser("ingest", help="file what arrived, as one receipt")
    p.set_defaults(run=ingest)
    p.add_argument("path", nargs="+", help="files or whole folders")
    p.add_argument("--party", default="", help="who sent it")
    p.add_argument("--subject", default="", help="what it is about")
    p.add_argument("--doc", default="", help="stable name of the document, to "
                   "link its versions (default: the subject)")
    to = p.add_mutually_exclusive_group()
    to.add_argument("--contract", action="store_true",
                    help="an executed contract document: 10_contract/")
    to.add_argument("--basis", action="store_true",
                    help="nobody in the project sent it: 20_basis/, no log row")
    to.add_argument("--return-on", nargs=2, metavar=("SLUG", "Rnn"),
                    help="it came back on this revision of ours")
    to.add_argument("--already-sent", default="", metavar="DATE",
                    help="our document, sent on DATE, before this project had it")
    p.add_argument("--folder", default="", help="sub-folder, if names repeat")
    p.add_argument("--received", default="", metavar="DATE",
                   help="date it arrived; leave out if not known")
    p.add_argument("--document-date", default="", metavar="DATE",
                   help="date on the document; never the date received")
    p.add_argument("--rev", default="", help="the sender's own revision")
    p.add_argument("--supersedes", default="", help="row ID it replaces")
    p.add_argument("--backfilled", action="store_true",
                   help="logged after the event, from the documents")
    p.add_argument("--device", default=update_index.platform.node().split(".")[0],
                   help=argparse.SUPPRESS)
    row_options(p)

    p = sub.add_parser("start", help="start a document, or record a shell or "
                                     "example it now uses")
    p.set_defaults(run=start)
    p.add_argument("slug", help="short stable name, such as pump-report")
    p.add_argument("--title", default="")
    p.add_argument("--shell", help="filed shell to copy the draft from")
    p.add_argument("--example", action="append", default=[],
                   help="filed example followed for its form; may repeat")
    p.add_argument("--as", dest="save_as", help="file name of the draft")

    p = sub.add_parser("show", help="versions, protected passages, releases, leaks")
    p.set_defaults(run=show)
    p.add_argument("slug")

    p = sub.add_parser("save", help="write a draft, if it is still what you read")
    p.set_defaults(run=save)
    p.add_argument("slug")
    p.add_argument("path", help="the new content, for example in 90_temp/")
    p.add_argument("--over", default="", metavar="VERSION",
                   help="the version you read, from `show`")
    p.add_argument("--as", dest="save_as", help="which file of the draft")
    p.add_argument("--control", action="store_true", help="the control file instead")
    p.add_argument("--allow-change", action="append", default=[], metavar="HEADING",
                   help="a protected passage the user told you to change")

    p = sub.add_parser("freeze", help="keep the draft as a revision; only when "
                                      "the user says so")
    p.set_defaults(run=freeze)
    p.add_argument("slug")
    p.add_argument("--rev", default="", help="default: the next number")
    p.add_argument("--note", default="", help="what changed")
    p.add_argument("--subject", default="")
    p.add_argument("--case", default="")

    p = sub.add_parser("issue", help="show, then record, what goes to a party")
    p.set_defaults(run=issue)
    p.add_argument("slug")
    p.add_argument("--to", required=True, help="the recipient")
    p.add_argument("--purpose", required=True, choices=["formal", "review"])
    p.add_argument("--file", required=True, action="append",
                   help="one file that goes out; repeat for each")
    p.add_argument("--rev", default="", help="the kept revision it comes from")
    p.add_argument("--subject", default="")
    p.add_argument("--allow", action="append", default=[], metavar="TERM",
                   help="a found term the user allows in this release")
    p.add_argument("--approve", default="", metavar="CODE",
                   help="the code shown with the list the user agreed to")
    row_options(p)

    p = sub.add_parser("not-sent", help="correct an issue that never went")
    p.set_defaults(run=not_sent)
    p.add_argument("row", help="log row ID, or enough of its start")
    p.add_argument("--source", required=True, help="who said so, and when")

    sub.add_parser("resume", help="finish an interrupted command"
                   ).set_defaults(run=resume)
    sub.add_parser("abandon", help="give up an interrupted command"
                   ).set_defaults(run=abandon)
    return ap


def main(argv=None):
    args = parser().parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        # A Windows console may not have every character of a file name.
        sys.stdout.reconfigure(errors="replace")
    try:
        root = _layout.find_root(args.root or __file__)
        if args.command != "show":
            ready(root)
        return args.run(root, args)
    except (_layout.StartupError, _paths.PathTooLong, ValueError, KeyError,
            OSError) as error:
        print(f"REFUSED: {error}", file=sys.stderr)
        if "root" in locals() and (root / PENDING).exists():
            print("Work is pending: `cowork.py resume` finishes it.", file=sys.stderr)
        return REFUSED


if __name__ == "__main__":
    sys.exit(main())
