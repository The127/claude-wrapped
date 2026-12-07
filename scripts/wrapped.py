#!/usr/bin/env python3
"""Count Claude Code usage from the local data folder and build the Wrapped page.

Reads two things under the Claude Code config folder (~/.claude by default):

- history.jsonl: one line per prompt the user typed. Covers the whole period.
  The Claude desktop app writes none, so for its sessions the prompts come from
  the transcripts below and cover only as much as they do.
- projects/**/*.jsonl: session transcripts. Claude Code deletes these after
  cleanupPeriodDays (30 by default), so they usually cover only recent weeks.

Nothing is sent anywhere. The output is one HTML file.
"""

import argparse
import collections
import datetime as dt
import fnmatch
import json
import os
import re
import statistics
import sys
from pathlib import Path

# Output tokens in a novel of about 90,000 words.
NOVEL_TOKENS = 120_000
# Transcripts that cover less than this share of the period count as partial.
FULL_COVERAGE = 0.9

SLASH = re.compile(r"^/([A-Za-z][\w:.-]*)(?:\s|$)")
PLEASE = re.compile(r"\b(please|pls|plz|bitte)\b", re.I)
THANKS = re.compile(r"\b(thanks|thank you|thx|ty|danke)\b", re.I)
ENV_ASSIGNMENT = re.compile(r"^\w+=")
COMMAND_NAME = re.compile(r"^[\w.+-]+$")
INTERRUPTED = "[Request interrupted by user"

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
READ_TOOLS = {"Read", "Grep", "Glob"}
AGENT_TOOLS = {"Agent", "Task"}
COMMAND_PREFIXES = {"sudo", "time", "timeout", "nohup", "env", "command", "exec"}
COMMAND_STEPS = re.compile(r"&&|;|\n")
SETUP_COMMANDS = {"cd", "export", "set", "source", "pushd"}
# Calls Claude Code makes for its own bookkeeping when a subagent finishes.
BOOKKEEPING_TOOLS = {"SubagentHandback"}
RECORD_TYPES = ("assistant", "user", "ai-title")
RECORD_MARKERS = tuple(f'"{kind}"' for kind in RECORD_TYPES)
TRANSCRIPT_CARDS = "the cards about tools, shell commands, files, models and tokens"
# A project counts as automated when a tool, not a person, starts its sessions: for example
# a menu bar app that opens a session every few minutes only to send /usage. Its sessions
# hold about one prompt each, and nearly every prompt is the same.
AUTOMATION_MIN_PROMPTS = 20
AUTOMATION_SAME_PROMPT = 0.9
AUTOMATION_PROMPTS_PER_SESSION = 1.5


def config_dir():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def top(counter, n):
    return [{"name": k, "count": v} for k, v in counter.most_common(n)]


def in_range(when, start, end):
    return not ((start and when < start) or (end and when >= end))


def history_records(path):
    """The records of the prompt history that carry a time, with that time.

    The Claude desktop app writes no history.jsonl, so the prompts of sessions that
    history.jsonl doesn't know are read from the transcripts next to it instead.
    """
    known = set()
    if path.is_file():
        with path.open(encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                    when = dt.datetime.fromtimestamp(rec["timestamp"] / 1000)
                except (ValueError, KeyError, TypeError, OSError):
                    continue
                known.add(rec.get("sessionId"))
                yield rec, when
    for rec, when in transcript_prompts(path.parent / "projects"):
        if rec["sessionId"] not in known:
            yield rec, when


# Text that Claude Code puts into a user record itself, not text the person typed.
INJECTED = ("<system-reminder", "<local-command", "<task-notification", "<command-message", "<bash-")
COMMAND_TAG = re.compile(r"<command-name>\s*(/?[^<\s]+)\s*</command-name>(?:.*?<command-args>(.*?)</command-args>)?", re.S)
_transcript_prompts = {}


def typed_text(rec):
    """The text a person typed in a transcript's user record, or None if no person typed it."""
    if rec.get("type") != "user" or rec.get("isSidechain") or rec.get("isMeta"):
        return None
    if rec.get("isCompactSummary") or rec.get("isVisibleInTranscriptOnly"):
        return None
    origin = rec.get("origin")
    if isinstance(origin, dict) and origin.get("kind") != "human":
        return None
    content = (rec.get("message") or {}).get("content")
    if isinstance(content, list):
        if any(not isinstance(b, dict) or b.get("type") not in ("text", "image") for b in content):
            return None
        content = "\n".join(b.get("text") or "" for b in content if b.get("type") == "text")
    if not isinstance(content, str):
        return None
    text = content.strip()
    command = COMMAND_TAG.search(text)
    if command:
        name = command.group(1)
        name = name if name.startswith("/") else "/" + name
        return f"{name} {(command.group(2) or '').strip()}".strip()
    if text.startswith(INJECTED) or text.startswith(INTERRUPTED):
        return None
    return text


def transcript_prompts(root):
    """The prompts a person typed, read from the transcripts, as prompt history records.

    Each session is filed under the folder it started in, as history.jsonl does it.
    """
    files = sorted(transcript_files(root))
    key = (root, tuple((f, *_stat(f)) for f in files))
    if key not in _transcript_prompts:
        _transcript_prompts.clear()
        found = {}
        folders = {}
        for path in files:
            for rec in transcript_records(path):
                text = typed_text(rec)
                when = parse_time(rec.get("timestamp"))
                session = rec.get("sessionId")
                if text is None or when is None or not session or rec.get("uuid") in found:
                    continue
                folders.setdefault(session, rec.get("cwd") or "")
                found[rec.get("uuid") or len(found)] = (session, text, when)
        prompts = [
            ({"display": text, "project": folders[session], "sessionId": session}, when)
            for session, text, when in found.values()
        ]
        _transcript_prompts[key] = sorted(prompts, key=lambda p: p[1])
    return _transcript_prompts[key]


def _stat(path):
    try:
        info = path.stat()
    except OSError:
        return (0, 0)
    return (info.st_mtime_ns, info.st_size)


def automated_projects(path):
    """The project folders in the history whose sessions a tool started, not a person.

    Maps each folder to the prompt it repeats.
    """
    prompts = collections.Counter()
    sessions = collections.defaultdict(set)
    texts = collections.defaultdict(collections.Counter)
    for rec, _ in history_records(path):
        project = rec.get("project")
        if not project:
            continue
        prompts[project] += 1
        sessions[project].add(rec.get("sessionId"))
        texts[project][(rec.get("display") or "").strip()] += 1
    found = {}
    for project, total in prompts.items():
        text, same = texts[project].most_common(1)[0]
        if (
            total >= AUTOMATION_MIN_PROMPTS
            and same >= AUTOMATION_SAME_PROMPT * total
            and total <= AUTOMATION_PROMPTS_PER_SESSION * len(sessions[project])
        ):
            found[project] = text
    return found


class Skip:
    """The project folders to leave out: automated ones, and the ones the user names."""

    def __init__(self, folders=(), patterns=()):
        self.folders = set(folders)
        self.patterns = list(patterns)

    def __call__(self, folder):
        if not folder:
            return False
        if folder in self.folders or any(folder.startswith(f.rstrip("/") + "/") for f in self.folders):
            return True
        name = Path(folder).name
        return any(fnmatch.fnmatch(folder, p) or fnmatch.fnmatch(name, p) for p in self.patterns)


def projects_to_skip(path, patterns=(), keep_automation=False):
    """What to leave out, and why, for each project folder in the history that is left out."""
    automated = {} if keep_automation else automated_projects(path)
    skip = Skip(automated, patterns)
    reasons = {folder: f'automated, nearly every session only sends "{text}"' for folder, text in automated.items()}
    for rec, _ in history_records(path):
        folder = rec.get("project")
        if folder and folder not in reasons and skip(folder):
            reasons[folder] = "matches --exclude"
    return skip, dict(sorted(reasons.items()))


def read_history(path, start, end, skip=None):
    """Numbers from the prompt history, or None if there are no prompts in range."""
    per_day = collections.Counter()
    hours = [0] * 24
    weekdays = [0] * 7
    projects = collections.Counter()
    project_sessions = collections.defaultdict(set)
    slash = collections.Counter()
    phrases = collections.Counter()
    sessions = set()
    lengths = []
    please = thanks = questions = pasted = late_night = 0

    for rec, when in history_records(path):
        if not in_range(when, start, end) or (skip and skip(rec.get("project"))):
            continue
        text = (rec.get("display") or "").strip()
        per_day[when.date().isoformat()] += 1
        hours[when.hour] += 1
        weekdays[when.weekday()] += 1
        if when.hour < 5:
            late_night += 1
        if rec.get("sessionId"):
            sessions.add(rec["sessionId"])
        project = Path(rec.get("project") or "").name
        if project:
            projects[project] += 1
            project_sessions[project].add(rec.get("sessionId"))
        if rec.get("pastedContents"):
            pasted += 1

        command = SLASH.match(text)
        if command:
            slash["/" + command.group(1)] += 1
            continue
        if not text:
            continue
        lengths.append(len(text))
        if text.endswith("?"):
            questions += 1
        if PLEASE.search(text):
            please += 1
        if THANKS.search(text):
            thanks += 1
        if len(text) <= 24 and len(text.split()) <= 3:
            phrases[text.lower()] += 1

    if not per_day:
        return None

    days = sorted(per_day)
    first, last = dt.date.fromisoformat(days[0]), dt.date.fromisoformat(days[-1])
    busiest = max(per_day.items(), key=lambda kv: kv[1])
    total = sum(per_day.values())
    return {
        "period": {
            "first": first.isoformat(),
            "last": last.isoformat(),
            "days": (last - first).days + 1,
        },
        "prompts": {
            "total": total,
            "sessions": len(sessions),
            "activeDays": len(per_day),
            "perDay": dict(sorted(per_day.items())),
            "typicalDay": round(statistics.median(per_day.values())),
            "busiestDay": {"date": busiest[0], "count": busiest[1]},
            "hours": hours,
            "weekdays": weekdays,
            "peakHour": hours.index(max(hours)),
            "peakWeekday": weekdays.index(max(weekdays)),
            "longestStreak": longest_streak(days),
            "lateNight": late_night,
            "typed": len(lengths),
            "medianLength": round(statistics.median(lengths)) if lengths else 0,
            "longest": max(lengths) if lengths else 0,
            "questions": questions,
            "please": please,
            "thanks": thanks,
            "pasted": pasted,
        },
        "projects": {
            "count": len(projects),
            "top": [
                {"name": k, "count": v, "sessions": len(project_sessions[k])}
                for k, v in projects.most_common(5)
            ],
        },
        "slash": top(slash, 5),
        "slashKinds": len(slash),
        "catchphrases": [
            {"name": k, "count": v} for k, v in phrases.most_common(5) if v >= 3
        ],
    }


def longest_streak(iso_days):
    best = run = 1
    best_end = run_end = dt.date.fromisoformat(iso_days[0])
    previous = run_end
    for iso in iso_days[1:]:
        day = dt.date.fromisoformat(iso)
        run = run + 1 if (day - previous).days == 1 else 1
        if run > best:
            best, best_end = run, day
        previous = day
    return {
        "days": best,
        "from": (best_end - dt.timedelta(days=best - 1)).isoformat(),
        "to": best_end.isoformat(),
    }


def parse_time(value):
    try:
        when = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None
    return when.astimezone().replace(tzinfo=None)


def command_name(command):
    """The program a shell command runs, or None if it isn't clear.

    "cd repo && git status" counts as git, because the cd only sets the folder.
    """
    for step in COMMAND_STEPS.split(command):
        for word in step.split():
            if ENV_ASSIGNMENT.match(word) or word in COMMAND_PREFIXES:
                continue
            name = word.rsplit("/", 1)[-1]
            if name in SETUP_COMMANDS:
                break
            return name if COMMAND_NAME.match(name) else None
    return None


def tool_label(name):
    """mcp__server__tool reads better as 'tool (server)'."""
    if name.startswith("mcp__"):
        parts = name.split("__")
        if len(parts) >= 3:
            return f"{parts[-1]} ({parts[1].replace('_', ' ')})"
    return name


def model_label(model):
    """claude-opus-5-5 becomes 'Opus 5.5'. Date suffixes are dropped."""
    parts = [p for p in re.split(r"[-_]", model.split("[")[0]) if p and p != "claude"]
    words = [p.capitalize() for p in parts if p.isalpha()]
    digits = [p for p in parts if p.isdigit() and len(p) < 6]
    if not words:
        return model
    return " ".join(words) + (" " + ".".join(digits) if digits else "")


def transcript_files(root):
    if not root.is_dir():
        return
    for path in root.rglob("*.jsonl"):
        if "memory" not in path.parts:
            yield path


def transcript_records(path):
    """The user, assistant and title records of one transcript file."""
    try:
        handle = path.open(encoding="utf-8", errors="replace")
    except OSError:
        return
    with handle:
        for line in handle:
            # Transcripts also hold large request records. Skip them before parsing.
            if not any(marker in line for marker in RECORD_MARKERS):
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict) and rec.get("type") in RECORD_TYPES:
                yield rec


class TranscriptCounts:
    """Running totals over the user and assistant records of all transcripts."""

    def __init__(self):
        self.tools = collections.Counter()
        self.shell = collections.Counter()
        self.extensions = collections.Counter()
        self.skills = collections.Counter()
        self.agent_types = collections.Counter()
        self.session_tools = collections.Counter()
        self.session_info = {}
        self.titles = {}
        self.usage = {}
        self.seen_tool_calls = set()
        self.files_edited = set()
        self.branches = set()
        self.days = set()
        self.thinking_ms = self.interruptions = self.tool_errors = self.edits = 0
        self.first = self.last = None

    def add(self, rec, when):
        self.first = when if self.first is None or when < self.first else self.first
        self.last = when if self.last is None or when > self.last else self.last
        self.days.add(when.date())
        session = rec.get("sessionId")
        if rec.get("gitBranch") and rec["gitBranch"] != "HEAD":
            self.branches.add((rec.get("cwd"), rec["gitBranch"]))
        if session and session not in self.session_info:
            self.session_info[session] = {
                "project": Path(rec.get("cwd") or "").name,
                "date": when.date().isoformat(),
            }
        message = rec.get("message") or {}
        if rec["type"] == "user":
            self.add_user_content(message.get("content"))
        else:
            self.add_reply(rec, message)

    def add_user_content(self, content):
        if isinstance(content, str):
            self.interruptions += content.startswith(INTERRUPTED)
            return
        for block in content or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_result" and block.get("is_error"):
                self.tool_errors += 1
            elif block.get("type") == "text":
                self.interruptions += str(block.get("text", "")).startswith(INTERRUPTED)

    def add_reply(self, rec, message):
        self.thinking_ms += rec.get("thinkingDurationMs") or 0
        model = message.get("model")
        # One reply is written as several records that repeat its usage.
        if message.get("id") and model and not model.startswith("<"):
            self.usage[message["id"]] = (model, message.get("usage") or {})
        for block in message.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                self.add_tool_call(block, rec.get("sessionId"))

    def add_tool_call(self, block, session):
        name = block.get("name") or "?"
        if name in BOOKKEEPING_TOOLS or block.get("id") in self.seen_tool_calls:
            return
        self.seen_tool_calls.add(block.get("id"))
        args = block.get("input") or {}
        self.tools[name] += 1
        self.session_tools[session] += 1
        if name == "Bash":
            program = command_name(str(args.get("command", "")))
            if program:
                self.shell[program] += 1
        elif name in EDIT_TOOLS:
            self.add_edit(args.get("file_path") or args.get("notebook_path"))
        elif name == "Skill" and args.get("skill"):
            self.skills[args["skill"]] += 1
        elif name in AGENT_TOOLS:
            self.agent_types[args.get("subagent_type") or "general-purpose"] += 1

    def add_edit(self, target):
        self.edits += 1
        if target:
            self.files_edited.add(target)
            self.extensions[Path(target).suffix or Path(target).name] += 1

    def share(self, names):
        total = sum(self.tools.values())
        return sum(self.tools[name] for name in names) / total if total else 0

    def models(self):
        """Replies and tokens per model, and token totals over all models."""
        per_model = collections.defaultdict(lambda: {"replies": 0, "outputTokens": 0})
        tokens = collections.Counter()
        for model, used in self.usage.values():
            entry = per_model[model_label(model)]
            entry["replies"] += 1
            entry["outputTokens"] += used.get("output_tokens") or 0
            tokens["input"] += used.get("input_tokens") or 0
            tokens["output"] += used.get("output_tokens") or 0
            tokens["cacheRead"] += used.get("cache_read_input_tokens") or 0
            tokens["cacheWrite"] += used.get("cache_creation_input_tokens") or 0
        ranked = sorted(
            ({"name": k, **v} for k, v in per_model.items()),
            key=lambda m: m["replies"],
            reverse=True,
        )
        return ranked[:4], dict(tokens)

    def biggest_session(self):
        if not self.session_tools:
            return None
        session, calls = self.session_tools.most_common(1)[0]
        return dict(self.session_info.get(session, {}), toolCalls=calls, title=self.titles.get(session))

    def result(self):
        if self.first is None:
            return None
        models, tokens = self.models()
        return {
            "first": self.first.date().isoformat(),
            "last": self.last.date().isoformat(),
            "days": (self.last.date() - self.first.date()).days + 1,
            "activeDays": len(self.days),
            "toolCalls": sum(self.tools.values()),
            "toolKinds": len(self.tools),
            "tools": [{"name": tool_label(k), "count": v} for k, v in self.tools.most_common(5)],
            "shares": {
                "shell": self.share(["Bash"]),
                "read": self.share(READ_TOOLS),
                "edit": self.share(EDIT_TOOLS),
                "agent": self.share(AGENT_TOOLS),
            },
            "toolErrors": self.tool_errors,
            "shell": top(self.shell, 5),
            "shellCalls": self.tools["Bash"],
            "edits": self.edits,
            "filesEdited": len(self.files_edited),
            "extensions": top(self.extensions, 3),
            "skills": top(self.skills, 3),
            "agents": sum(self.agent_types.values()),
            "agentTypes": top(self.agent_types, 3),
            "models": models,
            "replies": len(self.usage),
            "tokens": tokens,
            "novels": round(tokens.get("output", 0) / NOVEL_TOKENS, 1),
            "thinkingMs": self.thinking_ms,
            "interruptions": self.interruptions,
            "branches": len(self.branches),
            "biggestSession": self.biggest_session(),
        }


def read_transcripts(root, start, end, skip=None):
    """Numbers from the session transcripts, or None if there are none in range."""
    counts = TranscriptCounts()
    for path in transcript_files(root):
        for rec in transcript_records(path):
            if rec["type"] == "ai-title":
                counts.titles[rec.get("sessionId")] = rec.get("aiTitle")
                continue
            if skip and skip(rec.get("cwd")):
                continue
            when = parse_time(rec.get("timestamp"))
            if when is not None and in_range(when, start, end):
                counts.add(rec, when)
    return counts.result()


def persona(prompts, recent):
    """A two-part name: when the user works, and what the work mostly is."""
    hour = prompts["peakHour"]
    if 5 <= hour < 9:
        time_word = "Early-Morning"
    elif 9 <= hour < 12:
        time_word = "Mid-Morning"
    elif 12 <= hour < 14:
        time_word = "Lunch-Hour"
    elif 14 <= hour < 18:
        time_word = "Afternoon"
    elif 18 <= hour < 22:
        time_word = "Evening"
    else:
        time_word = "Late-Night"
    because = [f"Your busiest hour starts at {hour:02d}:00."]

    shares = (recent or {}).get("shares") or {}
    candidates = [
        ("Delegator", shares.get("agent", 0) * 4, "agent", "handed the work to another agent"),
        ("Shell Native", shares.get("shell", 0), "shell", "ran a shell command"),
        ("Investigator", shares.get("read", 0), "read", "read or searched files"),
        ("Rewriter", shares.get("edit", 0) * 1.5, "edit", "changed a file"),
    ]
    noun, score, key, what = max(candidates, key=lambda c: c[1])
    if score > 0:
        because.append(f"{round(shares[key] * 100)}% of Claude's tool calls for you {what}.")
    elif prompts["medianLength"] and prompts["medianLength"] < 50:
        noun = "Telegraphist"
        because.append(f"Your typical prompt is {prompts['medianLength']} characters long.")
    elif prompts["medianLength"] >= 200:
        noun = "Letter Writer"
        because.append(f"Your typical prompt is {prompts['medianLength']} characters long.")
    else:
        noun = "Regular"
        because.append(f"You showed up on {prompts['activeDays']} days.")
    return {"name": f"The {time_word} {noun}", "because": because}


def collect(year, skip=None):
    start = dt.datetime(year, 1, 1) if year else None
    end = dt.datetime(year + 1, 1, 1) if year else None
    base = config_dir()
    data = read_history(base / "history.jsonl", start, end, skip)
    if data is None:
        return None
    data["label"] = str(year) if year else "so far"
    recent = read_transcripts(base / "projects", start, end, skip)
    if recent:
        recent["partial"] = recent["days"] < FULL_COVERAGE * data["period"]["days"]
    data["recent"] = recent
    data["persona"] = persona(data["prompts"], recent)
    return data


def coverage_note(data):
    """What to tell the user when the transcript cards cover less than the rest, else None."""
    recent = data["recent"]
    if recent is None:
        return f"there are no session transcripts in this period, so the page leaves out {TRANSCRIPT_CARDS}"
    if recent["partial"]:
        return (
            f"the session transcripts only go back to {recent['first']}, so {TRANSCRIPT_CARDS} "
            f"cover {recent['days']} days and not the whole period"
        )
    return None


def build(data, out):
    template = Path(__file__).resolve().parent.parent / "assets" / "template.html"
    title = f"Claude Wrapped {data['label']}" if data["label"].isdigit() else "Claude Wrapped"
    # The numbers are embedded in a script element, so "<" must not appear in them as is.
    payload = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    page = template.read_text(encoding="utf-8")
    page = page.replace("__WRAPPED_TITLE__", title).replace("__WRAPPED_DATA__", payload)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return title


def main():
    today = dt.date.today()
    # In January people ask for the year that just ended.
    default_year = today.year if today.month > 1 else today.year - 1
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--year", type=int, default=default_year, help="year to cover (default: %(default)s)")
    parser.add_argument("--all", action="store_true", help="cover everything on disk, not one year")
    parser.add_argument("--out", type=Path, help="where to write the page")
    parser.add_argument("--json", action="store_true", help="print the numbers as JSON and write no page")
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="PATTERN",
        help="leave out projects whose folder or folder name matches PATTERN (* and ? work); can be repeated",
    )
    parser.add_argument(
        "--keep-automation",
        action="store_true",
        help="count projects that look automated too, instead of leaving them out",
    )
    args = parser.parse_args()

    year = None if args.all else args.year
    skip, excluded = projects_to_skip(config_dir() / "history.jsonl", args.exclude, args.keep_automation)
    data = collect(year, skip)
    if data is None:
        where = config_dir()
        scope = f"in {year}" if year else "at all"
        sys.exit(f"No prompts found {scope} in {where / 'history.jsonl'} or {where / 'projects'}.")
    if args.json:
        json.dump(data, sys.stdout, indent=2, ensure_ascii=False)
        return

    out = args.out or Path.cwd() / f"claude-wrapped-{data['label'].replace(' ', '-')}.html"
    title = build(data, out)
    period = data["period"]
    # The counts stay out of this output on purpose. The page is where they are shown.
    print(f"title: {title}")
    print(f"page: {out.resolve()}")
    print(f"covers: {period['first']} to {period['last']}")
    note = coverage_note(data)
    if note:
        print(f"note: {note}")
    for folder, reason in excluded.items():
        print(f"excluded: {folder} ({reason})")


if __name__ == "__main__":
    main()
