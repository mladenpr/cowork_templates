# How to use the `cowork` template

This guide takes you through the work step by step: what you do, what you say,
and what you should see. You talk to the session in plain words. You do not need
to know any command; the session runs them. Only creating a project and the
workspace need the terminal.

There is one copy of this guide, in the `cowork_templates` repository. Each project
has its own `README.md`, which explains the folders and the rules. Where a rule
matters here, there is a link to it in the [template's README](README.md); the
rules in your project are the same.

The template is used on macOS. Windows is not tested.

The sentences in quotes are examples. Your own words do as well. The boxes
show what the tools print. The session may retell it in its own words; ask "Show
me exactly what it printed" if you want to see it.

First read [Two kinds of session](#two-kinds-of-session). Then:

1. [Create a project](#1-create-a-project)
2. [The first session](#2-the-first-session)
3. [Something arrives](#3-something-arrives)
4. [Start a document](#4-start-a-document)
5. [Work on a draft](#5-work-on-a-draft)
6. [Keep a revision](#6-keep-a-revision)
7. [Send it for review, or issue it](#7-send-it-for-review-or-issue-it)
8. [It never went](#8-it-never-went)
9. [When the session reports a problem](#9-when-the-session-reports-a-problem)
10. [What never to do by hand](#10-what-never-to-do-by-hand)
11. [A small job](#11-a-small-job)
12. [Another AI program, or the terminal](#12-another-ai-program-or-the-terminal)

## Two kinds of session

You work in two kinds of session:

| Session | Folder you give it | What it is for |
|---|---|---|
| **Workspace session** | `_workspace/`, a small folder beside your projects | Create a project. Ask a question across all projects. |
| **Project session** | One project folder | The work itself: steps 2 to 12 of this guide. |

You can do without the workspace. If you have one or two projects, go to step 1.

The workspace session does not read your projects. A program in your clone of the
repository, `workspace.py`, reads a few fixed files in each project, mainly its
logs, and keeps a copy of what they say. The session asks that copy.

**Which commands you run yourself.** It has not yet been checked in Claude Desktop
how far a workspace session can reach into the folders beside it. Until that is
done, run `init`, `register`, `confirm`, `refresh` and `new` yourself in Terminal.
Only ask questions in the session. If it cannot run the program, run the question
in Terminal too.

### Set it up once

The examples assume that your clone is in `~/tools/cowork_templates` and that your
projects are in OneDrive. Use your own paths.

1. In Terminal, make the workspace. The value is the folder that holds your
   projects:

   ```
   python3 ~/tools/cowork_templates/bin/workspace.py init \
       ~/Library/CloudStorage/OneDrive-Northfield/Projects
   ```

   You see a line about `COWORK_CLONE` and the path of the new `_workspace`
   folder. Beside it there is now also `_workspace-data/`, which holds the copies.
   Never change anything in either folder by hand. Keep both on this device
   (step 1, point 4).
2. `COWORK_CLONE` tells the session where your clone is. You need to set it only if
   the clone is not in the same place below your home folder on every Mac you use,
   or is outside your home folder. Then put the line that `init` printed in the
   file `~/.zshenv` on that Mac, with the path that is right there. Without the
   setting, the session uses the place where the clone was when you ran `init`.
3. Go to the new folder. All other commands are run from there:

   ```
   cd ~/Library/CloudStorage/OneDrive-Northfield/Projects/_workspace
   python3 ~/tools/cowork_templates/bin/workspace.py refresh
   ```

   Projects made with this template are found by themselves. Every other folder
   is named, for example `unregistered Harbour-Cowork; not searched`.

   Is one of them not a project, such as a folder of photos? Then say so, or it is
   counted as not searched in every answer:

   ```
   python3 ~/tools/cowork_templates/bin/workspace.py ignore Photos
   ```

   You see `ignored Photos`. `unignore` takes it back. If you see `has a project stamp`
   instead, the folder is a project. Register it as in point 4, or leave it out as at
   the end of point 6.

   A line such as `Old-tender looks like an older project; still ignored`, here or at a
   refresh, means that the folder has a worklog but no answer will mention it. If that
   is not what you want, take it back with `unignore` and register it.
4. Register each older project that you want to ask about, with the company it
   belongs to:

   ```
   python3 ~/tools/cowork_templates/bin/workspace.py register Harbour-Cowork --company "Northfield"
   ```

   If the answer is `specify --layout pre-2.0`, the project is from before the
   templates kept a stamp. Give the command again with `--layout pre-2.0` at the
   end.
5. You see a preview: the company, the folder, the kind of project, how many
   entries it has, and the first and the last one with a date:

   ```
   Northfield · Harbour-Cowork · contractor · 2 events · 2026-03-04 receipt Move the pump house   Skylark current; 2026-03-09 issue Reply on the pump house   Skylark current ·
   If confirmed: confirm old-645d03344a0c45ce92942b2f6ae69034 yes
   old-645d03344a0c45ce92942b2f6ae69034
   ```

   Is it the right job and the right company? A line `Possible match:` means that
   you may have registered this job already, under another folder name.
6. If it is right, confirm it as the line `If confirmed:` says, and refresh. Until
   you do, the project is not searched:

   ```
   python3 ~/tools/cowork_templates/bin/workspace.py confirm old-645d03344a0c45ce92942b2f6ae69034 yes
   python3 ~/tools/cowork_templates/bin/workspace.py refresh
   ```

   If only the company is wrong, give `relink`, the ID, the folder and
   `--company` with the right name. You see a new preview; confirm that one.

   If you registered the wrong folder, take it off the list again:

   ```
   python3 ~/tools/cowork_templates/bin/workspace.py unregister old-645d03344a0c45ce92942b2f6ae69034 --forget
   python3 ~/tools/cowork_templates/bin/workspace.py refresh
   ```

   No file is deleted. The folder now counts as not searched, first as
   `forgotten, run refresh` and after the refresh as unregistered. You can register it
   again.

   To leave a project out of the answers, give `unregister` and its ID without
   `--forget`, and then `ignore` and its folder name. It must be registered for this,
   but you need not confirm it. For a project on this template this is the only way;
   `--forget` is refused: `Cannot forget a permanent cowork ID.`

### Refresh, then ask

An answer is as old as the last refresh. Refresh when work was done in the
projects and you want to ask about it. You see one line for each project, with the
time it was read:

```
prj-91e4701e622342f6ab720e2a620c5146 Cowork-Northfield-Quay_pumps: 2026-12-30T16:34+00:00
```

The times are in UTC, not in your local time.

Then start a Cowork session, give it the `_workspace` folder, and say: **"Read
CLAUDE.md."** Ask in plain words:

- **"Which projects do we have for Northfield, and when was each one read?"**
- **"What do the logs say about pumps, in all projects?"**
- **"What did we issue to Skylark since 1 March?"**
- **"List everything we received from Skylark for Northfield."**
- **"Show me what is known about the Quay pumps project."**

You can limit a question to what was issued or what was received, and to a company,
a party, a case or a first date. The session knows how.

The search looks for the exact word or words you give, in the log entries and in the
headings of old worklogs. It does not look inside documents. If nothing is found, try
another word. One answer has at most 50 lines. If it says `lines omitted`, ask a
narrower question.

Each line that is found names the project, the log and its row, how far you can
trust it, and the entry. This one is shortened at each `…`:

```
prj-91e4… · Cowork-Northfield-Quay_pumps · 30_exchange/LOG.jsonl #2026… · verified · read 2026-12-30T16:34+00:00 · … · 2026-12-29 · receipt · current · open · Skylark · Pump offer · …
```

One line counts what was read and what was not. If something was not read, it comes
first and begins with "Incomplete coverage". Otherwise it comes after the lines that
were found:

```
Incomplete coverage; 3 matching rows; read 2; stale 0; not searched 1 (unbound folders 0); unsupported 0; undated 0; blank filter fields 0; …
```

A project that was not searched is also named:

```
old-5ff3f7c958054873b0e7488c9c3baf56 Old-tender: not searched; waiting for your confirmation: confirm old-5ff3f7c958054873b0e7488c9c3baf56 yes
```

If the session does not mention this, ask: **"What was not searched?"**
The words mean:

| Words | What they mean | What you do |
|---|---|---|
| **verified** | A project on this template. Its logs passed all checks when they were read, and nothing read earlier was gone. Later changes are not in it. | Rely on it as of that date. |
| **as read on &lt;date&gt;, not verified** | An older project. This is what its log said that day. It can be incomplete or out of date, and nobody checked that the folder is still the same job. | Use it to find the place. Settle it in that project's own session. |
| **dated pointers, not verified** | How many older projects were read for this answer. | The same: settle what matters in their own sessions. |
| **stale** | The last refresh could not read the project. You get what was read before that. The reason is in the line, such as a `PENDING.json`, a conflict copy of a log, or `not available offline`. | Settle the reason in that project's session, then refresh. |
| **not searched** | Nothing from this project is in the answer: it is not registered, not confirmed, not refreshed since (`confirmed; run refresh` or `registration changed; run refresh`), renamed, or retired. | Register it, confirm it, refresh, or `relink` it. Until then the answer says nothing about it. |
| **Incomplete coverage** | Something was not read, so there may be more. The counts for "not searched", "stale" and "unsupported" say what. `unplaced rows` and `skipped tables` are parts of a hand-written log that could not be read. | Never take it as "that is all" or "there is none". |
| **retired** | You took this project off the list with `unregister`, without `--forget`. It still counts as not searched. | If it should no longer count, give `ignore` and the folder name. If you rename the folder later, it counts again: give `ignore` with the new name. To have it back, give `relink`, its ID and the folder, and confirm the preview if there is one. |
| **unsupported** | How many projects cannot answer this question. An old worklog, for example, has no parties. | Ask again without the party, the case, or issued and received. |
| **undated**, **blank filter fields** | How many rows were left out because a date, party or case you asked for is not filled in. The answer does not begin with "Incomplete coverage" for this. | If the number is not 0, ask again without that limit. |
| **not verified on this machine** | This Mac's own record of the last refresh cannot be read or written. | Read the dates. Ask for help before you refresh. |

If nothing was found, only `0 matching rows` means that there is nothing in the logs
that were read. If older projects were read too, that number is missing and the line
begins with "read": nothing was found, but their logs can be incomplete.

### What it will not do

- The session opens no project file. It shows log entries, headings of old
  worklogs and a few lines of a project's `STATE.md`, never the content of a
  document. **For the file itself, open that project's session.** The answer gives
  you the folder and the path.
- It changes nothing in an existing project. It files, writes and issues nothing.
- That the session stays in its folder is an instruction it follows, not a lock.
  If it asks for access to a project folder, say no.

### Its limits

- Only projects on this template are verified. All older ones are pointers with a
  date.
- Use one Mac at a time, and let OneDrive finish before you change. If a message
  says "wait for sync", do that first and try again. Some of these messages also
  name `repair --restart-checkpoints`. That is the last resort: afterwards you have
  to confirm every project again.
- After you rename a project folder, a refresh says "renamed", or for an older
  project `missing folder`. Give `relink`, the project's ID and the new folder name. For an older
  project, check the preview and confirm it again, as in point 6 above. Then
  refresh.
- After you update your clone, run `init` again with the same folder. It writes the
  session's instructions new and keeps your list of projects.
- If OneDrive puts all files of the workspace and the projects back to an older
  state together, and this Mac's own record is missing or just as old, the program
  cannot notice. The read date is the only sign. Look at it.

## 1. Create a project

You do this once for each project, in the terminal. If you have a project already,
go to step 2.

1. Open Terminal and go to your clone of the `cowork_templates` repository.
2. Run this command with your own values. The first value is the folder that will
   hold the project. It must exist already.

   ```
   python3 bin/new_project.py ~/Library/CloudStorage/OneDrive-Northfield/Projects \
       --template cowork --company "Northfield" --short-name "Quay pumps" \
       --client "Harbour Board" --owner "J. Berg"
   ```

   `--company` is your own company. `--short-name` is the job. If someone will also
   open the project on Windows, add `--windows`: Excel there needs shorter paths, and
   the names must be shorter from the start. You cannot add it later.
3. You see `Project created:` and the path. The folder is called
   `Cowork-Northfield-Quay_pumps`. If the name is taken or too long, nothing is
   created and the message says what to change. The last lines say where this guide
   is on your Mac.
4. In Finder, Control-click the new folder and choose **Always Keep on This
   Device**. Do this on every Mac you use for the project.

**With a workspace**, use `new` instead of points 1 and 2. It makes the same project,
always beside `_workspace/`, and puts it on the workspace's list:

```
cd ~/Library/CloudStorage/OneDrive-Northfield/Projects/_workspace
python3 ~/tools/cowork_templates/bin/workspace.py new --company "Northfield" \
    --short-name "Quay pumps" --client "Harbour Board" --owner "J. Berg"
```

The last line begins with `Registered` and gives the project's ID. Run `refresh`, and
you can ask about it. A project that you made with `new_project.py` in the same
folder is found at the next `refresh`.

## 2. The first session

1. In Claude Desktop, start a Cowork session and give it the project folder
   itself, not the folder above it.
2. Say: **"Read CLAUDE.md and run the session-start scan."**
3. In a new project the scan finds nothing to report:

   ```
   Clean — 27 files match the manifest (baseline 2026-12-30T13:32:12Z).
   ```

4. Tell the session what the project is: **"Fill in PROJECT.md with me. The
   Harbour Board wants a report on four pumps by 15 March. Skylark supplies the
   pumps."** It writes the brief that every later session reads first.
5. If you have files that must never leave the company, say so now: **"The margin
   sheet is internal only."** They are then refused in every issue
   ([rule 5](README.md#the-rules)).

Begin every later session with the same sentence as in point 2. Say it again when
you go back to an old chat. If the scan prints anything else than `Clean`, look
the word up in [step 9](#9-when-the-session-reports-a-problem).

When you stop for the day, say: **"Update STATE.md so the next session can go
on."**

## 3. Something arrives

1. Put the file in `_inbox/`. For an email, save it as a file and put that in,
   with its attachments. A whole folder is fine too.
2. Say who sent it and what it is: **"File what is in the inbox. It is Skylark's
   offer for the pumps; it came yesterday."** If you do not know the date, say
   so. It is left blank.
3. You should see where it went:

   ```
   Filed 1 file(s):
     30_exchange/received/Skylark/offer.docx
   ```

The filed copy never changes from now on ([rule 1](README.md#the-rules)). The
original is moved from `_inbox/` to `_to_delete/filed/`. If you dropped a folder,
the empty folder stays in `_inbox/`; you can remove it.

Where things end up:

| What you say | Where it goes |
|---|---|
| "Skylark sent this." | `30_exchange/received/Skylark/` |
| "This is the signed contract with the Harbour Board." | `10_contract/Harbour Board/` |
| "This is a standard" or "This is our own report template." | `20_basis/` |
| "These are the Harbour Board's comments on our report R01." | `40_revisions/pump-report/R01/returns/` |

If the same file arrives twice, there is still one copy. The log notes both
arrivals.

## 4. Start a document

A **shell** is an empty document of yours with the right layout. An **example** is
an older document whose form you want to follow.

1. Put the shell or example in `_inbox/` and say: **"File this as our report
   shell."**
2. Say: **"Start a pump report from that shell."**
3. The session asks which names to check for. Your shell was probably made from
   an older job, and that client's name may still be in it, also in a header, a
   comment or the file properties. The tools can only look for names you give
   them. Answer with everything that would be embarrassing in another client's
   hands: **"Wren Ltd, Wren Dock, and their project number 4471."** Say "none"
   only if you are sure.
4. You should see the new draft, and what was found in it:

   ```
   Draft: 50_working/drafts/pump-report/pump-report.docx, copied from 20_basis/report-shell.docx
   Control file: 00_AI_context/documents/pump-report.md (new)
   Other jobs' terms in the draft:
     Checked for: 'Wren Ltd'
     FOUND  'Wren Ltd' in pump-report.docx: word/document.xml
     NOT INSPECTED  pump-report.docx: 1 picture(s) or other object(s): image1.png
   ```

5. Say: **"Take those out first."** The draft goes to nobody while a name is in
   it, unless you allow that name.

An example is not copied. You start with an empty draft folder and the session
writes the document in the same form. You can also start without either: **"Start a
memo about the pump test."**

The control file is the session's notes on this one document: what was asked for,
the outline, your decisions.

## 5. Work on a draft

There is one draft of each document, in `50_working/drafts/`. It stays there, and
every session goes on with the same file.

**With the session.** Say: **"Go on with the pump report. Write the Results
section from Skylark's offer."**

**Yourself, in Word.**

1. Open the draft from `50_working/drafts/pump-report/`, edit it, save it under
   the same name, and close Word. The session refuses a file that Word has
   marked as open, but do not rely on that: close it first.
2. Tell the session: **"I edited the report. Read it again before you go on."**
   At the next start the scan says so as well, unless something was filed or a
   revision was kept since:

   ```
   DRAFT EDITED since the last index, outside a session — read it before writing it:
     CHANGED  50_working/drafts/pump-report/pump-report.docx
   ```

3. Your changes are safe from an old chat. A session that read the draft before
   your edit cannot save over it; it has to read it again.

**Protect a passage.** Say: **"Scope is finished. Lock it."** or **"I wrote Scope
myself. Mark it as mine."** From then on a session cannot change the text of that
section, and is told:

```
Protected passages would change. Nothing was written:
  Scope: changed
```

To open it again, name the section: **"You may change Scope: five pumps, not
four."** You can always edit it yourself in Word.

This works by headings. Give each section a heading style in Word, and let the
session list all of them in the outline. If you add or rename a heading in a
document with a protected section, tell the session, so that it corrects the
outline. Otherwise its next save may be refused.

## 6. Keep a revision

Keep a revision when the draft reaches a point you may want to go back to, and
always before you issue it. A session may suggest it; only you decide.

1. If a PDF is to go out, make it now and save it in the draft's folder, beside
   the Word file. A PDF that is made later is not part of the revision and cannot
   be issued with it.
2. Close Word. Remove from the folder what does not belong: every file in it is
   kept. Say: **"Move the old PDF to _to_delete."**
3. Say: **"Keep this as a revision. First complete version."**
4. You should see:

   ```
   Filed 1 file(s):
     40_revisions/pump-report/R01/pump-report.docx
   ```

   ```
   pump-report R01 is kept. The draft stays where it is.
   ```

The next one is R02, and so on. From the second one on you also see what differs
from the one before. R01 never changes; you go on in the draft.

## 7. Send it for review, or issue it

There are two ways for a document to go out:

- **For review**: someone looks at a draft or a revision. It does not count as
  issued.
- **Formal issue**: the document counts. Once a revision is kept, a formal issue
  is always made from a revision.

1. Say who gets it, why, and which file: **"Send the draft report to Skylark for
   review, the Word file."** Or: **"Issue R01 of the report to the Harbour Board,
   the Word file."**
2. Nothing goes out yet. You are shown a list:

   ```
   FORMAL ISSUE of pump-report R01: Pump report
   To: Harbour Board  (nothing in the log yet to or from them)
   Date: 2026-12-30
   Exactly these files:
     pump-report.docx  819 bytes  sha256 1f3832c6afadd3fd  from 40_revisions/pump-report/R01/pump-report.docx
   Replaces: nothing; the first issue
   Other jobs' terms:
     Checked for: 'Wren Ltd'
     NOT INSPECTED  pump-report.docx: 1 picture(s) or other object(s): image1.png
     No listed term was found in what could be read.
   ```

3. Read it. Is it the right recipient? Are these the right files, and only these?
   A line `not included:` names a file beside it that stays behind.
4. Look at each **NOT INSPECTED** line. It does not mean that something is wrong.
   It means that the tools could not look inside, for example at a picture or a
   scanned page, so nobody has checked it. Open that file and look yourself.
5. A **FOUND** line stops the issue. Say **"Take it out"**, or, if the name
   belongs there: **"Allow Wren Ltd here. It is their product name."** If it is in
   a revision, take it out of the draft and keep a new revision.
6. If all is right, say: **"Yes, issue it."** Your yes is good for that list on
   that day. If anything changes first, you see `NOTHING WENT OUT` and a new list.
7. You should see:

   ```
   pump-report is issued to Harbour Board: handed over for the user to send. If it never goes: `cowork.py not-sent`.
   ```

8. **Now send it yourself.** The tools send nothing. The files to attach are in
   `30_exchange/issued/Harbour Board/2026-12-30/`, or, for a review, in
   `40_revisions/pump-report/reviews/2026-12-30/1/`. Attach those, not the draft.

If the session says that a PDF was not inspected because `pypdf` is not
installed, say: **"Install pypdf, but not inside the project folder."**

## 8. It never went

If you did not send a formal issue after all, say: **"The report to the Harbour
Board never went out."** You should see:

```
Corrected: pump-report R01 of 2026-12-30 to Harbour Board was not sent. The row and the files stay.
Current now: none
```

If something was issued before it, that one is named as current again
([rule 6](README.md#the-rules)).

This is for formal issues only. For a review copy that never went, say: **"Note in
the worklog that Skylark never got the review copy."**

## 9. When the session reports a problem

The scan changes nothing. It prints a word and the file. Find the word here. If
you are not sure, say: **"Change nothing. Explain what happened to this file."**

| Word | What it means | What you do |
|---|---|---|
| **Clean** | Nothing changed since the last index. | Start working. |
| **NEW**, **CHANGED**, **MISSING** | A file was added, changed or taken away since the last index. | Normal outside the frozen folders. Check that it was you. |
| **INBOX** | A file waits in `_inbox/`. | Say who sent it ([step 3](#3-something-arrives)). |
| **DRAFT EDITED** | A draft changed since the last index. You edited it, or a program other than the tools did. | Say: "Read it again and keep my changes." |
| **PENDING** | A command was interrupted half way. | Let OneDrive finish. Say: "Resume it." If that is refused, say: "Go through 'If a command was interrupted' in the project's README with me." |
| **STOP** | Two computers wrote at the same time, or the record of first hashes is damaged. Nothing can be filed. One of the next three words says which. | Do no other work first. Let OneDrive finish on both computers. |
| **SYNC CONFLICT** | There are two copies of one record. | Say: "Show me what is only in one of them." Decide which one stays. Move the other to `_to_delete/`. If the one that stays has the other computer's name in its file name, give it the original name, such as `LOG.jsonl`. What only that one recorded must be recorded again. |
| **COMPETING FREEZE** | One revision number was used twice, or on two computers. | If there are two folders or two files: compare, decide, move the wrong one to `_to_delete/`. If the line says "two different first hashes", there is only one file. Do not move it. Say which content is right and let the session record it, as under RIVAL. |
| **HASH RECORD** | `HASHES.jsonl`, the record of first hashes, cannot be read. | Restore it from its version history in OneDrive. |
| **STOPPED** | The scan could not finish. | Read the reason after the word. If it says `MANIFEST.json is damaged`, say: "Rebuild the index with --rehash." |
| **START-UP FILES** | `CLAUDE.md` or `AGENTS.md` is missing or changed. | Say: "Restore the start-up files." |
| **LINK** | Something in the project is a link, not a real file or folder. Nothing can be filed. | Take it out of the project, and put the real file there if you need it ([step 10](#10-what-never-to-do-by-hand)). |
| **FROZEN FILE NOT AS FIRST RECORDED** | The heading above the next three words. | Settle it before other work. |
| **ALTERED** | A frozen file is not what was filed. Often someone opened it in Word and saved it. | Restore the old version from its version history in OneDrive. If the new content must stay, say: "Accept it, and note why." |
| **GONE** | A frozen file is no longer in its place. | Move it back, or restore it from the OneDrive recycle bin. If it is lost, say: "Record that it is lost." |
| **RIVAL** | Two computers filed different files under one name. | Look at the file. Say which content is right and let the session record it. |
| **FROZEN ZONE MOVED** | A file in a frozen folder changed or went since the last index. | It mostly comes with ALTERED or GONE. Settle that. |
| **UNRECORDED** | A file is in a frozen folder, but nobody filed it. | If you put it there, move it to `_inbox/` and have it filed. If it belongs there, say who sent it and have it filed where it is. |
| **BAD REVISION** | A folder in `40_revisions/` has a name such as R02A. | If you made it by hand, move it to `_to_delete/`. |
| **TWO SPELLINGS** | One party or document has two folders, such as Skylark and SKYLARK. | If one is empty, move it to `_to_delete/`. If both hold filed files, leave them. The line stays. |
| **UNKNOWN FOLDER** | There is a folder at the top that is not part of the layout. | Move its content where it belongs, or leave it if you want it. |
| **SCHEMA**, **MISSING DIR**, **MISSING FILE** | A folder or file of the layout is gone. | A folder: say "Make it again, empty." A file: restore it from OneDrive. |
| **CONFLICT?** | A file name looks like a second copy, such as `offer (1).pdf`. | Check which one is right before it is filed. |
| **BAD NAME** | OneDrive cannot sync a file with this name. | Rename it, in `_inbox/` before it is filed. |

After you have settled something, say: **"Update the index and scan again."**

A line that begins with `REFUSED:` comes from a command, not from the scan. It
says why. As a rule nothing was changed. If it goes on with `Work is pending`,
treat it as PENDING.

## 10. What never to do by hand

- **Never edit, rename, move or re-save anything in `10_contract/`, `20_basis/`,
  `30_exchange/` or `40_revisions/`.** To read a file, select it in Finder and
  press the space bar. To open it in Word, first copy it to `90_temp/`: Word may
  save by itself. The only exceptions are the repairs in step 9.
- **Never put a file straight into those folders.** Use `_inbox/`.
- **Never put a Python environment or a link in the project.** On a Mac, a link
  made with `ln -s` counts, and a Python environment is full of them. Every
  command that writes stops until it is gone.
- **Delete nothing.** Move it to `_to_delete/`. That is the only folder you empty,
  and only you do it.
- **Do not work on two computers at once**, nor with two AI programs. Let OneDrive
  finish before you change ([rule 8](README.md#the-rules)).

## 11. A small job

For small jobs, such as a quick bid, make one project for each company and use it
for all of them. Create it as in step 1, with `--short-name General` and without
`--client`.

Each small job in it is a **case**.

1. Say: **"Open a case for the valve bid from Nova. They asked on 3 March, it is
   due on the 17th."** The session gives it a short ID, such as B07, and makes one
   file for it in `00_AI_context/cases/`.
2. From then on, name the case: **"File this under B07."** **"Start the quotation
   for B07."** The log then shows what belongs together.
3. Later, ask: **"What went in and out for B07?"**
4. At the end, say: **"Close B07. We lost it."**

If a case grows into a real project, create a new project for it. Nothing is moved
out of the old one.

## 12. Another AI program, or the terminal

**Another AI program.** Open the same folder and say: **"Read AGENTS.md and run
the session-start scan."** It holds the same text as `CLAUDE.md`. Everything else
in this guide stays the same.

**No program that can run the commands.** Run them yourself in Terminal, in the
project folder. Three do most of the daily work:

```
python3 80_tools/update_index.py --diff
python3 80_tools/cowork.py ingest _inbox/offer.docx --party Skylark --subject "Pump offer"
python3 80_tools/cowork.py show pump-report
```

The first scans, the second files, the third shows where a document stands. The
others are listed in [README.md](README.md#commands). Each explains itself if you
add `--help`.
