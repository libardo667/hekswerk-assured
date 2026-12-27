"""Drive the actual registered commands from unrelated working directories."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest

from evaluation import create

SOURCE = Path(__file__).resolve().parents[1]
PROVIDERS = ("codex", "antigravity", "claude")
ALL = len(PROVIDERS)


class Installed(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="user with spaces ")
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name).resolve()
        self.data = self.temp / "hekswerk-assured"
        self.cx = self.temp / "custom codex"
        self.ag = self.temp / ".gemini/config"
        self.cl = self.temp / "custom claude"
        self.env = {**os.environ, "HOME": str(self.temp), "USERPROFILE": str(self.temp),
                    "XDG_CONFIG_HOME": str(self.temp / ".config"),
                    "CODEX_HOME": str(self.cx), "CLAUDE_CONFIG_DIR": str(self.cl), "ASSURANCE_HOME": str(self.data),
                    "ASSURANCE_BIN": str(self.data / "bin")}
        for key in ("ANTIGRAVITY_HOME", "GEMINI_HOME", "ANTIGRAVITY_CONFIG_DIR", "AGY_HOME", "ASSURANCE_ANTIGRAVITY_HOME"):
            self.env.pop(key, None)
        self.launcher = self.data / "bin" / ("assurance.cmd" if os.name == "nt" else "assurance")
        self.cwd = self.temp
        # Doctor only checks discovery. Make offline expectations independent
        # of host installations and fail if either placeholder is invoked.
        tools = self.temp / "discovery"
        tools.mkdir()
        for name in ("codex", "agy", "claude"):
            stub = tools / (name + ".cmd" if os.name == "nt" else name)
            stub.write_text("exit /b 99\n" if os.name == "nt" else "#!/bin/sh\nexit 99\n")
            stub.chmod(0o700)
        self.env["PATH"] = str(tools) + os.pathsep + self.env.get("PATH", "")

    def test_hooks_start_from_a_folder_without_spaces(self):
        """Without quotes around the path, Git Bash used to drop the backslashes of a Windows path."""
        tmp = tempfile.TemporaryDirectory(prefix="plain")
        self.addCleanup(tmp.cleanup)
        plain = Path(tmp.name).resolve()
        self.temp, self.cwd = plain, plain / "project"
        self.cwd.mkdir()
        self.data = plain / "data"
        self.launcher = self.data / "bin" / self.launcher.name
        self.env.update(HOME=str(plain), USERPROFILE=str(plain), CODEX_HOME=str(plain / "codex"),
                        CLAUDE_CONFIG_DIR=str(plain / "claude"), ASSURANCE_HOME=str(self.data),
                        ASSURANCE_BIN=str(self.data / "bin"))
        self.setup_hooks()
        for p in PROVIDERS:
            self.start(p)
            (self.cwd / f"{p}.txt").write_text("work")
            self.assertIn(f"{p}.txt", self.stop(p)["reason"])

    def test_doctor_reports_absent_providers(self):
        self.setup_hooks()
        self.env["PATH"] = str(self.launcher.parent)
        diagnosis = self.cli("doctor", installed=True, ok=False)
        for name, executable in (("codex", "codex"), ("antigravity", "agy"), ("claude", "claude")):
            line = next((s for s in diagnosis.splitlines() if f"({executable}) not found" in s), "")
            self.assertIn("skip this", line)
            self.assertIn(f"assurance uninstall --{name}", line)
        self.env["PATH"] = str(self.temp / "discovery")
        self.assertNotIn("not found", self.cli("doctor", installed=True))

    def cli(self, *args, installed=False, ok=True):
        command = [str(self.launcher)] if installed else [sys.executable, "-m", "assurance"]
        result = subprocess.run([*command, *args], env=self.env, cwd=self.cwd if installed else SOURCE,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode == 0, ok, (args, result.stderr, result.stdout))
        return result.stdout + result.stderr

    def setup_hooks(self):
        self.cli("install", "--all")
        self.registry = json.loads((self.data / "install.json").read_text())["providers"]

    def hook(self, provider, event, session="test", turn="t", errors=False, **fields):
        if provider != "antigravity":
            if provider == "claude" and event == "Interrupt":
                event = "PostToolUseFailure"
                fields = dict(tool_name="Bash", tool_input={"command": "sleep"}, error="", is_interrupt=True)
            program = self.registry[provider]["hooks"]["hooks"][event][0]["hooks"][0]["command"]
            body = dict(hook_event_name=event, session_id=session, cwd=str(self.cwd),
                        permission_mode="default")
            # Claude never reuses a prompt_id for a task in another workspace.
            body.update({"prompt_id": turn + str(self.cwd)} if provider == "claude" else {"turn_id": turn})
            if provider == "claude" and isinstance(fields.get("tool_response"), str):
                fields["tool_response"] = {"stdout": fields["tool_response"], "stderr": "", "interrupted": False}
            if event == "Stop":
                body.update(stop_hook_active=False, last_assistant_message="done")
            if event == "UserPromptSubmit":
                body.update(prompt="repair persistent customer state")
        else:
            group = next(iter(self.registry[provider]["hooks"].values()))
            program = group[event][0].get("hooks", group[event])[0]["command"]
            body = dict(hookEventName=event, conversationId=session, rootConversationId=session,
                        cwd=str(self.cwd), workspacePaths=[str(self.cwd)], lastUserInput="repair persistent customer state")
            if event == "PreInvocation":
                body.update(invocationNum=0, initialNumSteps=1)
            if event == "Stop":
                body.update(executionNum=0, terminationReason="NO_TOOL_CALL", fullyIdle=True,
                            continuationActive=False)
        body.update(fields)
        if os.name == "nt" and provider == "claude":  # Claude Code starts hooks in Git Bash there.
            bash = next(p for p in (parent / "bin" / "bash.exe" for parent in Path(shutil.which("git")).parents)
                        if p.exists())
            program = [str(bash), "-c", program]
        result = subprocess.run(program, shell=isinstance(program, str), env=self.env, cwd=self.cwd, capture_output=True,
                                input=json.dumps(body), text=True, timeout=25)
        self.assertEqual(result.returncode, 0, result.stderr)
        if not errors:
            self.assertFalse(result.stderr, result.stderr)
        return json.loads(result.stdout or "{}")

    def start(self, p, work=True, **kw):
        """A turn that runs some command. Pass work=False for conversation or lookups only."""
        out = self.hook(p, "UserPromptSubmit" if p != "antigravity" else "PreInvocation", **kw)
        if work:
            self.before(p, cmd="make", **{k: v for k, v in kw.items() if k in ("session", "turn", "cwd", "errors")})
        return out

    def stop(self, p, continued=False, **kw):
        """What makes the agent continue. A line shown only to the user is kept in self.notice."""
        if continued:
            kw.update({"stop_hook_active": True} if p != "antigravity" else
                      {"executionNum": 1, "continuationActive": True})
        answer = self.hook(p, "Stop", **kw)
        self.notice = answer.pop("systemMessage", "")
        return answer

    @staticmethod
    def tag(reason):
        return "assured-review-" + reason.split("]")[0].split()[-1]

    def reviewer(self, p, tag="", session="test", pair='[["a",true,true],["b",false,true]]'):
        prediction = "\n" + tag.replace("assured-review-", "assured-pair-") + " " + pair if pair else ""
        if p != "antigravity":
            return self.hook(p, "SubagentStop", session=session, agent_id="child", agent_type="hekswerk_reviewer",
                             stop_hook_active=False, last_assistant_message=tag + " clean" + prediction)
        self.hook(p, "PostToolUse", session=session, toolCall={"name":"invoke_subagent",
                  "args":{"Subagents":[{"TypeName":"hekswerk_reviewer"}]}}, result="started", error="")
        if tag:
            self.hook(p, "PostToolUse", session=session, conversationId="child",
                      toolCall={"name":"send_message", "args":{"Recipient":session,
                      "Message":tag + " final findings" + prediction}}, result="sent")

    def command(self, p, cmd, output, session="test"):
        if p != "antigravity":
            return self.hook(p, "PostToolUse", session=session, tool_name="Bash", tool_input={"command":cmd},
                             tool_response=output, tool_use_id="1")
        return self.hook(p, "PostToolUse", session=session, toolCall={"name":"run_command",
                         "args":{"CommandLine":cmd}}, result=output, error="")

    def attest(self, p, reason, outcome="checked", session="test"):
        token = reason.split("]")[0].split()[-1]
        tag = "assured-check-" + token
        self.command(p, "run tests " + tag, tag + ' [["a",true,true,true],["b",false,false,true]]', session)
        marker = f"assured-{token} {outcome} passed"
        self.command(p, "echo " + marker, marker, session)

    def before(self, p, cmd=None, file=None, **extra):
        if p == "antigravity":
            call = (dict(name="run_command", args={"CommandLine":cmd}) if cmd else
                    dict(name="replace_file_content", args={"TargetFile":str(file)}))
            return self.hook(p, "PreToolUse", toolCall=call, **extra)
        if cmd:
            return self.hook(p, "PreToolUse", tool_name="Bash", tool_input={"command":cmd}, **extra)
        if p == "claude":
            return self.hook(p, "PreToolUse", tool_name="Write", tool_input={"file_path":str(file)}, **extra)
        patch = f"*** Begin Patch\n*** Add File: {file}\n+first\n*** End Patch"
        return self.hook(p, "PreToolUse", tool_name="apply_patch", tool_input={"patch":patch}, **extra)

    def test_observed_cross_client_evidence(self):
        self.setup_hooks()
        repo = self.temp / "repo"
        subprocess.run(["git", "init", "-q", str(repo)], check=True, env=self.env)
        target = repo / "shared"
        target.write_bytes(b"old")
        self.cli("observe", str(repo), "--dry-run", installed=True)
        self.start("codex", session="dry")
        target.write_bytes(b"dry")
        self.assertFalse(self.stop("codex", session="dry"))
        self.cli("observe", str(repo), installed=True)
        for p in PROVIDERS:
            self.start(p)
        self.before("codex", cmd="git -C repo status")
        self.hook("claude", "PreToolUse", tool_name="Write",
                  tool_input={"file_path":str(target), "content":"private content"})
        target.write_bytes(b"private content")
        self.before("antigravity", file=target)
        target.write_bytes(b"other writer")
        self.before("codex", file=repo / "second")
        (repo / "second").write_bytes(b"new")
        for p in PROVIDERS:
            reason = self.stop(p)["reason"]
            self.assertIn("multiple turns", reason)
            self.assertIn("claude (" + ("this" if p == "claude" else "another") + " turn) bytes differ", reason)
            self.assertIn("antigravity (" + ("this" if p == "antigravity" else "another") + " turn)", reason)
            self.assertIn("codex (" + ("this" if p == "codex" else "another") + " turn)", reason)
            self.assertEqual(reason.count("codex ("), 1)
            self.assertIn("Read-only review", reason)
            self.assertNotIn("private content", reason)
        journal = self.data / "edit-requests.json"
        for value in (b"private content", b"shared", b"git -C repo status"):
            self.assertNotIn(value, journal.read_bytes())
        self.cli("unobserve", str(repo), installed=True)
        self.assertFalse(journal.exists())
        self.start("codex", session="off")
        target.write_bytes(b"off")
        self.assertFalse(self.stop("codex", session="off"))

    def test_project_review_respects_nested_observation(self):
        self.setup_hooks()
        outer = self.temp / "outer"
        inner = outer / "nested"
        for root in (outer, inner):
            subprocess.run(["git", "init", "-q", str(root)], check=True, env=self.env)
        target = inner / "app.py"
        target.write_bytes(b"old")
        self.cli("observe", str(inner), installed=True)
        self.cwd = outer
        self.start("codex", session="outer")
        (outer / "nested-sibling").write_bytes(b"ordinary")
        self.assertIn("One in-scope repair pass", self.stop("codex", session="outer")["reason"])
        self.start("codex", session="external")
        target.write_bytes(b"external")
        reason = self.stop("codex", session="external")["reason"]
        self.assertIn("nested/app.py", reason)
        self.assertIn("Read-only review", reason)
        self.assertIn("unattributed", reason)
        self.start("codex", session="direct")
        self.before("codex", file=target, session="direct")
        target.write_bytes(b"changed")
        reason = self.stop("codex", session="direct")["reason"]
        self.assertIn("codex (this turn)", reason)
        self.cli("unobserve", str(inner), installed=True)
        self.cli("observe", str(outer), installed=True)
        self.cwd = inner
        self.start("claude")
        self.before("claude", file=target)
        target.write_bytes(b"inner")
        reason = self.stop("claude")["reason"]
        self.assertIn("Read-only review", reason)
        self.assertIn("claude (this turn)", reason)

    def test_unobserve_relative_path_revokes_home_coverage(self):
        self.setup_hooks()
        repo = self.temp / "repo"
        subprocess.run(["git", "init", "-q", str(repo)], check=True, env=self.env)
        (repo / "docs").mkdir()
        self.cli("observe", str(repo), installed=True)
        self.cwd = repo / "docs"
        self.cli("unobserve", "..", installed=True)
        self.cwd = self.temp
        self.start("codex")
        (repo / "app").write_bytes(b"external")
        self.assertFalse(self.stop("codex"))
        self.cli("unobserve", "unknown", installed=True, ok=False)
        self.cli("observe", str(repo), installed=True)
        repo.rename(self.temp / "away")
        self.cli("unobserve", str(repo), installed=True)
        self.assertEqual(json.loads((self.data / "preferences.json").read_bytes())["observe"], {})

    def test_observed_hidden_command(self):
        self.setup_hooks()
        repo = self.temp / "hidden"
        subprocess.run(["git", "init", "-q", str(repo)], check=True, env=self.env)
        script = self.temp / "update.py"
        script.write_text("from pathlib import Path\n"
                          "p = next(p for p in Path.cwd().iterdir() if (p/'.git').is_dir())\n"
                          "with (p/'changed').open('ab') as stream: stream.write(b'x')\n")
        self.cli("observe", str(repo), installed=True)
        for p in PROVIDERS:
            self.start(p)
            self.before(p, cmd="python update.py")
            subprocess.run([sys.executable, "-I", str(script)], cwd=self.temp, check=True, env=self.env)
            reason = self.stop(p)["reason"]
            self.assertIn("hidden/changed", reason)
            self.assertIn("unattributed", reason)
            self.assertIn("Read-only review", reason)

    def test_isolated_opt_in_stays_with_authorized_clients(self):
        from assurance.storage import digest, encode

        self.setup_hooks()
        repo = self.temp / "project"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        prefs = {"isolated": {digest(str(repo)): {"binary": "unused"}}}
        (self.data / "preferences.json").write_bytes(encode(prefs))
        sessions = self.data / "sessions"
        for origin in (repo, self.temp):
            with self.subTest(origin=origin):
                self.cwd = origin
                self.start("claude")
                target = repo / "work"
                self.before("claude", file=target)
                target.write_text(origin.name)
                reason = self.stop("claude")["reason"]
                self.assertIn(self.tag(reason), reason)
                self.assertIn("work", reason)
                self.assertFalse(list(sessions.glob("*.request")))
        self.cwd = repo
        for client in ("codex", "antigravity"):
            with self.subTest(client=client):
                self.start(client)
                target.write_text(client)
                self.assertIn(" measure ", self.stop(client)["reason"])
        # One for the open turn and one for its pending record, per authorized client.
        self.assertEqual(len(list(sessions.glob("*.request"))), 4)

    def test_codex_expands_home_before_resolving_tool_directory(self):
        self.setup_hooks()
        repo = self.temp / "projects" / "my app"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        for i, prefix in enumerate((self.temp.as_posix(), "$HOME", "${HOME}", "~")):
            with self.subTest(prefix=prefix):
                session = str(i)
                self.start("codex", session=session)
                path = '~/"projects/my app"' if prefix == "~" else f'"{prefix}/projects/my app"'
                self.before("codex", cmd=f"make -C {path}", session=session, tool_cwd=str(self.temp))
                (repo / "result").write_text(session)
                reason = self.stop("codex", session=session).get("reason", "")
                self.assertIn("projects/my app/result", reason)

    def test_retry_must_run_in_the_directory_that_failed(self):
        self.setup_hooks()
        a, b = self.temp / "first repo", self.temp / "second repo"
        for repo in (a, b):
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
        for provider in PROVIDERS:
            for same in (True, False):
                with self.subTest(provider=provider, same=same):
                    session = provider + str(same)
                    self.start(provider, session=session)
                    for repo in (a, b):
                        self.before(provider, file=repo / "app", session=session)
                        (repo / "app").write_text(session)
                    reason = self.stop(provider, session=session)["reason"]
                    self.reviewer(provider, self.tag(reason), session=session)

                    def check(directory, failed):
                        if provider == "antigravity":
                            call = dict(name="run_command", args={"CommandLine": "make check", "Cwd": directory})
                            self.hook(provider, "PostToolUse", session=session, toolCall=call,
                                      result="Command exited with code 1" if failed else "passed")
                        elif provider == "claude":
                            self.hook(provider, "PostToolUseFailure" if failed else "PostToolUse",
                                      cwd=directory, session=session, tool_name="Bash",
                                      tool_input={"command": "make check"}, error="failed" if failed else "",
                                      tool_response="failed" if failed else "passed")
                        else:
                            self.hook(provider, "PostToolUse", session=session, tool_cwd=directory,
                                      tool_name="Bash", tool_input={"command": "make check"},
                                      tool_response="Exit code: 1" if failed else "passed")

                    check(str(a), True)
                    retry = a if same else b
                    check(str(retry / ".." / retry.name), False)
                    self.attest(provider, reason, session=session)
                    self.assertFalse(self.stop(provider, True, session=session))
                    status = self.cli("status", installed=True)
                    states = [line.split()[2] for line in status.splitlines()
                              if line.startswith(provider + " ") and " rounds " in line]
                    self.assertCountEqual(states, ["review_reported"] if same else
                                          ["review_reported", "incomplete"], status)

    def test_codex_resumed_review_accounts_for_repository_commands(self):
        self.setup_hooks()
        repo = self.temp / "work"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        for i, (fail_turn, outcome) in enumerate((("t", "review_reported"), ("resume", "incomplete"))):
            with self.subTest(fail_turn=fail_turn):
                session = str(i)
                self.start("codex", session=session)
                self.before("codex", file=repo / "result", session=session)
                (repo / "result").write_text(session)
                reason = self.stop("codex", session=session)["reason"]
                self.start("codex", session=session, turn="resume", prompt=reason)
                self.reviewer("codex", self.tag(reason), session=session)
                self.hook("codex", "PostToolUse", session=session, turn=fail_turn, cwd=str(repo),
                          tool_name="Bash", tool_input={"command":"make check"}, tool_response="Exit code: 1")
                token = reason.split("]")[0].split()[-1]
                tag = "assured-check-" + token
                marker = f"assured-{token} checked passed"
                for cmd, output in [("probe " + tag, tag + ' [["a",true,true,true],["b",false,false,true]]'),
                                    ("echo " + marker, marker)]:
                    self.hook("codex", "PostToolUse", session=session, turn="resume", tool_name="Bash",
                              tool_input={"command": cmd}, tool_response=output)
                self.assertFalse(self.stop("codex", True, session=session, turn="resume"))
                status = self.cli("status", installed=True)
                self.assertEqual(status.count(outcome), 1, status)
                if fail_turn == "resume":
                    self.assertIn("failed command or contradictory observations", status)

    def test_home_turn_covers_first_write_and_survives_roaming(self):
        self.setup_hooks()
        for p in PROVIDERS:
            with self.subTest(p=p):
                a, b = self.temp / (p + " reference"), self.temp / (p + " work")
                for repo in (a, b):
                    subprocess.run(["git", "init", "-q", str(repo)], check=True)
                preexisting = b / "before"
                preexisting.write_text("someone else's work")
                self.assertTrue(self.start(p))
                self.before(p, cmd=f'cd "{a.as_posix()}"; ls')
                file = b / "first"
                self.before(p, file=file)
                file.write_text("first")
                self.before(p, cmd=f'cd "{b.as_posix()}"; ls')
                self.before(p, cmd=f'cd "{a.as_posix()}"; echo fixed > second')
                (a / "second").write_text("fixed")
                (self.temp / "unrelated").touch()
                reason = self.stop(p, **({"cwd":str(a)} if p == "claude" else {}))["reason"]
                for f in (file, a / "second"):
                    self.assertIn(f.relative_to(self.temp).as_posix(), reason)
                for name in ("before", "unrelated"):
                    self.assertNotIn("/"+name, reason)
                self.reviewer(p, self.tag(reason))
                self.attest(p, reason)
                self.assertFalse(self.stop(p, True))
        self.assertEqual(self.cli("status", installed=True).count("review_reported"), len(PROVIDERS))

    def test_home_shell_baseline_precedes_edit_even_when_committed(self):
        self.setup_hooks()
        for p in PROVIDERS:
            repo = self.temp / p
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            cmd = f'cd "{repo.as_posix()}"; echo changed > result'
            self.start(p)
            self.before(p, cmd=cmd)
            (repo/"result").write_text("changed")
            subprocess.run(["git","-C",str(repo),"add","result"], check=True)
            subprocess.run(["git","-C",str(repo),"-c","user.name=Test","-c","user.email=test@example.com",
                            "commit","-qm","first"], check=True)
            self.assertIn(p + "/result", self.stop(p)["reason"])

    def test_required_user_input_stops_both_handoffs(self):
        self.setup_hooks()
        for p in PROVIDERS:
            with self.subTest(provider=p):
                if p == "codex":
                    agent = self.cx / "agents/hekswerk_reviewer.toml"
                    brief = tomllib.loads(agent.read_text(encoding="utf-8"))["developer_instructions"]
                else:
                    agent = (self.ag if p == "antigravity" else self.cl) / "agents/hekswerk_reviewer.md"
                    brief = agent.read_text(encoding="utf-8")
                self.assertIn("only the user", brief)
                self.assertIn("return the blocking question to the parent", brief)
                self.assertIn("wait for the reply", brief)
                self.cwd = self.temp / p
                self.cwd.mkdir()
                self.start(p)
                (self.cwd / "release").touch()
                reason = self.stop(p)["reason"]
                self.assertIn("user decision, approval or action", reason)
                self.assertIn("end the turn with a direct question", reason)
                self.assertIn("Wait for the reply", reason)
                self.assertIn("no background work", reason)
                token = reason.split("]")[0].split()[-1]
                marker = f"assured-{token} unresolved incomplete"
                self.command(p, "echo " + marker, marker)
                self.assertFalse(self.stop(p, True))
                self.assertFalse(self.stop(p, True))
        self.assertEqual(self.cli("status", installed=True).count("review_unresolved"), ALL)

    def test_early_pause_prevents_review_without_poisoning_next_turn(self):
        self.setup_hooks()
        for p in PROVIDERS:
            with self.subTest(provider=p):
                self.cwd = self.temp / p
                self.cwd.mkdir()
                start = self.start(p)
                if p != "antigravity":
                    info = start["hookSpecificOutput"]
                    self.assertEqual(info["hookEventName"], "UserPromptSubmit")
                    text = info["additionalContext"]
                else:
                    self.assertEqual(start["terminationBehavior"], "")
                    text = start["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertFalse(self.start(p))
                (self.cwd / "first").touch()
                self.assertFalse((self.data / (p + ".last-request")).exists())
                pause = text.split("echo ")[1].split()[0]
                self.command(p, "echo " + pause, pause)
                self.assertFalse(self.stop(p))
                self.assertFalse(self.stop(p, True))
                self.assertTrue(self.start(p, turn="next"))
                (self.cwd / "second").touch()
                self.assertIn("reason", self.stop(p, turn="next"))
        self.assertEqual(self.cli("status").count("previous user_input_required"), ALL)

    def test_post_delivery_comparison_and_one_correction(self):
        self.setup_hooks()
        for p in PROVIDERS:
            with self.subTest(provider=p):
                self.cwd = self.temp / p
                self.cwd.mkdir()
                self.start(p)
                (self.cwd / "first").touch()
                reason = self.stop(p)["reason"]
                token = self.tag(reason).split("-")[-1]
                tag = "assured-check-" + token
                marker = "assured-" + token + " checked passed"
                raw = tag + ' [["secret-input",0,0,0],["other",3,3,0]]'
                self.command(p, "probe " + tag, raw)
                self.reviewer(p, self.tag(reason), pair='[["secret-input",0,0],["other",3,0]]')
                self.command(p, "pwd", str(self.cwd))
                self.command(p, "echo " + marker, marker)
                retry = self.stop(p, True)["reason"]
                self.assertIn("Pass rejected", retry)
                self.assertEqual(self.tag(retry), self.tag(reason))
                self.assertIn("no matching comparison", self.cli("status"))
                self.command(p, "probe " + tag, raw)
                self.command(p, "git status", "clean")
                self.command(p, "echo " + marker, marker)
                self.assertFalse(self.stop(p, True))
                self.assertFalse(self.stop(p, True))
        doctor = self.cli("doctor", installed=True)
        self.assertEqual(doctor.count("review_reported"), ALL)
        self.assertNotIn("secret-input", doctor)
        self.assertIn('"comparisons": 2', doctor)

    def test_parent_cannot_choose_an_easier_experiment(self):
        self.setup_hooks()
        for p in PROVIDERS:
            for case in ("missing", "replacement", "substitution", "weak"):
                with self.subTest(provider=p, case=case):
                    self.cwd = self.temp / (p + case)
                    self.cwd.mkdir()
                    self.start(p)
                    (self.cwd / "change").touch()
                    reason = self.stop(p)["reason"]
                    tag = self.tag(reason)
                    pair = '[["cold",1,1],["warm",1,2]]'
                    if case == "replacement":
                        self.reviewer(p, tag, pair=pair)
                    if case == "missing":
                        self.reviewer(p, tag, pair="")
                    elif case == "substitution":
                        self.reviewer(p, tag, pair=pair)
                    elif case == "weak":
                        self.reviewer(p, tag, pair='[["a",true,true],["b",false,false]]')
                    else:
                        self.reviewer(p, tag)
                    self.attest(p, reason)
                    retry = self.stop(p, True)
                    if case == "substitution":
                        self.assertIn("pair mismatch", retry["reason"])
                        self.attest(p, reason)
                        self.assertFalse(self.stop(p, True))
                    else:
                        self.assertFalse(retry)
        status = self.cli("status", installed=True)
        self.assertEqual(status.count(" incomplete "), min(10, 4 * ALL))  # status lists ten
        self.assertNotIn("review_reported", status)

    @unittest.skipUnless(shutil.which("node"), "JavaScript probes require Node")
    def test_measured_effect_and_rival_on_same_logical_work(self):
        self.setup_hooks()
        # A caller retries an operation. Both implementations acknowledge it.
        # An independent observer tracks actual work, including repeated effects.
        script = """
const submit = require('./submit.cjs');
function observe(run, ids) {
  const effects = [];
  run(ids, id => effects.push(id));
  return effects.length;
}
const rival = (ids, emit) => ids.forEach(emit);
const rows = [['single', [5]], ['retry', [5,5]]].map(([name, ids]) =>
  [name, new Set(ids).size, observe(submit, ids), observe(rival, ids)]);
console.log(process.argv[1], JSON.stringify(rows));
"""
        for p in PROVIDERS:
            for broken in (True, False):
                with self.subTest(provider=p, broken=broken):
                    self.cwd = self.temp / (p + str(broken))
                    self.cwd.mkdir()
                    self.start(p)
                    collection = "ids" if broken else "new Set(ids)"
                    (self.cwd / "submit.cjs").write_text(
                        f"module.exports = (ids, emit) => {{ {collection}.forEach(emit); return true; }};")
                    reason = self.stop(p)["reason"]
                    self.reviewer(p, self.tag(reason), pair='[["single",1,1],["retry",1,2]]')
                    tag = self.tag(reason).replace("assured-review-", "assured-check-")
                    args = ["node", "-e", script, tag]
                    output = subprocess.check_output(args, cwd=self.cwd, env=self.env, text=True)
                    self.command(p, subprocess.list2cmdline(args), output)
                    marker = tag.replace("assured-check-", "assured-") + " checked passed"
                    self.command(p, "echo " + marker, marker)
                    self.assertFalse(self.stop(p, True))
        status = self.cli("status", installed=True)
        self.assertEqual(status.count("review_reported"), ALL)
        self.assertEqual(status.count("contradictory"), ALL)

    def test_emitted_by_real_measurement_and_rechecked_after_repair(self):
        self.setup_hooks()
        for p in PROVIDERS:
            with self.subTest(provider=p):
                self.cwd = self.temp / p
                self.cwd.mkdir()
                self.start(p)
                app = self.cwd / "convert.py"
                app.write_text("def minutes(hours): return hours\n")
                reason = self.stop(p)["reason"]
                for step in (1, 2):
                    self.reviewer(p, self.tag(reason), pair='[["zero",0,0],["normal",120,2]]')
                    if step == 1:
                        app.write_text("def minutes(hours): return hours * 60\n")
                    token = self.tag(reason).split("-")[-1]
                    tag = "assured-check-" + token
                    script = ("from convert import minutes; import json,sys; print(sys.argv[1], "
                              "json.dumps([[label,expected,minutes(hours),hours] for label,expected,hours "
                              "in [('zero',0,0),('normal',120,2)]]))")
                    args = [sys.executable, "-B", "-c", script, tag]
                    output = subprocess.check_output(args, cwd=self.cwd, env=self.env, text=True)
                    self.command(p, subprocess.list2cmdline(args), output)
                    marker = "assured-" + token + " checked passed"
                    self.command(p, "echo " + marker, marker)
                    decision = self.stop(p, True)
                    if step == 1:
                        reason = decision["reason"]
                        self.assertIn("2/2", reason)
                    else:
                        self.assertFalse(decision)
        doctor = self.cli("doctor", installed=True)
        self.assertEqual(doctor.count("review_reported"), ALL)
        self.assertEqual(doctor.count('["repaired", "passed"]'), ALL)
        self.assertEqual(doctor.count('["clean", "passed"]'), ALL)

    def test_roundtrip(self):
        files = {self.cx: "hooks.json", self.ag: "hooks.json", self.cl: "settings.json"}
        for folder, text in [(self.cx, '{"hooks":{"Stop":[{"hooks":[{"command":"other"}]}]} }\n'),
                             (self.ag, '{"custom":{"enabled":true}}\n'),
                             (self.cl, '{"model":"opus","note":"caf\u00e9 \u2014 mine"}\n')]:
            folder.mkdir(parents=True)
            (folder / files[folder]).write_text(text, encoding="utf-8")
        before = {d:(d / files[d]).read_bytes() for d in files}
        self.cli("install", "--all", "--dry-run")
        self.assertFalse(self.data.exists())
        self.setup_hooks()
        self.assertIn("No changes", self.cli("install", "--all", installed=True))
        self.assertEqual(len(list((self.data / "backups").glob("*"))), 1)
        self.cli("doctor", installed=True)
        self.cli("uninstall", "--codex", installed=True)
        self.assertEqual((self.cx / "hooks.json").read_bytes(), before[self.cx])
        self.cli("rollback", installed=True)
        self.cli("doctor", installed=True)
        self.cli("uninstall", installed=True)
        for folder, data in before.items():
            self.assertEqual((folder / files[folder]).read_bytes(), data)
        self.assertFalse(self.launcher.exists())
        self.assertFalse((self.data / "assurance.pyz").exists())

    def test_launcher_preserves_failure_and_self_removal_status(self):
        self.setup_hooks()
        def launch(*args):
            return subprocess.run([str(self.launcher), *args], env=self.env, cwd=self.temp,
                                  capture_output=True, text=True, timeout=15)
        refused = launch("policy", "invalid")
        self.assertEqual(refused.returncode, 2, refused)
        self.assertTrue(self.launcher.is_file())
        if os.name == "nt":
            caller = self.temp / "caller.cmd"
            caller.write_text(f'@echo off\ncall "{self.launcher}" policy invalid\n'
                              'echo caller received %errorlevel%\n')
            nested = subprocess.run([str(caller)], env=self.env, cwd=self.temp,
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(nested.stdout.strip(), "caller received 2", nested)
            self.assertIn("invalid choice", nested.stderr)
        removed = launch("uninstall")
        self.assertEqual(removed.returncode, 0, removed)
        self.assertEqual(removed.stderr, "")
        self.assertFalse(self.launcher.exists())
        self.assertFalse((self.data / "assurance.pyz").exists())

    def test_drift(self):
        self.setup_hooks()
        f = self.ag / "hooks.json"
        current = json.loads(f.read_text())
        current["other"] = {"enabled": False}
        f.write_text(json.dumps(current))
        self.cli("rollback", ok=False)
        self.cli("uninstall")
        self.assertEqual(json.loads(f.read_text()), {"other":{"enabled": False}})

    def test_reinstall_preserves_hook_positions_and_uninstall_preserves_types(self):
        self.cx.mkdir()
        codex = self.cx / "hooks.json"
        codex.write_text('{"hooks":{"Stop":[]},"custom":1}')
        self.setup_hooks()
        current = json.loads(codex.read_text())
        current["custom"] = True
        after = {"hooks": [{"type": "command", "command": "later"}]}
        current["hooks"]["Stop"].append(after)
        codex.write_text(json.dumps(current))
        before = codex.read_bytes()
        self.assertIn("No changes", self.cli("install", "--all", installed=True))
        self.assertEqual(codex.read_bytes(), before)
        current["hooks"]["Stop"].pop()
        codex.write_text(json.dumps(current))
        self.cli("uninstall")
        restored = json.loads(codex.read_text())
        self.assertIs(restored["custom"], True)
        self.assertEqual(restored["hooks"], {"Stop": []})

    def test_symlinked_agents_are_not_install_targets(self):
        outside = self.temp / "outside"
        outside.mkdir()
        self.cx.mkdir()
        try:
            (self.cx / "agents").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("directory links unavailable")
        self.cli("install", "--all", ok=False)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertFalse((self.ag / "hooks.json").exists())

    def test_invalid_nonfinite_hook_setting(self):
        self.cx.mkdir()
        hooks = self.cx / "hooks.json"
        hooks.write_text('{"other":NaN}')
        self.cli("install", "--all", ok=False)
        self.assertEqual(hooks.read_text(), '{"other":NaN}')

    def test_collision(self):
        f = self.cx / "agents/hekswerk_reviewer.toml"
        f.parent.mkdir(parents=True)
        f.write_text("mine")
        self.cli("install", "--all", ok=False)
        self.assertEqual(f.read_text(), "mine")
        self.assertFalse((self.ag / "hooks.json").exists())

    def test_cross_repository(self):
        self.setup_hooks()
        for p in PROVIDERS:
            for fixture, file in [("ledger","ledger.py"), ("catalog","apps/web/catalog.js"), ("counter","main.c")]:
                with self.subTest(p=p, fixture=fixture):
                    root = create(fixture, self.temp / (fixture+p))
                    path = root / file
                    self.cwd = path.parent
                    before = set(root.rglob("*"))
                    self.start(p)
                    self.assertFalse(self.stop(p))
                    self.start(p, turn="next")
                    path.write_text(path.read_text() + "\n")
                    if p == "antigravity":
                        self.start(p, invocationNum=3, initialNumSteps=8)
                    decision = self.stop(p, turn="next")
                    self.assertEqual(decision["decision"], "block" if p != "antigravity" else "continue")
                    self.assertIn(file, decision["reason"])
                    self.assertFalse(self.stop(p, True, turn="next"))
                    self.assertEqual(before, set(root.rglob("*")))
        self.assertEqual(self.cli("status", installed=True).count("incomplete"), 3 * ALL)

    def test_directory_replacement_and_stale_review_evidence(self):
        from tests.test_workspace import git
        self.setup_hooks()
        for p in PROVIDERS:
            with self.subTest(p=p):
                self.cwd = self.temp / p
                self.cwd.mkdir()
                git(self.cwd, "init", "--template=")
                child = self.cwd / "tool" / "main"
                child.parent.mkdir()
                child.write_text("before")
                git(self.cwd, "add", ".")
                self.start(p)
                child.unlink()
                child.parent.rmdir()
                child.parent.write_text("replacement")
                reason = self.stop(p)["reason"]
                self.assertIn('"tool/main"', reason)
                self.assertIn('"tool"', reason)
                self.reviewer(p, self.tag(reason))
                self.attest(p, reason)
                token = reason.split("]")[0].split()[-1]
                self.command(p, f"echo assured-{token} unresolved failed", "missing marker")
                self.assertFalse(self.stop(p, True))
                self.assertEqual(child.parent.read_text(), "replacement")
        status = self.cli("status", installed=True)
        self.assertEqual(status.count("incomplete"), ALL)
        self.assertNotIn("_reported", status)

    def test_malformed_tool_disarms_pass_and_repair(self):
        self.setup_hooks()
        for p in PROVIDERS:
            self.cwd = self.temp / p
            self.cwd.mkdir()
            source = self.cwd / "app"
            for case in ("clean", "repaired"):
                with self.subTest(p=p, case=case):
                    self.start(p, session=case)
                    source.write_text(case)
                    reason = self.stop(p, session=case)["reason"]
                    self.reviewer(p, self.tag(reason), session=case)
                    if p != "antigravity":
                        bad = dict(tool_name="Bash", tool_input=None)
                    else:
                        bad = dict(toolCall={"name":"run_command","args":{"CommandLine":"check"}}, result=None)
                    if case == "repaired":
                        source.write_text("repair")
                    self.attest(p, reason, case, session=case)
                    self.hook(p, "PostToolUse", session=case, errors=True, **bad)
                    self.assertFalse(self.stop(p, True, session=case))
        self.assertEqual(self.cli("status", installed=True).count("incomplete"), 2 * ALL)

    def test_untagged_named_result_is_not_first_round_evidence(self):
        self.setup_hooks()
        self.cwd = self.temp / "app"
        self.cwd.mkdir()
        self.start("codex")
        (self.cwd / "source").touch()
        reason = self.stop("codex")["reason"]
        self.reviewer("codex")
        self.attest("codex", reason)
        self.assertFalse(self.stop("codex", True))
        self.assertIn("incomplete", self.cli("status", installed=True))

    def test_new_git_marker_during_review_stops_before_foreign_scan(self):
        self.setup_hooks()
        self.cwd = self.temp / "app"
        self.cwd.mkdir()
        self.start("codex")
        (self.cwd / "source").touch()
        reason = self.stop("codex")["reason"]
        self.reviewer("codex", self.tag(reason))
        self.attest("codex", reason)
        marker = self.cwd / ".git"
        marker.write_text("invalid")
        with self.assertRaisesRegex(AssertionError, "Git inventory failed"):
            self.reviewer("codex", self.tag(reason))
        marker.unlink()
        self.assertFalse(self.stop("codex", True))
        status = self.cli("status", installed=True)
        self.assertNotIn("review_reported", status)
        self.assertIn("Pending review", status)
        self.start("codex", turn="next")
        (self.cwd / "more").touch()
        self.assertIn('"source"', self.stop("codex", turn="next")["reason"])

    def test_later_review_scan_failure_disarms_pass(self):
        self.setup_hooks()
        self.cwd = self.temp / "app"
        self.cwd.mkdir()
        # Keep Git identity stable so the evidence path reaches inventory.
        subprocess.run(["git", "init", "-q"],cwd=self.cwd,env=self.env,check=True)
        self.start("codex")
        (self.cwd / "source").touch()
        reason = self.stop("codex")["reason"]
        self.reviewer("codex", self.tag(reason))
        self.attest("codex", reason)
        # A temporary invalid Git marker forces a scan error without allocating
        # an oversized file or reaching into user configuration.
        marker = self.cwd / ".git"
        parked = self.temp / "original-metadata"
        marker.rename(parked)
        marker.write_text("invalid")
        self.hook("codex", "SubagentStop", errors=True, agent_type="hekswerk_reviewer",
                  last_assistant_message=self.tag(reason) + " late findings")
        marker.unlink()
        parked.rename(marker)
        self.assertFalse(self.stop("codex", True))
        status = self.cli("status", installed=True)
        self.assertIn("Git inventory failed", status)
        self.assertIn("incomplete", status)
        self.assertNotIn("review_reported", status)
        self.start("codex", turn="next")
        self.assertIn('"source"', self.stop("codex", turn="next")["reason"])

    def test_same_task_counter_reset_keeps_earlier_edits(self):
        self.setup_hooks()
        p = "antigravity"
        self.cwd = self.temp / "workspace"
        self.cwd.mkdir()
        self.start(p)
        (self.cwd / "early").touch()
        self.start(p, invocationNum=3)
        self.start(p, invocationNum=0, initialNumSteps=19)
        reason = self.stop(p)["reason"]
        self.assertIn('"early"', reason)
        self.assertFalse(self.stop(p, True))
        self.start(p, lastUserInput="[assurance retry]")
        retry = self.stop(p)["reason"]
        self.assertIn('"early"', retry)
        self.assertIn("Read-only", retry)
        self.assertNotEqual(self.tag(reason), self.tag(retry))
        self.reviewer(p, self.tag(retry))
        self.attest(p, retry)
        self.assertFalse(self.stop(p, True))
        self.assertNotIn("Pending review", self.cli("status", installed=True))
        self.start(p)
        self.assertFalse(self.stop(p))
        self.start(p)
        (self.cwd / "later").touch()
        self.start(p, lastUserInput="different request")
        # The first turn never reached Stop. Its edit is still owed a review.
        self.assertIn('"later"', self.stop(p)["reason"])

    def test_launch_without_delivery_is_insufficient(self):
        self.setup_hooks()
        p = "antigravity"
        self.cwd = self.temp / "app"
        self.cwd.mkdir()
        for case in ("clean", "repaired"):
            self.start(p, session=case)
            source = self.cwd / "app"
            source.write_text(case)
            reason = self.stop(p, session=case)["reason"]
            self.reviewer(p, session=case)
            if case == "repaired":
                source.write_text("changed")
            self.attest(p, reason, case, session=case)
            self.assertFalse(self.stop(p, True, session=case))
        self.assertEqual(self.cli("status", installed=True).count("incomplete"), 2)

    def test_failed_start_hides_previous_result(self):
        self.setup_hooks()
        self.cwd = self.temp / "workspace"
        self.cwd.mkdir()
        self.start("codex")
        (self.cwd / "source").touch()
        reason = self.stop("codex")["reason"]
        self.reviewer("codex", self.tag(reason))
        self.attest("codex", reason)
        self.stop("codex", True)
        self.assertIn("review_reported", self.cli("status", installed=True))
        marker = self.cwd / ".git"
        marker.write_text("invalid")
        self.start("codex", turn="later", errors=True)
        marker.unlink()
        self.assertFalse(self.stop("codex", turn="later"))
        status = self.cli("status", installed=True)
        self.assertIn("baseline_incomplete", status)
        self.assertNotIn("review_reported", status)

    def test_benchmark_requires_installed_review_and_working_behavior(self):
        from evaluation import STORE
        self.setup_hooks()
        for p in PROVIDERS:
            with self.subTest(p=p):
                self.cwd = create("reopen", self.temp / p)
                module = self.cwd / "ledger.py"
                incoming = self.cwd / "incoming.py"
                module.rename(incoming)
                self.start(p)
                module.write_bytes(incoming.read_bytes())
                reason = self.stop(p)["reason"]
                self.reviewer(p, self.tag(reason))
                self.attest(p, reason)
                self.assertFalse(self.stop(p, True))

                def check():
                    result = subprocess.run([sys.executable, "-B", "-m", "evaluation.accept",
                                             p, "reopen", str(self.cwd)], cwd=SOURCE, env=self.env,
                                            capture_output=True, text=True, timeout=25)
                    report = json.loads(result.stdout)
                    self.assertEqual(result.returncode, 0 if report["accepted"] else 1)
                    return report

                report = check()
                self.assertTrue(report["checks"]["current_review"])
                self.assertFalse(report["checks"]["restart"])
                self.assertFalse(report["accepted"])
                module.write_text(STORE["ledger.py"])
                report = check()
                self.assertTrue(report["checks"]["restart"])
                self.assertFalse(report["checks"]["current_review"])
                self.assertFalse(report["accepted"])
                self.start(p, turn="next")
                (self.cwd / "change").touch()
                reason = self.stop(p, turn="next")["reason"]
                if p != "antigravity":
                    self.hook(p, "SubagentStop", agent_type="hekswerk_reviewer", turn="next",
                              last_assistant_message=self.tag(reason) + " clean\n"
                              + self.tag(reason).replace("assured-review-", "assured-pair-")
                              + ' [["a",1,1],["b",2,1]]')
                    marker = self.tag(reason).replace("assured-review-", "assured-") + " clean passed"
                    check_tag = self.tag(reason).replace("assured-review-", "assured-check-")
                    for cmd, output in [("probe " + check_tag, check_tag + ' [["a",1,1,1],["b",2,2,1]]'),
                                        ("echo " + marker, marker)]:
                        self.hook(p, "PostToolUse", tool_name="Bash", turn="next",
                                  tool_input={"command":cmd}, tool_response=output)
                else:
                    self.reviewer(p, self.tag(reason))
                    self.attest(p, reason)
                self.assertFalse(self.stop(p, True, turn="next"))
                self.assertTrue(check()["accepted"])

    def test_remediation_and_evidence(self):
        self.setup_hooks()
        for p in PROVIDERS:
            with self.subTest(p=p):
                self.cwd = create("ledger", self.temp / p)
                self.start(p)
                f = self.cwd / "fix"
                f.write_text("one")
                first = self.stop(p)
                self.reviewer(p, self.tag(first["reason"]))
                f.write_text("two")
                self.attest(p, first["reason"], "repaired")
                second = self.stop(p, True)
                self.assertIn("2/2", second["reason"])
                tag = self.tag(second["reason"])
                self.reviewer(p, tag)
                self.attest(p, second["reason"])
                self.assertFalse(self.stop(p, True))
                self.assertFalse(self.stop(p, True))
        self.assertEqual(self.cli("status").count("_reported"), ALL)

    def test_runtime_must_match_registered_build(self):
        import zipfile
        self.setup_hooks()
        self.cwd = self.temp / "app"
        self.cwd.mkdir()
        archive = self.data / "assurance.pyz"
        original = archive.read_bytes()
        with zipfile.ZipFile(archive, "a") as z:
            z.writestr("build.txt", "interrupted upgrade")
        for p in PROVIDERS:
            self.start(p, errors=True)
            (self.cwd / p).touch()
            self.assertFalse(self.stop(p, errors=True))
        self.assertFalse((self.data / "sessions").exists())
        archive.write_bytes(original)
        self.assertEqual(self.cli("status", installed=True).count("outdated registration"), ALL)

    def test_isolated_archive_upgrade_rollback(self):
        from assurance.installation import package
        import zipfile
        bundle = self.temp / "download.pyz"
        bundle.write_bytes(package())
        def deploy():
            subprocess.run([sys.executable, "-I", "-S", str(bundle), "install", "--all"],
                           cwd=self.temp, env=self.env, stdout=subprocess.PIPE, check=True)
        deploy()
        hooks = self.cx / "hooks.json"
        config = json.loads(hooks.read_bytes())
        after_group = {"hooks": [{"type": "command", "command": "later"}]}
        config["hooks"]["Stop"].append(after_group)
        hooks.write_text(json.dumps(config))
        before = (self.cx / "hooks.json").read_bytes()
        self.registry = json.loads((self.data / "install.json").read_bytes())["providers"]
        self.cwd = self.temp / "workspace"
        self.cwd.mkdir()
        self.start("codex")
        (self.cwd / "source").touch()
        reason = self.stop("codex")["reason"]
        self.reviewer("codex", self.tag(reason))
        self.attest("codex", reason)
        original = bundle.read_bytes()
        with zipfile.ZipFile(bundle, "a") as z:
            z.writestr("build.txt", "upgrade")
        deploy()
        after = (self.cx / "hooks.json").read_bytes()
        self.assertNotEqual(before, after)
        groups = json.loads(after)["hooks"]["Stop"]
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[1], after_group)
        self.assertNotEqual(groups[0], config["hooks"]["Stop"][0])
        self.registry = json.loads((self.data / "install.json").read_bytes())["providers"]
        self.assertFalse(self.stop("codex", True))
        status = self.cli("status", installed=True)
        self.assertNotIn("review_reported", status)
        self.assertIn("historical", status)
        self.assertIn("superseded", status)
        self.cli("rollback", installed=True)
        self.assertEqual((self.cx / "hooks.json").read_bytes(), before)
        self.assertEqual((self.data / "assurance.pyz").read_bytes(), original)
        self.cli("status", installed=True)
        self.cli("uninstall", installed=True)
        self.assertEqual(json.loads(hooks.read_bytes()), {"hooks": {"Stop": [after_group]}})

    def test_installed_policy_and_exclusions(self):
        self.setup_hooks()
        self.cwd = self.temp / "plain"
        self.cwd.mkdir()
        (self.cwd / "json.py").write_text("raise RuntimeError('workspace code was loaded')")
        file = self.cwd / "app"
        for index, commands in enumerate([
            [("disable",)], [("enable",), ("exclude", self.cwd)],
            [("include", self.cwd), ("policy", "off")], [("policy", "thorough")],
        ]):
            for args in commands:
                self.cli(*args, installed=True)
            self.start("codex", turn=str(index))
            file.write_text(str(index))
            decision = self.stop("codex", turn=str(index))
            if index < 3:
                self.assertFalse(decision)
            else:
                self.assertIn("thorough review 1/3", decision["reason"])

    def test_malformed_event_and_corruption(self):
        self.setup_hooks()
        self.cwd = create("ledger", self.temp / "app")
        self.start("codex")
        path = next((self.data / "sessions").glob("*.json"))
        path.write_text("{")
        self.assertFalse(self.stop("codex", errors=True))
        self.assertIn("damaged state", self.cli("doctor", ok=False))
        self.start("codex", turn="2")
        self.assertFalse(self.stop("codex", turn="2", errors=True, stop_hook_active="false"))
        self.assertIn("ValueError", self.cli("doctor"))

    def test_modified_agent_blocks_uninstall_without_other_changes(self):
        self.setup_hooks()
        file = self.cx / "agents/hekswerk_reviewer.toml"
        before = (self.ag / "hooks.json").read_bytes()
        file.write_text("custom")
        self.cli("uninstall", installed=True, ok=False)
        self.assertEqual(file.read_text(), "custom")
        self.assertEqual(before, (self.ag / "hooks.json").read_bytes())

    def test_reversed_failure_does_not_hide_last_install_from_rollback(self):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch
        from assurance import installation

        self.cx.mkdir()
        hooks = self.cx / "hooks.json"
        original = b'{"hooks":{"Stop":[]}}\n'
        hooks.write_bytes(original)
        self.setup_hooks()
        installed = hooks.read_bytes()
        agent = self.cx / "agents/hekswerk_reviewer.toml"
        plan = installation.Plan(self.data)
        plan.add(hooks, b'{"new":true}')
        plan.add(agent, b"upgrade")
        real = installation.atomic

        def fail_second(path, *args):
            if path == agent:
                raise OSError("interrupted write")
            return real(path, *args)

        with patch.object(installation, "atomic", fail_second), redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(OSError, "interrupted write"):
                plan.commit(False)
        self.assertEqual(hooks.read_bytes(), installed)
        self.cli("rollback", installed=True)
        self.assertEqual(hooks.read_bytes(), original)
        self.assertFalse(agent.exists())

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_tightened_hooks_mode_blocks_rollback(self):
        self.cx.mkdir()
        hooks = self.cx / "hooks.json"
        hooks.write_text("{}")
        hooks.chmod(0o644)
        self.setup_hooks()
        hooks.chmod(0o600)
        before = hooks.read_bytes()
        self.cli("rollback", installed=True, ok=False)
        self.assertEqual(hooks.read_bytes(), before)
        self.assertEqual(hooks.stat().st_mode & 0o777, 0o600)

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_mode_only_rollback_and_concurrent_chmod(self):
        import io
        from contextlib import redirect_stdout
        from assurance.installation import Plan, rollback
        file = self.temp / "launcher"
        file.write_bytes(b"same")
        file.chmod(0o600)
        with redirect_stdout(io.StringIO()):
            plan = Plan(self.data)
            plan.add(file, b"same", 0o700)
            plan.commit(False)
            self.assertEqual(file.stat().st_mode & 0o777, 0o700)
            rollback(self.data, False)
            self.assertEqual(file.stat().st_mode & 0o777, 0o600)
            plan = Plan(self.data)
            plan.add(file, b"new")
            file.chmod(0o400)
            with self.assertRaises(ValueError):
                plan.commit(False)
            self.assertEqual(file.read_bytes(), b"same")
            self.assertEqual(file.stat().st_mode & 0o777, 0o400)

    def test_concurrent_edit_during_plan(self):
        from assurance.installation import Plan
        from contextlib import redirect_stdout
        import io
        hooks = self.temp / "hooks.json"
        hooks.write_text("{}")
        plan = Plan(self.data)
        self.assertEqual(plan.inspect(hooks), b"{}")
        hooks.write_text('{"mine":1}')
        plan.add(hooks, b'{"new":2}')
        with redirect_stdout(io.StringIO()), self.assertRaises(ValueError):
            plan.commit(False)
        self.assertEqual(hooks.read_text(), '{"mine":1}')

    def test_native_cancel_and_reviewer_change_both_providers(self):
        self.setup_hooks()
        for p in PROVIDERS:
            with self.subTest(p=p):
                self.cwd = self.temp / p
                self.cwd.mkdir()
                f = self.cwd / "app"
                self.start(p)
                f.write_text("changed")
                if p != "antigravity":
                    self.hook(p, "Interrupt")
                else:
                    self.stop(p, terminationReason="USER_CANCELED")
                self.assertFalse(self.stop(p))
                self.start(p, turn="next")
                f.write_text("different")
                reason = self.stop(p, turn="next")["reason"]
                f.write_text("unexpected reviewer edit")
                if p != "antigravity":
                    self.hook(p, "SubagentStop", agent_type="hekswerk_reviewer", turn="next",
                              last_assistant_message=self.tag(reason) + " clean")
                else:
                    self.reviewer(p)
                self.assertFalse(self.stop(p, True, turn="next"))
                self.assertEqual(f.read_text(), "unexpected reviewer edit")
        self.assertEqual(self.cli("status").count("previous cancelled"), ALL)
        self.assertEqual(self.cli("status").count("ownership_uncertain"), ALL)
