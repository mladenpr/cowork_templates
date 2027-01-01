# {{PROJECT_NAME}} — how this project folder works

For people. AI sessions get the rules they must follow from `CLAUDE.md` or
`AGENTS.md`, which hold the same text. This file explains them.

**How to use the project, step by step:** `templates/cowork/GUIDE.md` in your clone
of `cowork_templates`, or
<https://github.com/mladenpr/cowork_templates/blob/main/templates/cowork/GUIDE.md>.

There is one kind of project. You never choose a category, and nothing here
records one. A small job, a contract, a controlled document with many revisions
or a register can each be added later, and no filed document has to move.

The main distinction is between files that are **frozen** and files that still
change. What arrived, what was issued and each kept revision is a record and
never changes. Everything else is work in progress.

## Folders

```
{{PROJECT_FOLDER}}/
├── CLAUDE.md, AGENTS.md    start-up text for AI sessions, generated, identical
├── README.md               this file
├── 00_AI_context/
│   ├── PROJECT.md          the brief
│   ├── STATE.md            where things stand now, rewritten
│   ├── WORKLOG.md          dated decisions, only added to
│   ├── INDEX.md            every file with a one-line description, generated
│   ├── MANIFEST.json       what the last index saw, generated
│   ├── HASHES.jsonl        first-recorded hash of each frozen file
│   ├── PENDING.json        only while a command is unfinished
│   ├── TEMPLATE.json       template version, project ID, company, client
│   ├── datasets/           one file per set of filed material
│   ├── documents/          one file per document you produce
│   ├── cases/              one file per small job
│   └── registers/          numbered series, when one is needed
├── 10_contract/            FROZEN   contract documents (made when first needed)
├── 20_basis/               FROZEN   standards, examples, document shells
├── 30_exchange/            FROZEN
│   ├── received/<party>/   what they sent
│   ├── issued/<party>/     what we issued, by date
│   ├── LOG.jsonl           the record of both
│   └── LOG.md              the same, as a table, generated
├── 40_revisions/           FROZEN   (made at the first freeze)
│   ├── <document>/R01/     a kept revision; what came back on it in returns/
│   ├── <document>/reviews/ copies sent for review, by date
│   └── LOG.jsonl, LOG.md
├── 50_working/
│   ├── drafts/<document>/  the one live draft
│   ├── analysis/           calculations, figures
│   ├── library/            text used in several documents
│   └── _extracted/         searchable text of the frozen files, generated
├── 80_tools/               the commands
├── 90_temp/                scratch, not scanned
├── _inbox/                 drop things here
└── _to_delete/             only you empty this
```

The gaps in the numbers leave room; the numbers are not an order of work.

Revisions are numbered R01, R02 and so on, per document. A label such as R01A is
refused: a further change is the next number. The label the recipient sees
("Rev A") is separate and goes in the log.

## The rules

**1. Frozen files never change.** Nobody edits, renames, converts or re-saves
them, even to fix a mistake. Opening a Word file and saving it already changes
it. A correction is a new file in `50_working/`.

**2. Commands do the filing.** `cowork.py ingest`, `freeze` and `issue` copy the
file, record its hash, write the log row and update the index in one step. A
file put into a frozen folder by hand is reported at every scan.

**3. A file is filed once, under who sent it.** A drawing from the client goes
under `30_exchange/received/<client>/` even if you only use it as reference.
What it is used for is written in the context files. If the same file arrives
again, the new log row names the first filing and there is still one copy. Material that nobody in the
project sent, such as a standard or your own document shell, goes in
`20_basis/`. Party folders exist from the first file, because a frozen file
cannot be moved into one later.

**4. Every frozen file has a first hash.** It is written once, when the file is
filed, and a reindex never replaces it. If the file changes, every scan says so
until you decide. Your decision is recorded with
`80_tools/hashes.py rule <path> --note "..."`, beside the first hash and not
instead of it.

**5. You decide every freeze and every release.** The session may suggest one.
When you ask for an issue you name the recipient, the purpose and the files. You
then see the exact list, what was found in it and what could not be inspected.
Your agreement is tied to that list by a code. If a file is replaced or anything
else changes before the issue is recorded, nothing goes out and you are asked
again. A file to be issued with a revision, such as its PDF, must be in the draft
folder before the freeze. Files listed under "Internal only" in `PROJECT.md` are always refused,
also inside a zip, an Office file or a PDF where the content can be opened and
compared. What cannot is named in the list you see. That list, the lists of terms and the
outlines each have one exact form, shown in the file itself. A command that finds
any other line there stops and shows it. A copy for review is kept under `40_revisions/<document>/reviews/` and never counts
as an issue.

**6. "Issued" means handed to you to send.** The log cannot know whether it
went. If it did not, say so, and a "not sent" correction is added. The row and
the file stay, and the current revision is worked out again.

**7. Other clients' content is checked for** when a shell or example is first
used, and before a draft goes to anyone. List the names, numbers and references
to look for in the context file of the example. The check reads the whole file,
also headers, footers, comments, properties and the names of files inside. It
cannot read pictures or scans, nor compare every embedded picture or file with
the "Internal only" list. It names what it could not read, so look at that
before you agree. One thing it does not name: a picture written out as bare
base64 or hex characters in a `.csv` or `.txt` file. If a term is found, only you
can allow it.

**8. One person, one machine at a time.** Let the sync finish before you change
machine. If two machines wrote at once, the scan stops and names the copies.
You decide which is right; nothing is merged for you. A session that was left
open cannot save over a draft that has changed since it read it.

**9. Nothing is deleted.** Unwanted files are moved to `_to_delete/`.

**10. Facts need a source.** A figure, date or commitment in the record comes
from a filed file, or from you in the session, and says which. An email pasted
into a chat is not filed. To keep it, save it as a file and drop it in `_inbox/`.

**11. Long files are searched, not read.** The logs, the worklog and the index
grow for the life of the project. `STATE.md` is the short summary.

**12. Nothing depends on one AI program.** The rules are in plain files and
Python commands. If a program cannot run the commands, run them yourself in a
terminal.

## Commands

Run them in the project folder with `python3`. Each explains itself with `--help`.
The template is used on macOS. Windows, where the command is `py -3`, is not
tested.

| Command | What it does |
|---|---|
| `80_tools/update_index.py --diff` | scan: what changed, what is wrong, what waits |
| `80_tools/update_index.py` | regenerate the index |
| `80_tools/extract_text.py` | make the frozen files searchable |
| `80_tools/hashes.py check` | read every frozen file and compare it with its first hash |
| `80_tools/hashes.py rule` | record your decision on a changed frozen file |
| `80_tools/startup.py --write` | restore `CLAUDE.md` and `AGENTS.md` |
| `80_tools/cowork.py ingest` | file what arrived, as one receipt |
| `80_tools/cowork.py start` | start a document from a shell, and check it |
| `80_tools/cowork.py show` | versions, protected passages, releases, check |
| `80_tools/cowork.py save` | write a draft, if nobody changed it meanwhile |
| `80_tools/cowork.py freeze` | keep the draft as the next revision |
| `80_tools/cowork.py issue` | show what would go out, then record it |
| `80_tools/cowork.py not-sent` | correct an issue that never went |
| `80_tools/cowork.py resume`, `abandon` | finish an interrupted command, after checking it again, or give it up |
| `80_tools/log.py` | query the two logs |
| `80_tools/worklog.py` | add to the worklog, query it, rewrite `STATE.md` |

### If a command was interrupted

The scan says PENDING and nothing else can be filed. Run `cowork.py resume`. If it
refuses, it says why. `cowork.py abandon` gives the work up as long as no first
hash and no log row is written. If both refuse, neither has undone anything, and
you decide. What `resume` had finished before it stopped stays done: see step 3.
`00_AI_context/PENDING.json` lists the files, under "path". "On record" below
means: a log row or, for `20_basis/`, a first hash in `HASHES.jsonl`.

1. **Something is missing or changed.** Wait for the sync, or restore it from the
   version history of OneDrive. Then `resume`.
2. **It is on record, and a file is lost for good.** Record that with
   `hashes.py rule <path> --note "..."`. Then `resume`. If a log row names the
   file, `log.py check` goes on saying that it is missing. That is right.
3. **It is on record, and only the text layer or the index fails.** Move
   `PENDING.json` to `90_temp/`, under a name that is not used there. When the
   tool that failed works again, run `extract_text.py`, then `log.py render`.
4. **It is not on record, and you give it up.** This is the one time you move a
   file out of a frozen folder by hand.
   - Make a new folder in `_to_delete/`. Move the files into it that are listed
     under "files" and are in a frozen folder, each with the folders it is in, so that two files of one
     name do not meet. Leave a file that a log row names, or that was there
     before the command: its "staged" is empty.
   - Move a folder that this leaves empty there too, under a free name.
   - For each file listed under "files" that is in `HASHES.jsonl` and is no longer
     in its place, whether you moved it or it was already missing, run
     `hashes.py rule <path> --note "given up before it was logged"`.
   - Move `PENDING.json` to `90_temp/`, under a name that is not used there.
   - If a file that was there before the command has no log row, have it filed
     where it is, with `cowork.py ingest`.
5. Run `update_index.py`, then `update_index.py --diff` and `log.py check`. Both
   must be clean, but for a file you ruled lost in step 2.

Word, Excel and PowerPoint files need nothing extra. PDF text needs `pypdf`
(`pip install pypdf`). A Python environment belongs outside the project folder:
it holds links, and a link anywhere in the project stops every tool that writes.
A scanned page has no text to extract and is reported. A file with an encrypting
confidentiality label cannot be read by any tool here.

## OneDrive

- Set the folder to be always kept on the device. A scan of a folder that is
  only online downloads it first.
- Close a document before a session works on it.
- Keep names free of `" * : < > ? / \ |`, and of spaces or dots at the end.
- Keep names short. New files are checked before they are filed: a full path may
  have 400 characters. If the project is also used on Windows, it may have 218,
  because Excel there cannot open a file with a longer one.
- Do not run `git init` in this folder.

## Name and identity

The folder name is a label. The project ID in `TEMPLATE.json`
(`{{PROJECT_ID}}`) is the identity: it never changes and is never reused, also
if the folder is renamed, archived or restored.

---

Instantiated from the `cowork` template **v{{TEMPLATE_VERSION}}**
(<https://github.com/mladenpr/cowork_templates>) on {{DATE}}. A project is a
copy: later changes to the template do not reach it by themselves.
