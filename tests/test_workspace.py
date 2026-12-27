import os
from pathlib import Path
import tempfile
import unittest
import shutil
import subprocess
from unittest.mock import patch

from assurance.workspace import changes, discover, same, snapshot
from evaluation import create

GIT = shutil.which("git")


def git(path, *args):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    return subprocess.check_output([GIT, "-c", "user.name=Tester", "-c", "user.email=t@example.org",
                                    "-c", "commit.gpgsign=false", *args], cwd=path, env=env, stderr=subprocess.PIPE)


class Workspace(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name).resolve()
        home = self.temp / "home"
        home.mkdir()
        self.enterContext(patch.dict(os.environ, HOME=str(home), USERPROFILE=str(home),
                                    XDG_CONFIG_HOME=str(home / ".config")))

    def test_custom_user_ignore_and_local_override(self):
        root = self.temp / "project"
        root.mkdir()
        git(root, "init")
        ignore = Path.home() / "private ignores"
        ignore.write_text("scratch.private\n")
        (Path.home() / ".gitconfig").write_text(
            '[core]\nexcludesFile = "~/private ignores"\nfsmonitor = "touch SENTINEL"\n')
        (root / "scratch.private").write_text("private")
        (root / "source").touch()
        self.assertEqual(list(snapshot(root, GIT)["files"]), ["source"])
        self.assertFalse((root / "SENTINEL").exists())
        local = self.temp / "local"
        local.write_text("source\n")
        git(root, "config", "core.excludesFile", str(local))
        self.assertEqual(list(snapshot(root, GIT)["files"]), ["scratch.private"])

    def test_fixture_tracks_sources_despite_user_ignores(self):
        ignores = Path(os.environ["XDG_CONFIG_HOME"]) / "git/ignore"
        ignores.parent.mkdir(parents=True)
        ignores.write_text("*.py\n*.txt\n")
        root = create("ledger", self.temp / "repo")
        tracked = git(root, "ls-tree", "-r", "--name-only", "HEAD").splitlines()
        self.assertTrue({b"ledger.py", b"test_ledger.py", b"notes.txt"} <= set(tracked))
        self.assertNotIn(b"scratch.txt", tracked)

    def test_fixture_ignores_inherited_git_target(self):
        source, other = self.temp / "source", self.temp / "other"
        for folder in (source, other):
            folder.mkdir()
            git(folder, "init", "--template=")
        with patch.dict(os.environ, GIT_DIR=str(other / ".git"), GIT_WORK_TREE=str(other)):
            self.assertEqual(Path(os.fsdecode(git(source, "rev-parse", "--show-toplevel").strip())), source)

    def test_existing_dirt_and_commits(self):
        root = create("ledger", self.temp / "repo")
        before = snapshot(root, GIT)
        self.assertIn("scratch.txt", before["files"])
        self.assertEqual(changes(before, snapshot(root, GIT)), [])
        notes = root / "notes.txt"
        notes.write_text("changed")
        (root / "ledger.py").rename(root / "ledger with space.py")
        (root / "scratch.txt").unlink()
        after = snapshot(root, GIT)
        self.assertEqual(changes(before, after), ["ledger with space.py", "ledger.py", "notes.txt", "scratch.txt"])
        git(root, "add", "-A")
        staged = snapshot(root, GIT)
        self.assertNotEqual(after["id"], staged["id"])
        git(root, "commit", "-m", "change")
        self.assertNotEqual(staged["id"], snapshot(root, GIT)["id"])

    def test_stage_only_unborn_ignored(self):
        git(self.temp, "init")
        file = self.temp / "file"
        file.write_text("old")
        before = snapshot(self.temp, GIT)
        file.write_text("new")
        git(self.temp, "add", "file")
        file.write_text("old")
        self.assertEqual(changes(before, snapshot(self.temp, GIT)), ["file"])
        (self.temp / ".gitignore").write_text("data\n")
        (self.temp / "data").write_text("hidden")
        self.assertNotIn("data", snapshot(self.temp, GIT)["files"])

    def test_tracked_directory_replaced_by_file(self):
        git(self.temp, "init")
        child = self.temp / "bin/tool/main"
        child.parent.mkdir(parents=True)
        child.write_text("before")
        git(self.temp, "add", ".")
        before = snapshot(self.temp, GIT)
        child.unlink()
        child.parent.rmdir()
        child.parent.write_text("after")
        after = snapshot(self.temp, GIT)
        self.assertEqual(changes(before, after), ["bin/tool", "bin/tool/main"])

    def test_git_limits_before_parsing(self):
        from assurance import workspace
        git(self.temp, "init")
        (self.temp / "tracked").touch()
        git(self.temp, "add", ".")
        (self.temp / "new").touch()
        with patch.object(workspace, "MAX_FILES", 1), self.assertRaisesRegex(ValueError, "file limit"):
            workspace.inventory(self.temp, GIT, float("inf"))

    def test_nested_and_worktree(self):
        root = create("catalog", self.temp / "repo")
        self.assertEqual(discover(root / "apps/web"), root)
        linked = self.temp / "other"
        git(root, "worktree", "add", "--detach", str(linked))
        self.assertEqual(discover(linked / "apps/web"), linked)
        self.assertEqual(snapshot(root, GIT), snapshot(linked, GIT))

    def test_no_git_and_budget(self):
        f = self.temp / "main.xyz"
        f.write_text("start")
        before = snapshot(self.temp, None)
        f.write_text("after")
        self.assertEqual(changes(before, snapshot(self.temp, None)), ["main.xyz"])
        with patch("assurance.workspace.MAX_BYTES", 1), self.assertRaises(ValueError):
            snapshot(self.temp, None)

    def test_no_repository_execution(self):
        root = create("ledger", self.temp / "repo")
        for setting in ["core.fsmonitor", "filter.bad.clean", "diff.external", "core.pager"]:
            git(root, "config", setting, "touch SENTINEL")
        (root / ".gitattributes").write_text("* filter=bad\n")
        before = snapshot(root, GIT)
        self.assertFalse((root / "SENTINEL").exists())
        self.assertIn("ledger.py", before["files"])

    def test_symlink_content_is_not_read(self):
        root = create("catalog", self.temp / "repo")
        secret = self.temp / "outside"
        secret.write_text("first")
        try:
            (root / "link").symlink_to(secret)
        except OSError:
            self.skipTest("symlinks unavailable")
        before = snapshot(root, GIT)
        secret.write_text("second")
        self.assertEqual(before, snapshot(root, GIT))

    def test_worktree_config_cannot_redirect_inventory(self):
        root = create("catalog", self.temp / "repo")
        other = self.temp / "outside"
        other.mkdir()
        (other / "private").write_text("private")
        (root / "inside").write_text("inside")
        git(root, "config", "core.worktree", str(other))
        files = snapshot(root, GIT)["files"]
        self.assertIn("inside", files)
        self.assertNotIn("private", files)

    def test_empty_ancestor_git_is_not_a_workspace(self):
        (self.temp / ".git").mkdir()
        repo = self.temp / "plain"
        repo.mkdir()
        self.assertEqual(discover(repo), repo)

    def test_content_ignores_git_bookkeeping_but_not_a_submodule_revision(self):
        root = self.temp / "app"
        root.mkdir()
        git(root, "init")
        (root / "file").write_text("one")
        first = snapshot(root, GIT)
        git(root, "add", "file")
        staged = snapshot(root, GIT)
        git(root, "commit", "-qm", "one")
        committed = snapshot(root, GIT)
        self.assertEqual(len({s["id"] for s in (first, staged, committed)}), 3)
        self.assertTrue(same(first, staged) and same(first, committed))
        seen = [committed]
        for change in ("1" * 40, "2" * 40):  # A submodule nobody checked out has only its revision.
            (root / "sub").mkdir(exist_ok=True)
            git(root, "update-index", "--add", "--cacheinfo", f"160000,{change},sub")
            seen.append(snapshot(root, GIT))
        (root / "file").chmod(0o755)
        (root / "file").write_text("two")
        seen.append(snapshot(root, GIT))
        for i, a in enumerate(seen):
            for b in seen[i+1:]:
                self.assertFalse(same(a, b))

    def test_embedded_repository(self):
        outer = create("ledger", self.temp / "repo")
        inner = create("catalog", outer / "nested")
        original = snapshot(outer, GIT)
        (inner / "apps/web/catalog.js").write_text("changed")
        self.assertIn("nested/apps/web/catalog.js", changes(original, snapshot(outer, GIT)))
