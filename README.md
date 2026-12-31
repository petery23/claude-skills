# claude-skills

Personal Claude Code skills, packaged as a plugin marketplace.

The `work-loop` skill comes from the loop I built for my Roblox game,
[Postmark Isles](https://www.peteryungman.com/#/projects/postmark-isles).

## Install

```
/plugin marketplace add petery23/claude-skills
/plugin install workflow@claude-skills
```

From a local checkout: `/plugin marketplace add ~/Projects/claude-skills`.

## Plugins

| Plugin | Skills | What for |
|---|---|---|
| `workflow` | `handoff` | Hand a long chat over to a fresh one, with the state written down and first-time app access done up front. The old chat archives itself once it is done. |
| `workflow` | `self-reset` | Called once in a chat: whenever that chat gets full, it writes a note, clears itself and is woken by a small helper chat. Same chat, title and settings. Needs the Claude desktop app. |
| `workflow` | `work-loop` | Structure a project as a self-running loop: a task queue with pass/fail checks, a fresh session per task, a separate reviewer, and a chat that orchestrates. |
| `workflow` | `obsidian` | Called once in a project: research answers and decisions become short linked notes in Obsidian, and every new chat starts with the list of them. |

## Per-project config

Skills here stay generic. A project gives its own details in `.claude/handoff.md` (or a `## Handoff` section in
its `CLAUDE.md`): what state to gather, where notes go, which apps the new chat must request, standing duties, and
its never-list. See `examples/handoff.md`.

## Layout

```
.claude-plugin/marketplace.json     lists the plugins
plugins/<plugin>/.claude-plugin/plugin.json
plugins/<plugin>/skills/<skill>/SKILL.md
```

Check before pushing: `claude plugin validate .`, and for the work loop
`cd plugins/workflow/skills/work-loop/template/scripts && python3 -m unittest test_loop`,
for the notebook `cd plugins/workflow/skills/obsidian/scripts && python3 -m unittest test_notebook`

To ship a change: raise `version` in the plugin's `plugin.json`, push, then run `claude plugin marketplace update
claude-skills` and `claude plugin update workflow@claude-skills`. Chats started after that get the new version.
