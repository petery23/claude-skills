---
name: obsidian
description: Gives a project a notebook in Obsidian that the chat keeps up to date by itself, for good, after one call. Research answers, decisions and findings become short linked notes, and every new or emptied chat starts with the list of them, so nothing is researched twice. Use when the user types /obsidian or asks to "set up Obsidian", "remember the research", "keep notes on this project" or "store what you find". Also use it to look something up in, add to or repair a notebook that is already set up, and whenever a message says that something was looked up but not written down.
---

# The notebook

The user calls this **once** in a project. After that, two hooks do the remembering: one shows every new, emptied or summarized chat
the list of notes, the other reminds a chat that looked things up and wrote nothing down. You write the notes, and the user reads
them in Obsidian. Script: `<this skill's folder>/scripts/notebook.py`, called `NB` below.

| Belongs in the notebook | Belongs somewhere else |
|---|---|
| Answers to questions that took research, with their sources | How the user likes to work: the chat's own memory |
| Decisions: what, why, who, when | What is running right now and what comes next: the handoff note |
| What was tested or measured, also what failed | Tasks: the project's queue or to-do list |
| Facts about the project that no file shows | What the code or its history already says |

## Set up (the one call)

1. `NB list`. If this folder already has a notebook, say so, and go on with "Every day".
2. `NB on --name "<Project>" --folder "<the folder this chat works in>"`. Repeat `--folder` for each further folder whose chats should share it.
   It makes `~/Obsidian/<Project>/` with `notes`, `decisions` and `sources`, and keeps `~/Obsidian` in a local git history. It is never pushed.
   One vault holds all projects, so the user opens it in Obsidian only once.
3. **Fill it now** with what is already known: earlier research files, handoff notes, decisions in this chat. Keep the old files.
4. Obsidian itself is a free app, and the notes work without it. If it is missing (`ls -d /Applications/Obsidian.app`), offer it: installing is the user's yes.
   In Obsidian: "Open folder as vault", then `~/Obsidian`.
5. Tell the user in two lines what is in it and that they never have to call this again. The hooks work in chats started after the plugin was installed.

## Every day

**Before you research:** read the list (`_Index.md`), search with `grep -ril "<word>" ~/Obsidian/<Project>`, then read the notes that fit. A note that answers it is the answer.
Look again only when it is marked `unsure`, is past its `recheck` date, or the user asks. Say when an answer comes from the notebook and how old it is.

**After you found or decided something:** write it down in the same turn, without asking and without a long announcement.
- Change the note that is already about it. A new note only for a new question. The newest truth replaces the old text; git keeps the old.
- One question per note. The answer comes first and is complete by itself. Details below it.
- Every fact has its source beside it and says if you did not check it yourself (a search summary, someone's word). Never make a guess look like a fact.
- Two sources disagree and you can't settle it: keep both under `> [!warning] Conflict`, and put the question in `open`.
- Then `NB save --name "<Project>" -m "<what changed>"`. It rebuilds the list, checks links and fields, and stores a version. Fix what it reports.

**Never in a note:** passwords or keys, names or details of patients or other private people, anything the user calls off the record.

### A note
File name: the topic in plain words, unique in the vault (`REDCap at UF.md`), because links use it. Write it in the user's language.

```markdown
---
type: note
summary: One sentence with the answer itself, not what the note is about
status: solid
checked: 2026-01-31
recheck: 2026-07-31
open:
  - What is still unknown, as a question
---
# Title

**Answer:** two or three sentences.

## Details
- Fact ([source](https://...))

## Related
- [[Another note]]: why it matters here
```

- `type`: `note` (folder `notes`), `decision` (folder `decisions`; `checked` is the day of the decision, and the text says why, who, and what was turned down)
  or `source` (folder `sources`: a text worth keeping word for word, such as the user's own document; never changed afterwards).
- `status`: `solid` (seen in the original source or tested), `likely` (good reasons, not confirmed), `unsure`.
- `recheck` only for things that go out of date: prices, rules, versions. `open` only when something is open.
- The summary is what later chats see, so "Free for a year, then $150 per year" and not "Information about prices".

**Now and then** (the check says so, or about every 20 notes): join notes that overlap, answer or drop old open questions, recheck what is past its date.

## Good to know
- `_Index.md` is written by `NB save`. Never edit it by hand; it would only drift from the notes.
- Chats that run without a user (the workers of the work loop) get no list and no reminder. Give them the path of a note in their task when they need it.
- With `self-reset`: before a reset, save what is not written down yet. The emptied chat gets the list by itself.
- `NB off --name "<Project>"` stops the hooks. The notes stay.
- Why it looks like this: a wiki that the model keeps up and the person reads ([Karpathy](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f)),
  a generated list and plain search instead of a vector database ([Laravel](https://laravel.com/blog/semantic-memory-or-just-markdown)),
  flat fields and a script that finds broken links ([hippocampus](https://github.com/sturlese/hippocampus)). These are reports from practice, not controlled studies.
