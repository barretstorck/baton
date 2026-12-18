import base64
import calendar
import datetime
import io
import json
import os
import pathlib
import subprocess
import tempfile
import unittest
from unittest import mock

from baton import config, identity
from baton.run import run
from tests.fakes import FakeRunner

VALID = """
[baton]
app_id = 1
installation_id = 10
key_path = "/k/baton.pem"

[reviewer]
app_id = 2
installation_id = 20
key_path = "/k/rev.pem"
login = "custom[bot]"
"""


AT = "@"
SCP = "g" + "it" + AT + "github.com:"


class LoadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = pathlib.Path(self.tmp.name) / "o-r"
        self.dir.mkdir()

    def load(self, text=None):
        if text is not None:
            (self.dir / "identity.toml").write_text(text)
        return identity.load("o", "r", home=self.tmp.name)

    def test_absent(self):
        self.assertIsNone(self.load())

    def test_valid(self):
        ids = self.load(VALID)
        self.assertEqual(ids.baton, identity.App(1, 10, "/k/baton.pem", "baton[bot]"))
        self.assertEqual(ids.reviewer.login, "custom[bot]")
        self.assertEqual(ids.logins(), ["baton[bot]", "custom[bot]"])

    def test_machine_valid(self):
        ids = self.load(VALID + '[machine]\nlogin = "baton-user"\n')
        self.assertEqual(ids.machine, "baton-user")
        self.assertEqual(ids.logins(), ["baton[bot]", "custom[bot]"])

    def test_machine_not_table(self):
        with self.assertRaisesRegex(identity.IdentityError, r"identity.toml \[machine\] must be a table"):
            self.load('machine = "x"\n[baton]\napp_id = 1\ninstallation_id = 2\nkey_path = "k"\n')

    def test_machine_missing_login(self):
        with self.assertRaisesRegex(identity.IdentityError, r"identity.toml \[machine\] is missing login"):
            self.load('[baton]\napp_id = 1\ninstallation_id = 2\nkey_path = "k"\n' + '[machine]\n')

    def test_machine_empty_login(self):
        with self.assertRaisesRegex(identity.IdentityError, r"identity.toml \[machine\] login must be a non-empty"):
            self.load('[baton]\napp_id = 1\ninstallation_id = 2\nkey_path = "k"\n' + '[machine]\nlogin = ""\n')

    def test_machine_app_login(self):
        with self.assertRaisesRegex(identity.IdentityError, "must be a user login, not an App login"):
            self.load('[baton]\napp_id = 1\ninstallation_id = 2\nkey_path = "k"\n' + '[machine]\nlogin = "x[bot]"\n')

    def test_machine_unknown_keys(self):
        with self.assertRaisesRegex(identity.IdentityError, r"identity.toml \[machine\] has unknown keys: token"):
            self.load('[baton]\napp_id = 1\ninstallation_id = 2\nkey_path = "k"\n' + '[machine]\nlogin = "u"\ntoken = "t"\n')

    def test_machine_needs_baton(self):
        with self.assertRaisesRegex(identity.IdentityError, r"identity.toml \[machine\] needs a \[baton\] entry"):
            self.load('[machine]\nlogin = "u"\n')

    def test_only_one_entry(self):
        ids = self.load('[reviewer]\napp_id = 2\ninstallation_id = 3\nkey_path = "k"\n')
        self.assertIsNone(ids.baton)
        self.assertEqual(ids.logins(), ["baton-reviewer[bot]"])

    def test_missing_key(self):
        with self.assertRaisesRegex(identity.IdentityError, "missing key_path"):
            self.load("[baton]\napp_id = 1\ninstallation_id = 2\n")

    def test_bad_toml(self):
        with self.assertRaisesRegex(identity.IdentityError, "not valid TOML"):
            self.load("[baton\n")

    def test_wrong_types(self):
        for text in ('[baton]\napp_id = "1"\ninstallation_id = 2\nkey_path = "k"\n',
                     '[baton]\napp_id = 1\ninstallation_id = 2\nkey_path = 5\n',
                     '[baton]\napp_id = 1\ninstallation_id = 2\nkey_path = "k"\nlogin = 3\n',
                     'baton = 3\n', '[other]\nx = 1\n'):
            with self.assertRaises(identity.IdentityError, msg=text):
                self.load(text)

    def test_plain_login_is_refused(self):
        with self.assertRaisesRegex(identity.IdentityError, "login must be an App login"):
            self.load('[baton]\napp_id = 1\ninstallation_id = 2\nkey_path = "k"\nlogin = "baton"\n')


class ForgeTokenTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.dir = self.root / "o-r"
        self.dir.mkdir()
        self.tokfile = self.root / "tok"

    def token(self, environ=None):
        return identity.forge_token("forgejo", "o", "r", home=self.tmp.name,
                                    environ={} if environ is None else environ)

    def table(self, extra=""):
        (self.dir / "identity.toml").write_text(f'[forgejo]\ntoken_path = "{self.tokfile}"\n' + extra)

    def test_environment_wins(self):
        self.table()
        self.tokfile.write_text("file\n")
        (self.dir / "forgejo-token").write_text("bare\n")
        self.assertEqual(self.token({"FORGEJO_TOKEN": " env "}), "env")

    def test_token_path_beats_bare_file(self):
        self.table()
        self.tokfile.write_text("file\n")
        (self.dir / "forgejo-token").write_text("bare\n")
        self.assertEqual(self.token(), "file")

    def test_bare_file_last(self):
        (self.dir / "forgejo-token").write_text("bare\n")
        self.assertEqual(self.token(), "bare")

    def test_empty_environment_skipped(self):
        (self.dir / "forgejo-token").write_text("bare\n")
        self.assertEqual(self.token({"FORGEJO_TOKEN": "  "}), "bare")

    def test_none_raises_naming_places(self):
        with self.assertRaises(identity.IdentityError) as cm:
            self.token()
        for name in ("FORGEJO_TOKEN", "token_path", "forgejo-token"):
            self.assertIn(name, str(cm.exception))

    def test_unreadable_token_path_raises(self):
        self.table()
        with self.assertRaisesRegex(identity.IdentityError, "cannot read"):
            self.token()

    def test_load_only_forgejo_is_none(self):
        self.table()
        self.assertIsNone(identity.load("o", "r", home=self.tmp.name))

    def test_gitlab_three_sources_in_order(self):
        def tok(environ):
            return identity.forge_token("gitlab", "o", "r", home=self.tmp.name, environ=environ)
        (self.dir / "gitlab-token").write_text("bare\n")
        self.assertEqual(tok({}), "bare")
        self.tokfile.write_text("file\n")
        (self.dir / "identity.toml").write_text(f'[gitlab]\ntoken_path = "{self.tokfile}"\n')
        self.assertEqual(tok({}), "file")
        self.assertEqual(tok({"GITLAB_TOKEN": " env "}), "env")

    def test_load_only_gitlab_is_none(self):
        (self.dir / "identity.toml").write_text('[gitlab]\ntoken_path = "x"\n')
        self.assertIsNone(identity.load("o", "r", home=self.tmp.name))

    def test_gitlab_nested_owner_folder(self):
        folder = self.root / "a-b-p"
        folder.mkdir()
        (folder / "gitlab-token").write_text("nested\n")
        self.assertEqual(identity.forge_token("gitlab", "a/b", "p", home=self.tmp.name, environ={}), "nested")

    def test_load_rejects_bad_table(self):
        for text in ('[forgejo]\ntoken_path = "x"\nother = 1\n', '[forgejo]\ntoken_path = ""\n',
                     '[forgejo.baton]\ntoken_path = "x"\nother = 1\n', '[forgejo]\nbaton = "x"\n',
                     '[forgejo]\n', '[forgejo.reviewer]\n', '[forgejo.baton]\ntoken_path = ""\n'):
            (self.dir / "identity.toml").write_text(text)
            with self.assertRaises(identity.IdentityError):
                identity.load("o", "r", home=self.tmp.name)

    def test_bare_file_when_only_role_tables(self):
        (self.dir / "identity.toml").write_text('[forgejo.baton]\ntoken_path = "x"\n')
        (self.dir / "forgejo-token").write_text("bare\n")
        self.assertEqual(self.token(), "bare")

    def test_load_only_role_tables_is_none(self):
        (self.dir / "identity.toml").write_text('[forgejo.baton]\ntoken_path = "x"\n[forgejo.reviewer]\ntoken_path = "y"\n')
        self.assertIsNone(identity.load("o", "r", home=self.tmp.name))

    def test_load_with_baton_unchanged(self):
        (self.dir / "identity.toml").write_text(VALID)
        plain = identity.load("o", "r", home=self.tmp.name)
        self.table()
        with open(self.dir / "identity.toml", "a") as f:
            f.write(VALID)
        self.assertEqual(identity.load("o", "r", home=self.tmp.name), plain)


class ForgeRoleTokenTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.dir = self.root / "o-r"
        self.dir.mkdir()
        self.bat = self.root / "bat"
        self.rev = self.root / "rev"

    def write(self, text):
        (self.dir / "identity.toml").write_text(text)

    def both(self):
        self.bat.write_text("tok-baton\n")
        self.rev.write_text("tok-reviewer\n")
        self.write(f'[forgejo]\ntoken_path = "x"\n[forgejo.baton]\ntoken_path = "{self.bat}"\n'
                   f'[forgejo.reviewer]\ntoken_path = "{self.rev}"\n')

    def tok(self, role):
        return identity.forge_role_token("forgejo", "o", "r", role, home=self.tmp.name)

    def test_routing(self):
        self.both()
        self.assertEqual(self.tok("reviewer"), "tok-reviewer")
        for role in ("developer", "refine", "orchestrator"):
            self.assertEqual(self.tok(role), "tok-baton")

    def test_none_without_sub_tables(self):
        self.write('[forgejo]\ntoken_path = "x"\n')
        self.assertIsNone(self.tok("reviewer"))

    def test_none_without_forgejo_table(self):
        self.write(VALID)
        self.assertIsNone(self.tok("developer"))

    def test_none_without_file(self):
        self.assertIsNone(self.tok("developer"))

    def test_missing_routed_table_raises(self):
        self.bat.write_text("tok-baton\n")
        self.write(f'[forgejo.baton]\ntoken_path = "{self.bat}"\n')
        with self.assertRaisesRegex(identity.IdentityError, r"no \[forgejo.reviewer\] table for role reviewer"):
            self.tok("reviewer")
        self.assertEqual(self.tok("developer"), "tok-baton")

    def test_unreadable_file_raises_with_path(self):
        self.write(f'[forgejo.baton]\ntoken_path = "{self.bat}"\n')
        with self.assertRaises(identity.IdentityError) as cm:
            self.tok("developer")
        self.assertIn(str(self.bat), str(cm.exception))

    def test_empty_file_raises_with_path(self):
        self.bat.write_text("  \n")
        self.write(f'[forgejo.baton]\ntoken_path = "{self.bat}"\n')
        with self.assertRaises(identity.IdentityError) as cm:
            self.tok("developer")
        self.assertIn(str(self.bat), str(cm.exception))

    def test_environment_ignored(self):
        self.both()
        with mock.patch.dict(os.environ, {"FORGEJO_TOKEN": "env"}):
            self.assertEqual(self.tok("reviewer"), "tok-reviewer")


class GitlabRoleTokenTest(unittest.TestCase):
    def test_gitlab_tables(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "o-r").mkdir()
            (root / "bat").write_text("tok-baton\n")
            (root / "rev").write_text("tok-reviewer\n")
            (root / "o-r" / "identity.toml").write_text(
                f'[gitlab.baton]\ntoken_path = "{root / "bat"}"\n'
                f'[gitlab.reviewer]\ntoken_path = "{root / "rev"}"\n')
            tok = lambda role: identity.forge_role_token("gitlab", "o", "r", role, home=tmp)
            self.assertEqual(tok("reviewer"), "tok-reviewer")
            self.assertEqual(tok("developer"), "tok-baton")


class DetectForgeTest(unittest.TestCase):
    SETTING = {"kind": "forgejo", "url": "https://git.example.org/"}

    def test_shapes(self):
        for host, kind, base in (("github.com", "github", "https://github.com"),
                                 ("git.example.org", "forgejo", "https://git.example.org")):
            for url in (f"https://{host}/o/r.git", f"https://u{AT}{host}/o/r", f"https://{host}:8443/o/r/",
                        f"ssh://g{AT}{host}:2222/o/r.git", f"ssh://{host}/o/r/",
                        f"g{AT}{host}:o/r.git", f"{host}:o/r"):
                got = identity.detect_forge(url, self.SETTING)
                self.assertEqual(got, {"kind": kind, "url": base, "owner": "o", "repo": "r"}, url)

    def test_gitlab_nested(self):
        setting = {"kind": "gitlab", "url": "https://gl.example"}
        for url, owner, repo in (("https://gl.example/a/b/c/proj.git", "a/b/c", "proj"),
                                 ("https://gl.example:8443/a/proj", "a", "proj"),
                                 (f"ssh://g{AT}gl.example:2222/a/b/proj.git", "a/b", "proj"),
                                 (f"g{AT}gl.example:a/b/proj.git", "a/b", "proj"),
                                 ("gl.example:a/proj", "a", "proj")):
            self.assertEqual(identity.detect_forge(url, setting),
                             {"kind": "gitlab", "url": "https://gl.example", "owner": owner, "repo": repo}, url)

    def test_gitlab_com(self):
        self.assertEqual(identity.detect_forge("https://gitlab.com/g/sub/p.git", None),
                         {"kind": "gitlab", "url": "https://gitlab.com", "owner": "g/sub", "repo": "p"})

    def test_nested_refused_elsewhere(self):
        for url in ("https://github.com/a/b/c", "https://git.example.org/a/b/c"):
            with self.assertRaises(identity.ForgeError) as cm:
                identity.detect_forge(url, self.SETTING)
            self.assertEqual(str(cm.exception), identity.NESTED_REFUSAL)
            self.assertNotIn("example.org", str(cm.exception))

    def test_nested_dot_segments(self):
        for url in ("https://gl.example/a/../b/p", "https://gl.example/./a/p"):
            self.assertIsNone(identity.remote_parts(url), url)

    def test_host_lowercased(self):
        self.assertEqual(identity.remote_parts("https://GIT.Example.org/o/r"), ("git.example.org", "o", "r"))

    def test_refusal(self):
        for setting in (self.SETTING, {}, None):
            with self.assertRaises(identity.ForgeError) as cm:
                identity.detect_forge("https://other.example.net/o/r", setting)
            self.assertEqual(str(cm.exception), identity.FORGE_REFUSAL)
            self.assertNotIn("other.example.net", str(cm.exception))

    def test_unparseable(self):
        for url in ("./o/r", "file://host/o/r", "http://git.example.org/o/r",
                    "https://git.example.org/o", "", None,
                    "https://git.example.org/../repo", "https://git.example.org/owner/..",
                    "https://git.example.org/owner/...git", "https://git.example.org/./r",
                    "https://git.example.org/owner/repo%2Fx", "https://git.example.org/owner/repo?x=1",
                    "https://git.example.org/owner/re#po"):
            self.assertIsNone(identity.remote_parts(url), url)
            with self.assertRaises(identity.ForgeError) as cm:
                identity.detect_forge(url, self.SETTING)
            self.assertTrue(str(cm.exception).startswith("origin is not an https"))
            self.assertNotIn("example.org", str(cm.exception))


class ReviewerLoginsTest(unittest.TestCase):
    def test_reviewer_logins(self):
        self.addCleanup(identity.use, None)
        identity.use(lambda: identity.Identities(identity.App(1, 10, "k", "baton[bot]"),
                                                 identity.App(2, 20, "k", "baton-reviewer[bot]")))
        self.assertEqual(identity.reviewer_logins(), frozenset({"baton-reviewer[bot]"}))
        identity.use(lambda: identity.Identities(identity.App(1, 10, "k", "baton[bot]"), None))
        self.assertEqual(identity.reviewer_logins(), frozenset())
        identity.use(None)
        self.assertEqual(identity.reviewer_logins(), frozenset())


class MachineLoginTest(unittest.TestCase):
    def test_machine_login(self):
        self.addCleanup(identity.use, None)
        identity.use(None)
        self.assertIsNone(identity.machine_login())
        baton = identity.App(1, 10, "k", "baton[bot]")
        identity.use(lambda: identity.Identities(baton, None))
        self.assertIsNone(identity.machine_login())
        identity.use(lambda: identity.Identities(baton, None, "baton-user"))
        self.assertEqual(identity.machine_login(), "baton-user")
        self.assertNotIn("baton-user", identity.bot_logins())
        self.assertNotIn("baton-user", identity.reviewer_logins())


class MarkAuthorsTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(identity.use, None)
        identity.use(lambda: identity.Identities(identity.App(1, 10, "k", "baton[bot]"),
                                                 identity.App(2, 20, "k", "baton-reviewer[bot]")))

    @staticmethod
    def c(id_, login):
        return {"id": id_, "author": {"login": login}}

    def mark(self, comments, reply, number=7):
        runner = FakeRunner({"gh api": reply})
        return identity.mark_authors(runner, number, comments), runner

    def test_bot_comment_is_trusted(self):
        out, _ = self.mark([self.c("IC_1", "baton")], "IC_1\tBot\n")
        self.assertEqual(out[0]["author"]["type"], "Bot")
        self.assertTrue(config.has_login(out[0]["author"], ["baton[bot]"]))

    def test_human_comment_is_not_trusted(self):
        out, _ = self.mark([self.c("IC_2", "baton")], "IC_2\tUser\n")
        self.assertEqual(out[0]["author"]["type"], "User")
        self.assertFalse(config.has_login(out[0]["author"], ["baton[bot]"]))

    def test_missing_id_and_error_fail_closed(self):
        out, _ = self.mark([self.c("IC_3", "baton")], "IC_9\tBot\n")
        self.assertEqual(out[0]["author"]["type"], "User")

        def boom(argv, **kw):
            raise identity._run.RunError("x")
        out = identity.mark_authors(boom, 7, [self.c("IC_3", "baton")])
        self.assertEqual(out[0]["author"]["type"], "User")

    def test_one_call_per_thread(self):
        out, runner = self.mark([self.c("IC_1", "baton"), self.c("IC_2", "baton")],
                                "IC_1\tBot\nIC_2\tUser\n")
        self.assertEqual(len(runner.calls), 1)
        self.assertIn("repos/{owner}/{repo}/issues/7/comments?per_page=100", runner.calls[0])
        self.assertEqual([c["author"]["type"] for c in out], ["Bot", "User"])

    def test_no_call_without_candidates(self):
        comments = [self.c("IC_1", "barretstorck"), self.c("IC_2", "baton[bot]")]
        out, runner = self.mark(comments, "")
        self.assertEqual(runner.calls, [])
        self.assertEqual(out, comments)
        identity.use(None)
        out, runner = self.mark([self.c("IC_1", "baton")], "")
        self.assertEqual(runner.calls, [])

    def test_input_not_changed(self):
        comments = [self.c("IC_1", "baton")]
        self.mark(comments, "IC_1\tBot\n")
        self.assertEqual(comments, [self.c("IC_1", "baton")])


class CliMarkingTest(unittest.TestCase):
    OWNER = "octo"

    def setUp(self):
        self.addCleanup(identity.use, None)
        identity.use(lambda: identity.Identities(identity.App(1, 10, "k", "baton[bot]"),
                                                 identity.App(2, 20, "k", "baton-reviewer[bot]")))

    def thread(self):
        question = {"id": "IC_1", "url": "u1", "author": {"login": "baton"},
                    "body": "<!-- baton:developer:question -->\nWhich one?"}
        answer = {"id": "IC_2", "url": "u2", "author": {"login": self.OWNER}, "body": "The first."}
        return {"number": 5, "title": "t", "state": "OPEN", "author": {"login": self.OWNER},
                "labels": [], "body": "b", "comments": [question, answer]}

    def run_cmd(self, fn, args, rest_type):
        import contextlib
        import copy
        import io
        import pathlib
        from baton import cli
        cfg = config.Config(root=pathlib.Path("."), data=copy.deepcopy(config.DEFAULTS))
        runner = FakeRunner({"gh issue view": json.dumps(self.thread()),
                             "gh api": f"IC_1\t{rest_type}\nIC_2\tUser\n"})
        out = io.StringIO()
        with mock.patch.object(cli, "_require_config", return_value=cfg), \
                mock.patch.object(cli, "_maintainers", return_value=[self.OWNER]), \
                mock.patch.object(cli.run, "run", runner), contextlib.redirect_stdout(out):
            self.assertEqual(getattr(cli, fn)(args), 0)
        return out.getvalue(), runner

    def test_answers_trust_a_bot_question(self):
        out, _ = self.run_cmd("cmd_answers", ["5"], "Bot")
        self.assertEqual(json.loads(out)["question"], "u1")
        self.assertEqual([a["url"] for a in json.loads(out)["answers"]], ["u2"])

    def test_answers_ignore_a_human_named_baton(self):
        out, _ = self.run_cmd("cmd_answers", ["5"], "User")
        self.assertIsNone(json.loads(out)["question"])

    def test_issue_read_prints_a_bot_comment_in_full(self):
        out, _ = self.run_cmd("cmd_issue", ["read", "5"], "Bot")
        self.assertIn("Which one?", out)

    def test_issue_read_withholds_a_human_comment(self):
        out, _ = self.run_cmd("cmd_issue", ["read", "5"], "User")
        self.assertNotIn("Which one?", out)

    def test_tier_zero_makes_no_rest_call(self):
        identity.use(None)
        for fn, args in (("cmd_answers", ["5"]), ("cmd_issue", ["read", "5"])):
            _, runner = self.run_cmd(fn, args, "Bot")
            self.assertFalse(any(line.startswith("gh api") for line in runner.lines()))


class RoleTokenPathsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = pathlib.Path(self.tmp.name) / "o-r"
        self.dir.mkdir()

    def paths(self):
        return identity.role_token_paths("gitlab", "o", "r", home=self.tmp.name)

    def write(self, text):
        (self.dir / "identity.toml").write_text(text)

    def test_both_tables_in_order(self):
        self.write('[gitlab.reviewer]\ntoken_path = "/r"\n[gitlab.baton]\ntoken_path = "/b"\n')
        self.assertEqual(list(self.paths().items()), [("baton", "/b"), ("reviewer", "/r")])

    def test_one_table(self):
        self.write('[gitlab.reviewer]\ntoken_path = "/r"\n')
        self.assertEqual(self.paths(), {"reviewer": "/r"})

    def test_no_file(self):
        self.assertEqual(self.paths(), {})

    def test_no_kind_table(self):
        self.write(VALID)
        self.assertEqual(self.paths(), {})

    def test_only_token_path(self):
        self.write('[gitlab]\ntoken_path = "/x"\n')
        self.assertEqual(self.paths(), {})

    def test_tilde_expanded(self):
        self.write('[gitlab.baton]\ntoken_path = "~/tok"\n')
        self.assertEqual(self.paths(), {"baton": os.path.expanduser("~/tok")})

    def test_invalid_toml_and_table(self):
        self.write("[gitlab")
        with self.assertRaisesRegex(identity.IdentityError, "not valid TOML"):
            self.paths()
        self.write('[gitlab.baton]\nnope = 1\n')
        with self.assertRaisesRegex(identity.IdentityError, "unknown keys"):
            self.paths()


class ReplaceTokenFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = pathlib.Path(self.tmp.name)
        self.path = self.dir / "tok"
        self.path.write_text("old\n")
        os.chmod(self.path, 0o600)

    def test_replaces_keeping_mode(self):
        got = identity.replace_token_file(str(self.path), lambda: "new")
        self.assertEqual(got, "new")
        self.assertEqual(self.path.read_text(), "new\n")
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        self.assertEqual(os.listdir(self.dir), ["tok"])

    def test_produce_raising_leaves_file(self):
        def boom():
            raise RuntimeError("x")
        with self.assertRaises(RuntimeError):
            identity.replace_token_file(str(self.path), boom)
        self.assertEqual(self.path.read_text(), "old\n")
        self.assertEqual(os.listdir(self.dir), ["tok"])

    def test_unwritable_folder(self):
        produce = mock.Mock(return_value="new")
        os.chmod(self.dir, 0o500)
        self.addCleanup(os.chmod, self.dir, 0o700)
        if os.access(self.dir, os.W_OK):
            self.skipTest("folder permissions not enforced")
        with self.assertRaisesRegex(identity.IdentityError, "cannot write in"):
            identity.replace_token_file(str(self.path), produce)
        produce.assert_not_called()
        self.assertEqual(self.path.read_text(), "old\n")


class RedactTokenTest(unittest.TestCase):
    def test_replaces_every_occurrence(self):
        self.assertEqual(identity.redact_token("a s3cret b s3cret", "s3cret"), "a [token] b [token]")

    def test_text_without_token_unchanged(self):
        self.assertEqual(identity.redact_token("nothing here", "s3cret"), "nothing here")

    def test_empty_or_none_token_unchanged(self):
        self.assertEqual(identity.redact_token("abc", None), "abc")
        self.assertEqual(identity.redact_token("abc", ""), "abc")


if __name__ == "__main__":
    unittest.main()


class ReviewMarkingTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(identity.use, None)
        identity.use(lambda: identity.Identities(identity.App(1, 10, "k", "baton[bot]"),
                                                 identity.App(2, 20, "k", "baton-reviewer[bot]")))

    def tick(self, rest_type):
        from baton import review
        body = review.compose("changes", "b" * 40, "## Tasks\n- [ ] **1.1 Fix it**\n  - Check: none\n")
        comment = {"id": "IC_9", "url": "https://x/pull/9#issuecomment-55",
                   "author": {"login": "baton-reviewer"}, "body": body}
        runner = FakeRunner({"gh pr view 9 --json comments": json.dumps({"comments": [comment]}),
                             "gh api --paginate": f"IC_9\t{rest_type}\n",
                             "gh api --paginate repos/{owner}/{repo}/pulls/9/reviews": "",
                             "gh api -X PATCH": ""})
        owner = ["owner", "baton-reviewer[bot]"]
        with mock.patch.object(identity, "write", lambda run, argv, role: run(argv)):
            return review.tick_review(runner, 9, owner, "1.1"), runner

    def test_bot_review_is_found(self):
        ticked, runner = self.tick("Bot")
        self.assertTrue(ticked)
        self.assertTrue(any("PATCH" in line for line in runner.lines()))

    def test_user_review_is_not_found(self):
        from baton import review
        with self.assertRaises(review.ReviewError):
            self.tick("User")


class TokenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.key = pathlib.Path(cls.tmp.name) / "k.pem"
        cls.pub = pathlib.Path(cls.tmp.name) / "p.pem"
        subprocess.run(["openssl", "genrsa", "-out", str(cls.key), "2048"], check=True,
                       capture_output=True)
        subprocess.run(["openssl", "rsa", "-in", str(cls.key), "-pubout", "-out", str(cls.pub)],
                       check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        identity._cache.clear()
        self.app = identity.App(7, 70, str(self.key), "x[bot]")

    def test_jwt_verifies(self):
        now = 1_000_000
        signed = identity.jwt(self.app, run, now)
        head, claims, sig = signed.split(".")
        pad = lambda s: s + "=" * (-len(s) % 4)
        self.assertEqual(json.loads(base64.urlsafe_b64decode(pad(head))),
                         {"alg": "RS256", "typ": "JWT"})
        self.assertEqual(json.loads(base64.urlsafe_b64decode(pad(claims))),
                         {"iat": now - 60, "exp": now + 540, "iss": 7})
        sigfile = pathlib.Path(self.tmp.name) / "sig"
        sigfile.write_bytes(base64.urlsafe_b64decode(pad(sig)))
        proc = subprocess.run(["openssl", "dgst", "-sha256", "-verify", str(self.pub),
                               "-signature", str(sigfile)], input=f"{head}.{claims}".encode(),
                              capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_missing_key_is_identity_error(self):
        app = identity.App(7, 70, "/nonexistent/key.pem", "x")
        with self.assertRaises(identity.IdentityError):
            identity.jwt(app, run, 1000)

    def test_token_is_memoised(self):
        calls = []

        def post(url, headers):
            calls.append((url, headers))
            return {"token": "ghs_" + "a" * 30, "expires_at": "2026-01-01T01:00:00Z"}
        now = calendar.timegm((2026, 1, 1, 0, 0, 0))
        first = identity.token(self.app, run, post, now)
        self.assertEqual(identity.token(self.app, run, post, now + 3000), first)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0][0].endswith("/app/installations/70/access_tokens"))
        self.assertTrue(calls[0][1]["Authorization"].startswith("Bearer "))
        identity.token(self.app, run, post, now + 3560)
        self.assertEqual(len(calls), 2)

    def test_failing_post_leaks_nothing(self):
        def post(url, headers):
            raise RuntimeError("boom " + headers["Authorization"])
        with self.assertRaises(identity.IdentityError) as cm:
            identity.token(self.app, run, post, 1000)
        self.assertNotIn("eyJ", str(cm.exception))
        self.assertNotIn("boom", str(cm.exception))


class WriteTest(unittest.TestCase):
    def setUp(self):
        from tests.fakes import FakeRunner
        self.runner = FakeRunner()
        self.minted = []
        self._token = identity.token
        identity.token = lambda app, runner, post, now: (self.minted.append(app.app_id) or f"tok{app.app_id}")
        self.ids = identity.Identities(identity.App(1, 11, "k", "baton[bot]"),
                                       identity.App(2, 22, "k", "baton-reviewer[bot]"))

    def tearDown(self):
        identity.token = self._token
        identity.use(None)

    def test_route(self):
        self.assertEqual(identity.route("reviewer"), "reviewer")
        for role in ("developer", "orchestrator", "refine", "triager", "researcher"):
            self.assertEqual(identity.route(role), "baton")

    def test_tier0_has_no_env(self):
        identity.use(lambda: None)
        identity.write(self.runner, ["gh", "x"], "developer", cwd="d")
        self.assertEqual(self.runner.envs, [None])
        self.assertEqual(self.minted, [])

    def test_tier1_routes_token(self):
        identity.use(lambda: self.ids)
        identity.write(self.runner, ["gh", "x"], "developer")
        identity.write(self.runner, ["gh", "y"], "reviewer")
        self.assertEqual([e["GH_TOKEN"] for e in self.runner.envs], ["tok1", "tok2"])
        self.assertEqual(self.runner.envs[0]["GH_PROMPT_DISABLED"], "1")

    def test_loader_called_once(self):
        calls = []
        identity.use(lambda: calls.append(1) or self.ids)
        identity.write(self.runner, ["gh"], "developer")
        identity.write(self.runner, ["gh"], "developer")
        self.assertEqual(len(calls), 1)

    def test_missing_entry_raises(self):
        identity.use(lambda: identity.Identities(baton=self.ids.baton))
        with self.assertRaises(identity.IdentityError):
            identity.write(self.runner, ["gh"], "reviewer")
        self.assertEqual(self.runner.calls, [])

    def test_failed_mint_never_runs(self):
        def boom(*a):
            raise identity.IdentityError("nope")
        identity.token = boom
        identity.use(lambda: self.ids)
        with self.assertRaises(identity.IdentityError):
            identity.write(self.runner, ["gh"], "developer")
        self.assertEqual(self.runner.calls, [])


class DescribeTest(unittest.TestCase):
    def test_tier_zero(self):
        out = identity.describe(None)
        self.assertEqual(out["tier"], 0)
        self.assertEqual(out["roles"]["reviewer"], {"login": None, "route": "maintainer"})
        self.assertIn("orchestrator", out["roles"])
        self.assertNotIn("machine", out)

    def test_tier_one_has_nothing_secret(self):
        ids = identity.Identities(identity.App(11, 22, "/secret/key.pem", "baton[bot]"),
                                  identity.App(33, 44, "/secret/r.pem", "baton-reviewer[bot]"))
        out = identity.describe(ids)
        self.assertEqual(out["tier"], 1)
        self.assertNotIn("machine", out)
        self.assertEqual(out["roles"]["reviewer"], {"login": "baton-reviewer[bot]", "route": "reviewer"})
        self.assertEqual(out["roles"]["developer"], {"login": "baton[bot]", "route": "baton"})
        text = json.dumps(out)
        for bad in ("secret", "11", "22", "33", "44", ".pem"):
            self.assertNotIn(bad, text)

    def test_tier_two(self):
        ids = identity.Identities(identity.App(11, 22, "/secret/key.pem", "baton[bot]"),
                                  identity.App(33, 44, "/secret/r.pem", "baton-reviewer[bot]"),
                                  "baton-user")
        out = identity.describe(ids)
        self.assertEqual(out["tier"], 2)
        self.assertEqual(out["machine"], "baton-user")
        self.assertEqual(out["roles"]["reviewer"], {"login": "baton-reviewer[bot]", "route": "reviewer"})
        self.assertEqual(out["roles"]["developer"], {"login": "baton[bot]", "route": "baton"})
        text = json.dumps(out)
        for bad in ("secret", "11", "22", "33", "44", ".pem"):
            self.assertNotIn(bad, text)


class GitIdentityTest(unittest.TestCase):
    def setUp(self):
        from unittest import mock
        from tests.fakes import FakeRunner
        self.runner = FakeRunner()
        self.ids = identity.Identities(identity.App(1, 11, "k", "baton[bot]"))
        p = mock.patch.object(identity, "token", lambda *a: "tok-baton")
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(identity.use, None)

    def test_refspec_problem(self):
        ok = lambda ref: True
        self.assertIsNone(identity.refspec_problem("HEAD:refs/heads/b", "main", ok))
        self.assertIsNone(identity.refspec_problem("HEAD:refs/heads/issue-258-x", "main", ok))
        for bad in ["--delete", "-o", "--receive-pack=x", "--mirror", "+HEAD:refs/heads/b",
                    ":refs/heads/b", "HEAD", "a:b:c", "HEAD:main", "HEAD:refs/tags/v1",
                    "HEAD:refs/heads/", "HEAD:refs/heads/main",
                    "refs/heads/*:refs/heads/*", "HEAD:refs/heads/*", "HEAD*:refs/heads/b",
                    "HEAD:refs/heads/a^b", "HEAD^:refs/heads/b", "HEAD:refs/heads/a?b",
                    "HEAD:refs/heads/a[b", "HEAD:refs/heads/a\\b", "HEAD:refs/heads/a b",
                    "HEAD\t:refs/heads/b"]:
            with self.subTest(refspec=bad):
                self.assertIsInstance(identity.refspec_problem(bad, "main", ok), str)
        self.assertIsNone(identity.refspec_problem("HEAD:refs/heads/main", "trunk", ok))

    def test_refspec_problem_ref_ok(self):
        seen = []

        def no(ref):
            seen.append(ref)
            return False
        msg = identity.refspec_problem("HEAD:refs/heads/main", "main", no)
        self.assertIn("check-ref-format", msg)
        self.assertEqual(seen, ["refs/heads/main"])

    def test_ref_format_ok(self):
        from tests.fakes import FakeRunner
        runner = FakeRunner()
        with mock.patch.object(identity._run, "run", runner):
            self.assertTrue(identity.ref_format_ok("refs/heads/b"))
        self.assertEqual(runner.calls, [["git", "check-ref-format", "refs/heads/b"]])

        def boom(*a, **k):
            raise identity._run.RunError("bad")
        with mock.patch.object(identity._run, "run", boom):
            self.assertFalse(identity.ref_format_ok("refs/heads/b"))

    def test_github_repo(self):
        for url, want in [("https://github.com/o/r", "o/r"), ("https://github.com/o/r.git", "o/r"),
                          ("https://github.com/o/r.git/", "o/r"), ("https://u:pw" + AT + "github.com/o/r.git", "o/r"),
                          ("ssh://git" + AT + "github.com/o/r.git", "o/r"), ("ssh://git" + AT + "github.com:22/o/r", "o/r"),
                          (SCP + "o/r.git", "o/r"), ("../r.git", None),
                          ("https://gitlab.com/o/r.git", None), ("https://evilgithub.com/o/r", None),
                          ("", None)]:
            with self.subTest(url=url):
                self.assertEqual(identity.github_repo(url), want)

    def test_origin_problem(self):
        self.assertIsNone(identity.origin_problem(SCP + "O/R.git", "o/r"))
        self.assertIn("fork/r", identity.origin_problem(SCP + "fork/r.git", "o/r"))
        self.assertIn("not a GitHub", identity.origin_problem("https://gitlab.com/o/r.git", "o/r"))
        msg = identity.origin_problem("https://user:secret" + AT + "github.com/fork/r.git", "o/r")
        self.assertNotIn("secret", msg)
        self.assertNotIn("user", msg)

    def test_tier0(self):
        identity.use(lambda: None)
        self.assertEqual(identity.push_command("HEAD:refs/heads/b", "o/r"),
                         (["git", "push", "--", "origin", "HEAD:refs/heads/b"], None))
        self.assertIsNone(identity.commit_identity(self.runner))
        self.assertEqual(self.runner.calls, [])

    def test_tier1_push_keeps_token_out_of_argv(self):
        identity.use(lambda: self.ids)
        argv, env = identity.push_command("HEAD:refs/heads/b", "o/r")
        self.assertIn("https://github.com/o/r.git", argv)
        self.assertEqual(argv[-3:], ["--", "https://github.com/o/r.git", "HEAD:refs/heads/b"])
        self.assertEqual(argv[1:4], ["-c", "credential.helper=", "-c"])
        self.assertFalse(any("tok-baton" in a for a in argv))
        self.assertEqual(env, {"BATON_GIT_TOKEN": "tok-baton", "GIT_TERMINAL_PROMPT": "0"})

    def test_commit_identity(self):
        from tests.fakes import FakeRunner
        identity.use(lambda: self.ids)
        runner = FakeRunner({"gh api users/baton[bot]": '{"id": 42}'})
        self.assertEqual(identity.commit_identity(runner),
                         ("baton[bot]", "42+baton[bot]@users.noreply.github.com"))

    def test_missing_id_raises(self):
        from tests.fakes import FakeRunner
        identity.use(lambda: self.ids)
        for reply in ('{"login": "x"}', '{"id": "7"}', 'nope', ''):
            with self.assertRaises(identity.IdentityError) as cm:
                identity.commit_identity(FakeRunner({"gh api": reply}))
            self.assertIn("baton[bot]", str(cm.exception))


class ActualLoginTest(unittest.TestCase):
    app = identity.App(7, 70, "/k/x.pem", "x[bot]")

    def test_app_login(self):
        sent = []

        def get(url, headers):
            sent.append((url, headers))
            return {"slug": "baton"}
        with mock.patch.object(identity, "jwt", return_value="jwt-x"):
            self.assertEqual(identity.app_login(self.app, None, get, 0), "baton[bot]")
        self.assertEqual(sent[0][0], "https://api.github.com/app")
        self.assertEqual(sent[0][1]["Authorization"], "Bearer jwt-x")

    def test_no_slug(self):
        with mock.patch.object(identity, "jwt", return_value="j"):
            with self.assertRaisesRegex(identity.IdentityError, "no slug"):
                identity.app_login(self.app, None, lambda u, h: {}, 0)

    def test_installation_repos_pages(self):
        pages = {1: {"total_count": 101, "repositories": [{"full_name": f"o/r{i}"} for i in range(100)]},
                 2: {"total_count": 101, "repositories": [{"full_name": "o/last"}]}}
        urls = []

        def get(url, headers):
            urls.append(url)
            self.assertEqual(headers["Authorization"], "Bearer tok")
            return pages[int(url.rsplit("=", 1)[1])]
        names = identity.installation_repos("tok", get)
        self.assertEqual(len(names), 101)
        self.assertIn("o/last", names)
        self.assertEqual(len(urls), 2)


class ChildEnvTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(identity.use, None)

    def use(self, ids):
        identity.use(lambda: ids)
        patcher = mock.patch.object(identity, "token", lambda app, *a: (
            "tok-reviewer" if app.app_id == 2 else "tok-baton"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_tier_0(self):
        self.use(None)
        self.assertIsNone(identity.child_env("developer"))

    def test_tier_1(self):
        self.use(identity.Identities(identity.App(1, 10, "/k/b.pem", "baton[bot]"),
                                     identity.App(2, 20, "/k/r.pem", "baton-reviewer[bot]")))
        self.assertEqual(identity.child_env("developer"),
                         {"GH_TOKEN": "tok-baton", "GH_PROMPT_DISABLED": "1"})
        self.assertEqual(identity.child_env("reviewer")["GH_TOKEN"], "tok-reviewer")

    def test_missing_entry(self):
        self.use(identity.Identities(identity.App(1, 10, "/k/b.pem", "baton[bot]"), None))
        with self.assertRaises(identity.IdentityError):
            identity.child_env("reviewer")


class ConfiguredForTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = pathlib.Path(self.tmp.name) / "o-r"
        d.mkdir()
        (d / "identity.toml").write_text(VALID)

    def found(self, url):
        runner = FakeRunner({"git remote get-url origin": url})
        return identity.configured_for("/w", runner, home=self.tmp.name)

    def test_https_and_scp(self):
        self.assertEqual(self.found("https://github.com/o/r.git\n").baton.app_id, 1)
        self.assertEqual(self.found(SCP + "o/r.git\n").baton.app_id, 1)

    def test_not_github(self):
        self.assertIsNone(self.found("https://example.org/o/r\n"))

    def test_no_identity_file(self):
        self.assertIsNone(self.found("https://github.com/o/other\n"))

    def test_run_error(self):
        def boom(argv, cwd=None):
            raise identity._run.RunError("no origin")
        self.assertIsNone(identity.configured_for("/w", boom, home=self.tmp.name))


class StatusTest(unittest.TestCase):
    def test_204(self):
        resp = mock.MagicMock()
        resp.status = 204
        resp.__enter__.return_value = resp
        with mock.patch.object(identity.urllib.request, "urlopen", return_value=resp):
            self.assertEqual(identity._status("https://x/y", {}), 204)

    def test_http_error_code(self):
        err = identity.urllib.error.HTTPError("https://x/y", 404, "nf", {}, None)
        with mock.patch.object(identity.urllib.request, "urlopen", side_effect=err):
            self.assertEqual(identity._status("https://x/y", {}), 404)

    def test_url_error(self):
        err = identity.urllib.error.URLError("boom")
        with mock.patch.object(identity.urllib.request, "urlopen", side_effect=err):
            with self.assertRaises(identity.IdentityError) as cm:
                identity._status("https://x/y", {"Authorization": "Bearer SECRET"})
        self.assertNotIn("SECRET", str(cm.exception))


class CmdIdentityForgeTest(unittest.TestCase):
    FORGEJO = {"kind": "forgejo", "url": "https://f.example", "owner": "o", "repo": "r"}
    GITHUB = {"kind": "github", "url": "https://github.com", "owner": "o", "repo": "r"}

    def run_identity(self, logins, forge, who=None):
        from baton import cli
        err = io.StringIO()
        out = io.StringIO()
        commit = mock.Mock(return_value=who)
        detect = mock.Mock(return_value=forge)
        with mock.patch.object(cli.identity, "bot_logins", return_value=logins), \
                mock.patch.object(cli.config, "load", return_value=None), \
                mock.patch.object(cli, "_detect_forge", detect), \
                mock.patch.object(cli.identity, "commit_identity", commit), \
                mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            code = cli.main(["identity", "worktree"])
        return code, out.getvalue(), err.getvalue(), commit, detect

    def test_app_tier_refused_on_forgejo(self):
        code, _, err, commit, _ = self.run_identity(["baton[bot]"], self.FORGEJO)
        self.assertEqual(code, 1)
        self.assertIn("Forgejo", err)
        self.assertIn("machine-user", err)
        commit.assert_not_called()

    def test_tier_zero_on_forgejo_unchanged(self):
        code, out, _, commit, detect = self.run_identity([], self.FORGEJO)
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "tier 0: commits keep your git identity")
        detect.assert_not_called()

    def test_app_tier_on_github_unchanged(self):
        _, _, _, commit, _ = self.run_identity(["baton[bot]"], self.GITHUB)
        commit.assert_called()


class _RotateFiles:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.paths = {}
        for name in ("baton", "reviewer"):
            p = os.path.join(self.tmp.name, f"{name}.token")
            with open(p, "w") as f:
                f.write(f"old-{name}\n")
            os.chmod(p, 0o600)
            self.paths[name] = p

    def read(self, name):
        with open(self.paths[name]) as f:
            return f.read().strip()


class RotateRoleTokensTest(_RotateFiles, unittest.TestCase):
    DAY = datetime.date(2027, 11, 27)

    def rotate_with(self, rotate):
        with mock.patch.object(identity, "role_token_paths", return_value=self.paths):
            return identity.rotate_role_tokens("gitlab", "o", "r", rotate)

    def test_both_rewritten_mode_kept(self):
        lines, ok = self.rotate_with(lambda t: ("project", "new-" + t, self.DAY))
        self.assertTrue(ok)
        self.assertEqual(self.read("baton"), "new-old-baton")
        self.assertEqual(self.read("reviewer"), "new-old-reviewer")
        for p in self.paths.values():
            self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)
        self.assertEqual(lines[0], "rotated [gitlab.baton] (project access token), expires 2027-11-27")
        self.assertEqual(len(lines), 2)

    def test_one_failure_leaves_file_and_continues(self):
        from baton.forge.gitlab import GitLabError

        def rotate(token):
            if token == "old-baton":
                raise GitLabError("POST /x failed: HTTP 403", status=403)
            return ("personal", "new-secret", self.DAY)

        lines, ok = self.rotate_with(rotate)
        self.assertFalse(ok)
        self.assertEqual(self.read("baton"), "old-baton")
        self.assertEqual(self.read("reviewer"), "new-secret")
        self.assertTrue(lines[0].startswith("[gitlab.baton]: "))
        text = "\n".join(lines)
        for secret in ("old-baton", "old-reviewer", "new-secret"):
            self.assertNotIn(secret, text)

    def test_rotated_but_file_not_written_says_so(self):
        def rotate(token):
            return ("personal", "new-secret", self.DAY)

        with mock.patch("os.replace", side_effect=OSError("No space left on device")):
            lines, ok = self.rotate_with(rotate)
        self.assertFalse(ok)
        self.assertEqual(self.read("baton"), "old-baton")
        self.assertEqual(self.read("reviewer"), "old-reviewer")
        self.assertEqual(len(lines), 2)
        for line in lines:
            self.assertIn("rotated but", line)
            self.assertNotIn("new-secret", line)


class CmdIdentityRotateTest(_RotateFiles, unittest.TestCase):
    def found(self, kind):
        return {"kind": kind, "url": "https://g.example", "owner": "o", "repo": "r"}

    def run_rotate(self, kind, paths=None, replies=None):
        from baton import cli
        from baton.forge.gitlab import GitLab
        from tests.fakes import FakeTransport
        backend = GitLab("https://g.example/", "o", "r", token="x", transport=FakeTransport(replies or {}))
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli.config, "load", return_value=None), \
                mock.patch.object(cli, "_detect_forge", return_value=self.found(kind)), \
                mock.patch.object(cli.identity, "role_token_paths",
                                  return_value=self.paths if paths is None else paths), \
                mock.patch.object(cli.forge, "for_repo", return_value=backend), \
                mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            code = cli.main(["identity", "rotate"])
        return code, out.getvalue(), err.getvalue()

    def test_github_and_forgejo_not_supported(self):
        for kind, name in (("github", "GitHub"), ("forgejo", "Forgejo")):
            code, _, err = self.run_rotate(kind)
            self.assertEqual(code, 2)
            self.assertIn(f"not supported on {name}", err)

    def test_gitlab_without_tables(self):
        code, out, _ = self.run_rotate("gitlab", paths={})
        self.assertEqual(code, 0)
        self.assertIn("nothing to rotate", out)

    def test_gitlab_rotates_files(self):
        code, out, _ = self.run_rotate(
            "gitlab", replies={"POST /api/v4/personal_access_tokens/self/rotate": (200, {"token": "glpat-new"})})
        self.assertEqual(code, 0)
        self.assertEqual(self.read("baton"), "glpat-new")
        self.assertEqual(self.read("reviewer"), "glpat-new")
        self.assertIn("rotated [gitlab.baton]", out)

    def test_gitlab_403_exits_1(self):
        code, _, err = self.run_rotate(
            "gitlab", replies={"POST": (403, {"message": "insufficient_scope"})})
        self.assertEqual(code, 1)
        self.assertIn("[gitlab.baton]", err)
        self.assertEqual(self.read("baton"), "old-baton")
