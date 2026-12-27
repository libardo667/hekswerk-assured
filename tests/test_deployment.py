"""Drive installed pre-tool commands. Only an unblocked test script can write the sentinel."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest

from tests import test_installed as installed


class Deployment(unittest.TestCase):
    def setUp(self):
        h = self.h = installed.Installed()
        h.setUp()
        self.addCleanup(h.doCleanups)
        h.setup_hooks()
        self.repo = h.temp / "live"
        h.cwd = self.repo
        subprocess.run(["git", "init", "-q", str(self.repo)], env=h.env, check=True)
        self.script = "deploy/install_worker.py"
        self.command = "python3 " + self.script
        self.marker = h.temp / "deployed"
        path = self.repo / self.script
        path.parent.mkdir()
        path.write_text("from pathlib import Path\nPath('../deployed').write_text(Path('version').read_text())\n")
        self.version = self.repo / "version"
        self.version.write_text("v1")
        self.guard = ("guard", str(self.repo), "--script", self.script,
                      "--service", "example-city", "--command", "npm run deploy")

    def denied(self, p, cmd=None, **kw):
        ans = self.h.before(p, cmd=cmd or self.command, **kw)
        if p == "antigravity":
            self.assertEqual(ans.get("decision"), "deny", ans)
            return ans["reason"]
        out = ans.get("hookSpecificOutput", {})
        self.assertEqual(out.get("hookEventName"), "PreToolUse", ans)
        self.assertEqual(out.get("permissionDecision"), "deny", ans)
        return out["permissionDecisionReason"]

    def attempt(self, p, turn="t"):
        ans = self.h.before(p, cmd=self.command, turn=turn)
        if not ans:
            subprocess.run([sys.executable, self.script], cwd=self.repo, env=self.h.env, check=True)
        else:
            self.assertIn("deny", json.dumps(ans))

    def finish(self, p):
        h = self.h
        reason = h.stop(p)["reason"]
        self.assertIn("Deployment review", reason)
        h.reviewer(p, h.tag(reason))
        h.attest(p, reason)
        self.denied(p)
        self.assertFalse(h.stop(p, True))
        self.assertIn("review_reported", h.cli("status", installed=True))

    def test_failed_snapshot_still_requires_review_before_deployment(self):
        h = self.h
        h.cli(*self.guard, installed=True)
        h.start("claude")
        self.version.write_text("changed")
        first = h.stop("claude")["reason"]
        h.reviewer("claude",h.tag(first))
        marker = "assured-"+first.split("]")[0].split()[-1]+" unresolved failed"
        h.command("claude","echo "+marker,marker)
        self.assertFalse(h.stop("claude",True))
        h.start("claude",turn="chat")
        self.assertFalse(h.stop("claude",turn="chat"))
        h.start("claude",turn="deploy")
        self.denied("claude",turn="deploy")
        reason = h.stop("claude",turn="deploy")["reason"]
        self.assertIn("Deployment review", reason)
        self.assertIn('"version"',reason)
        self.assertFalse(self.marker.exists())

    def test_denial_review_retry_and_drift(self):
        h = self.h
        h.cli(*self.guard, installed=True)
        for p in installed.PROVIDERS:
            with self.subTest(p=p):
                self.marker.unlink(missing_ok=True)
                h.start(p)
                self.attempt(p)
                self.assertFalse(self.marker.exists())
                self.finish(p)  # No edits this turn. An existing release still needs review.
                h.start(p, turn="approved")
                self.attempt(p, "approved")
                self.assertEqual(self.marker.read_text(), self.version.read_text())
                self.marker.unlink()
                self.version.write_text(self.version.read_text() + "!")
                self.attempt(p, "approved")
                self.assertFalse(self.marker.exists())
                self.assertIn("version", h.stop(p, turn="approved")["reason"])

    def test_returning_to_the_reviewed_files_needs_no_second_review(self):
        h = self.h
        h.cli(*self.guard, installed=True)
        h.start("claude")
        self.attempt("claude")
        self.finish("claude")
        for turn in ("cut off", "cut off again"):  # No Stop. The work stays pending.
            h.start("claude", turn=turn)
            self.version.write_text("draft")
        self.denied("claude", turn="cut off again")
        h.start("claude", turn="back")
        self.version.write_text("v1")
        self.attempt("claude", "back")
        self.assertEqual(self.marker.read_text(), "v1")

    def test_a_quoted_native_path_can_request_a_review(self):
        """Every absolute Windows path contains backslashes. Within quotes they are literal."""
        from assurance import deployment
        root = Path(os.path.realpath(self.h.temp / "back\\slash"))
        root.mkdir(parents=True)
        rule = dict(scripts=[self.script], services=[], commands=[], identity=[])
        def found(command):
            raw = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=str(self.h.temp),
                       tool_input=dict(command=command))
            return deployment.identify(raw, dict(enabled=True, policy="standard", guards={str(root): rule}))
        for quote in "'\"":
            place = quote + str(root) + quote
            self.assertEqual(found(f"cd {place} && {self.command}"), root)
            # Anything a shell could expand or continue still leaves the call unclear.
            for command in (f"cd {place} && {self.command} $X", f"cd {place} && {self.command} \\x",
                            f"cd {place}/* && {self.command}", f"cd {place} && {self.command} && make",
                            f"cd {place}\n{self.command}", f"cd {place} && cd .. && {self.command}"):
                self.assertIs(found(command), deployment.AMBIGUOUS, command)
        self.assertIs(found(f'cd "$HOME" && {self.command}'), deployment.AMBIGUOUS)
        self.assertIs(found(f'cd "`pwd`" && {self.command}'), deployment.AMBIGUOUS)

    def test_unrelated_pending_work_never_blocks_a_reviewed_deployment(self):
        h = self.h
        h.cli(*self.guard, installed=True)
        other = h.temp / "other"
        subprocess.run(["git", "init", "-q", str(other)], env=h.env, check=True)
        h.cwd = h.temp
        command = f"cd '{self.repo}' && {self.command}"
        h.start("claude", turn="earlier")
        h.before("claude", file=other / "unfinished", turn="earlier")
        (other / "unfinished").touch()
        self.assertTrue(h.stop("claude", turn="earlier"))
        self.assertFalse(h.stop("claude", True, turn="earlier"))
        h.start("claude")
        self.denied("claude", command)
        reason = h.stop("claude")["reason"]
        self.assertNotIn("other/unfinished", reason)
        h.reviewer("claude", h.tag(reason))
        h.attest("claude", reason)
        self.assertFalse(h.stop("claude", True))
        self.assertEqual(h.cli("status", installed=True).count("Pending review"), 1)
        h.start("claude", turn="approved")
        self.assertFalse(h.before("claude", cmd=command, turn="approved"))
        # Pending work in the deployed checkout itself still blocks it.
        self.version.write_text("changed")
        self.assertTrue(h.stop("claude", turn="approved"))
        self.assertFalse(h.stop("claude", True, turn="approved"))
        h.start("claude", turn="again")
        self.denied("claude", command, turn="again")

    def test_home_and_service_with_pending_changes(self):
        h = self.h
        h.cli(*self.guard, installed=True)
        h.cwd = h.temp
        h.start("claude")
        h.before("claude", file=self.version)
        self.version.write_text("v2")
        self.denied("claude", "systemctl --user restart example-city.service")
        self.finish("claude")
        h.cwd = self.repo
        h.start("claude", turn="reply")
        self.assertFalse(h.before("claude", cmd="systemctl --user restart example-city", turn="reply"))
        self.assertFalse(h.before("claude", cmd="npm run deploy", turn="reply"))
        h.start("claude", session="other")
        self.denied("claude", session="other")

    def test_compound_calls_and_read_only_mentions(self):
        h = self.h
        h.cli(*self.guard, installed=True)
        h.start("codex")
        for cmd in ("cat " + self.script, "git diff -- " + self.script,
                    "systemctl --user status example-city", "echo 'npm run deploy'"):
            self.assertFalse(h.before("codex", cmd=cmd))
        for cmd in ("timeout 100 $M/.venv/bin/python $M/" + self.script + " > $S/install.log 2>&1",
                    "git -C $M merge --ff-only candidate && systemctl --user restart example-city",
                    "npm run deploy && echo success", "bash -lc 'npm run deploy'",
                    "python3 -u ./" + self.script, "systemctl restart example-city.service"):
            with self.subTest(cmd=cmd):
                self.denied("codex", cmd)

    def test_home_inspections_and_attempts_without_edits(self):
        h = self.h
        h.cli(*self.guard, installed=True)
        h.cwd = h.temp
        path = "live/" + self.script
        for p in installed.PROVIDERS:
            for name, cmd in (("cat", "cat " + path),
                              ("print", "sed -n '1,5p' " + path),
                              ("ranges", "sed -n '56,108p;215,257p' " + path),
                              ("inspection", "cd live\nls -ld .; git ls-files | head; "
                               "sed -n '55,109p;205,257p' " + self.script + "; git diff --name-only"),
                              ("deploy", "cd live && " + self.command)):
                with self.subTest(p=p, name=name):
                    h.start(p, session=name)
                    answer = h.before(p, cmd=cmd, session=name)
                    stop = h.stop(p, session=name)
                    if name == "deploy":
                        self.assertIn("deny", json.dumps(answer))
                        self.assertIn("Deployment review", stop.get("reason", ""))
                    else:
                        self.assertEqual((answer, stop), ({}, {}))
        self.assertFalse(self.marker.exists())

    def test_inspection_list_boundaries_and_literal_command_guard(self):
        h = self.h
        read = "sed -n '1,5p' " + self.script
        for session, extra in (("script", ()), ("both", ("--command", self.script))):
            h.cli(*self.guard, *extra, installed=True)
            h.start("codex", session=session)
            for sep in (" && ", " &&\n", " ||\n", ";\n", "\n\n"):
                with self.subTest(extra=extra, sep=sep):
                    self.assertFalse(h.before("codex", session=session, cmd="pwd" + sep + read + sep + "pwd"))
            self.denied("codex", read + " &&\n" + self.script, session=session)
            self.denied("codex", read + " |\npython3", session=session)
            self.assertFalse(h.stop("codex", session=session))
        explicit = "sed -n 1p " + self.script
        h.cli(*self.guard, "--command", explicit, installed=True)
        h.start("codex")
        self.denied("codex", explicit)
        self.assertIn("Deployment review", h.stop("codex")["reason"])

    def test_ambiguous_denial_does_not_choose_a_release(self):
        h = self.h
        h.cli(*self.guard, installed=True)
        for p in installed.PROVIDERS:
            h.start(p)
            for cmd in ("sed -i 's/a/b/' " + self.script, "sed -n '1e' " + self.script,
                        "sed -n '1p' -e '2w out' " + self.script,
                        "sed -n '1p' " + self.script + " ';' -e '2w out'",
                        "sed -n '1,5p' " + self.script + " | python3",
                        'python3 -c "$(sed -n 1,5p ' + self.script + ')"',
                        "sed -n '1p' " + self.script + " && " + self.command,
                        "sed -n '1p' " + self.script + ' "$(' + self.command + ')"',
                        "unknown " + self.script, "bash -c '" + self.command + "'"):
                with self.subTest(p=p, cmd=cmd):
                    self.assertIn("did not request review", self.denied(p, cmd))
            self.assertFalse(h.stop(p), p)

    def test_ambiguous_call_preserves_other_review_work(self):
        h = self.h
        h.cli(*self.guard, installed=True)
        h.start("codex")
        self.assertIn("requested at Stop", self.denied("codex"))
        self.denied("codex", "other " + self.script)
        self.finish("codex")
        h.start("codex", turn="again")
        self.denied("codex", "other " + self.script, turn="again")
        self.assertFalse(h.before("codex", cmd=self.command, turn="again"))
        self.version.write_text("changed")
        self.assertIn("Deployment review", h.stop("codex", turn="again")["reason"])

    def test_dry_run_waiver_and_settings_change(self):
        h = self.h
        h.cli(*self.guard, "--dry-run", installed=True)
        h.start("codex")
        self.assertFalse(h.before("codex", cmd=self.command))
        h.cli(*self.guard, installed=True)
        self.denied("codex")  # previous generation cannot supply permission
        h.start("codex", turn="new")
        self.denied("codex", turn="new")
        reason = h.stop("codex", turn="new")["reason"]
        h.start("codex", turn="t", prompt=reason)
        marker = "assured-" + reason.split("]")[0].split()[-1] + " unresolved incomplete"
        self.version.write_text("concurrent")
        h.command("codex", "echo " + marker, marker)
        self.assertFalse(h.stop("codex", True))
        status = h.cli("status", installed=True)
        token = status.split("Pending review codex ")[1].split()[0]
        h.cli("waive", token, installed=True)
        h.start("codex", turn="next")
        self.denied("codex", turn="next")
        h.cli("unguard", str(self.repo), installed=True)
        self.assertFalse(h.before("codex", cmd=self.command, turn="next"))

    def test_exact_release_and_literal_cd(self):
        h = self.h
        h.cli(*self.guard, installed=True)
        h.start("claude")
        self.version.write_text("ordinary change")
        self.finish("claude")  # Normal change review covers the deployment too.
        h.cwd = h.temp
        h.start("claude", turn="next")
        safe = 'cd "live" && ' + self.command
        self.assertFalse(h.before("claude", cmd=safe, turn="next"))
        self.denied("claude", safe + " && echo more", turn="next")
        self.assertFalse(h.before("claude", cmd=safe, turn="next"))
        # Change only Git metadata. A content-only rule would miss this.
        for args in (["add", "."], ["-c", "user.name=Tester", "-c", "user.email=t@example.org",
                                   "commit", "-qm", "release"]):
            subprocess.run(["git", *args], cwd=self.repo, env=h.env, check=True)
        self.denied("claude", safe, turn="next")
        self.assertIn("Deployment review", h.stop("claude", turn="next")["reason"])

    def test_pause_resume_and_stale_proof(self):
        h = self.h
        h.cli(*self.guard, installed=True)
        tag = re.search("assured-pause-[0-9a-f]{16}", json.dumps(h.start("codex")))[0]
        self.version.write_text("paused")
        h.command("codex", "echo " + tag, tag)
        self.assertFalse(h.stop("codex"))
        h.start("codex", turn="yes")
        self.denied("codex", turn="yes")
        reason = h.stop("codex", turn="yes")["reason"]
        self.assertIn("version", reason)
        self.assertIn("Deployment review", reason)
        h.start("codex", turn="t", prompt=reason)
        h.reviewer("codex", h.tag(reason))
        h.attest("codex", reason)
        self.assertFalse(h.stop("codex", True))
        h.start("codex", turn="retry")
        self.assertFalse(h.before("codex", cmd=self.command, turn="retry"))
        h.cli("policy", "autonomous", installed=True)
        h.start("codex", turn="later")
        self.denied("codex", turn="later")

    def test_wrong_directory_and_children_cannot_use_proof(self):
        h = self.h
        h.cli(*self.guard, installed=True)
        h.start("claude")
        self.denied("claude")
        self.finish("claude")
        h.start("claude", turn="next")
        self.denied("claude", turn="next", agent_id="child")
        self.denied("claude", turn="next", tool_cwd=str(h.temp))
        self.assertFalse(h.before("claude", cmd=self.command, turn="next"))
        self.denied("claude", turn="next", cmd="X=3 ./" + self.script)
        self.denied("claude", turn="next", cmd="python3 " + self.script + " --reset")
        self.assertFalse(h.before("claude", cmd="echo npm run deploy", turn="next"))
        self.assertFalse(h.before("claude", cmd="python - <<'PY'\n# don't parse this as shell\nprint(0)\nPY", turn="next"))

    def test_refuse_an_invisible_installer(self):
        h = self.h
        (self.repo/".gitignore").write_text("deploy/\n")
        h.cli(*self.guard, installed=True, ok=False)
        self.assertNotIn(str(self.repo), h.cli("status", installed=True))

    def test_missing_evidence_and_unrelated_reviews(self):
        h = self.h
        h.cli(*self.guard, installed=True)
        self.assertIn("No review requested", self.denied("claude"))
        h.start("claude")
        self.denied("claude")
        self.assertIn("Deployment review", h.stop("claude")["reason"])
        self.assertFalse(h.stop("claude", True))
        h.cwd = h.temp / "other"
        subprocess.run(["git", "init", "-q", str(h.cwd)], env=h.env, check=True)
        h.start("claude")
        (h.cwd/"other").touch()
        reason = h.stop("claude")["reason"]
        self.assertNotIn("Deployment review", reason)
        h.reviewer("claude", h.tag(reason))
        h.attest("claude", reason)
        self.assertFalse(h.stop("claude", True))
        h.cwd = self.repo
        h.start("claude", turn="retry")
        self.denied("claude", turn="retry")

    def test_home_retry_keeps_installer_output_in_next_review(self):
        h = self.h
        h.cli(*self.guard, installed=True)
        h.start("claude")
        installer = self.repo / self.script
        installer.write_text("from pathlib import Path\nPath('installed').write_text('v1')\n")
        self.finish("claude")
        h.cwd = h.temp
        h.start("claude", turn="fresh")
        self.assertFalse(h.before("claude", cmd="cd live && " + self.command, turn="fresh"))
        subprocess.run([sys.executable, self.script], env=h.env, cwd=self.repo, check=True)
        self.assertEqual((self.repo/"installed").read_text(), "v1")
        self.assertIn("live/installed", h.stop("claude", turn="fresh").get("reason", ""))

    def test_shell_forms_and_inert_mentions(self):
        h = self.h
        h.cli(*self.guard, installed=True)
        h.start("codex")
        for cmd in ("echo '$(npm run deploy)'", "git -C . diff -- " + self.script,
                    "printf '%s' '$(systemctl --user restart example-city)'"):
            with self.subTest(cmd=cmd):
                self.assertFalse(h.before("codex", cmd=cmd))
        for cmd in ('result="$(systemctl --user restart example-city)" && echo "$result"',
                    'output="$(' + self.command + ')"', "bash -euc 'npm run deploy'",
                    "systemctl restart 2>/dev/null example-city",
                    "systemctl --user restart " + chr(92) + "\n  example-city",
                    "npm run >output deploy", "npm run " + chr(92) + "\ndeploy",
                    "echo " + chr(96) + "npm run deploy" + chr(96)):
            with self.subTest(cmd=cmd):
                self.denied("codex", cmd)

    def test_antigravity_only_guards_cli(self):
        h = self.h
        h.cli(*self.guard, installed=True)
        for folder in ("antigravity", "antigravity-ide"):
            path = str(h.temp/".gemini"/folder/"session.json")
            self.assertFalse(h.before("antigravity", cmd=self.command, transcriptPath=path))
        self.denied("antigravity")
