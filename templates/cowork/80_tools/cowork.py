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
first hashes and the log row are recorded, the views, text layer and index are
rebuilt, and only then is the marker taken away. A failure before the marker
leaves the frozen folders untouched. After it, the scan says PENDING and no
other command runs. The log row and its ID are fixed in the marker, so `resume`,
or the same command again, never makes a second revision, release or row.

`resume` first makes every check again, as long as the row is not written. `abandon`
gives work up only while nothing is on record, neither a first hash nor the row,
and only if all it had put in place is there unchanged: that goes to _to_delete/.
In any other state both stop, say what they found and move nothing. README.md,
"If a command was interrupted", says what the user can do then.

Issuing
-------
`issue` without --approve does nothing but show what would go out, with a code.
The code stands for exactly that: every line shown, the content of the files, the
request, today's date and what is already in the log. Show the user the list. Once
they agree, run the same command with --approve CODE. If anything differs by
then, the code no longer fits, nothing goes out, and the new list is shown.
"""

import argparse
import hashlib
import itertools
import json
import os
import re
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
from _names import (PENDING, SKIP_FILES, document_names, existing,  # noqa: E402
                    identity, party_names, record_copies)

DONE, FOUND, REFUSED, SHOWN = 0, 1, 2, 3
DRAFTS = f"{WORKING}/drafts"
# Left behind by the system or by Office. Never part of what was sent.
JUNK_PREFIXES = ("~$", "~WRL", ".~lock.", "._")
# Left behind by these tools if they are stopped while they write.
OWN_TEMP = re.compile(r"\.[0-9a-f]{32}\.tmp")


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
    return name in SKIP_FILES or name.startswith(JUNK_PREFIXES) \
        or bool(OWN_TEMP.fullmatch(name))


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
    return existing(name, {found for _, found in party_names(root)}) or name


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
    return existing(name, {found for _, found in document_names(root)}) or name


def own_name(folder, name):
    """`name` as the disk spells it in `folder`, or as given if it is new."""
    names = os.listdir(folder) if os.path.isdir(folder) else []
    return name if name in names else existing(name, names) or name


def relative(root, path):
    """The project-relative path of `path`, or None if it is outside.

    Every path goes through here before anything is decided on it. macOS and
    Windows open 50_working/Drafts/A.md as drafts/a.md; the result has the one
    spelling that is on disk, and that of _layout for the project's own folders.
    """
    path = Path(path).resolve()  # there is no link in the project: check_startup
    top = next((p for p in (path, *path.parents)
                if p.exists() and os.path.samefile(p, root)), None)
    if top is None:
        return None
    rel = Path()
    for part in path.relative_to(top).parts:
        rel /= own_name(root / rel, part)
    rel = rel.as_posix()
    for own in (DRAFTS, f"{WORKING}/_extracted", f"{EXCHANGE}/received",
                f"{EXCHANGE}/issued", *FROZEN_ZONES, WORKING, CONTEXT, TOOLS, INBOX):
        if identity(rel + "/").startswith(identity(own) + "/") and (
                root / own).exists() and os.path.samefile(root / own,
                                                          root / rel[:len(own)]):
            return own + rel[len(own):]
    return rel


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


def recorded_under(root, folder):
    """First-hash lines of files under `folder`, also of files now gone."""
    start = hashes.key(folder) + "/"
    return [line for line in hashes.load(root) if line["kind"] == "first"
            and identity(line["path"]).startswith(identity(start))]


def last_number(root, slug):
    """The highest revision number ever used, also by one that was abandoned."""
    used = [line["path"].split("/")[2]
            for line in recorded_under(root, f"{REVISIONS}/{slug}")]
    return max([*revisions(root, slug), *(
        update_index.revision_number(d) for d in used
        if update_index.REVISION_DIR.match(d))], default=0)


def ready(root):
    """The checks before any command writes."""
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
                      f"`cowork.py resume`")
    go_on(root, plan)
    return True


def go_on(root, plan):
    """Finish a pending plan, for `resume` and for the same command again."""
    if plan.get("abandoning"):
        raise Refused(f"the {plan['command']} started {plan['started']} is being "
                      f"given up. Only `cowork.py abandon` can complete that")
    print(f"Finishing the {plan['command']} started {plan['started']}.")
    if not on_record(root, plan):
        try:
            verify(root, plan)
        except (ValueError, _paths.PathTooLong) as error:
            raise Refused(f"{error}\nThe interrupted {plan['command']} no longer "
                          f"passes the checks and was not finished") from None
    finish(root, plan)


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
        # Within the project the marker is relative: the folder may be moved.
        records.append({"source": relative(root, source) or str(source),
                        "staged": staged, "path": rel, "sha256": digest})
    return records


def fits(root, row):
    """Refuse a row that the log, as it is now, would not take."""
    rows = log.load(root)
    if row["kind"] == "issue" and log.predecessor(rows, row) != row["supersedes"]:
        raise Refused("another issue of this document has been logged meanwhile")
    clash = log.competing_freezes(log.state(rows + [row]).values())
    if clash:
        raise Refused("; ".join(clash))


def own_folder(plan):
    """The folder this command makes for itself alone, or None."""
    row = plan["row"]
    if row is None or row["kind"] not in ("issue", "freeze", "review"):
        return None
    depth = {"issue": 4, "freeze": 3, "review": 5}[row["kind"]]
    return "/".join(plan["files"][0]["path"].split("/")[:depth])


def by_of(plan):
    """How this operation signs the first hashes it records."""
    return f"{plan['command']} {plan['id']}"


def staged_copy(root, record):
    """The verified copy, if it is still waiting in 90_temp/."""
    copy = root / record["staged"] if record["staged"] else None
    return copy if copy and copy.is_file() \
        and hashes.sha256(copy) == record["sha256"] else None


def content(root, record):
    """The very bytes that go, or have gone, to the record's path."""
    path = staged_copy(root, record) or root / record["path"]
    if not path.is_file():
        path = root / record["source"]
    data = path.read_bytes() if path.is_file() else None
    if data is None or sha(data) != record["sha256"]:
        raise Refused(f"{record['path']}: the file that was to be filed is no "
                      f"longer there unchanged")
    return data


def as_filed(root, known, rel):
    """The hash of a filed file that is there as first recorded, or as the user
    accepted it later. None if it is not."""
    entry, path = known.get(hashes.key(rel)), root / rel
    digest = hashes.sha256(path) if entry and path.is_file() else None
    return digest if entry and not entry["rival"] \
        and digest in (entry["first"], entry["accepted"]) else None


def verify(root, plan):
    """Every check that can refuse the work, against the project as it is now.

    Made before the marker is written, and again when work is taken up later.
    """
    lines = hashes.load(root)
    known = hashes.history(lines)
    for record in plan["files"]:
        rel = record["path"]
        check_dest(root, rel)
        entry = known.get(hashes.key(rel))
        if entry and (entry["first"] != record["sha256"] or entry["rival"]):
            raise Refused(f"{rel} was filed before with other content. That name "
                          f"stays taken, also if the file is gone; use another "
                          f"--folder, or ask the user")
        content(root, record)
        if (root / rel).exists():
            if hashes.sha256(root / rel) != record["sha256"]:
                raise Refused(f"{rel} is there with other content. Nothing was "
                              f"overwritten")
            if staged_copy(root, record):
                raise Refused(f"{rel} is there already, and this command did not "
                              f"put it there")
    for repeat in plan["repeats"]:
        if as_filed(root, known, repeat["path"]) != repeat["sha256"]:
            raise Refused(f"{repeat['path']}, which this receipt refers to, is "
                          f"not there as recorded")
    if plan["command"] == "ingest" and not (plan["row"] and plan["row"]["dir"] == "out"):
        mine = {hashes.key(r["path"]) for r in plan["files"]}
        filed = filed_from(root, plan["row"]["party"] if plan["row"] else "")
        for record in plan["files"]:
            twice = [p for p in filed.get(record["sha256"], ())
                     if hashes.key(p) not in mine]
            if twice:
                raise Refused(f"{record['path']} has been filed meanwhile as "
                              f"{twice[0]}")
    folder = own_folder(plan)
    if folder:
        mine = {hashes.key(r["path"]) for r in plan["files"]}
        there = [p.relative_to(root).as_posix() for p in files_in(root / folder)] \
            if (root / folder).is_dir() else []
        there += [line["path"] for line in lines if line.get("by") != by_of(plan)
                  and hashes.key(line["path"]).startswith(hashes.key(folder) + "/")]
        extra = sorted({p for p in there if hashes.key(p) not in mine})
        if extra:
            raise Refused(f"{folder} holds more than this command put there: "
                          + ", ".join(extra))
    row = plan["row"]
    if row is None:
        return
    fits(root, row)
    if row["case_id"]:
        case_id(root, row["case_id"])
    if row["kind"] == "freeze":
        others = [d for n, d in revisions(root, row["doc"]).items()
                  if n >= update_index.revision_number(row["rev"]) and d != row["rev"]]
        if others:
            raise Refused(f"{row['doc']} has gained {', '.join(others)} meanwhile")
    if plan["command"] == "issue":
        args = argparse.Namespace(**plan["request"])
        view = release(root, args, plan["day"], plan["sources"],
                       [content(root, r) for r in plan["files"]])
        if view["blocking"] or view["code"] != args.approve:
            raise Refused("this is no longer what the user approved. It would now "
                          "read:\n" + "\n".join(view["lines"]))
    elif row["kind"] == "issue":
        check_past_issue(root, plan, row)


def file_away(root, args, records, row, *, repeats=(), sources=(), day=""):
    """Check, mark the work as pending, then do it."""
    plan = {"id": uuid.uuid4().hex[:12], "command": args.command,
            "started": datetime.now(timezone.utc).isoformat(), "day": day,
            "request": request_of(args), "files": records,
            "repeats": list(repeats), "sources": list(sources), "row": row}
    verify(root, plan)
    if (root / PENDING).exists():
        raise Refused("another command has just begun: `cowork.py resume`")
    mark(root, plan)
    finish(root, plan)


def mark(root, plan):
    update_index.write_atomic(str(root / PENDING), json.dumps(
        plan, indent=1, ensure_ascii=False) + "\n")


def place(root, record):
    """Move one verified file to its frozen path. Safe to repeat."""
    dest = root / record["path"]
    if dest.exists():
        if hashes.sha256(dest) != record["sha256"]:
            raise Refused(f"{record['path']} is there with other content. "
                          f"Nothing was overwritten")
        return
    copy = staged_copy(root, record)
    if copy is None:
        data = content(root, record)
        copy = root / record["staged"]
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(data)
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.rename(copy, dest)


def own_row(root, plan):
    return plan["row"] and next((r for r in log.load(root)
                                 if r["id"] == plan["row"]["id"]), None)


def signed(root, plan):
    """The paths whose first hash this very operation recorded."""
    return [line["path"] for line in hashes.load(root) if line.get("by") == by_of(plan)]


def on_record(root, plan):
    """True if only the views, the inbox and the index are left to do; False if
    there is more to write.

    Once a first hash or the row is written, every file must be there with its
    hash, or be ruled on by the user, and so must every file filed before. If
    not, that is named, and nothing is touched.
    """
    known, wrong = hashes.history(hashes.load(root)), []
    row, hashed = own_row(root, plan), plan["row"] is None and all(
        hashes.key(r["path"]) in known for r in plan["files"])
    if not row and (not (hashed or signed(root, plan))
                    or any(staged_copy(root, r) for r in plan["files"])):
        return False
    for record in plan["files"]:
        path, entry = root / record["path"], known.get(hashes.key(record["path"]))
        digest = hashes.sha256(path) if path.is_file() else None
        ruled = entry and entry["accepted"] != entry["first"] \
            and entry["accepted"] == digest
        if digest != record["sha256"] and not ruled:
            wrong.append(f"{record['path']} is "
                         + ("there with other content" if digest else "missing"))
        elif entry and (entry["first"] != record["sha256"] or entry["rival"]):
            wrong.append(f"{record['path']} was first recorded with other content")
    for path in (r["path"] for r in plan["repeats"]):
        entry = known.get(hashes.key(path))
        if not as_filed(root, known, path) and not (
                entry and entry["accepted"] is None and not (root / path).exists()):
            wrong.append(f"{path} is not there as filed before, or its first hash "
                         f"is missing")
    if row and row != plan["row"]:
        wrong.append(f"log row {row['id']} is not the one this command wrote")
    if wrong:
        raise Refused(f"the {plan['command']} is on record, but:\n  "
                      + "\n  ".join(wrong) + "\nNothing was touched. Wait for the "
                      "sync, or restore it from its version history")
    return bool(row) or hashed


def finish(root, plan):
    """Do whatever of the plan is not done yet, and take the marker away last."""
    row, first = plan["row"], {r["path"]: r["sha256"] for r in plan["files"]}
    if not on_record(root, plan):
        for record in plan["files"]:
            place(root, record)
        hashes.record_first(root, first, by_of(plan))
        if row:
            log.append(root, log.load(root), row)
        if not on_record(root, plan):
            raise Refused("the files are not on record as they should be")
    known = hashes.history(hashes.load(root))
    hashes.record_first(root, {p: d for p, d in first.items()
                               if hashes.key(p) not in known}, by_of(plan))
    if row:
        tidy(root)
        log.render(root)
    clear_inbox(root, plan)
    print(f"Filed {len(plan['files'])} file(s):")
    for record in plan["files"]:
        print(f"  {record['path']}")
    for repeat in plan["repeats"]:
        print(f"  filed before: {repeat['path']}")
    if row:
        print(f"Log row {row['id']} ({row['event']}).")
    refresh(root)
    retire_marker(root, plan)


def tidy(root):
    """Move half-written copies of LOG.md out of the frozen folders."""
    for zone in (EXCHANGE, REVISIONS):
        for path in (root / zone).glob(".*.tmp"):
            if OWN_TEMP.fullmatch(path.name):
                os.replace(path, root / TEMP / path.name[1:])


def free_path(path):
    n, out = 1, path
    while out.exists():
        n += 1
        out = path.with_name(f"{path.stem}-{n}{path.suffix}")
    return out


def retire(root, path, target):
    """Move a file to a free name under _to_delete/. The user empties it."""
    target = free_path(root / TO_DELETE / target)
    target.parent.mkdir(parents=True, exist_ok=True)
    os.rename(path, target)
    return relative(root, target)


def clear_inbox(root, plan):
    """Move filed originals from _inbox/ to _to_delete/."""
    for record in [*plan["files"], *plan["repeats"]]:
        source = root / record["source"]
        rel = relative(root, source)
        if rel and rel.startswith(INBOX + "/") and source.is_file():
            filed = root / record["path"]
            if hashes.sha256(source) != record["sha256"] or not filed.is_file() \
                    or hashes.sha256(filed) != record["sha256"]:
                print(f"Left in place, not the same as the filed copy: {rel}")
                continue
            retire(root, source, f"filed/{rel[len(INBOX) + 1:]}")


def retire_marker(root, plan):
    folder = root / TEMP / "finished"
    folder.mkdir(parents=True, exist_ok=True)
    os.replace(root / PENDING, folder / f"{plan['id']}.json")


def refresh(root, saved=""):
    """Text layer and index; after a save, whose file is not extracted, the index."""
    sys.stdout.flush()
    for tool in ("extract_text.py", "update_index.py")[bool(saved):]:
        done = subprocess.run([sys.executable, str(root / TOOLS / tool), str(root),
                               "--within-command", *["--saved", saved] * bool(saved)])
        if done.returncode:
            raise Refused(f"what was asked is done and recorded, but {tool} failed, "
                          f"so the text layer or the index is behind")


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
        path = path.parent / own_name(path.parent, path.name)
        if path.is_dir():
            found = files_in(path)
            if not found:
                raise Refused(f"{name} holds no files")
            out += [(p, f"{path.name}/{p.relative_to(path).as_posix()}") for p in found]
        else:
            out.append((path, path.name))
    seen = set()
    for path, _ in out:
        if path.resolve() in seen:
            raise Refused(f"{path.name} is given twice, alone and in its folder. "
                          f"Name each file once")
        seen.add(path.resolve())
    return out


def filed_from(root, party):
    """{sha256: [paths]} of what the log has from `party`, or of 20_basis/ if
    there is no party. Only files that are there as recorded."""
    known, out = hashes.history(hashes.load(root)), {}
    keys = {hashes.key(p) for view in log.state(log.load(root)).values()
            if view["dir"] == "in" and identity(view["party"]) == identity(party)
            for p in log.paths(view)} if party else \
        {k for k in known if k.startswith(BASIS + "/")}
    for rel in (known[k]["path"] for k in sorted(keys & known.keys())):
        digest = as_filed(root, known, rel)
        if digest:
            out.setdefault(digest, []).append(rel)
    return out


def split_repeats(root, party, base, found):
    """(new files, repeats): what arrived again is not copied a second time. The
    row names the first filing under `also`, with the name it has now."""
    filed, new, repeats = filed_from(root, party), [], []
    for source, rel in found:
        digest = hashes.sha256(source)
        if digest not in filed:
            new.append((source, f"{base}/{rel}"))
            continue
        # Of equal files, the one whose name and folders agree most, from the end.
        ends = {p: [identity(x).split("/")[::-1] for x in (p, rel)] for p in filed[digest]}
        repeats.append({"source": relative(root, source) or str(source),
                        "sha256": digest, "as": rel, "path": max(
                            ends, key=lambda p: len(list(itertools.takewhile(
                                lambda pair: pair[0] == pair[1], zip(*ends[p])))))})
    if repeats and not new and base.startswith(CONTRACT + "/") and not any(
            r["path"].startswith(CONTRACT + "/") for r in repeats):
        raise Refused(f"it is all filed already, as {repeats[0]['path']}, so nothing "
                      f"would go to {CONTRACT}/. Record this arrival without "
                      f"--contract, or ask the user")
    return new, repeats


def check_past_issue(root, plan, row):
    """Refuse an earlier issue that would be shown as the current one, and one
    that holds an internal-only file, unless the user confirmed that it went."""
    if row["date"] > today():
        raise Refused(f"--already-sent {row['date']} is in the future")
    newer = [v for v in log.state(log.load(root)).values()
             if v["kind"] == "issue" and v["status"] != "not sent"
             and log.series(v) == log.series(row) and v["date"] > row["date"]]
    if newer:
        raise Refused(f"{row['doc']} has a later issue in the log "
                      f"({newer[0]['date']}). Filed now, this older one would be "
                      f"shown as current. Ask the user")
    if plan["request"]["internal_went_out"]:
        return
    datas = [content(root, r) for r in plan["files"]]
    internal, _ = internal_hits(root, [
        (r["path"], d, _leaks.inspect(r["path"].rsplit("/", 1)[-1], d))
        for r, d in zip(plan["files"], datas)])
    if internal:
        raise Refused("this is on the internal-only list:\n  " + "\n  ".join(internal)
                      + "\nAsk the user whether it really went out. If so, record "
                        "it with --internal-went-out")


def ingest(root, args):
    if resumed(root, args):
        return DONE
    kind, fields, slug = "receipt", {}, ""
    if args.received > today():
        raise Refused(f"--received {args.received} is in the future")
    if args.internal_went_out and not args.already_sent:
        raise Refused("--internal-went-out belongs to --already-sent")
    if args.basis:
        if args.party or args.subject or args.received or args.case:
            raise Refused(f"{BASIS}/ is for material no party sent, and gets no "
                          f"log row. A file from a party goes under received/, "
                          f"whatever it is used for")
        party, base, kind = "", BASIS, ""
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
    for part in filter(None, (args.folder or "").split("/")):
        base += "/" + label(part, "folder name")

    found = sources(root, args.path)
    for source, _ in found:
        here = relative(root, source)
        if here and here.split("/", 1)[0] in (CONTEXT, TOOLS):
            raise Refused(f"{here} belongs to the project's own records")
    new, repeats = ([(p, f"{base}/{rel}") for p, rel in found], []) \
        if kind == "issue" else split_repeats(root, party, base, found)
    new = [(p, relative(root, root / rel)) for p, rel in new]
    for source, rel in new:
        here = relative(root, source)
        if here and here.split("/", 1)[0] in FROZEN_ZONES and here != rel:
            raise Refused(f"{here} is already in a frozen folder and would be "
                          f"filed twice, as {rel}. Link it in the context files "
                          f"instead; if it was put there by mistake, ask the user")
        check_dest(root, rel)
        reason = update_index.conflict_reason(source.name, args.device)
        if reason:
            print(f"Note: {source.name}: {reason}. Check that it is the right one.")
    if not kind and not new:
        raise Refused(f"it is all filed already, as {repeats[0]['path']}")

    row = None
    if kind:
        note = [args.note, "the user confirms that an internal-only file went out"
                if args.internal_went_out else ""]
        fields.update(
            party=party, subject=args.subject, doc=slug or args.doc or args.subject,
            files=[rel for _, rel in new],
            also=[{k: r[k] for k in ("path", "sha256", "as")} for r in repeats],
            case_id=case_id(root, args.case),
            thread=args.thread, type=args.type, ref=args.ref,
            note="; ".join(filter(None, note)),
            document_date=args.document_date, action=args.action, due=args.due,
            answers=args.answers, supersedes=args.supersedes,
            backfilled=args.backfilled)
        fields.setdefault("rev", args.rev)
        fields["date" if kind == "issue" else "received_date"] = \
            args.already_sent or args.received
        row = log.prepare(root, kind, **fields)
    file_away(root, args, stage(root, new), row, repeats=repeats)
    if row and kind != "issue" and not args.received:
        print("The date received is not known and is left blank.")
    print(f"Next: describe it in {_control.DATASETS}/, one file for the set.")
    return DONE


# --------------------------------------------------------------------------
# drafts: start, show, save
# --------------------------------------------------------------------------

def leak_report(root, contents):
    """(hits, notes, what was looked for) for [(Content, slugs)]: each file is held
    against the shells and examples of every document it belongs to."""
    hits, notes, listed, checked, sources = [], [], {}, {}, {}
    for path in sorted((root / _control.DATASETS).glob("*.md")):
        rel = f"{_control.DATASETS}/{path.name}"
        if path.name != "_TEMPLATE.md" and _control.says_terms(root, rel):
            listed[rel] = _control.terms(root, rel)
    for content, slugs in contents:
        used = dict.fromkeys(d for slug in slugs
                             for d in _control.context_files(root, slug))
        wanted = dict.fromkeys(t for d in used for t in _control.terms(root, d))
        checked.update(wanted)
        sources.update(used)
        hits += [h for h in _leaks.find(wanted, content) if h not in hits]
        notes += [f"{term!r} in {where}, from {rel}, which this document does "
                  f"not list as used" for rel, terms in listed.items()
                  if rel not in used for term, where in _leaks.find(terms, content)]
    return hits, notes, ", ".join(map(repr, checked)) or "nothing; " + (
        "there is no draft yet" if not contents
        else "the shell or example used has no terms listed" if sources
        else "no shell or example is listed as used")


def leak_lines(hits, notes, checked, contents):
    out = [f"  Checked for: {checked}"]
    out += [f"  FOUND  {term!r} in {where}" for term, where in hits]
    out += [f"  ALSO   {note}" for note in notes]
    out += [f"  NOT INSPECTED  {unread}" for c, _ in contents for unread in c.unread]
    return out + ["  No listed term was found in what could be read."] * (not hits)


def draft_files(root, slug):
    folder = root / relative(root, root / DRAFTS / slug)
    return files_in(folder) if folder.is_dir() else []


def check_draft(root, slug):
    contents = [(_leaks.inspect(p.relative_to(root / DRAFTS / slug).as_posix(),
                                p.read_bytes()), [slug])
                for p in draft_files(root, slug)]
    hits, notes, checked = leak_report(root, contents)
    print("Other jobs' terms in the draft:")
    print("\n".join(leak_lines(hits, notes, checked, contents)))
    return bool(hits)


def context_of(root, rel):
    """The one dataset file that describes a shell or example."""
    found = [f"{_control.DATASETS}/{p.name}"
             for p in sorted((root / _control.DATASETS).glob("*.md"))
             if p.name != "_TEMPLATE.md"
             and identity(f"`{rel}`") in identity(p.read_text(encoding="utf-8"))]
    if len(found) != 1:
        raise Refused(f"{rel} must be named, in backticks, in exactly one file in "
                      f"{_control.DATASETS}/, with its terms to check for; "
                      f"found {len(found)}. Write that first")
    return found[0]


def start(root, args):
    if read_pending(root):
        raise Refused("an interrupted command comes first: `cowork.py resume`")
    slug = slug_of(root, args.slug)
    known = hashes.history(hashes.load(root))
    entries = []
    for role, given in [("shell", args.shell)] * bool(args.shell) \
            + [("example", e) for e in args.example]:
        rel = relative(root, root / given)
        if not rel or not as_filed(root, known, rel):
            raise Refused(f"{given} is not a filed file as first recorded. File "
                          f"a shell or example with `ingest --basis`")
        context = context_of(root, rel)
        _control.terms(root, context)
        entries.append(_control.use_line(rel, role, context))
        if role == "shell":
            shell = rel

    control = root / _control.DOCUMENTS / f"{slug}.md"
    new = not control.exists()
    if new:
        text = _control.read(root, f"{_control.DOCUMENTS}/_TEMPLATE.md")
        text = text.replace("<slug>", slug).replace(
            "<Document title>", args.title or slug)
    else:
        seen = control.read_bytes()
        text = seen.decode("utf-8")
        _control.context_files(root, slug)  # an emptied list is not filled in
    text = _control.with_used(text, relative(root, control),
                              entries or ["- none"] * new)
    drafts, target = draft_files(root, slug), None
    if args.shell:
        target = root / DRAFTS / slug / label(
            args.save_as or slug + Path(shell).suffix, "file name")
        if drafts:
            raise Refused(f"{DRAFTS}/{slug}/ already holds a draft. Nothing was "
                          f"written over it")
        _paths.check_filing(root, relative(root, target))
    hashes.write_checked(control, text.encode("utf-8"), None if new else sha(seen))
    (root / DRAFTS / slug).mkdir(parents=True, exist_ok=True)
    if target:
        hashes.write_checked(target, (root / shell).read_bytes(), None)
        print(f"Draft: {relative(root, target)}, copied from {shell}")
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


def text_lines(path, suffix):
    """The text of a file as heading and paragraph lines, or None."""
    res = extract_text.extract_file(str(path), max_rows=10 ** 9, suffix=suffix)
    if set(res.flags) & {"not-extractable", "not-extracted", "extract-error",
                         "encrypted", "rights-managed-or-encrypted",
                         "not-a-valid-office-file", "not-utf-8"} \
            or any(flag.startswith("unreadable-") for flag in res.flags):
        return None
    return res.body


def passages_of(path, outline, target=None):
    """The passages of a file, read as what it becomes: a file like `target`. The
    name of a scratch file says nothing about its type."""
    suffix = (target or path).suffix.lower()
    lines = text_lines(path, suffix)
    return None if lines is None else _control.passages(
        lines, [h for h, _ in outline], suffix)


def changed_passages(outline, old, new):
    """Protected passages that differ, or cannot be compared: [(heading, why)]."""
    guarded = [h for h, status in outline if status in _control.GUARDED]
    before, after = passages_of(old, outline), passages_of(new, outline, old)
    if before is None or after is None:
        return [(h, "the text cannot be read, so it cannot be compared")
                for h in guarded]
    return [(h, "changed" if h in after else "gone")
            for h in guarded if before.get(h) != after.get(h)]


def times(outline, files, new=None):
    """{heading: how often it is in all these files, and in `new`, together}."""
    found = [new or {}, *(passages_of(path, outline) or {} for path in files)]
    return {h: sum(len(each.get(h, ())) for each in found) for h, _ in outline}


def check_encoding(path, target):
    """Refuse a text file that is not UTF-8: read with replacement characters, a
    change from one special character to another would not be seen."""
    if extract_text.classify(target.suffix.lower()) != "text":
        return
    try:
        path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise Refused(f"{path.name} is not UTF-8 text, so it cannot be compared "
                      f"without loss, and the outline has protected passages. Nothing "
                      f"was written. Have it saved as UTF-8 first") from None


def check_headings(outline, source, target, others):
    """Refuse a draft, as it would be after the save, whose headings are not those
    of its outline: it would not be certain where a protected passage ends."""
    new = passages_of(source, outline, target)
    if new is None:
        raise Refused(f"{source.name} cannot be read as a file like {target.name}, so "
                      f"it cannot be held against the outline, which has protected "
                      f"passages. Nothing was written")
    found = times(outline, others, new)
    wrong = [f"{h}: {status} in the outline, and {found[h]} time(s) a heading in the "
             f"draft" for h, status in outline
             if found[h] != 1 and (found[h] or status != "planned")]
    if wrong:
        wrong += [f"{p.name} cannot be read" for p in others
                  if text_lines(p, p.suffix) is None]
        raise Refused("after this save the draft, all its files together, and its "
                      "outline would not have the same headings, so it is not "
                      "certain where a protected passage ends. Nothing was written:"
                      "\n  " + "\n  ".join(wrong) + "\nEach section of the outline "
                      "must be there once, with exactly that heading. Only a planned "
                      "one may be missing. Correct the new text or the outline")


def allowed_passages(root, slug, given):
    """The outline headings the user named, each exactly as the outline has it."""
    headings = [h for h, _ in _control.outline(root, slug)]
    for heading in given:
        if _control.same_heading(heading) not in headings:
            raise Refused(f"--allow-change {heading!r} is not a heading of the "
                          f"outline. Give it exactly as there, with its number: "
                          + "; ".join(headings))
    return set(map(_control.same_heading, given))


def save(root, args):
    if read_pending(root):
        raise Refused("an interrupted command comes first: `cowork.py resume`")
    slug = slug_of(root, args.slug)
    source = Path(args.path).expanduser()
    if not source.is_absolute() and (root / source).is_file():
        source = root / source
    if not source.is_file():
        raise Refused(f"{args.path}: no such file")
    data = source.read_bytes()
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
    target = root / relative(root, target)
    seen = hashes.sha256(target) if target.exists() else None
    outline = [] if args.control else _control.outline(root, slug)
    guarded = [h for h, status in outline if status in _control.GUARDED]
    if seen:
        if not args.over:
            raise Refused(f"{relative(root, target)} exists. Read it, then give "
                          f"--over with the version you read")
        if args.over != seen[:16]:
            raise Refused(f"{relative(root, target)} is now version {seen[:16]}, "
                          f"not the {args.over} you read. Someone changed it "
                          f"since. Nothing was written. Read it again and put "
                          f"your changes into that")
        not_open(target)
    if guarded:
        for path, like in [(source, target), *zip(drafts, drafts)]:
            check_encoding(path, like)
        check_headings(outline, source, target, [d for d in drafts if d != target])
    if seen:
        allowed = allowed_passages(root, slug, args.allow_change) \
            if args.allow_change else set()
        touched = changed_passages(outline, target, source) if guarded else []
        twice = [h for h, n in times(outline, drafts).items() if n > 1] if guarded else []
        if twice:
            touched = [(h, f"where it ends is not certain: {', '.join(twice)} is a "
                           f"heading more than once in the present draft")
                       for h in guarded]
        touched = [(h, why) for h, why in touched if h not in allowed]
        if touched:
            print("Protected passages would change. Nothing was written:")
            for heading, why in touched:
                print(f"  {heading}: {why}")
            print("A new section must be in the outline first, as planned: until "
                  "then it counts as part of the passage above it. Only if the user "
                  "names the passage: --allow-change \"HEADING\"")
            return FOUND
        if hashes.sha256(source) != sha(data):
            raise Refused(f"{args.path} changed while it was read. Nothing was "
                          f"written")
    elif args.over:
        raise Refused(f"{relative(root, target)} is gone, though you read it. "
                      f"Nothing was written. Ask the user")
    else:
        _paths.check_filing(root, relative(root, target))
    target.parent.mkdir(parents=True, exist_ok=True)
    hashes.write_checked(target, data, seen)
    print(f"Saved {relative(root, target)}  version {version(target)}")
    refresh(root, saved=relative(root, target))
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
    last, used = max(kept, default=0), last_number(root, slug)
    rev = args.rev or f"R{used + 1:02d}"
    number = update_index.revision_number(rev)
    if used and number != used + 1:
        raise Refused(f"the last number used is R{used:02d}, so this one is "
                      f"R{used + 1:02d}, not {rev}. Numbers are never reused or "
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
        outline = _control.outline(root, slug) if control else []
        for path, name in zip(drafts, names):
            if name in before and before[name] != now[name]:
                for heading, why in changed_passages(outline, old / name, path):
                    print(f"  protected passage {heading!r}: {why} since {kept[last]}")
    else:
        print("The first revision: there is nothing to compare it with.")

    fields = dict(doc=slug, subject=args.note or args.subject or slug, rev=rev,
                  files=[rel for _, rel in files], date=today(),
                  case_id=case_id(root, args.case), note=args.note)
    file_away(root, args, stage(root, files), log.prepare(root, "freeze", **fields))
    print(f"{slug} {rev} is kept. The draft stays where it is.")
    return DONE


# --------------------------------------------------------------------------
# issue
# --------------------------------------------------------------------------

def free_folder(root, base, names):
    """The first of `names` under `base` that holds nothing and never did."""
    for name in names:
        folder = f"{base}/{name}"
        if not (root / folder).exists() and not recorded_under(root, folder):
            return folder


def issue_folder(root, party, day):
    """A folder of its own for each issue: names repeat between issues."""
    return free_folder(root, f"{EXCHANGE}/issued/{party}", (
        day if n == 1 else f"{day}-{n}" for n in itertools.count(1)))


def review_folder(root, slug, day):
    """One numbered folder for each release of the day, side by side."""
    return free_folder(root, f"{REVISIONS}/{slug}/reviews/{day}",
                       map(str, itertools.count(1)))


def frozen_as(root, rel):
    """True if a freeze row lists this file of a revision folder."""
    return any(log.file_key(rel) in map(log.file_key, v["files"])
               for v in log.state(log.load(root)).values() if v["kind"] == "freeze")


def owner(root, rel):
    """The document a draft or revision file belongs to, or None."""
    for folder in (DRAFTS, REVISIONS):
        if rel.startswith(folder + "/") and rel.count("/") > folder.count("/") + 1:
            return slug_of(root, rel[len(folder) + 1:].split("/")[0])
    return None


def requested(root, args, slug):
    """The project paths of the files asked for."""
    folder = root / REVISIONS / slug / args.rev if args.rev else None
    out = []
    for given in args.file:
        path = Path(given)
        if folder and not path.is_absolute() and (folder / path).is_file():
            path = folder / path
        elif not path.is_absolute():
            path = root / path
        if path.is_dir():
            raise Refused(f"{given} is a folder. Name each file: a folder may "
                          f"hold more than was asked for")
        if not path.is_file():
            raise Refused(f"{given}: no such file")
        rel = relative(root, path)
        if rel is None:
            raise Refused(f"{given} is outside this project")
        not_open(path)
        out.append(rel)
    return out


def check_outgoing(root, args, slug, rels, digests):
    """Refuse files that may not go out as asked. Returns remarks to show."""
    kept, remarks = revisions(root, slug), []
    if args.rev:
        number = update_index.revision_number(args.rev)
        if number not in kept:
            raise Refused(f"{slug} has no kept revision {args.rev}")
        if number != max(kept):
            remarks.append(f"{args.rev} is not the latest revision; "
                           f"{kept[max(kept)]} is")
    elif args.purpose == "formal" and kept:
        raise Refused(f"{slug} has kept revisions, so a formal issue is made from "
                      f"one: add --rev. If the draft is newer than "
                      f"{kept[max(kept)]}, ask the user to freeze it first")
    known = hashes.history(hashes.load(root))
    names = {}
    for rel, digest in zip(rels, digests):
        parts = rel.split("/")
        if parts[0] not in (WORKING, *FROZEN_ZONES) \
                or rel.startswith(f"{WORKING}/_extracted/"):
            raise Refused(f"{rel} cannot go out from there. What goes out is a "
                          f"draft or a filed file of this project")
        if parts[0] in FROZEN_ZONES:
            entry = known.get(hashes.key(rel))
            if entry is None or entry["rival"] or digest not in (
                    entry["first"], entry["accepted"]):
                raise Refused(f"{rel} is not as first recorded, or was never "
                              f"recorded. Raise it with the user")
        in_revision = parts[0] == REVISIONS and len(parts) > 3 \
            and update_index.REVISION_DIR.match(parts[2]) and parts[3] != "returns"
        if args.rev and not (in_revision and parts[2] == args.rev
                             and identity(parts[1]) == identity(slug)
                             and frozen_as(root, rel)):
            raise Refused(f"{rel} is not one of the files frozen as {slug} "
                          f"{args.rev}. Freeze it with a revision, or issue it "
                          f"without --rev under its own document")
        if in_revision and not frozen_as(root, rel):
            raise Refused(f"{rel} is in a revision folder, but no freeze lists it. "
                          f"Raise it with the user")
        if args.purpose == "formal" and parts[0] == REVISIONS \
                and parts[2] == "reviews":
            raise Refused(f"{rel} is a review copy. Issue the revision or the draft")
        mine = owner(root, rel)
        if args.purpose == "formal" and rel.startswith(DRAFTS + "/") and mine \
                and revisions(root, mine):
            raise Refused(f"{rel} is a draft of {mine}, which has kept revisions. "
                          f"Take the file from one of them")
        other = names.setdefault(identity(parts[-1]), rel)
        if other != rel or rels.count(rel) > 1:
            raise Refused(f"{parts[-1]} is asked for twice ({other}, {rel})")
    return remarks


def internal_hits(root, items):
    """(refusals, listed patterns that fit no file at present).

    items: [(project path, data, Content)]. A file is kept in by its path, its
    name or its content, and so is every file inside it that could be listed.
    """
    patterns = _control.internal_only(root)
    listed, fitting = {}, set()
    if patterns:
        for folder, dirs, files in os.walk(root):
            top = Path(folder) == root
            dirs[:] = [d for d in dirs if not d.startswith(".")
                       and not (top and d in (TEMP, TOOLS))]
            for fn in files:
                path = Path(folder) / fn
                rel = path.relative_to(root).as_posix()
                if junk(fn):
                    continue
                keeping = [p for p in patterns if _control.is_internal(rel, [p])]
                fitting.update(keeping)
                if keeping:
                    listed[hashes.sha256(path)] = rel
    out = []
    for rel, data, content in items:
        for where, name, body in [(rel, rel, data), *content.members]:
            pattern = _control.is_internal(name, patterns)
            if pattern:
                out.append(f"{where} is internal only ({pattern})")
            elif body and sha(body) in listed:
                out.append(f"{where} has the content of {listed[sha(body)]}, "
                           f"which is internal only")
    return out, [p for p in dict.fromkeys(patterns) if p not in fitting]


def approval(facts):
    """The code for exactly this release."""
    return sha(json.dumps(facts, sort_keys=True, default=str).encode())[:12]


def release(root, args, day, rels, datas):
    """What would go out, checked against the project as it is now.

    Used for the list, for the approved release, and again if that release was
    interrupted. The code covers every line of the list, so nothing shown can
    change without a new approval. It also covers this very project, by its
    start-up text, and every log row the issue refers to, as that row is now.
    """
    slug = Path(_control.document_file(root, slug_of(root, args.slug))).stem
    party, formal = party_label(root, args.to), args.purpose == "formal"
    digests = [sha(d) for d in datas]
    remarks = check_outgoing(root, args, slug, rels, digests)
    items = [(rel, data, _leaks.inspect(rel.rsplit("/", 1)[-1], data))
             for rel, data in zip(rels, datas)]
    internal, idle = internal_hits(root, items)
    if internal:
        raise Refused("this does not go out:\n  " + "\n  ".join(internal))
    owners = [list(dict.fromkeys(filter(None, (slug, owner(root, rel)))))
              for rel in rels]
    contents = [(item[2], slugs) for item, slugs in zip(items, owners)]
    hits, notes, checked = leak_report(root, contents)
    allowed = {identity(t) for t in args.allow}
    blocking = [h for h in hits if identity(h[0]) not in allowed]
    unread = [u for c, _ in contents for u in c.unread]

    title = args.subject or document_title(root, slug)
    views = log.state(log.load(root))
    case = case_id(root, args.case)
    series = [v for v in views.values() if v["kind"] in ("issue", "review")
              and identity(v["doc"]) == identity(slug)
              and identity(v["party"]) == identity(party)]
    lines = [f"{'FORMAL ISSUE' if formal else 'RELEASE FOR REVIEW'} of {slug} "
             + (args.rev or "(draft, no kept revision)") + f": {title}"]
    met = any(identity(v["party"]) == identity(party) for v in views.values())
    lines += [f"To: {party}" + ("" if met else "  (nothing in the log yet to or "
                                               "from them)"),
              f"Date: {day}", "Exactly these files:"]
    for (rel, data, _), digest in zip(items, digests):
        lines.append(f"  {rel.rsplit('/', 1)[-1]}  {len(data)} bytes  "
                     f"sha256 {digest[:16]}  from {rel}")
    for folder in sorted({rel.rsplit("/", 1)[0] for rel in rels}):
        lines += [f"  not included: {folder}/{p.name}"
                  for p in sorted((root / folder).glob("*"))
                  if p.is_file() and not junk(p.name)
                  and f"{folder}/{p.name}" not in rels]
    lines += [f"Note: {remark}" for remark in remarks]
    referred, before = [], ""
    if formal:
        before = log.predecessor(log.load(root), dict(
            doc=slug, party=party, case_id=case, supersedes=""))
        last = views.get(before)
        referred += [last] * bool(last)
        lines.append(f"Replaces: {last['date']} {last['rev']} (status: "
                     f"{last['status']}; row {before})" if last else
                     "Replaces: nothing; the first issue")
    for field in ("case", "thread", "type", "ref", "due", "note", "action"):
        if getattr(args, field):
            lines.append(f"{field.capitalize()}: {getattr(args, field)}")
    if args.answers:
        asked = views.get(args.answers)
        if asked is None:
            raise Refused(f"--answers: there is no row {args.answers}")
        lines.append(f"Answers: {asked['date']} {asked['party']}, {asked['subject']} "
                     f"(status: {asked['status']}; action: "
                     f"{asked['action'] or 'none'}; row {asked['id']})")
        if asked["status"] != "current":
            lines.append("Note: the row this answers is no longer current. Ask the "
                         "user which one is meant")
        referred.append(asked)
    lines.append("Other jobs' terms:")
    lines += leak_lines(blocking, notes, checked, contents)
    lines += [f"  allowed by the user: {term!r} in {where}" for term, where in hits
              if identity(term) in allowed]
    if unread and _control.internal_only(root):
        lines.append("NOT COMPARED with the internal-only list: what is marked NOT "
                     "INSPECTED above. The user looks at it before agreeing")
    lines += [f"On the internal-only list, but fits no file at present: {p}"
              for p in idle]
    lines += [f"Requirement still open: {need}" if mine == slug else
              f"Requirement still open in {mine}: {need}"
              for mine in dict.fromkeys(s for slugs in owners for s in slugs)
              for need in _control.open_requirements(root, mine)]
    wanted = {k: v for k, v in request_of(args).items() if k != "approve"}
    note = "; ".join(filter(None, [
        args.note,
        "leak check, allowed by the user: " + ", ".join(args.allow) if args.allow else "",
        "not inspected: " + ", ".join(unread) if unread else ""]))
    return {"slug": slug, "party": party, "lines": lines, "blocking": blocking,
            "code": approval([sha((root / "CLAUDE.md").read_bytes()), wanted, lines,
                              digests, day, referred,
                              [[v["id"], v["status"]] for v in series]]),
            "fields": dict(doc=slug, subject=title, party=party, rev=args.rev,
                           date=day, case_id=case, thread=args.thread,
                           type=args.type, ref=args.ref, action=args.action,
                           due=args.due, answers=args.answers, note=note,
                           supersedes=before)}


def issue(root, args):
    if resumed(root, args):
        return DONE
    slug = Path(_control.document_file(root, slug_of(root, args.slug))).stem
    party, day = party_label(root, args.to), today()
    formal = args.purpose == "formal"
    if args.allow and not args.note:
        raise Refused("--allow needs --note: what the user ruled, and why")
    if args.answers and not formal:
        raise Refused("only a formal issue answers a letter in the log")
    rels = requested(root, args, slug)
    base = (issue_folder(root, party, day) if formal
            else review_folder(root, slug, day))
    files = [(root / rel, f"{base}/{rel.rsplit('/', 1)[-1]}") for rel in rels]
    for _, rel in files:
        check_dest(root, rel)

    datas = [(root / rel).read_bytes() for rel in rels]
    view = release(root, args, day, rels, datas)
    row = log.prepare(root, "issue" if formal else "review", **view["fields"],
                      files=[rel for _, rel in files])
    fits(root, row)
    if args.approve == view["code"] and not view["blocking"]:
        records = stage(root, files)
        if [r["sha256"] for r in records] != [sha(d) for d in datas]:
            raise Refused("a file changed while it was being copied. Nothing went "
                          "out")
        file_away(root, args, records, row, sources=rels, day=day)
        print(f"{slug} is issued to {party}: handed over for the user to send. If "
              f"it never goes: `cowork.py not-sent`." if formal else
              f"{slug} is released for review to {party}. The issued revision is "
              f"unchanged.")
        return DONE

    if args.approve:
        print("NOTHING WENT OUT. The approval does not fit what would go out now: "
              "something in the list below has changed since, the day is over, or "
              "it has gone out already. This is a new request:\n")
    print("\n".join(view["lines"]))
    if view["blocking"]:
        print("\nStopped until the user rules. Take the term out of the draft, or, "
              "if the user allows it here: --allow \"TERM\" --note \"their reason\".")
        return FOUND
    print(f"\nNothing has gone out. Show the user this list. If they agree, run "
          f"the same command with --approve {view['code']}")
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
    if not args.row.strip():
        raise Refused("which issue? Give its row ID")
    if not args.source.strip():
        raise Refused("--source must say who told you, and when")
    views = log.state(log.load(root))
    found = [v for rid, v in views.items() if rid.startswith(args.row.strip())]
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
    go_on(root, plan)
    return DONE


def abandon(root, args):
    """Give up work of which nothing is on record; see the top of this file."""
    copies = record_copies(root)
    if copies:
        raise Refused("; ".join(f"{copy} is a second copy of {record}"
                                for copy, record in copies)
                      + ". The user settles that first")
    plan = read_pending(root)
    if plan is None:
        print("Nothing is pending.")
        return DONE
    known = hashes.history(hashes.load(root))
    listed = {log.file_key(p): row["id"] for row in log.load(root)
              for p in log.paths(row)}
    wrong = [f"{rel} has its first hash" for rel in signed(root, plan)]
    if own_row(root, plan):
        wrong.append(f"log row {plan['row']['id']} is written")
    # Placing moves the staged copy. While that still waits, or if there never was
    # one, a file at the destination is not ours and is left alone.
    moves, moved = [], plan.setdefault("moved", [])
    for n, record in enumerate(plan["files"]):
        rel = record["path"]
        path, target = root / rel, root / TO_DELETE / f"abandoned-{plan['id']}" \
            / str(n) / rel.rsplit("/", 1)[-1]
        if not record["staged"] or staged_copy(root, record) or rel in moved:
            continue
        here, there = (hashes.sha256(p) if p.is_file() else None for p in (path, target))
        if plan.get("abandoning") and not here and there == record["sha256"]:
            continue  # moved just before the stop
        if here != record["sha256"] or there:
            wrong.append(f"{rel} is " + ("missing" if not here else
                                         "not as this command placed it"))
        elif hashes.key(rel) in known or log.file_key(rel) in listed:
            wrong.append(f"{rel} is on record through another command: "
                         f"{listed.get(log.file_key(rel), 'it has a first hash')}")
        moves.append((rel, path, target))
    if wrong:
        raise Refused(f"the {plan['command']} cannot be given up:\n  "
                      + "\n  ".join(wrong) + "\nNothing was moved now"
                      + (", and before: " + ", ".join(moved) if moved else ""))
    # From here on it can only be given up, also if this is interrupted.
    plan["abandoning"] = True
    mark(root, plan)
    for rel, path, target in moves:
        target.parent.mkdir(parents=True, exist_ok=True)
        os.rename(path, target)
        moved.append(rel)
        mark(root, plan)
        print(f"Moved {rel} to {relative(root, target)}")
    # An empty revision folder would claim its number.
    for folder in sorted({(root / r["path"]).parent for r in plan["files"]
                          if r["staged"]}, key=lambda p: -len(p.parts)):
        while len(folder.relative_to(root).parts) > 2 and (
                not folder.exists() or all(p.is_file() and junk(p.name)
                                           for p in folder.iterdir())):
            for path in list(folder.iterdir()) if folder.exists() else ():
                retire(root, path, f"abandoned-{plan['id']}/{path.name}")
            if folder.exists():
                folder.rmdir()
            folder = folder.parent
    retire_marker(root, plan)
    print(f"The {plan['command']} was given up. No log row was written.")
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
    p.add_argument("--internal-went-out", action="store_true",
                   help="with --already-sent: the user confirms that a file on the "
                        "internal-only list really was sent")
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
    sub.add_parser("abandon", help="give up an interrupted command of which "
                   "nothing is on record").set_defaults(run=abandon)
    return ap


def main(argv=None):
    args = parser().parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        # A Windows console may not have every character of a file name.
        sys.stdout.reconfigure(errors="replace")
    try:
        root = _layout.find_root(args.root or __file__)
        with _layout.one_look(root):
            _layout.check_startup(root)
            if args.command not in ("show", "abandon"):  # abandon has its own
                ready(root)
            return args.run(root, args)
    except (_layout.StartupError, _paths.PathTooLong, ValueError, KeyError,
            OSError) as error:
        print(f"REFUSED: {error}", file=sys.stderr)
        if "root" in locals() and (root / PENDING).exists():
            print("Work is pending. Tell the user. `cowork.py resume` finishes it; "
                  "`cowork.py abandon` gives it up while nothing is on record. If "
                  "both refuse: README.md, \"If a command was interrupted\".",
                  file=sys.stderr)
        return REFUSED


if __name__ == "__main__":
    sys.exit(main())
