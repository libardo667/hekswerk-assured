"""Contract tests. The optional CLI check only lists hooks and never grants trust."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import tomllib
import unittest
from unittest.mock import patch

from assurance import codex
from assurance.policy import BRIEF


def envelope(name, **extra):
    return dict(hook_event_name=name, session_id="main", turn_id="turn",
                cwd=str(Path.cwd()), model="any", permission_mode="default",
                transcript_path=None, **extra)


class CodexAdapter(unittest.TestCase):
    def test_role_name_collisions(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            (home / "agents").mkdir()
            (home / codex.AGENT).write_text(codex.agent(BRIEF), encoding="utf-8")
            other = home / "agents" / "other.toml"
            other.write_text('name = "another"')
            codex.check_collision(home)
            other.write_text('name = "hekswerk_reviewer"')
            with self.assertRaisesRegex(ValueError, "other.toml"):
                codex.check_collision(home)
            other.unlink()
            config = home / "config.toml"
            config.write_text('[agents.hekswerk_reviewer]\ndescription = "other"')
            with self.assertRaisesRegex(ValueError, "config.toml"):
                codex.check_collision(home)
            config.write_text('invalid config')
            with self.assertRaisesRegex(ValueError, "cannot check"):
                codex.check_collision(home)

    def test_registration(self):
        with patch.dict(os.environ, {"CODEX_HOME": str(Path.cwd() / "codex home")}):
            self.assertEqual(codex.home(), Path.cwd() / "codex home")
        brief = BRIEF + '\nExample "quoted" path C:\\repo\\. Unicode λ'
        definition = tomllib.loads(codex.agent(brief))
        self.assertEqual(definition["name"], codex.ROLE)
        self.assertEqual(definition["developer_instructions"], brief)
        self.assertNotIn("sandbox_mode", definition)
        hooks = codex.registration("echo probe")["hooks"]
        self.assertEqual(set(hooks), {"UserPromptSubmit", "Interrupt", "Stop", "PreToolUse", "PostToolUse", "SubagentStop"})
        self.assertEqual(hooks["Interrupt"][0]["hooks"][0]["timeout"], 3)
        self.assertEqual(hooks["PostToolUse"][0]["matcher"], "^Bash$")

    def test_lifecycle(self):
        start = codex.normalize(envelope("UserPromptSubmit", prompt="fix"))
        self.assertEqual((start.kind, start.session, start.turn, start.prompt), ("start", "main", "turn", "fix"))
        stop = envelope("Stop", stop_hook_active=False, last_assistant_message=None)
        self.assertFalse(codex.normalize(stop).continued)
        self.assertTrue(codex.normalize({**stop, "stop_hook_active": True}).continued)
        self.assertEqual(codex.normalize({**stop, "aborted": True}).kind, "cancel")
        self.assertEqual(codex.normalize({**stop, "stop_reason": "cancelled"}).kind, "cancel")
        self.assertEqual(codex.normalize(envelope("Interrupt")).kind, "cancel")
        self.assertEqual(codex.response("review"), {"decision": "block", "reason": "review"})
        self.assertEqual(codex.response(None), {})

    def test_schema_drift(self):
        for event in [{}, envelope("Stop"), envelope("Stop", stop_hook_active="false"),
                      envelope("UserPromptSubmit", prompt=["drift"]), envelope("SubagentStop"),
                      envelope("PostToolUse", tool_name="Bash", tool_input=3)]:
            with self.subTest(event=event), self.assertRaises(ValueError):
                codex.normalize(event)
        self.assertIsNone(codex.normalize(envelope("PreModelRequest")))
        self.assertIsNone(codex.normalize(envelope("PostToolUse", tool_name="apply_patch")))

    def test_child_cannot_trigger_stop(self):
        child = {"agent_id": "child", "agent_type": codex.ROLE}
        self.assertIsNone(codex.normalize(envelope("Stop", **child, stop_hook_active=False)))
        self.assertIsNone(codex.normalize(envelope("SubagentStop", agent_type="explorer")))
        reviewer = envelope("SubagentStop", **child, stop_hook_active=False, agent_transcript_path=None)
        self.assertTrue(codex.normalize({**reviewer, "last_assistant_message": None}).failed)
        got = codex.normalize({**reviewer, "last_assistant_message": "No reproducer"})
        self.assertEqual((got.kind, got.output, got.failed), ("reviewer", "No reproducer", False))

    def test_command_evidence(self):
        bash = envelope("PostToolUse", tool_name="Bash", tool_input={"command": "run test"}, tool_use_id="c")
        for value, failed in [("Process exited with code 0\nOutput:\nok", False),
                              ("Process exited with code 41\nOutput:\nok", True),
                              ("Exit code: 1\nOutput:\nok", True),
                              ("Process running with session ID 8821", True),
                              ({"stdout": "ok", "exit_code": 0}, False),
                              ({"output": "ok", "exit_code": 2}, True), (None, True), ([], True)]:
            with self.subTest(value=value):
                event = codex.normalize({**bash, "tool_response": value})
                self.assertEqual((event.kind, event.command, event.failed), ("command", "run test", failed))

    @unittest.skipUnless(os.environ.get("ASSURANCE_TEST_CODEX") == "1", "opt-in local Codex discovery")
    def test_native_discovery_without_trust(self):
        exe = shutil.which("codex")
        self.assertIsNotNone(exe)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp).resolve()
            project = path / "unused workspace"
            home = path / "custom codex"
            project.mkdir()
            env = dict(os.environ, HOME=temp, USERPROFILE=temp, CODEX_HOME=str(home),
                       ASSURANCE_HOME=str(path / "assurance data"), ASSURANCE_BIN=str(path / "bin"))
            cli = [sys.executable, "-m", "assurance"]
            source = Path(__file__).resolve().parents[1]
            subprocess.run([*cli, "install", "--codex"], cwd=source, env=env, check=True,
                           stdout=subprocess.DEVNULL, timeout=15)
            installed = json.loads((home / "hooks.json").read_bytes())
            command = installed["hooks"]["Stop"][0]["hooks"][0]["command"]
            self.assertIn("assurance.pyz", command)
            with subprocess.Popen([exe, "app-server", "--stdio"], cwd=project, env=env,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, encoding="utf-8") as server:
                # stdin must remain open until the native server completes both requests.
                watchdog = threading.Timer(15, server.kill)
                watchdog.start()
                try:
                    def send(method, params=None, request=None):
                        message = {"method": method}
                        if params is not None:
                            message["params"] = params
                        if request is not None:
                            message["id"] = request
                        print(json.dumps(message), file=server.stdin, flush=True)
                        if request is not None:
                            for line in server.stdout:
                                packet = json.loads(line)
                                if packet.get("id") == request:
                                    return packet["result"]
                            self.fail(f"No response to {method}")
                    info = send("initialize", {"clientInfo": {"name": "probe", "version": "1"},
                                               "capabilities": {"experimentalApi": True}}, 1)
                    self.assertEqual(Path(info["codexHome"]).resolve(), home)
                    send("initialized")
                    result = send("hooks/list", {"cwds": [str(project)]}, 2)["data"][0]
                    self.assertEqual(result["errors"], [])
                    hooks = [h for h in result["hooks"] if h["command"] == command]
                    self.assertEqual(len(hooks), 6)
                    self.assertTrue(all(h["trustStatus"] == "untrusted" and h["enabled"] for h in hooks))
                    self.assertEqual({h["eventName"] for h in hooks}, {
                        "userPromptSubmit", "stop", "interrupt", "preToolUse", "postToolUse", "subagentStop"})
                finally:
                    server.stdin.close()
                    try:
                        server.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        server.kill()
                        raise
                    finally:
                        watchdog.cancel()
            subprocess.run([*cli, "uninstall", "--codex"], cwd=source, env=env, check=True,
                           stdout=subprocess.DEVNULL, timeout=15)
            self.assertFalse((home / "hooks.json").exists())
            self.assertFalse((home / codex.AGENT).exists())
