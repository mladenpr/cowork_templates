# {{PROJECT_NAME}} — how this project folder works

For people. AI sessions get the rules they must follow from `CLAUDE.md` or
`AGENTS.md`, which hold the same text. This file explains them.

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
│   ├── TEMPLATE.json       template version, project ID, company, client
│   ├── datasets/           one file per set of filed material
│   ├── documents/          one file per document you produce
│   ├── cases/              one file per small job
│   └── registers/          numbered series, when one is needed
├── 10_contract/            FROZEN   contract documents (made when first needed)
├── 20_basis/               FROZEN   standards, examples, document shells
├── 30_exchange/            FROZEN
│   ├── received/<party>/   what they sent
│   ├── issued/<party>/     what we issued
│   ├── LOG.jsonl           the record of both
│   └── LOG.md              the same, as a table, generated
├── 40_revisions/           FROZEN   (made at the first freeze)
│   ├── <document>/R01/     a kept revision; what came back on it in returns/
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
What it is used for is written in the context files. Material that nobody in the
project sent, such as a standard or your own document shell, goes in
`20_basis/`. Party folders exist from the first file, because a frozen file
cannot be moved into one later.

**4. Every frozen file has a first hash.** It is written once, when the file is
filed, and a reindex never replaces it. If the file changes, every scan says so
until you decide. Your decision is recorded with
`80_tools/hashes.py rule <path> --note "..."`, beside the first hash and not
instead of it.

**5. You decide every freeze and every release.** The session may suggest one.
When you ask for an issue you name the recipient, the purpose and the files, and
you see the exact list first. A different file, recipient or purpose is a new
request.

**6. "Issued" means handed to you to send.** The log cannot know whether it
went. If it did not, say so, and a "not sent" correction is added. The row and
the file stay, and the current revision is worked out again.

**7. Other clients' content is checked for** from the first use of an example or
a shell, and before a draft goes to anyone. List the names, numbers and
references to look for in the context file of the example.

**8. One person, one machine at a time.** Let the sync finish before you change
machine. If two machines wrote at once, the scan stops and names the copies.
You decide which is right; nothing is merged for you.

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

Run them in the project folder with `python3` (macOS) or `py -3` (Windows). Each
explains itself with `--help`.

| Command | What it does |
|---|---|
| `80_tools/update_index.py --diff` | scan: what changed, what is wrong, what waits |
| `80_tools/update_index.py` | regenerate the index |
| `80_tools/extract_text.py` | make the frozen files searchable |
| `80_tools/hashes.py check` | read every frozen file and compare it with its first hash |
| `80_tools/hashes.py rule` | record your decision on a changed frozen file |
| `80_tools/startup.py --write` | restore `CLAUDE.md` and `AGENTS.md` |
| `80_tools/cowork.py` | file, freeze, issue, mark as not sent |
| `80_tools/log.py` | query the two logs |
| `80_tools/worklog.py` | add to the worklog, or query it |

Word, Excel and PowerPoint files need nothing extra. PDF text needs `pypdf`
(`pip install pypdf`). A scanned page has no text to extract and is reported. A
file with an encrypting confidentiality label cannot be read by any tool here.

## OneDrive

- Set the folder to be always kept on the device. A scan of a folder that is
  only online downloads it first.
- Close a document before a session works on it.
- Keep names free of `" * : < > ? / \ |`, and of spaces or dots at the end.
- Keep names short. Excel cannot open a file whose full path is over 218
  characters. New files are checked against this before they are filed.
- Do not run `git init` in this folder.

## Name and identity

The folder name is a label. The project ID in `TEMPLATE.json`
(`{{PROJECT_ID}}`) is the identity: it never changes and is never reused, also
if the folder is renamed, archived or restored.

---

Instantiated from the `cowork` template **v{{TEMPLATE_VERSION}}**
(<https://github.com/mladenpr/cowork_templates>) on {{DATE}}. A project is a
copy: later changes to the template do not reach it by themselves.
