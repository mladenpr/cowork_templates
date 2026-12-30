# <Document title> — `<slug>`

> The control file of one document we write. `cowork.py start <slug>` makes it.
> Read it before the draft. It holds the present state; history is in the log
> and the worklog. The commands read three parts by their headings, so keep
> those: "Shell and examples used", "Requirements" and "Outline". Under them, a
> line the commands cannot read stops the command; start a remark with ">".

- **Draft:** `50_working/drafts/<slug>/`
- **Our document number:**
- **Recipient:**
- **Case:** (if it belongs to one)

## Brief

> What it must achieve, for whom, as asked by whom and when. Length, language,
> deadline.

## Shell and examples used

> One line for each: the file, what it is, and its context file, which lists the
> terms to check for and the permitted use. `cowork.py start` writes these. The
> check before every release reads the terms from there. Write "- none" only if
> nothing from another job was used.

## What we take from them

> Structure, tone, layout, standard wording. Never names, figures or text of the
> other job. Say what was taken out of the shell.

## Requirements

> One row for each thing asked for. Status: open, drafted, done, or n/a with the
> reason. Open rows are shown before every release.

| Ref | Source | Requirement | Where answered | Status |
|---|---|---|---|---|

## Outline

> One row per section. Status: planned, drafted, revised, user-edited, locked.
> **user-edited**: the user changed it by hand, so the passage is theirs.
> **locked**: the user says it is finished. `cowork.py save` refuses to change
> either unless the user names the passage. The heading must be written as in
> the draft; its number may be left out.

| # | Heading | Status | Notes |
|---|---|---|---|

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
