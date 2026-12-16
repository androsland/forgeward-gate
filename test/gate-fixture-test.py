"""Offline checks for the live CLI conformance repository."""

import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("fixture", str(ROOT / "live-test" / "fixture.py"))
fixture = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fixture)


class FixtureTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="gate fixture ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.git_env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        self.git_env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")

    def git(self, repo, *args, env=None):
        return subprocess.check_output(
            ["git", *args], cwd=str(repo), env=self.git_env if env is None else env,
            universal_newlines=True,
        ).rstrip("\n")

    def create_under(self, name):
        parent = self.root / name
        parent.mkdir(mode=0o700)
        return fixture.create(parent)

    def test_reproducible_local_fixture(self):
        result = self.create_under("first")
        second = self.create_under("second")
        repo = self.root / "first" / "work"
        base, head = result["base"], result["head"]
        self.assertEqual(result, dict(repository=repo.as_posix(), base=base, head=head,
                                      base_ref="main", branch="sample"))
        self.assertEqual(second, dict(result, repository=(self.root / "second" / "work").as_posix()))
        self.assertRegex(base, r"\A[0-9a-f]{40}\Z")
        self.assertRegex(head, r"\A[0-9a-f]{40}\Z")
        self.assertEqual(self.git(repo, "rev-parse", "refs/heads/main"), base)
        self.assertEqual(self.git(repo, "rev-parse", "HEAD"), head)
        self.assertEqual(self.git(repo, "symbolic-ref", "--short", "HEAD"), "sample")
        self.assertEqual(self.git(repo, "rev-list", "--parents", "HEAD"),
                         "{} {}\n{}".format(head, base, base))
        self.assertEqual(self.git(repo, "remote"), "")
        self.assertFalse(any((repo / ".git" / "hooks").glob("*")))
        self.assertEqual(self.git(repo, "status", "--porcelain", "--untracked-files=all"), "")
        self.assertEqual(sorted(path.name for path in repo.iterdir()), [".git", "README.md"])
        self.assertEqual(self.git(repo, "diff", "--name-status", "main...HEAD"), "M\tREADME.md")
        self.assertEqual(self.git(repo, "diff", "--numstat", "main...HEAD"), "1\t0\tREADME.md")
        self.assertIn("Basil", self.git(repo, "show", "main:README.md"))
        self.assertIn("Mint", self.git(repo, "show", "HEAD:README.md"))

        detect_base = ROOT / "scripts" / "forgeward-detect-base.sh"
        command = [str(detect_base)]
        if os.name == "nt":
            bash = self.git_env.get("FORGEWARD_GIT_BASH") or subprocess.check_output(
                ["cygpath", "-am", "/usr/bin/bash.exe"], universal_newlines=True).strip()
            command = [bash, "--noprofile", "--norc", detect_base.as_posix()]
        observed = subprocess.check_output(command, cwd=str(repo), env=self.git_env)
        self.assertEqual(observed, b"main\n")

    def test_refuses_existing_work(self):
        work = self.root / "work"
        work.mkdir()
        sentinel = work / "README.md"
        sentinel.write_bytes(b"existing garden notes\n")
        with self.assertRaises(FileExistsError):
            fixture.create(self.root)
        self.assertEqual(sentinel.read_bytes(), b"existing garden notes\n")
        self.assertEqual(list(work.iterdir()), [sentinel])

    def test_ignores_inherited_git_overrides(self):
        control = self.root / "control"
        control.mkdir()
        self.git(control, "init", "-q", "--template=", "--initial-branch=unrelated")
        control_git = control / ".git"
        expected = self.create_under("expected")
        external_config = self.root / "external-config"
        external_config.write_bytes(b"[core]\n\tbare = true\n")
        hostile_env = dict(self.git_env, GIT_DIR=str(control_git),
                           GIT_CONFIG_GLOBAL=str(external_config), GIT_DEFAULT_HASH="sha256",
                           GIT_AUTHOR_NAME="Unexpected author")
        with mock.patch.dict(os.environ, hostile_env, clear=True):
            # Prove a raw Git command in the fixture would pick up the foreign Git directory.
            self.assertEqual(self.git(expected["repository"], "rev-parse", "--absolute-git-dir",
                                      env=os.environ), control_git.as_posix())
            actual = self.create_under("hostile")

        self.assertEqual(actual, dict(expected, repository=(self.root / "hostile" / "work").as_posix()))
        self.assertEqual(self.git(actual["repository"], "rev-parse", "HEAD"), expected["head"])
        self.assertEqual(self.git(control, "symbolic-ref", "HEAD"), "refs/heads/unrelated")
        self.assertEqual(self.git(control, "for-each-ref"), "")


if __name__ == "__main__":
    unittest.main()
