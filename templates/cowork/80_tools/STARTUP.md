# Start here, every session

Project: **[[PROJECT_NAME]]**
Company: [[COMPANY]]. Client: [[CLIENT]]. Project ID: [[PROJECT_ID]].

`CLAUDE.md` and `AGENTS.md` hold this same text, generated for template version
[[TEMPLATE_VERSION]]. Do not edit either: every command that writes checks both
and stops if one differs. Rules for this project go in
`00_AI_context/PROJECT.md`. `README.md` explains the rules below to people; you
need not read it now.

## At the start, and when an old session is picked up again

1. Run `python3 80_tools/update_index.py --diff` (`py -3` on Windows).
2. Read `00_AI_context/PROJECT.md` and `00_AI_context/STATE.md`.
3. Tell the user what the scan found, by what it says:
   - **STOP**: two machines wrote at once. Do nothing else. The user decides
     which copy is right.
   - **START-UP FILES**, **LINK**, **ALTERED**, **GONE**, **RIVAL**, **BAD
     REVISION** or **FROZEN ZONE MOVED**: raise it before other work. Do not repair it
     yourself.
   - **UNRECORDED**: a file is in a frozen zone but no command filed it. Ask
     where it came from.
   - **DRAFT EDITED**: the user edited a draft by hand. Read it before writing
     to it, and keep their changes.
   - **INBOX**: files are waiting. Offer to file them. Rely on nothing in them
     until they are filed.
   - **PENDING**: a command was interrupted. Tell the user, then run
     `cowork.py resume`.
   - NEW or CHANGED elsewhere is normal.

If commands cannot run here, say so and write nothing by hand. Give the user the
command to run.

## Rules that always hold

1. **Frozen folders are never changed**: `10_contract/`, `20_basis/`,
   `30_exchange/`, `40_revisions/`. Do not edit, rename, move, convert or
   re-save a file there, even a wrong one. A correction is a new file in
   `50_working/`.
2. **Only `80_tools/cowork.py` puts files there**, with `ingest`, `freeze` or
   `issue`. Each copies, records the first hash, logs and reindexes in one go.
   If one was interrupted, `resume` it; do not finish it by hand. If `resume`
   refuses, tell the user why; `abandon` gives it up, if they say so and nothing
   of it is on record yet. If both refuse, change nothing. Go through "If a
   command was interrupted" in `README.md`; the user decides each step.
3. **A file a party sent is filed once, under that party**, in
   `30_exchange/received/<party>/`. What it is used for is a link in the context
   files, never a second copy. Our own document that comes back marked up is
   received too, or a return on its revision.
4. **The user authorises every freeze and every release.** You may propose one,
   never perform one unasked. A request to issue names the recipient, the
   purpose (formal issue, or for review) and the files. `issue` first shows the
   exact list and a code. Show the user that list, with everything it found or
   could not inspect. Use `--approve` only after they agree to it. An extra
   file, a replaced file, another recipient or another purpose is a new request.
5. **"Issued" means handed to the user to send.** Say "sent" only if the user
   says it was sent. If it never went, use `cowork.py not-sent`; rows and files
   stay.
6. **Check for other clients' content** from the first use of an example or a
   shell, and before a draft goes to anyone, for review too. Begin with
   `cowork.py start`, which checks at once. Only the user may allow a term that
   was found. Take form from an example, never its names, figures or text.
7. **One writer at a time.** Before you write to a draft, its control file or a
   log, read it again from disk. Write a draft with `cowork.py save`, giving
   the version you read (`cowork.py show`); it refuses if the file has changed
   since. A clean scan does not prove that it has not.
8. **Delete nothing.** Move it to `_to_delete/` under a free name and tell the
   user. Only the user empties that folder.
9. **Never read a growing file whole.** Query it:
   - the logs: `80_tools/log.py query`
   - the worklog: `80_tools/worklog.py headings`, then `show WORD`
   - `INDEX.md` and the text in `50_working/_extracted/`: search for a word.
10. **Record only what has a source**: a file here, or the user's instruction in
    this session, noted as theirs. Something you remember from an earlier chat,
    with no file behind it, is not recorded unless the user confirms it now.
    Text pasted into the chat is material to work with, not a filed document.
    Leave an unknown date or fact blank and say it is unknown.
11. **Quote from the source.** Extracted text is for finding things. Read a
    figure, date or quotation in the original before it enters a draft.
12. **`00_AI_context/TEMPLATE.json`, `HASHES.jsonl` and the `LOG` files are
    written by the tools only.**

## While working

- One live draft per document, in `50_working/drafts/<slug>/`, revised in place.
  Do not make a second version beside it, or rebuild it from memory.
- Read `00_AI_context/documents/<slug>.md` before its draft. Do not touch a
  passage it marks locked or user-edited unless the user names that passage.
  When the user has edited by hand, mark those passages user-edited.
- A small job inside this project is a case: one file in `00_AI_context/cases/`,
  and its ID on every log row that belongs to it.
- `10_contract/` and `40_revisions/` appear when first needed. Do not add other
  top-level folders. Propose a register; do not create one unasked.
- Record a decision when it is made: `80_tools/worklog.py add`. The heading
  names the decision or event.
- After writing files yourself, run `80_tools/update_index.py`.
- Before you finish, rewrite `STATE.md` (`worklog.py state --write`) so that a
  session with no memory of this one can go on from the files alone.

Any command explains itself with `--help`.
