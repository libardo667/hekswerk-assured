"""The live-checkout Git warning. A false denial is a bug. A missed spelling is not."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from assurance import deployment, release


class GitWarning(unittest.TestCase):
    CHANGES = ("merge --ff-only next", "pull", "reset --hard HEAD~1", "switch next", "checkout next",
               "checkout -- file", "restore .", "rebase next", "cherry-pick next", "revert --no-edit HEAD",
               "am change.patch", "clean -fd", "clean --force")
    READS = ("status", "diff", "log -1", "fetch", "clean -n", "clean -nfd", "merge --help", "reset -h",
             "pull --dry-run", "rebase --show-current-patch", "show HEAD", "branch reset", "log --grep reset")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        for name in ("live", "next", "live/vendor/nested"):
            subprocess.run([shutil.which("git"), "init", "-q", str(self.home / name)], check=True)
        (self.home / "live/deploy").mkdir()
        (self.home / "live link").symlink_to(self.home / "live", target_is_directory=True)
        env = patch.dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home))
        env.start()
        self.addCleanup(env.stop)
        rule = dict(scripts=["deploy/install.py"], services=["example-city"], commands=[], identity=[],
                    profile="town", candidate=str(self.home / "next"), rollout="deploy/rollout.py")
        self.prefs = dict(enabled=True, policy="standard", guards={str(self.home / "live"): rule})

    def warned(self, command, cwd="next"):
        raw = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=str(self.home / cwd),
                   tool_input={"command": command})
        target = deployment.identify(raw, self.prefs)
        self.assertIn(target, (None, release.Call(profile="town")), command)
        return target is not None

    def test_plain_updates_of_the_live_checkout(self):
        plain = self.home / "live"
        live = shlex.quote(str(plain))
        for op in self.CHANGES:
            for form, cwd in ((f"git {op}", "live"), (f"git {op}", "live/deploy"), (f"git -C {live} {op}", "next"),
                              (f"git -C ../live {op}", "next"), (f'git --no-pager -C "{plain}" -c a.b=c {op}', "."),
                              (f"git -C ~/live {op}", "."), (f'cd "$HOME/live" && git {op}', "next"),
                              (f"cd {live} && git fetch && git {op} && make", "next"),
                              (f"git -C ~ -C live {op}", "next"), (f"git -C '../live link' {op}", "next")):
                self.assertTrue(self.warned(form, cwd), form)

    def test_everything_else_passes(self):
        live = shlex.quote(str(self.home / "live"))
        for op in self.READS:
            for form in (f"git {op}", f"git -C {live} {op}", f"cd {live} && git {op}"):
                self.assertFalse(self.warned(form, "live"), form)
        for op in self.CHANGES:
            # Work in any other checkout, wherever the shell happens to start.
            for form in (f"git -C ../next {op}", f"cd ../next && git {op}", f"cd ../next && make && git {op}",
                         f"cd ../next; git {op}", f"(cd ../next && git {op})", f"pushd ../next && git {op}",
                         f"make; cd ../next && git {op}", f'cd "$TARGET" && git {op}', f'git -C "$(pwd)" {op}',
                         f"git -C live/vendor/nested -C .. -C nested {op}", f"git -C vendor/nested {op}",
                         f"git --work-tree=../next --git-dir=../next/.git {op}", f"git -C ../missing {op}",
                         f"echo git {op}", f"echo 'run\ngit {op}'", f"cat > notes <<'END'\ngit {op}\nIt's fine\nEND",
                         f"cat > notes <<'END'\ngit {op}\nEND",
                         f"# git {op}", f"ls # later; git {op}", f"ls\n# then && git {op}", f"grep 'git {op}' notes", f"ssh host git {op}",
                         f"git commit -m 'undo; git {op}'",
                         f'for d in ../next; do cd "$d"; git {op}; done', f"{{ cd ../next; git {op}; }}",
                         f"if cd ../next; then :; fi; git {op}", f'up() {{ cd "$1"; git {op}; }}; up ../next',
                         f'ls -d ../next | while read d; do cd "$d" && git {op}; done',
                         f"command cd ../next && git {op}", f"X=1 cd ../next && git {op}",
                         f"cd . && cd ../next && git {op}"):
                self.assertFalse(self.warned(form, "live"), form)
            # This cd may never run, so the location is unclear.
            self.assertFalse(self.warned(f"test -d . || cd ../live && git {op}"), op)

    def test_paused_or_unconfigured_guard_is_silent(self):
        for change in ({"enabled": False}, {"policy": "off"}, {"guards": {}}):
            with patch.dict(self.prefs, change):
                self.assertFalse(self.warned("git reset --hard", "live"))
