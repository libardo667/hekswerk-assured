"""Contract tests against event shapes captured from Claude Code 2.1.357."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from assurance import claude, installation, lifecycle
from assurance.policy import BRIEF

TAG = "assured-review-0123456789abcdef"


def envelope(name, **extra):
    return dict(hook_event_name=name, session_id="main", prompt_id="turn", cwd=str(Path.cwd()),
                transcript_path="/unused.jsonl", permission_mode="default", **extra)


def bash(name="PostToolUse", command="run test", **extra):
    return envelope(name, tool_name="Bash", tool_input={"command": command}, tool_use_id="c", **extra)


def result(stdout="", **extra):
    return dict(stdout=stdout, stderr="", interrupted=False, isImage=False, **extra)


class ClaudeAdapter(unittest.TestCase):
    def test_registration(self):
        with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(Path.cwd() / "other claude")}):
            self.assertEqual(claude.home(), Path.cwd() / "other claude")
        definition = claude.agent(BRIEF)
        self.assertIn(BRIEF, definition)
        tools = definition.split("tools: ")[1].splitlines()[0].split(", ")
        self.assertFalse({"Edit", "Write", "NotebookEdit", "Agent"} & set(tools))

    def test_role_name_collisions(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            (home / "agents/team").mkdir(parents=True)
            (home / claude.AGENT).write_text(claude.agent(BRIEF), encoding="utf-8")
            other = home / "agents/team/other.md"
            other.write_text("---\nname: another\n---\nname: hekswerk_reviewer\n")
            claude.check_collision(home)
            other.write_text('---\nname: "hekswerk_reviewer"\n---\n')
            with self.assertRaisesRegex(ValueError, "other.md"):
                claude.check_collision(home)

    def test_command_outcomes(self):
        for raw, failed in [
                (bash(tool_response=result("ok")), False),
                (bash(tool_response=result("")), False),
                (bash(tool_response=result("ok") | {"interrupted": True}), True),
                (bash(tool_response=result("ok", backgroundTaskId="b1")), True),
                (bash("PostToolUseFailure", error="Exit code 1", is_interrupt=False), True)]:
            with self.subTest(raw=raw):
                event = claude.normalize(raw)
                self.assertEqual((event.kind, event.command, event.failed), ("command", "run test", failed))
        self.assertIsNone(claude.normalize(envelope("PostToolUse", tool_name="Edit", tool_input={})))
        self.assertIsNone(claude.normalize(bash(tool_response=result("ok"), agent_id="child")))

    def test_ends_of_turn(self):
        def stop(tasks):
            return claude.normalize(envelope("Stop", stop_hook_active=False, background_tasks=tasks)).kind
        self.assertEqual(stop([]), "stop")
        self.assertEqual(stop([{"type": "subagent", "status": "running"}]), "busy")
        self.assertEqual(stop([{"type": "subagent", "status": "completed"}]), "stop")
        self.assertEqual(stop([{"type": "shell", "status": "running"}]), "stop")
        self.assertEqual(claude.normalize(envelope("StopFailure", error="rate_limit")).kind, "cancel")
        self.assertEqual(claude.normalize(bash("PostToolUseFailure", error="", is_interrupt=True)).kind, "cancel")

    def test_only_reviewers_supply_findings(self):
        def child(role, text):
            return claude.normalize(envelope("SubagentStop", agent_id="a", agent_type=role,
                                             stop_hook_active=False, last_assistant_message=text))
        self.assertIsNone(child("Explore", "found it"))
        self.assertEqual(child("general-purpose", TAG + " clean").signal, "child_result")
        self.assertTrue(child(claude.ROLE, None).failed)

    def test_schema_drift(self):
        missing = envelope("UserPromptSubmit", prompt="fix")
        del missing["prompt_id"]
        for event in [{}, missing, envelope("Stop"), envelope("Stop", stop_hook_active="false"),
                      envelope("Stop", stop_hook_active=False, background_tasks="none"),
                      bash(tool_response="text"), bash()]:
            with self.subTest(event=event), self.assertRaises(ValueError):
                claude.normalize(event)
        self.assertIsNone(claude.normalize(envelope("SessionStart")))


class MovingShell(unittest.TestCase):
    """Claude keeps a cd between tool calls. Later events then report the new cwd."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.data = base / "data"
        self.first, self.second = base / "first", base / "second"
        self.first.mkdir()
        self.second.mkdir()

    def send(self, name, cwd, turn="turn", **extra):
        raw = envelope(name, **extra) | {"cwd": str(cwd), "prompt_id": turn}
        out = lifecycle.handle(self.data, "claude", claude, raw, None)
        if name == "UserPromptSubmit":
            self.send("PreToolUse", cwd, turn, tool_name="Bash", tool_input={"command": "make"})
        return out

    def stop(self, cwd, turn="turn"):
        return self.send("Stop", cwd, turn, stop_hook_active=False)

    def test_change_is_reviewed_after_leaving_the_workspace(self):
        self.send("UserPromptSubmit", self.first, prompt="fix")
        (self.first / "edited").touch()
        self.assertIn('"edited"', self.stop(self.second))

    def test_messages_within_a_turn_keep_its_baseline(self):
        self.send("UserPromptSubmit", self.first, prompt="fix")
        (self.first / "early").touch()
        self.assertIsNone(self.send("UserPromptSubmit", self.second, prompt="<task-notification>"))
        self.assertIn('"early"', self.stop(self.second))

    def test_next_turn_follows_the_shell(self):
        self.send("UserPromptSubmit", self.first, prompt="fix")
        self.assertIsNone(self.stop(self.first))
        self.send("UserPromptSubmit", self.second, "next", prompt="fix")
        (self.second / "later").touch()
        self.assertIn('"later"', self.stop(self.first, "next"))


class SharedSettings(unittest.TestCase):
    def test_unrelated_settings_survive_upgrade_and_removal(self):
        mine = {"matcher": "compact", "hooks": [{"type": "command", "command": "guard"}]}
        settings = {"theme": "dark", "hooks": {"SessionStart": [mine], "Stop": [mine]}, "note": "a — b"}
        config = json.loads(json.dumps(settings))
        registration = claude.registration("assure")
        installation.merge("claude", config, registration)
        self.assertEqual(config["hooks"]["SessionStart"], [mine])
        self.assertEqual(set(config["hooks"]), {"SessionStart", *claude.EVENTS})
        self.assertIn("a — b".encode(), installation.render(config))
        installation.merge("claude", config, registration, True)
        self.assertEqual(config, settings)
