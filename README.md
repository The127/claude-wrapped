# claude-wrapped

claude-wrapped is a Claude Code skill that shows you your year in Claude Code, the way Spotify Wrapped shows you your year in music.

Claude Code has no year in review. The numbers exist, in files under `~/.claude` on your machine, but nothing shows them to you. This skill counts them and builds one page that plays like a story: one card per screen, one fact per card, and a summary card at the end.

The cards cover how many prompts you sent, on which days, your busiest hour and weekday, your longest streak, your top projects, the prompts you repeat most and your slash commands. For the weeks that Claude Code still has session transcripts for, they also cover the tools Claude used for you, the shell commands it ran, the files it changed, the models that answered and the tokens they wrote.

## Install

```sh
git clone https://github.com/The127/claude-wrapped ~/.claude/skills/claude-wrapped
```

On Windows, use PowerShell:

```powershell
git clone https://github.com/The127/claude-wrapped "$HOME\.claude\skills\claude-wrapped"
```

Don't run the first command in cmd, and don't put the path in quotes. In both cases `~` is not turned into your home folder, and git creates a folder named `~` in the current folder instead, where Claude Code won't find the skill.

This puts the skill where Claude Code looks for your personal skills. Start a new Claude Code session afterwards. The skill needs Python 3 and nothing else.

## Use it

```
/claude-wrapped
```

Claude counts your usage, publishes the page as an artifact that only you can see, and gives you the link. If your Claude Code has no artifact tool, you get the path of an HTML file to open in a browser.

Without an argument you get the current year. In January you get the year that just ended. To pick a year, or to get everything on disk:

```
/claude-wrapped 2025
/claude-wrapped all
```

On the page, tap a card, use the arrow buttons or press the right arrow key to go on.

### Without Claude

```sh
python3 ~/.claude/skills/claude-wrapped/scripts/wrapped.py --out wrapped.html
```

This writes the same page to `wrapped.html`. Open it in a browser. The script takes `--year 2025` and `--all` too.

### Leaving projects out

Some tools run Claude Code on their own, for example a menu bar app that opens a session every few minutes to check `/usage`. Those sessions would swamp your counts, so the script leaves them out. It looks for projects where nearly every session sends only one prompt, and it's the same prompt each time. It prints an `excluded:` line for each project it leaves out.

To count them anyway, add `--keep-automation`. To leave out more projects yourself, add `--exclude` with a folder name or a pattern. You can repeat it:

```sh
python3 scripts/wrapped.py --out wrapped.html --exclude scratch --exclude '*/tmp/*'
```

## What it reads

The script reads two things under `~/.claude`, or under `CLAUDE_CONFIG_DIR` if you set that.

`history.jsonl` has one line for every prompt you typed, with its time, project and session. Claude Code never cleans it up, so the cards about prompts, days, hours, projects and slash commands cover the whole period.

The Claude desktop app writes no `history.jsonl`. For its sessions, the script reads the prompts you typed from the session transcripts instead, so those cards only go back as far as the transcripts do.

`projects/**/*.jsonl` are the session transcripts. The cards about tools, shell commands, files, models and tokens are counted from these.

The script sends nothing anywhere. Note that the page loads its font from Google Fonts when you open it. Without a connection it uses a system font.

## What the page shows about you

The page shows your project names, your slash commands, short prompts that you typed at least three times (like "yes"), and the title of your biggest session. It shows no other prompt text.

An artifact starts private to you. If you share it, you share those names, so check them first if a project or session is named after a client.

## Why some cards cover only a month

Claude Code deletes session transcripts after 30 days by default. The cards that are counted from transcripts carry a label that says how many days they cover. If you want next year's page to cover a full year, raise the limit in `~/.claude/settings.json`:

```json
{
  "cleanupPeriodDays": 400
}
```

This keeps transcripts for 400 days. Note that they take up disk space.

## Limitations

The script and the page template read Claude Code's own file formats. These aren't documented and can change with a Claude Code release. If a card looks wrong after an update, that is the likely cause.

The page counts the sessions on one machine. It doesn't know your claude.ai chats or what you did on another computer.

## Development

`scripts/wrapped.py` computes every number and writes them into `assets/template.html` as JSON. The template turns the JSON into cards. To see the numbers without building a page:

```sh
python3 scripts/wrapped.py --json
```

Run the tests after a change:

```sh
python3 -I scripts/test_wrapped.py
```

## License

MIT. See [LICENSE.md](LICENSE.md).
