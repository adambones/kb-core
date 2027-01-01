import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import export_session as exporter


SESSION = "00000000-0000-0000-0000-000000000001"
# Four hours behind UTC all year, so a rendered time never turns on the machine's own zone
ZONE = {"TZ": "Etc/GMT+4"}
NOW = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d-04:00"


def event(kind, **fields):
    return {"type": "event_msg", "payload": {"type": kind, **fields}}


def message(role, text):
    return event("item_completed", item={
        "type": "UserMessage" if role == "user" else "AgentMessage",
        "content": [{"type": "text" if role == "user" else "Text", "text": text}],
    })


class ExportSessionTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)

    def in_zone(self):
        patcher = patch.dict(os.environ, ZONE)
        patcher.start()
        # The C library rereads TZ only when told to, here and again once the patch has lifted
        time.tzset()
        self.addCleanup(time.tzset)
        self.addCleanup(patcher.stop)

    def export(self, path, out, check=True):
        return subprocess.run([
            sys.executable, str(Path(exporter.__file__)), path, "--title", "Export", "--out", str(out), "--user", "Reader",
        ], check=check, capture_output=True, text=True, env={**os.environ, **ZONE})

    def transcript(self, rows, path=None):
        path = path or self.root / "session.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
        return str(path)

    def test_modern_dialogue_excludes_internal_records_and_unfinished_reply(self):
        path = self.transcript([
            {"type": "session_meta", "payload": {"id": SESSION}},
            {"type": "response_item", "payload": {"role": "user", "content": "injected instructions"}},
            message("user", "Question"),
            {"type": "response_item", "payload": {"role": "user", "content": "Question"}},
            message("assistant", "Checking"),
            event("item_completed", item={"type": "Reasoning", "raw_content": "private reasoning"}),
            event("item_completed", item={"type": "CommandExecution", "aggregated_output": "tool output"}),
            {"type": "response_item", "payload": {"role": "assistant", "content": "duplicate answer"}},
            message("assistant", "Answer"),
            event("task_complete", last_agent_message="Answer"),
            message("user", "Next question"),
            message("assistant", "Still working"),
        ])
        with open(path, "a") as stream:
            stream.write('{"unfinished":')
        self.assertEqual(exporter.read_codex_session(path, "User", "Codex", set()), [
            ("User", "Question", None), ("Codex", "Checking\n\nAnswer", None), ("User", "Next question", None),
        ])

    def test_legacy_events_preserve_party_and_image(self):
        path = self.transcript([
            event("user_message", message="Guest\nA reply", images=["image"]),
            event("agent_reasoning", text="private"),
            event("agent_message", message="$export-session is available"),
            event("task_complete"),
        ])
        self.assertEqual(exporter.read_codex_session(path, "User", "Codex", {"Guest"}), [
            ("Guest", "A reply\n\n[image]", None), ("Codex", "$export-session is available", None),
        ])

    def test_export_commands_and_their_replies_are_omitted(self):
        for command in ("$export-session", "/export-session --title Export", "$export-session\nplease"):
            with self.subTest(command=command):
                path = self.transcript([
                    message("user", "Keep this"), message("assistant", "Answer"), event("task_complete"),
                    message("user", command), message("assistant", "Saved"), event("task_complete"),
                    message("user", "Continue"), message("assistant", "Continued"), event("task_complete"),
                ])
                self.assertEqual(exporter.read_codex_session(path, "User", "Codex", set()), [
                    ("User", "Keep this", None), ("Codex", "Answer", None), ("User", "Continue", None), ("Codex", "Continued", None),
                ])

    def test_modern_image_and_aborted_turn(self):
        path = self.transcript([
            event("item_completed", item={"type": "UserMessage", "content": [{"type": "localImage", "path": "photo.png"}]}),
            message("assistant", "Partial reply"), event("turn_aborted"),
        ])
        self.assertEqual(exporter.read_codex_session(path, "User", "Codex", set()), [
            ("User", "[image]", None), ("Codex", "Partial reply", None),
        ])

    def test_custom_home_lookup_path_detection_and_archive(self):
        for number, folder in enumerate(("sessions/2026/10/27", "archived_sessions")):
            with self.subTest(folder=folder):
                home = self.root / str(number)
                path = self.transcript([{"type": "session_meta", "payload": {"id": SESSION}}],
                                       home / folder / f"rollout-date-{SESSION}.jsonl")
                with patch.dict(os.environ, {"CODEX_HOME": str(home), "CLAUDE_CONFIG_DIR": str(home / "claude")}):
                    self.assertEqual(exporter.find_transcript(SESSION), (path, "Codex", SESSION))
                self.assertEqual(exporter.find_transcript(path), (path, "Codex", SESSION))

    def test_cli_reexport_keeps_original_path_resume_header_and_each_export_time(self):
        path = self.transcript([
            {"type": "session_meta", "payload": {"id": SESSION}},
            message("user", "Hello"), message("assistant", "World"), event("task_complete"),
        ])
        first, second = self.root / "first.md", self.root / "second.md"
        head, body = f"Session: {SESSION} · `codex resume {SESSION}`\n\nExported: ", "\n\n# Export\n\n**Reader:**\n\nHello\n\n**Codex:**\n\nWorld\n"
        self.assertEqual(self.export(path, first).stdout.strip(), str(first))
        self.assertRegex(first.read_text(), "^" + re.escape(head) + NOW + re.escape(body) + "$")
        # An earlier export made two zones east, which the next one has to keep, keep first and bring to its own offset
        first.write_text(head + "2026-12-28T19:27:10+02:00" + body)
        self.assertEqual(self.export(path, second).stdout.strip(), str(first))
        self.assertFalse(second.exists())
        self.assertRegex(first.read_text(), "^" + re.escape(head + "2026-12-28T13:27:10-04:00 · ") + NOW + re.escape(body) + "$")

    def test_an_export_of_no_known_session_starts_its_times_over(self):
        path = self.transcript([{"type": "user", "origin": {"kind": "human"}, "message": {"content": "Question"}}])
        out = self.root / "export.md"
        for _ in range(2):
            self.export(path, out)
            self.assertRegex(out.read_text(), "^Exported: " + NOW + "\n\n# Export\n")

    def test_a_time_that_cannot_be_read_leaves_the_earlier_export_whole(self):
        rows = [{"type": "session_meta", "payload": {"id": SESSION}}, message("user", "Hello"), event("task_complete")]
        path, out = self.transcript(rows), self.root / "export.md"
        self.export(path, out)
        earlier = out.read_text()
        self.transcript([*rows, {**message("user", "Again"), "timestamp": "yesterday"}])
        self.assertNotEqual(self.export(path, out, check=False).returncode, 0)
        self.assertEqual(out.read_text(), earlier)

    def test_a_codex_reply_takes_the_time_its_turn_ended(self):
        path = self.transcript([
            {**message("user", "Question"), "timestamp": "2026-12-16T15:12:08.347Z"},
            {**message("assistant", "Checking"), "timestamp": "2026-12-16T15:13:00.000Z"},
            {**message("assistant", "Answer"), "timestamp": "2026-12-16T15:21:30.000Z"},
            {**event("task_complete"), "timestamp": "2026-12-16T15:21:37.889Z"},
        ])
        self.assertEqual(exporter.read_codex_session(path, "User", "Codex", set()), [
            ("User", "Question", "2026-12-16T15:12:08.347Z"), ("Codex", "Checking\n\nAnswer", "2026-12-16T15:21:37.889Z"),
        ])

    def test_an_antigravity_reply_takes_the_time_of_its_last_tool_result(self):
        path = self.transcript([
            {"step_index": 1, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Question", "created_at": "2027-01-01T20:24:46Z"},
            {"step_index": 2, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Checking", "tool_calls": [{}],
             "created_at": "2027-01-01T20:24:54Z"},
            {"step_index": 3, "type": "GENERIC", "source": "MODEL", "content": "result", "created_at": "2027-01-01T20:25:30Z"},
        ])
        self.assertEqual(exporter.read_session(path, "User", "Gemini", set()), [
            ("User", "Question", "2027-01-01T20:24:46Z"), ("Gemini", "Checking", "2027-01-01T20:25:30Z"),
        ])

    def test_a_reply_and_a_block_carry_the_time_they_last_grew(self):
        path = self.transcript([
            {"type": "user", "origin": {"kind": "human"}, "timestamp": "2026-12-28T17:20:05.123Z", "message": {"content": "Question"}},
            {"type": "assistant", "timestamp": "2026-12-28T17:21:00.000Z",
             "message": {"content": [{"type": "text", "text": "Checking"}, {"type": "tool_use"}]}},
            {"type": "user", "timestamp": "2026-12-28T17:30:59.000Z", "message": {"content": [{"type": "tool_result"}]}},
            {"type": "user", "origin": {"kind": "human"}, "timestamp": "2026-12-28T18:02:00.000Z", "message": {"content": "First"}},
            {"type": "attachment", "timestamp": "2026-12-28T18:05:00.000Z",
             "attachment": {"type": "queued_command", "origin": {"kind": "human"}, "prompt": "Second"}},
        ])
        turns = exporter.read_session(path, "User", "Claude", set())
        self.assertEqual(turns, [
            ("User", "Question", "2026-12-28T17:20:05.123Z"), ("Claude", "Checking", "2026-12-28T17:30:59.000Z"),
            ("User", "First", "2026-12-28T18:02:00.000Z"), ("User", "Second", "2026-12-28T18:05:00.000Z"),
        ])
        self.in_zone()
        self.assertEqual(exporter.render("Title", None, "Claude", None, turns, ["2026-12-28T17:27:10.5Z"]),
                         "Exported: 2026-12-28T13:27:10-04:00\n\n# Title\n\n**User:** 2026-12-28T13:20-04:00\n\nQuestion\n\n"
                         "**Claude:** 2026-12-28T13:30-04:00\n\nChecking\n\n**User:** 2026-12-28T14:05-04:00\n\nFirst\n\nSecond\n")

    def test_a_block_whose_last_turn_has_no_time_carries_none(self):
        self.in_zone()
        turns = [("User", "First", "2026-12-28T18:02:00.123456789Z"), ("Claude", "Answer", "2026-12-28T18:03:00Z"), ("Claude", "More", None)]
        self.assertEqual(exporter.render("Title", None, "Claude", None, turns, ["2026-12-28T17:27:10Z"]),
                         "Exported: 2026-12-28T13:27:10-04:00\n\n# Title\n\n**User:** 2026-12-28T14:02-04:00\n\nFirst\n\n**Claude:**\n\nAnswer\n\nMore\n")

    def test_a_command_sent_twice_leaves_one_mirror_at_the_time_it_was_written(self):
        turns = [("User", "/transcribe memo.m4a", "2026-12-28T17:00:00Z"), ("User", "/transcribe memo.m4a", "2026-12-28T17:01:00Z"),
                 ("Claude", "> Words said\n\n---\n\nAnswer", "2026-12-28T17:03:00Z")]
        self.assertEqual(exporter.lift_mirrors(turns, "User", "Claude"), [
            ("User", "Words said", "2026-12-28T17:03:00Z"), ("Claude", "Answer", "2026-12-28T17:03:00Z"),
        ])

    def test_export_times_come_from_the_head_of_the_file_alone(self):
        out = self.root / "export.md"
        out.write_text("Session: id · resume\n\nExported: one · two\n\n# Title\n\n**User:**\n\nExported: three\n")
        self.assertEqual(exporter.exported(str(out)), ["one", "two"])
        out.write_text("Session: id · resume\n\n# Title\n\n**User:**\n\nExported: three\n")
        self.assertEqual(exporter.exported(str(out)), [])

    def test_model_is_the_one_behind_most_replies(self):
        claude = self.transcript([
            {"type": "assistant", "message": {"model": "claude-opus-5-5", "content": []}},
            {"type": "assistant", "message": {"model": "claude-opus-5-5", "content": []}},
            {"type": "assistant", "message": {"model": "claude-fable-5-1", "content": []}},
            {"type": "assistant", "isSidechain": True, "message": {"model": "claude-haiku-4-5-20251001", "content": []}},
            {"type": "assistant", "isSidechain": True, "message": {"model": "claude-haiku-4-5-20251001", "content": []}},
            {"type": "assistant", "isApiErrorMessage": True, "message": {"model": "<synthetic>", "content": []}},
        ], self.root / "claude.jsonl")
        codex = self.transcript([
            {"type": "turn_context", "payload": {"model": "gpt-6.1-sol"}},
            {"type": "turn_context", "payload": {"model": "gpt-6.1-sol"}},
        ], self.root / "codex.jsonl")
        notice = "The user changed setting `Model Selection` from None to Gemini 4 Argon (High). No need to comment on this change."
        gemini = self.transcript([
            {"step_index": 0, "type": "USER_INPUT", "content": f"<USER_SETTINGS_CHANGE>\n{notice}\n</USER_SETTINGS_CHANGE>"},
            {"step_index": 1, "type": "PLANNER_RESPONSE", "content": "Answer"},
        ], self.root / "gemini.jsonl")
        unnamed = self.transcript([{"step_index": 1, "type": "PLANNER_RESPONSE", "content": "Answer"}], self.root / "unnamed.jsonl")
        self.assertEqual(exporter.model_of(claude, "Claude"), "claude-opus-5-5")
        self.assertEqual(exporter.model_of(codex, "Codex"), "gpt-6.1-sol")
        self.assertEqual(exporter.model_of(gemini, "Gemini"), "Gemini 4 Argon (High)")
        self.assertIsNone(exporter.model_of(unnamed, "Gemini"))

    def test_model_word_drops_vendor_date_and_effort(self):
        for model, word in (("claude-opus-5-5", "opus-5-5"), ("claude-haiku-4-5-20251001", "haiku-4-5"),
                            ("gpt-6.1-sol", "gpt-6-1-sol"), ("Gemini 4 Argon (High)", "gemini-4-argon"), (None, "gemini")):
            with self.subTest(model=model):
                self.assertEqual(exporter.model_word(model, "Gemini"), word)

    def test_cli_names_a_file_in_a_folder_and_keeps_it_on_reexport(self):
        path = self.transcript([
            {"type": "session_meta", "payload": {"id": SESSION}},
            {"type": "turn_context", "payload": {"model": "gpt-6.1-sol"}},
            message("user", "Hello"), message("assistant", "World"), event("task_complete"),
        ])
        folder = self.root / "sessions"
        written = []
        for title in ("Core Housekeeping!", "Another title"):
            result = subprocess.run([
                sys.executable, str(Path(exporter.__file__)), path, "--title", title, "--out", f"{folder}/",
            ], check=True, capture_output=True, text=True)
            written.append(result.stdout.strip())
        today = datetime.date.today().isoformat()
        self.assertEqual(written, [str(folder / f"{today}-core-housekeeping-gpt-6-1-sol.md")] * 2)
        self.assertRegex(Path(written[0]).read_text(), "^" + re.escape(
            f"Session: {SESSION} · gpt-6.1-sol · `codex resume {SESSION}`\n\nExported: ") + r"\S+ · \S+\n\n# Another title\n")

    def test_existing_harnesses_still_export(self):
        fixtures = [
            [{"type": "user", "origin": {"kind": "human"}, "message": {"content": "Question"}},
             {"type": "assistant", "message": {"content": [{"type": "text", "text": "Answer"}]}}],
            [{"step_index": 1, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Question"},
             {"step_index": 2, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Answer"}],
        ]
        for rows in fixtures:
            with self.subTest(rows=rows):
                path = self.transcript(rows)
                self.assertEqual(exporter.read_session(path, "User", "Assistant", set()), [
                    ("User", "Question", None), ("Assistant", "Answer", None),
                ])

    def test_filename_collision_preserves_other_session(self):
        out = self.root / "existing.md"
        original = "Session: another-session · resume\n\nKeep me\n"
        out.write_text(original)
        with self.assertRaisesRegex(SystemExit, "already exists"):
            exporter.target(str(out), SESSION)
        self.assertEqual(out.read_text(), original)

    def test_source_transcript_cannot_be_overwritten_without_session_id(self):
        path = self.transcript([
            {"type": "user", "origin": {"kind": "human"}, "message": {"content": "Question"}},
        ])
        original = Path(path).read_text()
        result = subprocess.run([
            sys.executable, str(Path(exporter.__file__)), path,
            "--title", "Export", "--out", path,
        ], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("source transcript", result.stderr)
        self.assertEqual(Path(path).read_text(), original)


if __name__ == "__main__":
    unittest.main()
