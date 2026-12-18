"""`baton identity worktree` and `baton push` at both tiers."""
import io
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from baton import cli, identity
from tests.fakes import FakeRunner


def call(fn, args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = fn(args)
    return code, out.getvalue(), err.getvalue()


def tier1(test):
    ids = identity.Identities(identity.App(1, 10, "/k/b.pem", "baton[bot]"), None)
    identity.use(lambda: ids)
    test.addCleanup(identity.use, None)
    p = mock.patch.object(identity, "token", lambda *a: "tok-baton")
    p.start()
    test.addCleanup(p.stop)


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


AT = "@"
SCP = "g" + "it" + AT + "github.com:"


class Tier0Test(unittest.TestCase):
    def setUp(self):
        identity.use(lambda: None)
        self.addCleanup(identity.use, None)

    def test_worktree_runs_no_git(self):
        runner = FakeRunner()
        with mock.patch.object(cli.run, "run", runner):
            code, out, _ = call(cli.cmd_identity, ["worktree"])
        self.assertEqual(code, 0)
        self.assertIn("tier 0: commits keep your git identity", out)
        self.assertEqual(runner.calls, [])

    def test_push_is_plain(self):
        runner = FakeRunner({"gh repo view": '{"nameWithOwner": "o/r", "defaultBranchRef": {"name": "main"}}',
                             "git remote get-url": SCP + "o/r.git\n"})
        with mock.patch.object(cli.run, "run", runner):
            code, _, _ = call(cli.cmd_push, ["HEAD:refs/heads/b"])
        self.assertEqual(code, 0)
        self.assertEqual(runner.calls[-1], ["git", "push", "--", "origin", "HEAD:refs/heads/b"])
        self.assertIsNone(runner.envs[-1])

    def test_usage(self):
        self.assertEqual(call(cli.cmd_push, [])[0], 64)
        self.assertEqual(call(cli.cmd_identity, ["x"])[0], 64)


class Tier1Test(unittest.TestCase):
    def setUp(self):
        tier1(self)
        p = mock.patch.object(identity, "bot_user_id", lambda runner, login: 42)
        p.start()
        self.addCleanup(p.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.main = os.path.join(tmp.name, "main")
        self.wt = os.path.join(tmp.name, "wt")
        os.mkdir(self.main)
        git(self.main, "init", "-q")
        git(self.main, "config", "user.name", "Maint")
        git(self.main, "config", "user.email", "maint@example.com")
        git(self.main, "commit", "-q", "--allow-empty", "-m", "x")
        git(self.main, "worktree", "add", "-q", "--detach", self.wt)

    def run_in(self, cwd):
        old = os.getcwd()
        os.chdir(cwd)
        try:
            return call(cli.cmd_identity, ["worktree"])
        finally:
            os.chdir(old)

    def test_sets_worktree_identity_only(self):
        code, out, _ = self.run_in(self.wt)
        self.assertEqual(code, 0)
        self.assertIn("baton[bot] 42+baton[bot]@users.noreply.github.com", out)
        self.assertEqual(git(self.wt, "config", "user.email"), "42+baton[bot]@users.noreply.github.com")
        self.assertEqual(git(self.wt, "config", "user.name"), "baton[bot]")
        self.assertEqual(git(self.main, "config", "user.email"), "maint@example.com")
        self.assertEqual(git(self.main, "config", "user.name"), "Maint")

    def test_refuses_in_main_checkout(self):
        code, _, err = self.run_in(self.main)
        self.assertEqual(code, 1)
        self.assertIn("linked worktree", err)
        self.assertEqual(git(self.main, "config", "user.email"), "maint@example.com")

    def test_push_uses_token_env(self):
        runner = FakeRunner({"gh repo view": '{"nameWithOwner": "o/r", "defaultBranchRef": {"name": "main"}}'})
        with mock.patch.object(cli.run, "run", runner):
            call(cli.cmd_push, ["HEAD:refs/heads/b"])
        i = [n for n, c in enumerate(runner.calls) if "push" in c][0]
        self.assertIn("https://github.com/o/r.git", runner.calls[i])
        self.assertEqual(runner.envs[i]["BATON_GIT_TOKEN"], "tok-baton")
        self.assertFalse(any("tok-baton" in a for a in runner.calls[i]))

    def test_push_moves_remote_tracking_ref(self):
        runner = FakeRunner({"gh repo view": '{"nameWithOwner": "o/r", "defaultBranchRef": {"name": "main"}}',
                             "git rev-parse --verify": "abc123\n"})
        with mock.patch.object(cli.run, "run", runner):
            call(cli.cmd_push, ["HEAD:refs/heads/b"])
        self.assertEqual(runner.calls[-1], ["git", "update-ref", "refs/remotes/origin/b", "abc123"])
        self.assertIsNone(runner.envs[-1])


REPO = '{"nameWithOwner": "o/r", "defaultBranchRef": {"name": "main"}}'


class PushRefusalTest(unittest.TestCase):
    def setUp(self):
        tier1(self)

    def test_refusals(self):
        for refspec in ["--delete", "-o", "--receive-pack=x", "+HEAD:refs/heads/b",
                        ":refs/heads/b", "HEAD", "HEAD:main", "HEAD:refs/tags/v1",
                        "HEAD:refs/heads/main"]:
            with self.subTest(refspec=refspec):
                runner = FakeRunner({"gh repo view": REPO})
                with mock.patch.object(cli.run, "run", runner), \
                        mock.patch.object(identity, "token", side_effect=AssertionError("token minted")):
                    code, _, err = call(cli.cmd_push, [refspec])
                self.assertEqual(code, 1)
                self.assertIn("refused", err)
                self.assertFalse(any("push" in c for c in runner.calls))

    def test_branch_push(self):
        runner = FakeRunner({"gh repo view": REPO})
        with mock.patch.object(cli.run, "run", runner):
            code, _, _ = call(cli.cmd_push, ["HEAD:refs/heads/issue-258-x"])
        self.assertEqual(code, 0)
        self.assertFalse(any(c[:2] == ["git", "remote"] for c in runner.calls))
        push = [c for c in runner.calls if "push" in c][-1]
        self.assertEqual(push[-3:], ["--", "https://github.com/o/r.git", "HEAD:refs/heads/issue-258-x"])


class BypassTest(unittest.TestCase):
    """#262: glob, special-character and unnormalised refspecs."""

    def setUp(self):
        tier1(self)

    def test_bypasses_refused(self):
        bad_refs = {"refs/heads//main", "refs/heads/main/", "refs/heads/./main"}
        for refspec in ["refs/heads/*:refs/heads/*", "HEAD:refs/heads/*", "HEAD*:refs/heads/b",
                        "HEAD:refs/heads/a^b", "HEAD^:refs/heads/b", "HEAD:refs/heads/a?b",
                        "HEAD:refs/heads/a[b", "HEAD:refs/heads/a\\b", "HEAD:refs/heads/a b",
                        "HEAD\t:refs/heads/b", "HEAD:refs/heads//main", "HEAD:refs/heads/main/",
                        "HEAD:refs/heads/./main"]:
            with self.subTest(refspec=refspec):
                calls = []

                def runner(argv, cwd=None, input=None, env=None):
                    calls.append(argv)
                    if argv[:3] == ["gh", "repo", "view"]:
                        return REPO
                    if argv[:2] == ["git", "check-ref-format"] and argv[-1] in bad_refs:
                        raise cli.run.RunError("bad ref")
                    return ""

                with mock.patch.object(cli.run, "run", runner), \
                        mock.patch.object(identity, "token", side_effect=AssertionError("token minted")):
                    code, _, err = call(cli.cmd_push, [refspec])
                self.assertEqual(code, 1)
                self.assertIn("refused", err)
                self.assertFalse(any("push" in c for c in calls))


class Tier0OriginTest(unittest.TestCase):
    """#262: at tier 0 the default-branch check and the push use the same repository."""

    def setUp(self):
        identity.use(lambda: None)
        self.addCleanup(identity.use, None)

    def test_refuses_when_origin_is_another_repository(self):
        for url in ["git@github.com:fork/r.git", "https://github.com/o/other.git", "../r.git", ""]:
            with self.subTest(url=url):
                runner = FakeRunner({"gh repo view": REPO, "git remote get-url": url + "\n"})
                with mock.patch.object(cli.run, "run", runner):
                    code, _, err = call(cli.cmd_push, ["HEAD:refs/heads/b"])
                self.assertEqual(code, 1)
                self.assertIn("refused", err)
                self.assertFalse(any("push" in c for c in runner.calls))

    def test_pushes_when_origin_matches(self):
        for url in ["git@github.com:o/r.git", "https://github.com/O/R", "https://github.com/o/r.git/",
                    "ssh://git@github.com/o/r.git"]:
            with self.subTest(url=url):
                runner = FakeRunner({"gh repo view": REPO, "git remote get-url": url + "\n"})
                with mock.patch.object(cli.run, "run", runner):
                    code, _, err = call(cli.cmd_push, ["HEAD:refs/heads/b"])
                self.assertEqual(code, 0, err)
                self.assertIn(["git", "remote", "get-url", "--push", "origin"], runner.calls)
                self.assertEqual(runner.calls[-1], ["git", "push", "--", "origin", "HEAD:refs/heads/b"])


class Tier0ForgeOriginTest(unittest.TestCase):
    """#455: at tier 0 a Forgejo or GitLab origin is checked against the resolved forge."""

    def setUp(self):
        identity.use(lambda: None)
        self.addCleanup(identity.use, None)

    def push(self, url, repo_json=REPO, found=None):
        runner = FakeRunner({"gh repo view": repo_json, "git remote get-url": url + "\n"})
        with mock.patch.object(cli.run, "run", runner), \
                mock.patch.object(cli.config, "load", return_value=None), \
                mock.patch.object(cli.forge, "detect", return_value=None):
            if found is None:
                code, _, err = call(cli.cmd_push, ["HEAD:refs/heads/b"])
            else:
                with mock.patch.object(cli.forge, "resolve", return_value=found) as resolve:
                    code, _, err = call(cli.cmd_push, ["HEAD:refs/heads/b"])
                resolve.assert_called_once_with(url, None)
        return code, err, runner

    def test_forgejo_origin_pushes(self):
        found = {"kind": "forgejo", "url": "https://f.example", "owner": "O", "repo": "R"}
        code, err, runner = self.push("https://f.example/O/R.git", found=found)
        self.assertEqual(code, 0, err)
        self.assertEqual(runner.calls[-1], ["git", "push", "--", "origin", "HEAD:refs/heads/b"])

    def test_gitlab_nested_origin_pushes(self):
        repo_json = '{"nameWithOwner": "g/sub/r", "defaultBranchRef": {"name": "main"}}'
        code, err, runner = self.push("git" + AT + "gitlab.com:g/sub/r.git", repo_json=repo_json)
        self.assertEqual(code, 0, err)
        self.assertEqual(runner.calls[-1], ["git", "push", "--", "origin", "HEAD:refs/heads/b"])

    def test_forgejo_origin_of_another_repository_is_refused(self):
        found = {"kind": "forgejo", "url": "https://f.example", "owner": "fork", "repo": "r"}
        code, err, runner = self.push("https://f.example/fork/r.git", found=found)
        self.assertEqual(code, 1)
        self.assertIn("refused HEAD:refs/heads/b: origin is fork/r, not o/r", err)
        self.assertFalse(any("push" in c for c in runner.calls))

    def test_unresolvable_origin_keeps_github_message(self):
        code, err, runner = self.push("https://unknown.example/o/r.git")
        self.assertEqual(code, 1)
        self.assertIn("origin is not a GitHub repository", err)
        self.assertFalse(any("push" in c for c in runner.calls))


if __name__ == "__main__":
    unittest.main()
