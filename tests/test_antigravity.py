"""Replay native Antigravity payloads. Runtime probes require explicit opt-in."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from assurance import antigravity as agy, lifecycle, policy


class NativeEvents(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.state = root / "state"
        self.repo = root / "workspace"
        self.repo.mkdir()
        self.common = dict(cwd=str(self.repo), workspacePaths=[str(self.repo)],
                           conversationId="c", rootConversationId="c",
                           lastUserInput="repair counter")
        self.normal = dict(hookEventName="Stop", executionNum=0, continuationActive=False,
                           fullyIdle=True, terminationReason="NO_TOOL_CALL", error="")
        self.begin = dict(hookEventName="PreInvocation", invocationNum=0, initialNumSteps=1)

    def event(self, raw, **changes):
        out = agy.response(lifecycle.handle(self.state, "antigravity", agy,
                                            self.common | raw | changes, None))
        if raw is self.begin:  # Every turn here runs some command.
            self.event(dict(hookEventName="PreToolUse", toolCall={"name":"run_command", "args":{"CommandLine":"make"}}),
                       **{k:v for k,v in changes.items() if k in self.common})
        return out

    def test_multiple_calls_and_same_next_prompt(self):
        self.event(self.begin)
        file = self.repo / "main"
        file.write_text("changed")
        self.event(self.begin, invocationNum=1, initialNumSteps=3, lastUserInput="changed metadata")
        self.assertEqual(self.event(self.normal)["decision"], "continue")
        self.event(self.begin, invocationNum=0, initialNumSteps=7)
        self.assertEqual(self.event(self.normal, executionNum=1, continuationActive=True), {})
        self.event(self.begin)
        # No child delivered the previous review. The same files are not
        # requested twice, until something changes or the user asks.
        self.assertNotIn("decision", self.event(self.normal))
        self.event(self.begin, lastUserInput="[assurance retry]")
        fresh = self.event(self.normal)
        self.assertIn('"main"', fresh["reason"])
        self.assertIn("Read-only", fresh["reason"])
        self.assertEqual(self.event(self.normal, executionNum=1, continuationActive=True), {})
        file.unlink()
        self.event(self.begin)
        self.assertEqual(self.event(self.normal), {})
        self.event(self.begin)
        file.write_text("changed again")
        self.assertEqual(self.event(self.normal)["decision"], "continue")

    def test_live_singular_dispatch_and_wait(self):
        self.event(self.begin)
        (self.repo / "main").write_text("fix")
        self.assertEqual(self.event(self.normal)["decision"], "continue")
        self.event(dict(hookEventName="PostToolUse", toolCall={"name":"invoke_subagent",
                        "args":{"TypeName":"hekswerk_reviewer", "Workspace":"inherit",
                                "Role":"Review", "Prompt":"check"}}, result="Created the following subagent"))
        self.assertFalse(self.event(self.normal, fullyIdle=False, continuationActive=True, executionNum=1))
        state = lifecycle.load(next((self.state / "sessions").glob("*.json")))
        self.assertEqual(state["status"], "review_requested")
        self.assertEqual(state["history"][0]["signal"], "dispatch")
        def deliver(tag):
            self.event(dict(hookEventName="PostToolUse", conversationId="child",
                            toolCall={"name":"send_message","args":{"Recipient":"c",
                                "Message":"assured-review-" + tag + " final findings"}}, result="Message sent"))
            return lifecycle.load(next((self.state / "sessions").glob("*.json")))["history"][0]
        self.assertEqual(deliver("unrelated")["signal"], "dispatch")
        self.assertEqual(deliver(state["token"] + "a")["signal"], "dispatch")
        self.assertEqual(deliver(state["token"])["signal"], "child_message")
        self.assertFalse(self.event(self.normal, terminationReason="USER_CANCELED", fullyIdle=False))
        self.assertFalse(self.event(self.normal))

    def test_cancel_during_initial_snapshot(self):
        from assurance import workspace
        real = workspace.snapshot

        def interrupted(*args):
            self.event(self.normal, terminationReason="USER_CANCELED")
            return real(*args)

        with patch.object(workspace, "snapshot", interrupted):
            self.event(dict(self.begin))  # The prompt alone, without this harness's command.
        (self.repo / "main").touch()
        self.assertFalse(self.event(self.normal))
        self.assertEqual(lifecycle.load(next((self.state / "sessions").glob("*.json")))["status"],
                         "cancelled")

    def test_busy_before_review_requires_normal_idle(self):
        self.event(self.begin)
        (self.repo / "main").touch()
        self.assertFalse(self.event(self.normal, fullyIdle=False))
        self.assertEqual(self.event(self.normal)["decision"], "continue")

    def test_missing_second_reviewer_cannot_defer_a_failure(self):
        self.event(self.begin)
        (self.repo / "main").touch()
        token = self.event(self.normal)["reason"].split("]")[0].split()[-1]
        self.event(dict(hookEventName="PostToolUse", toolCall={"name":"invoke_subagent",
                        "args":{"Subagents":[{"TypeName":agy.ROLE}] * 2}}, result="started"))
        message = f'assured-review-{token} final\nassured-pair-{token} [["x",1,1],["y",2,1]]'
        self.event(dict(hookEventName="PostToolUse", conversationId="child",
                        toolCall={"name":"send_message","args":{"Recipient":"c","Message":message}},
                        result="sent"))
        marker = f"assured-{token} unresolved failed"
        self.event(dict(hookEventName="PostToolUse", toolCall={"name":"run_command",
                        "args":{"CommandLine":"echo "+marker}}, result=marker))
        self.assertFalse(self.event(self.normal, executionNum=1, continuationActive=True))
        self.event(self.begin, lastUserInput="thanks")
        (self.repo / "later").touch()
        self.assertIn('"main"',self.event(self.normal).get("reason",""))

    def test_only_distinct_final_deliveries_support_review(self):
        for case in ("batch", "progress", "quote", "malformed", "complete"):
            with self.subTest(case=case):
                self.event(self.begin)
                (self.repo / "main").write_text(case)
                reason = self.event(self.normal)["reason"]
                token = reason.split("]")[0].split()[-1]
                count = 2 if case in ("batch", "complete") else 1
                self.event(dict(hookEventName="PostToolUse", toolCall={"name":"invoke_subagent",
                           "args":{"Subagents":[{"TypeName":agy.ROLE}] * count}}, result="started"))
                for i in range(count):
                    message = "still reviewing" if case == "progress" else "final findings"
                    if i == 0:
                        message += f'\nassured-pair-{token} [["x",1,1],["y",2,1]]'
                    prefix = "example " if case == "quote" else ""
                    sender = f"child-{i}" if case == "complete" else "child"
                    self.event(dict(hookEventName="PostToolUse", conversationId=sender,
                        toolCall={"name":"send_message","args":{"Recipient":"c",
                        "Message":f"{prefix}assured-review-{token} {message}"}},
                        result=None if case == "malformed" else "sent"))
                marker = f"assured-{token} clean passed"
                tag = "assured-check-" + token
                for cmd, output in [("check " + tag, tag + ' [["x",1,1,1],["y",2,2,1]]'),
                                    ("echo " + marker, marker)]:
                    self.event(dict(hookEventName="PostToolUse", toolCall={"name":"run_command",
                               "args":{"CommandLine":cmd}}, result=output))
                self.assertFalse(self.event(self.normal))
                state = lifecycle.load(next((self.state / "sessions").glob("*.json")))
                self.assertEqual(state["status"] == "review_reported", case == "complete")

    def test_no_resumption(self):
        cases = [{"terminationReason": value} for value in [
            "USER_CANCELED", "MAX_INVOCATIONS", "MAX_FORCED_INVOCATIONS",
            "MAX_TOKEN_BUDGET_EXCEEDED", "ERROR", "TERMINAL_STEP_TYPE",
            "TERMINAL_CUSTOM_HOOK", "INJECTED_RESPONSE", "NEW_REASON", None,
        ]]
        cases.extend([{"fullyIdle": "true"}, {"error": "failed"}])
        for i, override in enumerate(cases):
            with self.subTest(override=override):
                self.event(self.begin)
                (self.repo / "main").write_text(str(i))
                self.assertEqual(self.event(self.normal, **override), {})
                self.assertEqual(self.event(self.normal), {})

    def test_children_and_drift(self):
        self.assertIsNone(agy.normalize(self.common | self.begin | {"conversationId": "child"}))
        for path in ["/home/u/.gemini/antigravity/brain/id", r"C:\u\.gemini\antigravity-ide\brain\id"]:
            self.assertIsNone(agy.normalize(self.common | self.begin | {"transcriptPath": path}))
        path = "/home/u/.gemini/antigravity-cli/brain/id"
        self.assertEqual(agy.normalize(self.common | self.begin | {"transcriptPath": path}).kind, "start")
        for raw in [{"session_id": "c", "hook_event_name": "Stop"},
                    self.common | self.normal | {"rootConversationId": None},
                    self.common | self.begin | {"invocationNum": False},
                    self.common | self.normal | {"continuationActive": "no"}]:
            with self.assertRaises(ValueError):
                agy.normalize(raw)

    def test_post_tool_use(self):
        def tool(name, args, result):
            return agy.normalize(dict(**self.common, hookEventName="PostToolUse", result=result,
                                      toolCall={"name": name, "id": "1", "args": args}))
        info = {"Subagents": [{"TypeName": "research"}]}
        self.assertIsNone(tool("invoke_subagent", info, "started"))
        info["Subagents"].append({"TypeName": "hekswerk_reviewer"})
        self.assertEqual(tool("invoke_subagent", info, "started").kind, "reviewer")
        args = {"CommandLine": "run tests"}
        self.assertTrue(tool("run_command", args, "Command exited with code 1.").failed)
        self.assertFalse(tool("run_command", args, "Command exited with code 0.").failed)
        self.assertTrue(tool("run_command", args, "Command still running").failed)

    def test_paths_and_role(self):
        with patch.dict(os.environ, {"ASSURANCE_ANTIGRAVITY_HOME": str(self.state)}):
            self.assertEqual(agy.home(), self.state)
        definition = agy.agent(policy.BRIEF)
        self.assertIn(policy.BRIEF, definition)
        self.assertIn("mainAgent: false", definition)
        self.assertIn("excludeDefaultComponents: true", definition)
        self.assertNotIn("run_command", definition)
        hooks = agy.registration("probe")["hekswerk-assured"]
        self.assertEqual(hooks["Stop"][0]["command"], "probe")
        self.assertEqual(hooks["PostToolUse"][0]["hooks"][0]["command"], "probe")

    def test_existing_role(self):
        path = self.state / agy.AGENT
        path.parent.mkdir(parents=True)
        path.write_text(agy.agent(policy.BRIEF))
        agy.check_collision(self.state)
        for file in ("different.md", "old/agent.md"):
            other = path.parent / file
            other.parent.mkdir(exist_ok=True)
            other.write_text('---\nname: "hekswerk_reviewer" # owned elsewhere\n---')
            with self.assertRaises(ValueError):
                agy.check_collision(self.state)
            other.write_text('---\nname: mine\n---\nname: hekswerk_reviewer')
            agy.check_collision(self.state)


class LocalCLI(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.work = base / "work"
        self.work.mkdir()
        self.config = base / ".gemini/config"
        self.agent = self.config / agy.AGENT
        self.agent.parent.mkdir(parents=True)
        self.agent.write_text(agy.agent(policy.BRIEF), encoding="utf-8")
        self.env = {k: v for k, v in os.environ.items()
                    if k.upper() in ("PATH", "PATHEXT", "SYSTEMROOT", "TEMP", "TMP", "LANG")}
        self.env.update(HOME=str(base), USERPROFILE=str(base), AGY_CLI_DISABLE_AUTO_UPDATE="1")

    def cli(self, *args):
        return subprocess.run([shutil.which("agy") or "agy", *args], env=self.env, cwd=self.work,
                              capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)

    @unittest.skipUnless(os.getenv("ASSURANCE_VALIDATE_AGY") == "1", "opt-in local manifest validation")
    def test_loader(self):
        manifest = {"name": "probe", "version": "1.0.0", "description": "Disposable test"}
        (self.config / "plugin.json").write_text(json.dumps(manifest))
        hook = self.config / "hooks.json"
        hook.write_text(json.dumps(agy.registration("echo {}")))
        command = ("plugin", "validate", str(self.config), "--strict", "--json")
        result = self.cli(*command)
        self.assertEqual(result.returncode, 0, (result.stderr, result.stdout))
        found = json.loads(result.stdout)["components"]
        self.assertEqual((found["agents"], found["hooks"]), (1, 1))
        hook.write_text('{"broken":{"PreInvocation":[{}]}}')
        result = self.cli(*command)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("command", result.stdout)

    @unittest.skipUnless(os.getenv("ASSURANCE_DISCOVER_AGY") == "1", "opt-in local agy agents")
    def test_global_discovery(self):
        # Distinguish an empty agent catalog from a main-agent-only list.
        control = self.agent.with_name("visible-control.md")
        control.write_text("---\nname: visible-control\ndescription: Discovery probe\n"
                           "mainAgent: true\nsubagent: true\ntools: [read_file]\n---\n"
                           "You are a read-only discovery probe.\n")
        result = self.cli("agents")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("visible-control", result.stdout, "main-agent control absent from CLI listing")
        self.assertNotIn("hekswerk_reviewer", result.stdout)
        definition = self.agent.read_text(encoding="utf-8")
        self.agent.write_text(definition.replace("mainAgent: false", "mainAgent: true"), encoding="utf-8")
        result = self.cli("agents")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("hekswerk_reviewer", result.stdout)
