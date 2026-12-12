#!/usr/bin/env python3
"""End-to-end verification tests for Neo claude-mem hooks, CLI, and plugin layout."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
HOOK_SCRIPT = PLUGIN_ROOT / "scripts" / "mem_hook.py"
CLI_SCRIPT = PLUGIN_ROOT / "scripts" / "mem_cli.py"


class TestNeoClaudeMem(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmpdir.name)
        self.plugin_data = self.tmp_path / "plugin_data"
        self.plugin_data.mkdir(parents=True, exist_ok=True)
        self.workspace_a = str(self.tmp_path / "workspace-alpha")
        self.workspace_b = str(self.tmp_path / "workspace-beta")

        self.env = os.environ.copy()
        self.env["PLUGIN_DATA"] = str(self.plugin_data)
        self.env.pop("NEO_MEM_DB", None)
        self.env["PYTHONIOENCODING"] = "utf-8"

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _run_hook(self, event: str, payload: dict | str) -> tuple[int, dict]:
        stdin_text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        proc = subprocess.run(
            [sys.executable, str(HOOK_SCRIPT), event],
            input=stdin_text,
            text=True,
            encoding="utf-8",
            capture_output=True,
            cwd=str(PLUGIN_ROOT),
            env=self.env,
            timeout=15,
        )
        parsed = json.loads(proc.stdout)
        return proc.returncode, parsed

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            text=True,
            encoding="utf-8",
            capture_output=True,
            cwd=str(PLUGIN_ROOT),
            env=self.env,
            timeout=15,
        )

    def test_plugin_manifest_and_hooks_schema(self) -> None:
        allowed_plugin_keys = {
            "name",
            "displayName",
            "version",
            "description",
            "logo",
            "suggestedPrompts",
            "author",
            "homepage",
            "repository",
            "disabled",
        }
        manifest = json.loads((PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))
        self.assertTrue(set(manifest.keys()).issubset(allowed_plugin_keys))
        self.assertEqual(manifest["name"], "neo-claude-mem")
        self.assertEqual(manifest["displayName"], "Neo claude-mem")
        self.assertEqual(manifest["version"], "1.0.0")
        self.assertIs(manifest["disabled"], True)
        self.assertEqual(len(manifest["suggestedPrompts"]), 3)

        hooks = json.loads((PLUGIN_ROOT / "hooks.json").read_text(encoding="utf-8"))
        self.assertIn("neo-claude-mem", hooks)
        spec = hooks["neo-claude-mem"]
        # Flat lists for SessionStart and Stop
        self.assertIsInstance(spec["SessionStart"], list)
        self.assertIn("command", spec["SessionStart"][0])
        self.assertIsInstance(spec["Stop"], list)
        self.assertIn("command", spec["Stop"][0])
        # Grouped matcher + hooks for PostToolUse
        self.assertIsInstance(spec["PostToolUse"], list)
        self.assertEqual(spec["PostToolUse"][0]["matcher"], "edit_file|write_file|run_command")
        self.assertIsInstance(spec["PostToolUse"][0]["hooks"], list)
        self.assertIn("command", spec["PostToolUse"][0]["hooks"][0])

        # Rules file: plain markdown, NO YAML frontmatter, < 3 KB
        rules_text = (PLUGIN_ROOT / "rules" / "AGENTS.md").read_text(encoding="utf-8")
        self.assertFalse(rules_text.lstrip().startswith("---"))
        self.assertLess(len(rules_text.encode("utf-8")), 3072)

        # Skill file: valid frontmatter with name: neo-mem
        skill_text = (PLUGIN_ROOT / "skills" / "neo-mem" / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(skill_text.startswith("---"))
        self.assertIn("name: neo-mem", skill_text)

    def test_session_start_empty_then_populated(self) -> None:
        code, out = self._run_hook(
            "session-start",
            {
                "conversationId": "conv-001",
                "workspacePaths": [self.workspace_a],
                "cwd": self.workspace_a,
                "hookEventName": "SessionStart",
            },
        )
        self.assertEqual(code, 0)
        self.assertEqual(out, {})

        # Save a memory for workspace A and one for workspace B
        res_a = self._run_cli(
            "save",
            "--workspace",
            self.workspace_a,
            "--tag",
            "architecture",
            "--importance",
            "9",
            "--title",
            "SQLite WAL concurrency decision",
            "--content",
            "Always enable WAL mode and busy_timeout=5000 for concurrent hooks.",
            "--json",
        )
        self.assertEqual(res_a.returncode, 0, res_a.stderr)

        res_b = self._run_cli(
            "save",
            "--workspace",
            self.workspace_b,
            "--tag",
            "decision",
            "--importance",
            "9",
            "--title",
            "Beta only secret architecture",
            "--content",
            "Should never leak into workspace alpha.",
            "--json",
        )
        self.assertEqual(res_b.returncode, 0, res_b.stderr)

        # SessionStart for workspace A must inject A's memory and NOT B's
        code2, out2 = self._run_hook(
            "session-start",
            {
                "conversationId": "conv-002",
                "workspacePaths": [self.workspace_a],
                "cwd": self.workspace_a,
                "hookEventName": "SessionStart",
            },
        )
        self.assertEqual(code2, 0)
        self.assertIn("injectSteps", out2)
        self.assertEqual(len(out2["injectSteps"]), 1)
        sys_msg = out2["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("SQLite WAL concurrency decision", sys_msg)
        self.assertNotIn("Beta only secret architecture", sys_msg)

    def test_post_tool_capture_privacy_and_noise_filtering(self) -> None:
        # 1. edit_file capture
        code, out = self._run_hook(
            "post-tool",
            {
                "conversationId": "conv-edit-1",
                "workspacePaths": [self.workspace_a],
                "cwd": self.workspace_a,
                "hookEventName": "PostToolUse",
                "stepIdx": 3,
                "toolCall": {
                    "id": "toolu_01",
                    "name": "edit_file",
                    "args": {
                        "Path": str(Path(self.workspace_a) / "src" / "auth.py"),
                        "Edits": [{"Target": "a", "Replacement": "b"}, {"Target": "c", "Replacement": "d"}],
                    },
                },
            },
        )
        self.assertEqual(code, 0)
        self.assertEqual(out, {})

        # 2. run_command with error + private tag + fake API key (must redact!)
        code, out = self._run_hook(
            "post-tool",
            {
                "conversationId": "conv-edit-1",
                "workspacePaths": [self.workspace_a],
                "cwd": self.workspace_a,
                "hookEventName": "PostToolUse",
                "stepIdx": 4,
                "error": "exit status 1: <private>TOP_SECRET_BLOCK</private> token=supersecret123 sk-live-abcdefghijklmnop1234",
                "toolCall": {
                    "id": "toolu_02",
                    "name": "run_command",
                    "args": {"CommandLine": "pytest tests/test_auth.py"},
                },
            },
        )
        self.assertEqual(code, 0)
        self.assertEqual(out, {})

        # 3. Trivial noise command (`ls`) should be skipped
        code, out = self._run_hook(
            "post-tool",
            {
                "conversationId": "conv-edit-1",
                "workspacePaths": [self.workspace_a],
                "cwd": self.workspace_a,
                "hookEventName": "PostToolUse",
                "stepIdx": 5,
                "toolCall": {
                    "id": "toolu_03",
                    "name": "run_command",
                    "args": {"CommandLine": "ls"},
                },
            },
        )
        self.assertEqual(code, 0)
        self.assertEqual(out, {})

        # Verify captured observations via CLI
        recent = self._run_cli("recent", "--workspace", self.workspace_a, "--json")
        self.assertEqual(recent.returncode, 0, recent.stderr)
        data = json.loads(recent.stdout)
        self.assertEqual(data["count"], 2)
        combined = json.dumps(data["results"], ensure_ascii=False)
        self.assertIn("src/auth.py", combined)
        self.assertIn("pytest tests/test_auth.py", combined)
        self.assertNotIn("TOP_SECRET_BLOCK", combined)
        self.assertNotIn("supersecret123", combined)
        self.assertNotIn("sk-live-abcdefghijklmnop1234", combined)

    def test_stop_hook_transcript_summary_and_upsert(self) -> None:
        transcript = self.tmp_path / "transcript.jsonl"
        lines = [
            json.dumps({"role": "user", "content": "Fix flaky JWT refresh test and update docs"}),
            json.dumps(
                {
                    "role": "assistant",
                    "content": "Fixed clock skew check in jwt_refresh.py and verified all tests pass.",
                    "toolCalls": [
                        {
                            "name": "write_file",
                            "args": {"Path": str(Path(self.workspace_a) / "src" / "jwt_refresh.py")},
                        }
                    ],
                }
            ),
            "not-valid-json-should-not-crash",
        ]
        transcript.write_text("\n".join(lines), encoding="utf-8")

        stop_payload = {
            "conversationId": "conv-stop-99",
            "workspacePaths": [self.workspace_a],
            "cwd": self.workspace_a,
            "transcriptPath": str(transcript),
            "lastUserInput": "Fix flaky JWT refresh test and update docs",
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
            "continuationActive": False,
            "hookEventName": "Stop",
        }
        code1, out1 = self._run_hook("stop", stop_payload)
        self.assertEqual(code1, 0)
        self.assertEqual(out1, {})

        # Calling stop a second time for same conversationId should upsert (not duplicate)
        code2, out2 = self._run_hook("stop", stop_payload)
        self.assertEqual(code2, 0)
        self.assertEqual(out2, {})

        summaries = self._run_cli(
            "recent", "--workspace", self.workspace_a, "--kind", "summary", "--json"
        )
        self.assertEqual(summaries.returncode, 0, summaries.stderr)
        data = json.loads(summaries.stdout)
        self.assertEqual(data["count"], 1)
        row = data["results"][0]
        self.assertEqual(row["tag"], "session")
        self.assertIn("JWT refresh", row["title"])
        self.assertIn("src/jwt_refresh.py", row["files"])
        self.assertIn("clock skew", row["content"])

    def test_hook_never_crashes_on_malformed_stdin(self) -> None:
        for ev in ("session-start", "post-tool", "stop", "unknown-event"):
            code, out = self._run_hook(ev, "{this is invalid json!!!")
            self.assertEqual(code, 0)
            self.assertEqual(out, {})

    def test_cli_full_lifecycle_save_search_timeline_stats_export_delete(self) -> None:
        ids: list[int] = []
        samples = [
            ("decision", 8, "Use SQLite FTS5 for search", "Porter tokenizer with unicode61 supports English and Cyrillic."),
            ("bugfix", 7, "Fix Windows UTF-8 stdin decoding", "Call sys.stdin.reconfigure(encoding='utf-8') on startup."),
            ("preference", 7, "Prefer compact Markdown tables", "Keep search index output concise to save tokens. Поддержка кириллицы."),
        ]
        for tag, imp, title, content in samples:
            r = self._run_cli(
                "save",
                "--workspace",
                self.workspace_a,
                "--tag",
                tag,
                "--importance",
                str(imp),
                "--title",
                title,
                "--content",
                content,
                "--json",
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            ids.append(json.loads(r.stdout)["id"])

        # FTS5 search including punctuation and Unicode
        s1 = self._run_cli("search", "UTF-8 stdin", "--workspace", self.workspace_a, "--json")
        self.assertEqual(s1.returncode, 0, s1.stderr)
        s1_data = json.loads(s1.stdout)
        self.assertGreaterEqual(s1_data["count"], 1)
        self.assertEqual(s1_data["results"][0]["id"], ids[1])

        s_ru = self._run_cli("search", "кириллицы", "--workspace", self.workspace_a, "--json")
        self.assertEqual(s_ru.returncode, 0, s_ru.stderr)
        self.assertEqual(json.loads(s_ru.stdout)["results"][0]["id"], ids[2])

        # Timeline around middle anchor
        tl = self._run_cli(
            "timeline", "--anchor", str(ids[1]), "--before", "2", "--after", "2", "--json"
        )
        self.assertEqual(tl.returncode, 0, tl.stderr)
        tl_data = json.loads(tl.stdout)
        self.assertEqual(tl_data["anchor_id"], ids[1])
        self.assertEqual([item["id"] for item in tl_data["items"]], ids)

        # Get full records by IDs
        got = self._run_cli("get", str(ids[0]), str(ids[2]), "--json")
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(json.loads(got.stdout)["count"], 2)

        # Stats
        st = self._run_cli("stats", "--workspace", self.workspace_a, "--json")
        self.assertEqual(st.returncode, 0, st.stderr)
        st_data = json.loads(st.stdout)
        self.assertEqual(st_data["total"], 3)
        self.assertTrue(st_data["fts5_enabled"])

        # Export & import into a fresh DB
        export_file = self.tmp_path / "export.json"
        ex = self._run_cli("export", "--workspace", self.workspace_a, "--output", str(export_file))
        self.assertEqual(ex.returncode, 0, ex.stderr)
        self.assertTrue(export_file.is_file())

        fresh_db = self.tmp_path / "imported.db"
        im = self._run_cli("--db", str(fresh_db), "import", str(export_file), "--json")
        self.assertEqual(im.returncode, 0, im.stderr)
        self.assertEqual(json.loads(im.stdout)["imported"], 3)

        # Delete
        dl = self._run_cli("delete", str(ids[0]), "--json")
        self.assertEqual(dl.returncode, 0, dl.stderr)
        self.assertEqual(json.loads(dl.stdout)["deleted"], 1)

        st_after = self._run_cli("stats", "--workspace", self.workspace_a, "--json")
        self.assertEqual(json.loads(st_after.stdout)["total"], 2)


if __name__ == "__main__":
    unittest.main()
