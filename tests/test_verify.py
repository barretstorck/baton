import contextlib
import datetime
import io
import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

from baton import cli, config, verify
from tests.fakes import FakeRunner
from tests.test_config import make_repo

SHA = "a" * 40
OTHER = "b" * 40


class VerifyFilesTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = self._tmp.name

    def folder(self):
        return verify.logs_dir("o", "r", 7, home=self.home)

    def test_logs_dir_layout(self):
        self.assertEqual(self.folder(), pathlib.Path(self.home) / "o-r" / "logs" / "pr-7")

    def test_write_then_read_back(self):
        path = verify.write_result(self.folder(), SHA, "green", 0, 12, "20261026T100000Z")
        self.assertEqual(path.name, "verify-aaaaaaa-20261026T100000Z.json")
        got = verify.latest_result("o", "r", 7, SHA, home=self.home)
        self.assertEqual(got, {"commit": SHA, "result": "green", "exit": 0, "seconds": 12})

    def test_newest_wins(self):
        verify.write_result(self.folder(), SHA, "red", 1, 5, "20261026T100000Z")
        verify.write_result(self.folder(), SHA, "green", 0, 6, "20261026T110000Z")
        self.assertEqual(verify.latest_result("o", "r", 7, SHA, home=self.home)["result"], "green")

    def test_other_commit_ignored(self):
        verify.write_result(self.folder(), OTHER, "green", 0, 1, "20261026T100000Z")
        self.assertIsNone(verify.latest_result("o", "r", 7, SHA, home=self.home))

    def test_malformed_skipped_and_missing_folder(self):
        self.assertIsNone(verify.latest_result("o", "r", 7, SHA, home=self.home))
        verify.write_result(self.folder(), SHA, "red", 1, 5, "20261026T100000Z")
        (self.folder() / "verify-aaaaaaa-20261026T120000Z.json").write_text("{not json")
        self.assertEqual(verify.latest_result("o", "r", 7, SHA, home=self.home)["result"], "red")

    def test_remove_logs(self):
        self.assertFalse(verify.remove_logs("o", "r", 7, home=self.home))
        verify.write_result(self.folder(), SHA, "green", 0, 1, "20261026T100000Z")
        self.assertTrue(verify.remove_logs("o", "r", 7, home=self.home))
        self.assertFalse(self.folder().exists())

    def test_tail(self):
        short = pathlib.Path(self.home) / "short.log"
        short.write_text("a\nb\n")
        self.assertEqual(verify.tail(short), ["a", "b"])
        long = pathlib.Path(self.home) / "long.log"
        long.write_text("".join(f"{i}\n" for i in range(100)))
        got = verify.tail(long)
        self.assertEqual(len(got), 40)
        self.assertEqual(got[-1], "99")


if __name__ == "__main__":
    unittest.main()


class VerifyRunTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = self._tmp.name
        self.cfg = {"verify": {"command": "make check {worktree}", "timeout_minutes": 10}}
        self.now = datetime.datetime(2026, 10, 26, 10, 0, 0, tzinfo=datetime.timezone.utc)
        self.seen = []

    def runner(self, head=SHA, local=SHA, dirty=""):
        return FakeRunner({
            "gh pr view": json.dumps({"headRefOid": head}),
            "git -C /w rev-parse HEAD": local + "\n",
            "git -C /w status": dirty,
        })

    def fake(self, status, text="line1\nline2\n"):
        def execute(command, cwd, log_path, timeout_seconds):
            self.seen.append((command, cwd, timeout_seconds))
            pathlib.Path(log_path).write_text(text)
            return status
        return execute

    def run_verify(self, status=0, runner=None, cfg=None):
        runner = runner or self.runner()
        out = verify.verify(cfg or self.cfg, runner, 7, "/w", "o", "r",
                            execute=self.fake(status), now=self.now, home=self.home)
        return out, runner

    def reading(self, status_reply, loadavg):
        runner = FakeRunner({
            "gh pr view": json.dumps({"headRefOid": SHA}),
            "git -C /w rev-parse HEAD": SHA + "\n",
            "git -C /w status --porcelain --ignored": status_reply,
            "git -C /w status": "",
        })
        verify.verify(self.cfg, runner, 7, "/w", "o", "r", execute=self.fake(0),
                      now=self.now, home=self.home, loadavg=loadavg)
        return verify.latest_result("o", "r", 7, SHA, home=self.home)

    def test_records_load_and_fresh_worktree(self):
        got = self.reading("!! .baton-scratch/\n", lambda: (1.5, 1.0, 0.5))
        self.assertEqual((got["load"], got["worktree_state"]), (1.5, "fresh"))

    def test_records_reused_worktree(self):
        got = self.reading("!! build/\n", lambda: (1.5, 1.0, 0.5))
        self.assertEqual(got["worktree_state"], "reused")

    def test_load_unavailable(self):
        def nothing():
            raise OSError("no load")
        got = self.reading("", nothing)
        self.assertNotIn("load", got)
        out, _ = self.run_verify(0)
        self.assertIn("worktree_state", out)

    def test_green(self):
        out, _ = self.run_verify(0)
        self.assertEqual((out["result"], out["exit"], out["commit"]), ("green", 0, SHA))
        self.assertEqual(out["tail"], ["line1", "line2"])
        self.assertEqual(self.seen[0], ("make check /w", "/w", 600))

    def test_red(self):
        out, _ = self.run_verify(2)
        self.assertEqual((out["result"], out["exit"]), ("red", 2))

    def test_timeout(self):
        out, _ = self.run_verify(None)
        self.assertEqual((out["result"], out["exit"]), ("timeout", None))

    def test_result_file_written(self):
        out, _ = self.run_verify(0)
        got = verify.latest_result("o", "r", 7, SHA, home=self.home)
        self.assertEqual(got["result"], "green")
        self.assertTrue(pathlib.Path(out["log"]).is_file())

    def test_head_mismatch(self):
        with self.assertRaises(verify.VerifyError):
            self.run_verify(runner=self.runner(local=OTHER))
        self.assertEqual(self.seen, [])

    def test_dirty_worktree(self):
        with self.assertRaises(verify.VerifyError):
            self.run_verify(runner=self.runner(dirty=" M a.py\n"))
        self.assertEqual(self.seen, [])

    def test_empty_command(self):
        with self.assertRaises(verify.VerifyError):
            self.run_verify(cfg={"verify": {"command": "", "timeout_minutes": 10}})

    def test_quotes_worktree(self):
        runner = FakeRunner({"gh pr view": json.dumps({"headRefOid": SHA}),
                             "git -C /my w rev-parse": SHA, "git -C /my w status": ""})
        verify.verify(self.cfg, runner, 7, "/my w", "o", "r", execute=self.fake(0),
                      now=self.now, home=self.home)
        self.assertEqual(self.seen[0][0], "make check '/my w'")

    def test_no_writes_to_pull_request(self):
        _, runner = self.run_verify(0)
        for line in runner.lines():
            self.assertTrue(line.startswith(("gh pr view", "git -C")), line)
            self.assertNotIn("comment", line)


class ExecuteTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.log = pathlib.Path(self._tmp.name) / "x.log"

    def test_exit_statuses(self):
        self.assertEqual(verify.execute("true", self._tmp.name, self.log, 5), 0)
        self.assertEqual(verify.execute("false", self._tmp.name, self.log, 5), 1)

    def test_output_logged(self):
        verify.execute("echo out; echo err >&2", self._tmp.name, self.log, 5)
        self.assertEqual(sorted(self.log.read_text().split()), ["err", "out"])

    def test_timeout(self):
        self.assertIsNone(verify.execute("sleep 5", self._tmp.name, self.log, 1))


class CmdVerifyTest(unittest.TestCase):
    def run_cmd(self, args, out):
        import contextlib
        import io
        from unittest import mock
        from baton import cli
        buf, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "_require_config", return_value={}), \
                mock.patch.object(cli, "_repo_name", return_value="o/r"), \
                mock.patch.object(cli.verify, "verify", return_value=out) as v, \
                contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            code = cli.cmd_verify(args)
        return code, buf.getvalue(), err.getvalue(), v

    def result(self, state, exit_status):
        return {"result": state, "exit": exit_status, "seconds": 7, "commit": SHA,
                "log": "/logs/x.log", "tail": ["one", "two"]}

    def test_green_output_and_codes(self):
        code, out, _, v = self.run_cmd(["12", "/w"], self.result("green", 0))
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), [
            "verify green commit=aaaaaaa exit=0 duration=7s", "log: /logs/x.log",
            "--- last 40 lines ---", "one", "two"])
        self.assertEqual(v.call_args.args[2:], (12, "/w", "o", "r"))

    def test_red_and_timeout(self):
        code, out, _, _ = self.run_cmd(["12", "/w"], self.result("red", 2))
        self.assertEqual(code, 1)
        self.assertIn("exit=2", out)
        code, out, _, _ = self.run_cmd(["12", "/w"], self.result("timeout", None))
        self.assertEqual(code, 3)
        self.assertIn("exit=-", out)

    def test_usage(self):
        for args in ([], ["12"], ["x", "/w"], ["1", "/w", "z"]):
            code, _, err, _ = self.run_cmd(args, self.result("green", 0))
            self.assertEqual(code, 64)
            self.assertIn("usage", err)

    def test_main_reports_refusal(self):
        import io
        import contextlib
        from unittest import mock
        from baton import cli
        err = io.StringIO()
        with mock.patch.dict(cli.COMMANDS, {"verify": mock.Mock(side_effect=verify.VerifyError("no"))}), \
                contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["verify", "1", "/w"]), 1)
        self.assertEqual(err.getvalue().strip(), "baton: no")

    def test_main_with_a_loaded_config(self):
        cfg = config.load(str(make_repo(
            "---\nverify:\n  command: \"true\"\n  timeout_minutes: 3\n---\n")))
        seen = {}

        def execute(command, cwd, log_path, timeout):
            seen["timeout"] = timeout
            pathlib.Path(log_path).write_text("ok\n")
            return 0

        real = verify.verify

        def wrapped(*args, **kwargs):
            return real(*args, execute=execute, **kwargs)

        runner = FakeRunner({"gh repo view": json.dumps({"nameWithOwner": "o/r"}),
                             "gh pr view": json.dumps({"headRefOid": SHA}),
                             "git -C /w rev-parse HEAD": SHA + "\n"})
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as home:
            with mock.patch.object(cli, "_require_config", return_value=cfg), \
                    mock.patch.object(cli.run, "run", runner), \
                    mock.patch.object(cli.verify, "verify", wrapped), \
                    mock.patch.dict(os.environ, {"BATON_HOME": home}), \
                    contextlib.redirect_stdout(out):
                code = cli.main(["verify", "12", "/w"])
        self.assertEqual(code, 0)
        self.assertEqual(seen["timeout"], 180)
        self.assertTrue(out.getvalue().startswith("verify green commit=aaaaaaa exit=0 "))


class RepoDirTest(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(verify.repo_dir("o", "r", home="/h"), pathlib.Path("/h/o-r"))

    def test_nested(self):
        self.assertEqual(verify.repo_dir("a/b/c", "proj", home="/h"), pathlib.Path("/h/a-b-c-proj"))

    def test_brief_path(self):
        from baton import sandbox
        self.assertEqual(sandbox.brief_path("a/b", "p", home="/h"), pathlib.Path("/h/a-b-p/brief.local.md"))
