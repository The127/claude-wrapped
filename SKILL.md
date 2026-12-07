---
name: claude-wrapped
description: Build a Spotify Wrapped style summary of the user's Claude Code usage from the local files in ~/.claude and publish it as an artifact page of full-screen cards. Use when asked for "claude wrapped", "my year in Claude Code" or a year in review. Takes an optional year, or "all".
argument-hint: "[YEAR | all]"
---

# Claude Wrapped

## Purpose

Claude Code has no year in review. This skill builds one from the files
Claude Code already keeps on the machine. The result is one HTML page that
plays like a story: one card per screen, one fact per card, with a summary
card at the end.

Do not use it for claude.ai chats or for the usage of a whole team. It only
knows the Claude Code sessions of the person who runs it, on the machine
they run it on.

## Requirements

Python 3. The script uses only the standard library. It is tested with
Python 3.13 and 3.15.

## Scripts

The paths are relative to the folder this file is in.

| Script | What it does | Arguments |
| --- | --- | --- |
| `scripts/wrapped.py` | Counts the usage and writes the page | `--out FILE`, `--year YEAR`, `--all`, `--json` (print the numbers, write no page), `--exclude PATTERN` (leave out matching projects, can be repeated), `--keep-automation` (count automated projects too) |
| `scripts/test_wrapped.py` | Tests the counting against small sample files | none |

## How to run it

First, make a new folder for the page, so that the script overwrites
nothing. If the session has a scratchpad directory, make the folder there.
If it doesn't, make it in the system's temp directory.

Then run the script from the folder this file is in:

```bash
python3 scripts/wrapped.py --out FOLDER/index.html
```

If the argument is a year, add `--year` with that year. If the argument is
`all`, add `--all`. If the user names projects to leave out, add
`--exclude` once for each, with the folder name or a pattern like
`*/scratch/*`. With no argument, the script covers the current year. In
January it covers the year that just ended.

The script prints five kinds of lines:

- `title:` is the page's title.
- `page:` is the path of the page.
- `covers:` is the first and last day with prompts.
- `note:` appears only when the cards about tools, shell commands, files,
  models and tokens cover less than the other cards, or are left out.
- `excluded:` names one project folder that the page leaves out, and why.
  By default the script leaves out projects that a tool, not a person, uses:
  ones where nearly every session sends only the same prompt, like a menu
  bar app that checks `/usage` every few minutes. These would otherwise
  swamp the prompt and session counts.

Finally, publish the page. If an artifact tool that publishes files is
available, publish `index.html` with the title the script printed and the
icon `gift`, and give the user the link. Follow the artifact tool's own
rules on the way, for example reading its guide or reading the page before
publishing. If publishing is refused because the folder is outside the
working folder, make a new folder in the working folder, run the script
again with `--out` in that folder, publish, and delete that folder
afterwards. If there is no artifact tool, give the user the path of the
page so they can open it in a browser.

## If the script fails

| Output | Cause | What to do |
| --- | --- | --- |
| `No prompts found in YEAR in ...` | No prompts were typed in that year on this machine | Tell the user, and offer to run it with `all` |
| `No prompts found at all in ...` | `history.jsonl` is missing or empty, and no transcript has a typed prompt | Tell the user. If they keep Claude Code's files elsewhere, `CLAUDE_CONFIG_DIR` must point there |
| Any other error | A bug, or Claude Code changed its file format | Show the user the error |

Don't build a page by hand when the script fails.

## What to say afterwards

Say that the page is ready and where it is. Don't repeat the counts from
the page in the reply, because finding them on the cards is the point.
Dates are fine.

If the script printed a `note:` line, pass it on in one sentence. Add a
second sentence that raising `cleanupPeriodDays` in the Claude Code
settings makes next year's summary cover a full year. Don't change that
setting yourself.

If the script printed `excluded:` lines, name the folders in one sentence
and say they look automated, so they are left out. Offer to run it again
with `--keep-automation` if one of them is the user's own work. If the user
says another project is automated, run it again with `--exclude` for it.

Then say in one sentence, each time the skill runs, that the page shows
project names, slash command names, short repeated prompts and the title of
the biggest session, and that sharing the page shares them.

## Where the numbers come from

The script reads two things under `~/.claude`, or under `CLAUDE_CONFIG_DIR`
if that is set.

`history.jsonl` has one line per prompt the user typed, with its time,
project and session. It is never cleaned up, so the cards about prompts,
days, hours, projects and slash commands cover the whole period.

The Claude desktop app writes no `history.jsonl`. For sessions it doesn't
list, the script reads the typed prompts from the transcripts, so for
desktop users those cards only cover as much as the transcripts do.

`projects/**/*.jsonl` are the session transcripts. The cards about tools,
shell commands, files, models and tokens are counted from these.

## Limitations

Claude Code deletes session transcripts after `cleanupPeriodDays`, which is
30 days by default. The cards counted from them usually cover only the last
weeks. They carry a label that says how many days they cover. If there are
no transcripts in the period, the script leaves those cards out.

The script sends nothing anywhere. The page loads its font from Google
Fonts when it is opened, and falls back to a system font without it.

The page shows project names, slash command names, short prompts that were
typed at least three times (like "yes"), and the title of the biggest
session. It shows no other prompt text. Note that project names and session
titles can contain names the user doesn't want to share, like a client's.
An artifact starts private to the user, and sharing it shares those names.

The script and the template read Claude Code's own file formats. These are
not documented and can change with a release.

## Changing it

`scripts/wrapped.py` computes every number and writes them into
`assets/template.html` as JSON. The template turns the JSON into cards. To
add a card, add the number in the script and a card in the template's
script block.

Run the tests after a change:

```bash
python3 -I scripts/test_wrapped.py
```
