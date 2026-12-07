"""Offline tests for the counting in wrapped.py: python3 -I test_wrapped.py"""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wrapped as w  # noqa: E402

NOON = dt.datetime(2026, 3, 2, 12, 0)
LAST_DAY = NOON + dt.timedelta(days=29)


def write_jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def prompt(text, when=NOON, project="/home/me/repos/alpha", session="s1"):
    return {
        "display": text,
        "pastedContents": {},
        "project": project,
        "sessionId": session,
        "timestamp": int(when.timestamp() * 1000),
    }


def utc(when):
    return when.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def reply(blocks, message_id="msg_1", when=NOON, session="s1", output_tokens=100):
    return {
        "type": "assistant",
        "timestamp": utc(when),
        "sessionId": session,
        "cwd": "/home/me/repos/alpha",
        "gitBranch": "main",
        "message": {
            "id": message_id,
            "model": "claude-opus-5-5",
            "usage": {"input_tokens": 1, "output_tokens": output_tokens},
            "content": blocks,
        },
    }


def tool_call(name, args, call_id="toolu_1"):
    return {"type": "tool_use", "id": call_id, "name": name, "input": args}


def user(content, when=NOON, session="s1"):
    return {"type": "user", "timestamp": utc(when), "sessionId": session, "message": {"content": content}}


class TempDirTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)


class LongestStreakTest(unittest.TestCase):
    def test_counts_days_in_a_row(self):
        days = ["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-05"]

        streak = w.longest_streak(days)

        self.assertEqual(streak, {"days": 3, "from": "2026-01-01", "to": "2026-01-03"})

    def test_later_longer_run_wins(self):
        days = ["2026-01-01", "2026-01-02", "2026-01-10", "2026-01-11", "2026-01-12"]

        streak = w.longest_streak(days)

        self.assertEqual(streak, {"days": 3, "from": "2026-01-10", "to": "2026-01-12"})

    def test_single_day_is_a_streak_of_one(self):
        streak = w.longest_streak(["2026-01-01"])

        self.assertEqual(streak["days"], 1)

    def test_streak_crosses_a_month_end(self):
        streak = w.longest_streak(["2026-01-31", "2026-02-01"])

        self.assertEqual(streak["days"], 2)


class CommandNameTest(unittest.TestCase):
    def test_plain_command(self):
        self.assertEqual(w.command_name("git status"), "git")

    def test_cd_before_the_command_is_skipped(self):
        self.assertEqual(w.command_name("cd repo && git status"), "git")

    def test_environment_and_sudo_are_skipped(self):
        self.assertEqual(w.command_name("FOO=1 sudo /usr/bin/make build"), "make")

    def test_only_a_cd_gives_no_command(self):
        self.assertIsNone(w.command_name("cd repo"))

    def test_unclear_first_word_gives_no_command(self):
        self.assertIsNone(w.command_name("(cd repo && go test)"))


class LabelTest(unittest.TestCase):
    def test_model_name(self):
        self.assertEqual(w.model_label("claude-opus-5-5"), "Opus 5.5")

    def test_model_name_with_date_suffix(self):
        self.assertEqual(w.model_label("claude-3-5-sonnet-20241022"), "Sonnet 3.5")

    def test_model_name_with_context_suffix(self):
        self.assertEqual(w.model_label("claude-fable-5-1[1m]"), "Fable 5.1")

    def test_mcp_tool_name(self):
        self.assertEqual(w.tool_label("mcp__github__list_issues"), "list_issues (github)")

    def test_built_in_tool_name_is_kept(self):
        self.assertEqual(w.tool_label("Bash"), "Bash")


class ReadHistoryTest(TempDirTest):
    def read(self, records, start=None, end=None):
        path = self.dir / "history.jsonl"
        write_jsonl(path, records)
        return w.read_history(path, start, end)

    def test_counts_prompts_per_day(self):
        data = self.read([prompt("fix the test"), prompt("and the lint"), prompt("ship it", NOON + dt.timedelta(days=1))])

        self.assertEqual(data["prompts"]["perDay"], {"2026-03-02": 2, "2026-03-03": 1})

    def test_counts_prompts_per_hour_in_local_time(self):
        data = self.read([prompt("fix the test", dt.datetime(2026, 3, 2, 9, 30))])

        self.assertEqual(data["prompts"]["hours"][9], 1)

    def test_weekdays_start_on_monday(self):
        data = self.read([prompt("fix the test", dt.datetime(2026, 3, 2, 9, 30))])  # a Monday

        self.assertEqual(data["prompts"]["weekdays"][0], 1)

    def test_slash_command_is_counted_as_a_command(self):
        data = self.read([prompt("/model opus")])

        self.assertEqual(data["slash"], [{"name": "/model", "count": 1}])

    def test_slash_command_is_not_counted_as_typed_text(self):
        data = self.read([prompt("/model opus")])

        self.assertEqual(data["prompts"]["typed"], 0)

    def test_file_path_is_not_a_slash_command(self):
        data = self.read([prompt("/home/me/file.txt is broken")])

        self.assertEqual(data["slash"], [])

    def test_short_prompt_typed_three_times_is_listed(self):
        data = self.read([prompt("Yes"), prompt("yes"), prompt("yes "), prompt("ok"), prompt("ok")])

        self.assertEqual(data["catchphrases"], [{"name": "yes", "count": 3}])

    def test_long_repeated_prompt_is_not_listed(self):
        text = "please run the whole test suite again now"
        data = self.read([prompt(text), prompt(text), prompt(text)])

        self.assertEqual(data["catchphrases"], [])

    def test_projects_are_named_by_folder(self):
        data = self.read([prompt("a"), prompt("b", project="/home/me/repos/beta"), prompt("c")])

        self.assertEqual([p["name"] for p in data["projects"]["top"]], ["alpha", "beta"])

    def test_prompts_outside_the_year_are_left_out(self):
        records = [prompt("old", dt.datetime(2025, 12, 31, 23, 0)), prompt("new")]

        data = self.read(records, dt.datetime(2026, 1, 1), dt.datetime(2027, 1, 1))

        self.assertEqual(data["prompts"]["total"], 1)

    def test_broken_lines_are_skipped(self):
        path = self.dir / "history.jsonl"
        path.write_text("not json\n" + json.dumps(prompt("fix it")) + '\n{"display": "no time"}\n')

        data = w.read_history(path, None, None)

        self.assertEqual(data["prompts"]["total"], 1)

    def test_no_prompts_gives_none(self):
        self.assertIsNone(self.read([]))

    def test_missing_file_gives_none(self):
        self.assertIsNone(w.read_history(self.dir / "nothing.jsonl", None, None))


class ReadTranscriptsTest(TempDirTest):
    def read(self, records, name="alpha/s1.jsonl"):
        write_jsonl(self.dir / name, records)
        return w.read_transcripts(self.dir, None, None)

    def test_reply_written_as_two_records_is_counted_once(self):
        data = self.read([reply([{"type": "thinking"}]), reply([{"type": "text"}])])

        self.assertEqual((data["replies"], data["tokens"]["output"]), (1, 100))

    def test_tool_call_repeated_in_two_records_is_counted_once(self):
        call = tool_call("Read", {"file_path": "/x/a.go"})

        data = self.read([reply([call]), reply([call], message_id="msg_2")])

        self.assertEqual(data["toolCalls"], 1)

    def test_shell_command_is_counted_by_program(self):
        data = self.read([reply([tool_call("Bash", {"command": "cd repo && git status"})])])

        self.assertEqual(data["shell"], [{"name": "git", "count": 1}])

    def test_edited_file_is_counted_once_per_path(self):
        first = tool_call("Edit", {"file_path": "/x/a.go"}, "toolu_1")
        second = tool_call("Edit", {"file_path": "/x/a.go"}, "toolu_2")

        data = self.read([reply([first, second])])

        self.assertEqual((data["filesEdited"], data["edits"]), (1, 2))

    def test_edits_are_grouped_by_file_extension(self):
        data = self.read([reply([tool_call("Write", {"file_path": "/x/a.go"})])])

        self.assertEqual(data["extensions"], [{"name": ".go", "count": 1}])

    def test_bookkeeping_tool_is_left_out(self):
        data = self.read([reply([tool_call("SubagentHandback", {}), tool_call("Read", {}, "toolu_2")])])

        self.assertEqual([t["name"] for t in data["tools"]], ["Read"])

    def test_interruption_is_counted(self):
        data = self.read([reply([]), user("[Request interrupted by user]")])

        self.assertEqual(data["interruptions"], 1)

    def test_prompt_that_quotes_the_interruption_text_is_not_counted(self):
        data = self.read([reply([]), user("why does it say [Request interrupted by user]?")])

        self.assertEqual(data["interruptions"], 0)

    def test_failed_tool_call_is_counted(self):
        data = self.read([reply([]), user([{"type": "tool_result", "is_error": True}])])

        self.assertEqual(data["toolErrors"], 1)

    def test_biggest_session_carries_its_title(self):
        records = [
            {"type": "ai-title", "sessionId": "s1", "aiTitle": "Fix the flaky test"},
            reply([tool_call("Read", {})]),
        ]

        data = self.read(records)

        self.assertEqual(data["biggestSession"]["title"], "Fix the flaky test")

    def test_memory_folder_is_not_read(self):
        data = self.read([reply([tool_call("Read", {})])], name="alpha/memory/notes.jsonl")

        self.assertIsNone(data)

    def test_records_of_other_types_are_ignored(self):
        data = self.read([{"type": "api-request", "note": 'mentions "assistant"', "timestamp": utc(NOON)}])

        self.assertIsNone(data)

    def test_missing_folder_gives_none(self):
        self.assertIsNone(w.read_transcripts(self.dir / "nothing", None, None))


class AutomationTest(TempDirTest):
    PROBE = "/home/me/.local/share/SomeBar/Probe"

    def probe_sessions(self, n=25):
        return [prompt("/usage", project=self.PROBE, session=f"probe-{i}") for i in range(n)]

    def history(self, records):
        path = self.dir / "history.jsonl"
        write_jsonl(path, records)
        return path

    def test_project_sending_one_prompt_per_session_is_automated(self):
        path = self.history(self.probe_sessions())

        self.assertEqual(w.automated_projects(path), {self.PROBE: "/usage"})

    def test_person_repeating_a_short_prompt_is_not_automated(self):
        records = [prompt("exit", session=f"s{i}") for i in range(25)]
        records += [prompt(f"fix bug {i}", session=f"s{i}") for i in range(25)]

        self.assertEqual(w.automated_projects(self.history(records)), {})

    def test_few_repeated_sessions_are_not_automated(self):
        path = self.history(self.probe_sessions(5))

        self.assertEqual(w.automated_projects(path), {})

    def test_automated_project_is_left_out_of_the_history(self):
        path = self.history(self.probe_sessions() + [prompt("fix the test")])
        skip, _ = w.projects_to_skip(path)

        data = w.read_history(path, None, None, skip)

        self.assertEqual(data["prompts"]["total"], 1)

    def test_keep_automation_leaves_nothing_out(self):
        path = self.history(self.probe_sessions() + [prompt("fix the test")])

        _, excluded = w.projects_to_skip(path, keep_automation=True)

        self.assertEqual(excluded, {})

    def test_left_out_project_is_named_with_the_reason(self):
        path = self.history(self.probe_sessions())

        _, excluded = w.projects_to_skip(path)

        self.assertIn("/usage", excluded[self.PROBE])

    def test_exclude_pattern_matches_the_folder_name(self):
        path = self.history([prompt("a"), prompt("b", project="/home/me/repos/beta")])
        skip, excluded = w.projects_to_skip(path, ["bet?"])

        data = w.read_history(path, None, None, skip)

        self.assertEqual((data["prompts"]["total"], list(excluded)), (1, ["/home/me/repos/beta"]))

    def test_exclude_pattern_matches_the_whole_path(self):
        skip = w.Skip(patterns=["/home/me/scratch/*"])

        self.assertTrue(skip("/home/me/scratch/try-1"))

    def test_subfolder_of_a_left_out_project_is_left_out(self):
        skip = w.Skip(folders=[self.PROBE])

        self.assertTrue(skip(self.PROBE + "/sub"))

    def test_folder_that_only_starts_with_the_same_name_is_kept(self):
        skip = w.Skip(folders=[self.PROBE])

        self.assertFalse(skip(self.PROBE + "2"))

    def test_transcripts_of_a_left_out_project_are_not_counted(self):
        kept = reply([tool_call("Read", {})])
        left_out = dict(reply([tool_call("Bash", {"command": "ls"}, "toolu_2")], "msg_2"), cwd=self.PROBE)
        write_jsonl(self.dir / "projects" / "a" / "s1.jsonl", [kept, left_out])

        data = w.read_transcripts(self.dir / "projects", None, None, w.Skip(folders=[self.PROBE]))

        self.assertEqual([t["name"] for t in data["tools"]], ["Read"])


class PersonaTest(unittest.TestCase):
    PROMPTS = {"peakHour": 11, "medianLength": 41, "activeDays": 3}

    def test_name_joins_busiest_hour_and_main_kind_of_tool_call(self):
        recent = {"shares": {"shell": 0.66, "read": 0.09, "edit": 0.17, "agent": 0.02}}

        name = w.persona(self.PROMPTS, recent)["name"]

        self.assertEqual(name, "The Mid-Morning Shell Native")

    def test_without_transcripts_the_name_comes_from_prompt_length(self):
        name = w.persona(self.PROMPTS, None)["name"]

        self.assertEqual(name, "The Mid-Morning Telegraphist")

    def test_hour_after_midnight_counts_as_late_night(self):
        name = w.persona(dict(self.PROMPTS, peakHour=1), None)["name"]

        self.assertEqual(name, "The Late-Night Telegraphist")


class CollectAndBuildTest(TempDirTest):
    def collect(self, records):
        write_jsonl(self.dir / "history.jsonl", records)
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.dir)}):
            return w.collect(2026)

    def test_reads_the_folder_named_in_the_environment(self):
        data = self.collect([prompt("fix the test")])

        self.assertEqual(data["prompts"]["total"], 1)

    def test_without_transcripts_the_recent_part_is_empty(self):
        data = self.collect([prompt("fix the test")])

        self.assertIsNone(data["recent"])

    def test_page_holds_the_numbers_it_was_built_from(self):
        data = self.collect([prompt("fix the test")])
        out = self.dir / "page" / "index.html"

        w.build(data, out)

        embedded = out.read_text().split('id="data">', 1)[1].split("</script>", 1)[0]
        self.assertEqual(json.loads(embedded), data)

    def test_repeated_prompt_cannot_close_the_script_element(self):
        data = self.collect([prompt("</script><b>")] * 3)
        out = self.dir / "index.html"

        w.build(data, out)

        self.assertNotIn("</script><b>", out.read_text())

    def collect_month(self, replies):
        """A history of 30 days, with the given transcript records."""
        if replies:
            write_jsonl(self.dir / "projects" / "alpha" / "s1.jsonl", replies)
        return self.collect([prompt("start"), prompt("end", LAST_DAY)])

    def test_transcripts_shorter_than_the_history_are_marked_partial(self):
        data = self.collect_month([reply([], when=LAST_DAY)])

        self.assertTrue(data["recent"]["partial"])

    def test_transcripts_as_long_as_the_history_are_not_partial(self):
        data = self.collect_month([reply([]), reply([], "msg_2", LAST_DAY)])

        self.assertFalse(data["recent"]["partial"])

    def test_note_says_how_far_back_partial_transcripts_go(self):
        data = self.collect_month([reply([], when=LAST_DAY)])

        self.assertIn("only go back to 2026-03-31", w.coverage_note(data))

    def test_no_note_when_transcripts_cover_the_history(self):
        data = self.collect_month([reply([]), reply([], "msg_2", LAST_DAY)])

        self.assertIsNone(w.coverage_note(data))

    def test_note_says_when_there_are_no_transcripts(self):
        data = self.collect_month([])

        self.assertIn("no session transcripts", w.coverage_note(data))

    def test_title_names_the_year(self):
        data = self.collect([prompt("fix the test")])

        title = w.build(data, self.dir / "index.html")

        self.assertEqual(title, "Claude Wrapped 2026")


def desktop_prompt(content, when=NOON, session="d1", cwd="/home/me/repos/beta", uuid=None, **extra):
    rec = user(content, when, session)
    rec.update(cwd=cwd, uuid=uuid or f"{session}-{when.timestamp()}-{content!r:.20}", entrypoint="claude-desktop")
    rec.update(extra)
    return rec


class DesktopPromptsTest(TempDirTest):
    """The desktop app writes no history.jsonl, so prompts come from the transcripts."""

    def read(self, transcript, history=()):
        write_jsonl(self.dir / "projects" / "-home-me-repos-beta" / "d1.jsonl", transcript)
        if history:
            write_jsonl(self.dir / "history.jsonl", history)
        return w.read_history(self.dir / "history.jsonl", None, None)

    def test_typed_prompts_are_counted_without_a_history_file(self):
        data = self.read([desktop_prompt("fix the test"), desktop_prompt("thanks", when=NOON + dt.timedelta(hours=1))])

        self.assertEqual(data["prompts"]["total"], 2)
        self.assertEqual(data["projects"]["top"][0]["name"], "beta")

    def test_tool_results_and_injected_text_are_not_prompts(self):
        data = self.read([
            desktop_prompt("fix the test"),
            desktop_prompt([{"type": "tool_result", "content": "ok"}]),
            desktop_prompt("<system-reminder>hi</system-reminder>"),
            desktop_prompt("[Request interrupted by user]"),
            desktop_prompt("meta", isMeta=True),
            desktop_prompt("summary", isCompactSummary=True),
            desktop_prompt("subagent task", isSidechain=True),
        ])

        self.assertEqual(data["prompts"]["total"], 1)

    def test_messages_from_other_sessions_are_not_prompts(self):
        data = self.read([
            desktop_prompt("fix the test", origin={"kind": "human"}),
            desktop_prompt("Another Claude session says hi", origin={"kind": "peer"}),
            desktop_prompt("task done", origin={"kind": "task-notification"}),
        ])

        self.assertEqual(data["prompts"]["total"], 1)

    def test_slash_command_record_counts_as_the_command(self):
        data = self.read([desktop_prompt("<command-name>/compact</command-name>\n<command-args></command-args>")])

        self.assertEqual(data["slash"], [{"name": "/compact", "count": 1}])

    def test_text_blocks_with_an_image_are_a_prompt(self):
        data = self.read([desktop_prompt([{"type": "image"}, {"type": "text", "text": "what is this?"}])])

        self.assertEqual(data["prompts"]["questions"], 1)

    def test_record_copied_into_a_second_file_is_counted_once(self):
        record = desktop_prompt("fix the test", uuid="u1")
        write_jsonl(self.dir / "projects" / "-home-me-repos-beta" / "d2.jsonl", [record])

        data = self.read([record])

        self.assertEqual(data["prompts"]["total"], 1)

    def test_session_in_the_history_is_not_counted_twice(self):
        data = self.read([desktop_prompt("fix the test", session="s1")], history=[prompt("fix the test")])

        self.assertEqual(data["prompts"]["total"], 1)

    def test_session_missing_from_the_history_is_added(self):
        data = self.read([desktop_prompt("fix the test")], history=[prompt("fix the test")])

        self.assertEqual(data["prompts"]["total"], 2)
        self.assertEqual(data["prompts"]["sessions"], 2)

    def test_session_is_filed_under_the_folder_it_started_in(self):
        data = self.read([
            desktop_prompt("fix the test"),
            desktop_prompt("go on", when=NOON + dt.timedelta(minutes=5), cwd="/home/me/repos/beta/sub"),
        ])

        self.assertEqual(data["projects"]["top"], [{"name": "beta", "count": 2, "sessions": 1}])


if __name__ == "__main__":
    unittest.main()
