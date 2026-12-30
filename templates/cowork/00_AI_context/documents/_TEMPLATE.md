# <Document title> — `<slug>`

> The control file of one document we write. `cowork.py start <slug>` makes it.
> Read it before the draft. It holds the present state; history is in the log
> and the worklog. The commands read three parts by their headings, so keep
> those exactly: "Shell and examples used", "Requirements" and "Outline". Under
> them, a line of any other shape than described there stops the command; start a
> remark with ">".

- **Draft:** `50_working/drafts/<slug>/`
- **Our document number:**
- **Recipient:**
- **Case:** (if it belongs to one)

## Brief

> What it must achieve, for whom, as asked by whom and when. Length, language,
> deadline.

## Shell and examples used

> One line for each: the file, "shell" or "example", and its context file, which
> lists the terms to check for and the permitted use. `cowork.py start` writes
> them, in exactly this shape:
> - `20_basis/shell.docx` — shell — `00_AI_context/datasets/shell.md`
>
> Write "- none" only if nothing from another job was used.

## What we take from them

> Structure, tone, layout, standard wording. Never names, figures or text of the
> other job. Say what was taken out of the shell.

## Requirements

> One row for each thing asked for. Status is exactly one of: open, drafted, done,
> n/a. Put the reason for n/a under "Where answered". Open rows are shown before
> every release.

| Ref | Source | Requirement | Where answered | Status |
|---|---|---|---|---|

## Outline

> One row per section. Status is exactly one of: planned, drafted, revised,
> user-edited, locked.
> **user-edited**: the user changed it by hand, so the passage is theirs.
> **locked**: the user says it is finished. `cowork.py save` refuses to change
> either unless the user names the passage. Write the heading exactly as in the
> draft, with its number if it has one ("2.1 Scope"), and give it in the same way
> to `--allow-change`.
> A passage runs to the next heading in this table, so list every section, and
> lock a sub-section that has its own row by itself. Once a row is protected,
> the draft must have exactly these headings, each once in all its files
> together; only a planned one may be missing. Add a new or renamed section here as planned before saving it.

| Heading | Status | Notes |
|---|---|---|

## Decisions in force

> What the user has ruled for this document, dated.

## Feedback

> Each comment when it is given. Status: open, addressed in Rnn, rejected with
> the reason. A rejected one stays here.

| ID | Date | From | Comment | Status |
|---|---|---|---|---|

## Revision state

> Last kept revision and why. Who has a copy for review and has not answered.
> What was issued last. What the next revision is for.
