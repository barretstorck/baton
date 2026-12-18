import copy
import json
import os
import pathlib
import unittest
from baton import checklist, config, planfile
from tests.fakes import FakeRunner

SHA = "a" * 40
BODY = f"""## Context
x

## Plan
Written against: {SHA}

- [x] **1. First step**
  - Files: `a.py`
  - Check: none
- [ ] **2. Second step**
  - Files: `b.py`
- [ ] **3. Third step**
  - Check: `tests/test_c.py`

## Decisions
- kept
"""

DEV_BODY = f"""## Context
x

## Developer Plan

Written against: {SHA}

### Verification
`make test`

### Pattern
Some text.

- [x] Task 1: First step
  <details>
  <summary>Click to see plan details</summary>

  - Files: `a.py`
  - Provides: `f()`
  - Check: none

  </details>
- [ ] Task 2: Second step
  <details>
  <summary>Click to see plan details</summary>

  - Files: `b.py`
  - Provides: `g()`

  </details>

## Decisions
- kept
"""


class DeveloperPlanTest(unittest.TestCase):
    def test_plan_parse(self):
        got = checklist.plan(DEV_BODY)
        self.assertEqual(got["written_against"], SHA)
        self.assertEqual(got["next"], "2")
        self.assertEqual([(t["id"], t["title"], t["done"]) for t in got["tasks"]],
                         [("1", "First step", True), ("2", "Second step", False)])

    def test_tick_changes_only_task_line(self):
        out, changed = checklist.tick(DEV_BODY, "plan", "2")
        self.assertTrue(changed)
        self.assertEqual(out, DEV_BODY.replace("- [ ] Task 2", "- [x] Task 2"))

    def test_task_line(self):
        n = checklist.task_line(DEV_BODY, "2")
        self.assertTrue(DEV_BODY.splitlines()[n - 1].startswith("- [ ] Task 2"))

    def test_as_built_inside_details(self):
        out = checklist.add_as_built(DEV_BODY, "plan", "2", "g(x)")
        self.assertIn("  - Provides: `g()`\n  - Provides (as built): g(x)\n", out)

    def test_star_bullet_and_dotted_id(self):
        got = checklist.parse("* [X] Task 2.1: Sub\n")
        self.assertEqual(got, [{"id": "2.1", "title": "Sub", "done": True}])


def _dev_task(n, title, uses=""):
    return (f"- [ ] Task {n}: {title}\n  <details>\n"
            f"  <summary>Click to see plan details</summary>\n\n"
            f"  - Files: `f{n}.py`\n{uses}\n  </details>\n")


class DeveloperPlanEditTest(unittest.TestCase):
    BODY = (f"## Developer Plan\n\nWritten against: {SHA}\n\n### Verification\n`make`\n\n"
            + _dev_task(1, "One").replace("[ ]", "[x]") + _dev_task(2, "Two")
            + _dev_task(3, "Three", "  - Uses: task 2\n") + "\n## Decisions\n- kept\n")

    def ids(self, body):
        return [(t["id"], t["title"]) for t in checklist.plan(body)["tasks"]]

    def test_replace_from_task_two(self):
        new = _dev_task(2, "New two") + _dev_task(3, "New three")
        out = checklist.replace_plan(self.BODY, "2", new)
        self.assertEqual(self.ids(out), [("1", "One"), ("2", "New two"), ("3", "New three")])
        self.assertIn(_dev_task(1, "One").replace("[ ]", "[x]"), out)
        self.assertIn("## Decisions\n- kept\n", out)

    def test_insert_before_task_two(self):
        out = checklist.replace_plan(self.BODY, "2", _dev_task(2, "Inserted"), insert=True)
        self.assertEqual(self.ids(out), [("1", "One"), ("2", "Inserted"), ("3", "Two"),
                                         ("4", "Three")])
        self.assertIn(_dev_task(3, "Two").replace("f3.py", "f2.py"), out)
        self.assertIn(_dev_task(4, "Three", "  - Uses: task 3\n").replace("f4.py", "f3.py"), out)

    def test_done_task_refused(self):
        with self.assertRaises(checklist.TaskError):
            checklist.replace_plan(self.BODY, "1", _dev_task(1, "Again"))

    def test_error_names_new_form(self):
        with self.assertRaisesRegex(checklist.TaskError, r"Task <n>: <title>"):
            checklist.replace_plan(self.BODY, "2", "junk\n")


REVIEW = """<!-- baton:reviewer:review verdict=changes commit=%s -->
**Baton reviewer: review (changes requested, commit aaaaaaa)**

## Tasks
- [ ] **1.1 Clamp the estimate**
  - Problem: `x.py:5`
  - Fix:
    ```sh
    # not a heading
    cargo test x
    ```
- [ ] **1.2 Rename**

## Follow-up issues
- none
""" % SHA


def _review_task(rid, title):
    return (f"- [ ] Task {rid}: {title}\n  <details>\n"
            f"  <summary>Click to see plan details</summary>\n\n"
            f"  - Problem: `x.py:5` it breaks\n"
            f"  - Fix:\n    ```sh\n    # not a heading\n    cargo test x\n    ```\n"
            f"  - Check: none\n\n  </details>\n")


REVIEW_NEW = (f"<!-- baton:reviewer:review verdict=changes commit={SHA} -->\n"
              "**Baton reviewer: review (changes requested, commit aaaaaaa)**\n\n## Tasks\n"
              + _review_task("1.1", "Clamp the estimate")
              + _review_task("1.2", "Rename")
              + "\n## Follow-up issues\n- none\n")


class ReviewNewLayoutTest(unittest.TestCase):
    def test_tasks_under_reads_only_the_box_lines(self):
        tasks = checklist.tasks_under(REVIEW_NEW, "tasks")
        self.assertEqual(tasks, [{"id": "1.1", "title": "Clamp the estimate", "done": False},
                                 {"id": "1.2", "title": "Rename", "done": False}])
        self.assertEqual(checklist.tasks_under(REVIEW_NEW, "follow-up issues"), [])

    def test_tick_only_that_box_and_leaves_the_block(self):
        new, changed = checklist.tick(REVIEW_NEW, "tasks", "1.2")
        self.assertTrue(changed)
        self.assertEqual(new, REVIEW_NEW.replace("- [ ] Task 1.2:", "- [x] Task 1.2:"))

    def test_ticked_task_reads_as_done(self):
        new, _ = checklist.tick(REVIEW_NEW, "tasks", "1.1")
        tasks = checklist.tasks_under(new, "tasks")
        self.assertEqual([t["done"] for t in tasks], [True, False])
        self.assertEqual(checklist.tick(new, "tasks", "1.1"), (new, False))
        self.assertEqual(checklist.progress(tasks), {"done": 1, "total": 2, "next": "1.2"})


class BodyLimitTest(unittest.TestCase):
    def test_oversized_body_runs_nothing(self):
        runner = FakeRunner()
        body = "x" * (checklist.MAX_BODY + 1)
        with self.assertRaises(checklist.TaskError) as ctx:
            checklist._save_issue(runner, 5, body)
        self.assertEqual(runner.calls, [])
        self.assertIn("65536", str(ctx.exception))
        self.assertIn(str(len(body)), str(ctx.exception))

    def test_body_at_limit_is_saved(self):
        runner = FakeRunner()
        checklist._save_issue(runner, 5, "x" * checklist.MAX_BODY)
        self.assertEqual(len(runner.calls), 1)


class ParseTest(unittest.TestCase):
    def test_plan(self):
        found = checklist.plan(BODY)
        self.assertEqual(found["written_against"], SHA)
        self.assertEqual([(t["id"], t["done"]) for t in found["tasks"]],
                         [("1", True), ("2", False), ("3", False)])
        self.assertEqual(found["tasks"][1]["title"], "Second step")
        self.assertEqual(found["next"], "2")

    def test_no_plan(self):
        self.assertIsNone(checklist.plan("## Context\nx\n"))

    def test_fenced_hash_lines_are_not_headings(self):
        tasks = checklist.tasks_under(REVIEW, "tasks")
        self.assertEqual([t["id"] for t in tasks], ["1.1", "1.2"])
        self.assertEqual(checklist.tasks_under(REVIEW, "follow-up issues"), [])

    def test_crlf(self):
        found = checklist.plan(BODY.replace("\n", "\r\n"))
        self.assertEqual(found["next"], "2")
        self.assertEqual(found["written_against"], SHA)

    def test_progress(self):
        self.assertEqual(checklist.progress(checklist.plan(BODY)["tasks"]),
                         {"done": 1, "total": 3, "next": "2"})


class TaskLineTest(unittest.TestCase):
    def test_line_of_each_task(self):
        lines = BODY.splitlines()
        for task_id in ("1", "2", "3"):
            number = checklist.task_line(BODY, task_id)
            self.assertTrue(lines[number - 1].startswith(f"- [") and f"**{task_id}." in lines[number - 1])

    def test_unknown_task_or_no_plan(self):
        self.assertIsNone(checklist.task_line(BODY, "9"))
        self.assertIsNone(checklist.task_line("## Context\nx\n", "1"))
        self.assertIsNone(checklist.task_line("", "1"))

    def test_crlf(self):
        crlf = BODY.replace("\n", "\r\n")
        self.assertEqual(checklist.task_line(crlf, "2"), checklist.task_line(BODY, "2"))


class TickTest(unittest.TestCase):
    def test_ticks_only_that_box(self):
        new, changed = checklist.tick(BODY, "plan", "2")
        self.assertTrue(changed)
        self.assertEqual(new, BODY.replace("- [ ] **2.", "- [x] **2."))

    def test_already_ticked_is_unchanged(self):
        self.assertEqual(checklist.tick(BODY, "plan", "1"), (BODY, False))

    def test_unknown_task_or_section(self):
        with self.assertRaises(checklist.TaskError):
            checklist.tick(BODY, "plan", "9")
        with self.assertRaises(checklist.TaskError):
            checklist.tick(BODY, "tasks", "1")

    def test_review_task_and_crlf(self):
        crlf = REVIEW.replace("\n", "\r\n")
        new, changed = checklist.tick(crlf, "tasks", "1.2")
        self.assertTrue(changed)
        self.assertEqual(new, crlf.replace("- [ ] **1.2", "- [x] **1.2"))


class InsertTest(unittest.TestCase):
    PLAN = f"""## Plan
Written against: {SHA}

- [x] **1. One**
  - Files: `a.py`
- [ ] **2. Two**
  - Files: `b.py`
- [ ] **3. Three**
  - Uses: task 1 and task 2
- [ ] **4. Four**
  - Uses: task 4 and Task 3, see task 1.2

## Decisions
- kept
"""
    NEW = "- [ ] **3. Inserted**\n  - Uses: task 3\n"

    def test_renumbers_and_shifts_references(self):
        body = checklist.replace_plan(self.PLAN, "3", self.NEW, insert=True)
        found = checklist.plan(body)
        self.assertEqual([(t["id"], t["title"]) for t in found["tasks"]],
                         [("1", "One"), ("2", "Two"), ("3", "Inserted"),
                          ("4", "Three"), ("5", "Four")])
        self.assertIn("  - Uses: task 3\n- [ ] **4. Three**", body)
        self.assertIn("  - Uses: task 1 and task 2\n", body)
        self.assertIn("  - Uses: task 5 and Task 4, see task 1.2\n", body)
        self.assertTrue(body.endswith("## Decisions\n- kept\n"))

    def test_refuses_when_a_later_task_is_done(self):
        with self.assertRaises(checklist.TaskError):
            checklist.replace_plan(self.PLAN, "1", self.NEW, insert=True)

    def test_shifts_every_number_in_a_task_list(self):
        plan = self.PLAN.replace("task 4 and Task 3, see task 1.2",
                                 "tasks 2 and 3, tasks 1, 2 and 3, see task 1.2")
        body = checklist.replace_plan(plan, "2", "- [ ] **2. Inserted**\n", insert=True)
        self.assertIn("  - Uses: tasks 3 and 4, tasks 1, 3 and 4, see task 1.2\n", body)

    def test_inserting_after_the_last_task_appends(self):
        body = checklist.replace_plan(self.PLAN, "5", "- [ ] **5. Last**\n", insert=True)
        self.assertEqual([t["title"] for t in checklist.plan(body)["tasks"]],
                         ["One", "Two", "Three", "Four", "Last"])
        with self.assertRaises(checklist.TaskError):
            checklist.replace_plan(self.PLAN, "6", "- [ ] **6. Gap**\n", insert=True)

    def test_plan_changes_lists_the_shift(self):
        replaced, written = checklist.plan_changes(self.PLAN, "3", self.NEW, insert=True)
        self.assertEqual(replaced, [("3", "Three"), ("4", "Four")])
        self.assertEqual([i for i, _ in written], ["3", "4", "5"])


class ReplaceTest(unittest.TestCase):
    NEW = "- [ ] **2. New second**\n  - Files: `d.py`\n- [ ] **3. New third**\n"

    def test_replaces_open_tasks_from_n(self):
        body = checklist.replace_plan(BODY, "2", self.NEW)
        found = checklist.plan(body)
        self.assertEqual([t["title"] for t in found["tasks"]],
                         ["First step", "New second", "New third"])
        self.assertIn(f"Written against: {SHA}", body)
        self.assertTrue(body.endswith("## Decisions\n- kept\n"))
        self.assertIn("  - Files: `a.py`", body)
        self.assertNotIn("b.py", body)

    def test_refuses_to_replace_a_done_task(self):
        with self.assertRaises(checklist.TaskError):
            checklist.replace_plan(BODY, "1", "- [ ] **1. Again**\n")

    def test_refuses_bad_numbering_or_ticked_or_text_first(self):
        for text in ("- [ ] **3. Skips two**\n", "- [x] **2. Done already**\n",
                     "Intro\n- [ ] **2. X**\n", "no tasks at all\n"):
            with self.subTest(text=text), self.assertRaises(checklist.TaskError):
                checklist.replace_plan(BODY, "2", text)

    def test_needs_a_plan(self):
        with self.assertRaises(checklist.TaskError):
            checklist.replace_plan("## Context\nx\n", "1", "- [ ] **1. X**\n")


PHOTO = """## Plan
Written against: %s

- [x] **4. Four**
- [ ] **5. Five**
  - Files: `e.py`
- [ ] **6. Six**
  - Files: `f.py`

## Decisions
- kept
""" % SHA
MERGED = "- [ ] **5. Five and six**\n  - Files: `e.py`, `f.py`\n"


class DropTest(unittest.TestCase):
    def test_fewer_tasks_refused_naming_the_dropped(self):
        with self.assertRaises(checklist.TaskError) as caught:
            checklist.replace_plan(PHOTO, "5", MERGED)
        self.assertIn("6 (Six)", str(caught.exception))
        self.assertIn("--drop", str(caught.exception))

    def test_drop_accepts(self):
        body = checklist.replace_plan(PHOTO, "5", MERGED, drop=True)
        self.assertEqual([t["id"] for t in checklist.plan(body)["tasks"]], ["4", "5"])

    def test_equal_or_more_accepted(self):
        two = "- [ ] **5. A**\n- [ ] **6. B**\n- [ ] **7. C**\n"
        checklist.replace_plan(PHOTO, "5", "- [ ] **5. A**\n- [ ] **6. B**\n")
        checklist.replace_plan(PHOTO, "5", two)

    def test_plan_changes(self):
        self.assertEqual(checklist.plan_changes(PHOTO, "5", MERGED),
                         ([("5", "Five"), ("6", "Six")], [("5", "Five and six")]))

    def test_body_plan_issue_level(self):
        runner = issue_runner(PHOTO)
        with self.assertRaises(checklist.TaskError):
            checklist.replace_issue_plan(cfg(), runner, 7, "5", MERGED, [])
        self.assertFalse(any("issue edit" in line for line in runner.lines()))
        found = checklist.replace_issue_plan(cfg(), runner, 7, "5", MERGED, [], drop=True)
        self.assertEqual(found["dropped"], [("6", "Six")])
        self.assertEqual(found["replaced"], [("5", "Five"), ("6", "Six")])
        self.assertTrue(any("issue edit" in line for line in runner.lines()))


def cfg():
    return config.Config(root=pathlib.Path("."), data=copy.deepcopy(config.DEFAULTS))


def issue_runner(body=BODY):
    return FakeRunner({"gh issue view 7 --json body": json.dumps({"body": body})})


def _forge_comment(kind, body, author="maint", url="https://x/c/1"):
    return {"author": {"login": author}, "url": url,
            "body": f"<!-- baton:{kind} -->\n{body}"}


def comments_runner(comments):
    runner = issue_runner()
    runner.replies["gh issue view 7 --json comments"] = json.dumps({"comments": comments})
    return runner


class IssueForgeTest(unittest.TestCase):
    def test_tick_issue_refuses_after_replan(self):
        runner = comments_runner([_forge_comment("developer:status", "REPLAN from task 2\nwhy")])
        with self.assertRaises(checklist.TaskError) as caught:
            checklist.tick_issue(runner, 7, "2", trusted=["maint"])
        self.assertIn("open REPLAN from task 2 (https://x/c/1)", str(caught.exception))
        self.assertFalse(any("issue edit" in l for l in runner.lines()))

    def test_tick_issue_ticks_after_decision(self):
        runner = comments_runner([_forge_comment("developer:status", "REPLAN from task 2"),
                                  _forge_comment("orchestrator:decision", "replaced")])
        self.assertTrue(checklist.tick_issue(runner, 7, "2", trusted=["maint"]))
        self.assertEqual(sum("issue edit" in l for l in runner.lines()), 1)

    def test_tick_issue_writes_the_whole_body(self):
        runner = issue_runner()
        written = {}
        original = runner.__call__

        def capture(argv, cwd=None):
            if argv[:3] == ["gh", "issue", "edit"]:
                written["body"] = pathlib.Path(argv[argv.index("--body-file") + 1]).read_text()
            return original(argv, cwd)

        self.assertTrue(checklist.tick_issue(capture, 7, "2"))
        self.assertEqual(written["body"], BODY.replace("- [ ] **2.", "- [x] **2."))

    def test_as_built_with_a_private_term_is_refused_before_any_write(self):
        body = BODY.replace("  - Files: `b.py`\n", "  - Files: `b.py`\n  - Provides: `g()`\n")
        runner = issue_runner(body)
        with self.assertRaises(checklist.TaskError) as caught:
            checklist.tick_issue(runner, 7, "2", as_built="`g(x)` for secretterm",
                                 terms=["secretterm"])
        self.assertIn("privacy scan found", str(caught.exception))
        self.assertFalse(any("issue edit" in l for l in runner.lines()))

    def test_clean_as_built_ticks_and_writes_once(self):
        body = BODY.replace("  - Files: `b.py`\n", "  - Files: `b.py`\n  - Provides: `g()`\n")
        runner = issue_runner(body)
        self.assertTrue(checklist.tick_issue(runner, 7, "2", as_built="`g(x)`",
                                             terms=["secretterm"]))
        self.assertEqual(sum("issue edit" in l for l in runner.lines()), 1)

    def test_tick_issue_already_done_writes_nothing(self):
        runner = issue_runner()
        self.assertFalse(checklist.tick_issue(runner, 7, "1"))
        self.assertFalse(any("issue edit" in line for line in runner.lines()))

    def test_replace_scans_new_text(self):
        runner = issue_runner()
        with self.assertRaises(checklist.TaskError):
            checklist.replace_issue_plan(cfg(), runner, 7, "2",
                                         "- [ ] **2. Copy from 192.168.1.20**\n", [])
        self.assertFalse(any("issue edit" in line for line in runner.lines()))

    def test_replace_refused_keeps_body(self):
        runner = issue_runner()
        with self.assertRaises(checklist.TaskError):
            checklist.replace_issue_plan(cfg(), runner, 7, "1", "- [ ] **1. X**\n", [])
        self.assertFalse(any("issue edit" in line for line in runner.lines()))

    def test_issue_plan_lists_hand_checks(self):
        body = DEV_BODY.replace("  - Provides: `g()`\n", "  - Provides: `g()`\n  - Hand check: run it by hand\n")
        found = checklist.issue_plan(issue_runner(body), 7)
        self.assertEqual(found["hand_checks"], {"2": "run it by hand"})

    def test_issue_plan_without_plan(self):
        with self.assertRaises(checklist.TaskError):
            checklist.issue_plan(issue_runner("## Context\nx\n"), 7)


REF_LINK = "Plan: [docs/baton/plans/7-x.md](https://github.com/o/r/commits/refs/plans/7)"


class TickedByTest(unittest.TestCase):
    def plan(self, link, ticked):
        from unittest import mock
        runner = issue_runner(link + "\n")
        with mock.patch.object(planfile, "read", return_value=FILE):
            return checklist.issue_plan(runner, 7)

    def test_ref_plan_is_refused_without_fetching(self):
        runner = issue_runner(REF_LINK + "\n")
        with self.assertRaises(checklist.TaskError) as caught:
            checklist.issue_plan(runner, 7)
        self.assertEqual(str(caught.exception), MIGRATE_MESSAGE)
        self.assertEqual(no_ref_commands(runner), [])

    def test_branch_plan_has_no_ticked_by(self):
        found = self.plan(planfile.link_line("o/r", "issue-7-x", "docs/baton/plans/7-x.md"),
                          {"1": "abc1234 Task 1: A"})
        self.assertTrue(all("ticked_by" not in t for t in found["tasks"]))

    def test_body_plan_has_no_ticked_by(self):
        found = checklist.issue_plan(issue_runner(), 7)
        self.assertTrue(all("ticked_by" not in t for t in found["tasks"]))


LINK = planfile.link_line("o/r", "issue-7-x", "docs/baton/plans/7-x.md")
FILE = "## Pattern\nx\n\n## Plan\n\nWritten against: " + SHA + "\n\n- [x] **1. A**\n- [ ] **2. B**\n"


class BadLinkTest(unittest.TestCase):
    BAD = [("--upload-pack=x", "docs/baton/plans/7-x.md"), ("issue-7-x", "../../x.md"),
           ("issue-7-x", "/etc/x.md"), ("issue-7-x", "docs/baton/other/x.md")]

    def runner(self, ref, path):
        link = f"Plan: [{path}](https://github.com/o/r/blob/{ref}/{path})"
        return FakeRunner({
            "gh issue view 7 --json body": json.dumps({"body": link + "\n\n## Context\nx\n"})})

    def test_tick_issue_refuses_without_running_or_writing(self):
        import tempfile
        for ref, path in self.BAD:
            runner = self.runner(ref, path)
            with self.subTest(ref=ref, path=path), tempfile.TemporaryDirectory() as tree:
                with self.assertRaises(checklist.TaskError):
                    checklist.tick_issue(runner, 7, "1", cwd=tree)
                self.assertEqual(runner.lines(), ["gh issue view 7 --json body"])
                self.assertEqual(os.listdir(tree), [])

    def test_replace_issue_plan_refuses_without_git_or_edit(self):
        for ref, path in self.BAD:
            runner = self.runner(ref, path)
            with self.subTest(ref=ref, path=path), self.assertRaises(checklist.TaskError):
                checklist.replace_issue_plan(cfg(), runner, 7, "1", "- [ ] **1. X**\n", [])
            self.assertEqual(runner.lines(), ["gh issue view 7 --json body"])

    def test_issue_plan_refuses_without_git(self):
        runner = self.runner(*self.BAD[0])
        with self.assertRaises(checklist.TaskError):
            checklist.issue_plan(runner, 7)
        self.assertEqual(runner.lines(), ["gh issue view 7 --json body"])


class LinkedPlanTest(unittest.TestCase):
    def runner(self, link=LINK):
        return FakeRunner({
            "gh issue view 7 --json body": json.dumps({"body": link + "\n\n## Context\nx\n"}),
            "git show --end-of-options origin/issue-7-x:docs/baton/plans/7-x.md": FILE})

    def test_plan_source_reads_the_file(self):
        runner = self.runner()
        text, link = checklist.plan_source(runner, LINK + "\n")
        self.assertEqual(text, FILE)
        self.assertEqual(link["ref"], "issue-7-x")
        self.assertIn("git fetch --quiet --end-of-options origin issue-7-x", runner.lines())

    def test_plan_source_legacy_body(self):
        runner = FakeRunner()
        self.assertEqual(checklist.plan_source(runner, BODY), (BODY, None))
        self.assertEqual(runner.calls, [])

    def test_plan_source_cache_fetches_once(self):
        runner, cache = self.runner(), {}
        for _ in range(2):
            checklist.plan_source(runner, LINK + "\n", cache)
        self.assertEqual(sum(1 for c in runner.lines() if "fetch" in c), 1)

    def test_issue_plan_linked(self):
        found = checklist.issue_plan(self.runner(), 7)
        self.assertEqual(found["source"], "file")
        self.assertEqual(found["ref"], "issue-7-x")
        self.assertEqual(found["path"], "docs/baton/plans/7-x.md")
        self.assertEqual(found["written_against"], SHA)
        self.assertEqual(found["next"], "2")

    def test_issue_plan_legacy_has_source_body(self):
        self.assertEqual(checklist.issue_plan(issue_runner(), 7)["source"], "body")

    def test_missing_file_raises(self):
        from baton.run import RunError

        def runner(argv, cwd=None):
            if argv[1] == "show":
                raise RunError("missing")
            return json.dumps({"body": LINK + "\n"})
        with self.assertRaises(checklist.TaskError):
            checklist.issue_plan(runner, 7)


class LinkedTickReplaceTest(unittest.TestCase):
    PATH = "docs/baton/plans/7-x.md"

    def issue(self, link=LINK):
        return json.dumps({"body": link + "\n\n## Context\nx\n"})

    def fake_worktree(self, base):
        def runner(argv, cwd=None):
            base(argv, cwd)
            if argv[:4] == ["git", "worktree", "add", "--detach"]:
                target = pathlib.Path(argv[4], self.PATH)
                target.parent.mkdir(parents=True)
                target.write_text(FILE)
            return base.replies.get(" ".join(argv[:4]), "")
        return runner

    def test_tick_edits_the_file_not_the_issue(self):
        import tempfile
        with tempfile.TemporaryDirectory() as cwd:
            target = pathlib.Path(cwd, self.PATH)
            target.parent.mkdir(parents=True)
            target.write_text(FILE)
            runner = FakeRunner({"gh issue view 7": self.issue()})
            self.assertTrue(checklist.tick_issue(runner, 7, "2", cwd=cwd))
            self.assertEqual(target.read_text(), FILE.replace("- [ ] **2.", "- [x] **2."))
            self.assertFalse(checklist.tick_issue(runner, 7, "2", cwd=cwd))
        self.assertFalse(any("issue edit" in line for line in runner.lines()))

    def test_tick_missing_file_raises(self):
        import tempfile
        with tempfile.TemporaryDirectory() as cwd:
            with self.assertRaises(checklist.TaskError):
                checklist.tick_issue(FakeRunner({"gh issue view 7": self.issue()}), 7, "2", cwd=cwd)

    def test_pinned_link_is_refused(self):
        pinned = planfile.link_line("o/r", SHA, self.PATH)
        runner = FakeRunner({"gh issue view 7": self.issue(pinned)})
        with self.assertRaises(checklist.TaskError):
            checklist.tick_issue(runner, 7, "2")
        with self.assertRaises(checklist.TaskError):
            checklist.replace_issue_plan(cfg(), runner, 7, "2", "- [ ] **2. X**\n", [])

    def test_replace_commits_and_pushes_without_editing_the_issue(self):
        base = FakeRunner({"gh issue view 7": self.issue()})
        seen = {}
        inner = self.fake_worktree(base)

        def runner(argv, cwd=None):
            if argv[:2] == ["git", "push"]:
                seen["push"] = (argv, cwd)
                seen["text"] = pathlib.Path(cwd, self.PATH).read_text()
            return inner(argv, cwd)

        found = checklist.replace_issue_plan(cfg(), runner, 7, "2",
                                             "- [ ] **2. New B**\n- [ ] **3. New C**\n", [])
        self.assertEqual([t["title"] for t in found["tasks"]], ["A", "New B", "New C"])
        argv, tree = seen["push"]
        self.assertEqual(argv, ["git", "push", "origin", "HEAD:issue-7-x"])
        self.assertIn("- [ ] **3. New C**", seen["text"])
        self.assertIn("git commit -q -m Replan from task 2", base.lines())
        self.assertIn(f"git worktree remove --force {tree}", base.lines())
        self.assertFalse(pathlib.Path(tree).exists())
        self.assertFalse(any("issue edit" in line for line in base.lines()))

    def test_replace_done_task_refused_before_commit(self):
        base = FakeRunner({"gh issue view 7": self.issue()})
        with self.assertRaises(checklist.TaskError):
            checklist.replace_issue_plan(cfg(), self.fake_worktree(base), 7, "1",
                                         "- [ ] **1. X**\n", [])
        lines = base.lines()
        self.assertFalse(any(l.startswith("git commit") or l.startswith("git push") for l in lines))
        self.assertTrue(any(l.startswith("git worktree remove") for l in lines))

    def test_replace_refuses_a_branch_that_is_not_the_issues_own(self):
        for branch in ("main", "issue-8-x", "issue-7-"):
            link = planfile.link_line("o/r", branch, "docs/baton/plans/7-x.md")
            base = FakeRunner({"gh issue view 7": self.issue(link)})
            with self.subTest(branch=branch), self.assertRaises(checklist.TaskError):
                checklist.replace_issue_plan(cfg(), self.fake_worktree(base), 7, "2",
                                             "- [ ] **2. X**\n", [])
            self.assertEqual(base.lines(), ["gh issue view 7 --json body"])

    def test_tick_refuses_a_symlinked_plan_path(self):
        import tempfile
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as other:
            victim = pathlib.Path(other, "victim.md")
            victim.write_text(FILE)
            target = pathlib.Path(cwd, self.PATH)
            target.parent.mkdir(parents=True)
            target.symlink_to(victim)
            runner = FakeRunner({"gh issue view 7": self.issue()})
            with self.assertRaises(checklist.TaskError):
                checklist.tick_issue(runner, 7, "2", cwd=cwd)
            self.assertEqual(victim.read_text(), FILE)

    def test_tick_refuses_a_symlinked_parent_folder(self):
        import tempfile
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as other:
            pathlib.Path(other, "plans").mkdir()
            victim = pathlib.Path(other, "plans", "7-x.md")
            victim.write_text(FILE)
            pathlib.Path(cwd, "docs").mkdir()
            pathlib.Path(cwd, "docs", "baton").symlink_to(other)
            runner = FakeRunner({"gh issue view 7": self.issue()})
            with self.assertRaises(checklist.TaskError):
                checklist.tick_issue(runner, 7, "2", cwd=cwd)
            self.assertEqual(victim.read_text(), FILE)

    def test_replace_refuses_a_symlinked_plan_in_the_branch(self):
        base = FakeRunner({"gh issue view 7": self.issue()})

        def runner(argv, cwd=None):
            out = base(argv, cwd)
            if argv[:4] == ["git", "worktree", "add", "--detach"]:
                target = pathlib.Path(argv[4], self.PATH)
                target.parent.mkdir(parents=True)
                target.symlink_to("/etc/hostname")
            return out

        with self.assertRaises(checklist.TaskError):
            checklist.replace_issue_plan(cfg(), runner, 7, "2", "- [ ] **2. X**\n", [])
        self.assertFalse(any(l.startswith(("git commit", "git push")) for l in base.lines()))


class LinkedDropTest(unittest.TestCase):
    PATH = LinkedTickReplaceTest.PATH
    issue = LinkedTickReplaceTest.issue
    fake_worktree = LinkedTickReplaceTest.fake_worktree
    FILE = FILE.replace("- [ ] **2. B**\n", "- [ ] **2. B**\n- [ ] **3. C**\n")

    def runner(self):
        base = FakeRunner({"gh issue view 7": self.issue()})
        original = self.fake_worktree(base)

        def run(argv, cwd=None):
            result = original(argv, cwd)
            if argv[:4] == ["git", "worktree", "add", "--detach"]:
                pathlib.Path(argv[4], self.PATH).write_text(self.FILE)
            return result
        return base, run

    def test_refused_without_drop_before_commit(self):
        base, run = self.runner()
        with self.assertRaises(checklist.TaskError):
            checklist.replace_issue_plan(cfg(), run, 7, "2", "- [ ] **2. BC**\n", [])
        self.assertFalse(any(l.startswith("git commit") or l.startswith("git push")
                             for l in base.lines()))

    def test_drop_names_the_tasks_in_the_commit(self):
        base, run = self.runner()
        found = checklist.replace_issue_plan(cfg(), run, 7, "2", "- [ ] **2. BC**\n", [],
                                             drop=True)
        self.assertEqual(found["dropped"], [("3", "C")])
        commit = [l for l in base.lines() if l.startswith("git commit")][0]
        self.assertIn("Replan from task 2", commit)
        self.assertIn("Dropped: 3 (C)", commit)
        self.assertFalse(any("issue edit" in l for l in base.lines()))

    def test_no_dropped_line_when_nothing_dropped(self):
        base, run = self.runner()
        checklist.replace_issue_plan(cfg(), run, 7, "2", "- [ ] **2. B**\n- [ ] **3. C**\n", [])
        self.assertIn("git commit -q -m Replan from task 2", base.lines())


MIGRATE_MESSAGE = ("issue #7 still links its plan on refs/plans/7; "
                   "run 'baton plan migrate 7' first")


def no_ref_commands(runner):
    """The git commands that would touch a plan ref (there must be none)."""
    return [l for l in runner.lines()
            if l.startswith(("git fetch", "git push", "git commit-tree", "git ls-remote"))
            or "issue edit" in l]


class RefPlanTest(unittest.TestCase):
    """A plan kept at refs/plans/<N> is refused: baton plan migrate is the only way on."""
    PATH = "docs/baton/plans/7-x.md"
    REF = "refs/plans/7"
    TEXT = ("## Plan\n\nWritten against: " + SHA + "\n\n- [x] **1. A**\n  - Provides: `f()`\n"
            "- [ ] **2. B**\n  - Provides: `g()`\n  - Check: none\n- [ ] **3. C**\n")

    def runner(self):
        return FakeRunner({"gh issue view 7": json.dumps({"body": REF_LINK + "\n\n## Context\nx\n"})})

    def refused(self, call):
        runner = self.runner()
        with self.assertRaises(checklist.TaskError) as caught:
            call(runner)
        self.assertEqual(str(caught.exception), MIGRATE_MESSAGE)
        self.assertEqual(no_ref_commands(runner), [])

    def test_tick_is_refused(self):
        self.refused(lambda r: checklist.tick_issue(r, 7, "2"))

    def test_tick_with_as_built_is_refused(self):
        self.refused(lambda r: checklist.tick_issue(r, 7, "2", as_built="`g(x)`"))

    def test_replace_is_refused(self):
        self.refused(lambda r: checklist.replace_issue_plan(
            cfg(), r, 7, "2", "- [ ] **2. New B**\n", []))

    def test_insert_is_refused(self):
        self.refused(lambda r: checklist.replace_issue_plan(
            cfg(), r, 7, "3", "- [ ] **3. New**\n", [], insert=True))

    def test_set_plan_is_refused(self):
        self.refused(lambda r: checklist.set_issue_plan(cfg(), r, 7, "## Developer Plan\n", []))

    def test_written_against_is_refused(self):
        self.refused(lambda r: checklist.against_issue_plan(cfg(), r, 7, "d" * 40))

    def test_plan_source_is_refused(self):
        self.refused(lambda r: checklist.plan_source(r, REF_LINK + "\n"))

    def test_as_built_needs_a_provides_line(self):
        with self.assertRaises(checklist.TaskError):
            checklist.add_as_built(self.TEXT, "plan", "3", "x")
        with self.assertRaises(checklist.TaskError):
            checklist.add_as_built(self.TEXT, "plan", "9", "x")

    def test_as_built_is_refused_for_a_branch_plan(self):
        link = planfile.link_line("o/r", "issue-7-x", "docs/baton/plans/7-x.md")
        runner = FakeRunner({"gh issue view 7": json.dumps({"body": link + "\n"})})
        with self.assertRaises(checklist.TaskError):
            checklist.tick_issue(runner, 7, "2", as_built="x")


class WrittenAgainstTest(unittest.TestCase):
    NEW = "d" * 40

    def test_changes_only_the_line_and_keeps_boxes(self):
        text = RefPlanTest.TEXT + "\n## Other\nWritten against: " + SHA + "\n"
        new = checklist.set_written_against(text, self.NEW)
        self.assertEqual(new, text.replace(f"Written against: {SHA}\n\n- [x]",
                                           f"Written against: {self.NEW}\n\n- [x]", 1))
        self.assertEqual(new.count(SHA), 1)
        self.assertEqual(checklist.plan(new)["tasks"], checklist.plan(text)["tasks"])

    def test_refusals(self):
        for sha in ("abc", "g" * 40, SHA.upper()):
            with self.subTest(sha=sha), self.assertRaises(checklist.TaskError):
                checklist.set_written_against(RefPlanTest.TEXT, sha)
        with self.assertRaises(checklist.TaskError):
            checklist.set_written_against("- [ ] **1. A**\n", self.NEW)
        with self.assertRaises(checklist.TaskError):
            checklist.set_written_against("## Plan\n\n- [ ] **1. A**\n", self.NEW)

    def test_branch_plan_is_refused(self):
        link = planfile.link_line("o/r", "issue-7-x", "docs/baton/plans/7-x.md")
        runner = FakeRunner({"gh issue view 7": json.dumps({"body": link + "\n"})})
        with self.assertRaises(checklist.TaskError):
            checklist.against_issue_plan(cfg(), runner, 7, self.NEW)
        self.assertFalse(any(l.startswith("git push") for l in runner.lines()))


class BumpsTest(unittest.TestCase):
    def _plan(self, *tasks):
        return "## Plan\nWritten against: " + SHA + "\n\n" + "\n".join(tasks) + "\n"

    def test_ticked_and_open_tasks(self):
        text = self._plan("- [x] **1. A**", "  - Bumps: `schema`",
                          "- [ ] **2. B**", "  - Bumps: schema, `format`")
        self.assertEqual(checklist.bumps(text), ["format", "schema"])

    def test_outside_plan_section(self):
        self.assertEqual(checklist.bumps("## Context\n- Bumps: `schema`\n"), [])

    def test_no_plan(self):
        self.assertEqual(checklist.bumps("nothing"), [])

    def test_placeholder(self):
        text = self._plan("- [ ] **1. A**", "  - Bumps: `<name>`")
        self.assertEqual(checklist.bumps(text), [])


class NamedPathsTest(unittest.TestCase):
    def test_open_tasks_only_and_filtering(self):
        text = f"""## Plan
Written against: {SHA}

- [x] **1. Done**
  - Files: `done.py`
- [ ] **2. Open**
  - Files: `lib/a.py`, `tests/new_test.py` (new), `README.md`
  - Uses: `f(x) -> int` (`lib/b.py:12-30`), `span(text, heading)`, `<placeholder>.py`
  - Port from: `ref/c.rs:5`
  - Check: `tests/test_zzz.py`
- [ ] **3. Other**
  - Files: `lib/a.py`, `Makefile`

## Decisions
- `outside.py`
"""
        self.assertEqual(checklist.named_paths(text),
                         ["README.md", "lib/a.py", "lib/b.py", "ref/c.rs"])

    def test_no_plan(self):
        self.assertEqual(checklist.named_paths("## Context\nx"), [])

    def _plan(self, *tasks):
        return "## Plan\nWritten against: " + SHA + "\n\n" + "\n".join(tasks) + "\n"

    def test_comma_line_suffixes(self):
        text = self._plan("- [ ] **1. A**", "  - Uses: `lib/b.py:13,41`, `lib/c.py:5,9-12`, "
                          "`lib/d.py:3-4`, `lib/e.py:7`")
        self.assertEqual(checklist.named_paths(text),
                         ["lib/b.py", "lib/c.py", "lib/d.py", "lib/e.py"])

    def test_double_colon_and_plugin_root_tokens(self):
        text = self._plan("- [ ] **1. A**", "  - Check: `lib/cli.py::test_a`, `tests/test_t.py::T::test_b`, "
                          "`${CLAUDE_PLUGIN_ROOT}/references/x.md`, `::x`")
        # Check lines are not path lines; use Uses
        text = text.replace("Check:", "Uses:")
        self.assertEqual(checklist.named_paths(text),
                         ["lib/cli.py", "references/x.md", "tests/test_t.py"])

    def test_new_mark_on_double_colon_token(self):
        text = self._plan("- [ ] **1. A**", "  - Files: `tests/test_n.py::test_x` (new)")
        self.assertEqual(checklist.created_paths(text), {"tests/test_n.py"})

    def test_placeholders_dropped(self):
        text = self._plan("- [ ] **1. A**", "  - Files: `owner/name`, `lib/x/y`, `a/b.py`")
        self.assertEqual(checklist.named_paths(text), ["a/b.py", "lib/x/y"])

    def test_new_in_earlier_task_not_reported_later(self):
        for mark in (" ", "x"):
            with self.subTest(mark=mark):
                text = self._plan(f"- [{mark}] **1. A**", "  - Files: `lib/n.py` (new)",
                                  "- [ ] **2. B**", "  - Uses: `lib/n.py`, `lib/o.py`")
                self.assertEqual(checklist.named_paths(text), ["lib/o.py"])

    def test_new_only_in_later_task_still_reported(self):
        text = self._plan("- [ ] **1. A**", "  - Uses: `lib/n.py`",
                          "- [ ] **2. B**", "  - Files: `lib/n.py` (new)")
        self.assertEqual(checklist.named_paths(text), ["lib/n.py"])

    def test_anchor_is_cut_off(self):
        text = self._plan("- [ ] **1. A**", "  - Files: `docs/a.md#usage`, `docs/n.md` (new)",
                          "- [ ] **2. B**", "  - Uses: `docs/n.md#x`")
        self.assertEqual(checklist.named_paths(text), ["docs/a.md"])

    def test_spike_ref_token_is_kept(self):
        text = self._plan("- [ ] **1. A**",
                          "  - Uses: `refs/spikes/304:spike/policy.py`, `ghcr.io/hacs/action:main`")
        self.assertEqual(checklist.named_paths(text), ["refs/spikes/304:spike/policy.py"])

    def test_images_and_dotted_code_references_are_not_paths(self):
        text = self._plan("- [ ] **1. A**",
                          "  - Uses: `ghcr.io/home-assistant/hassfest`, `ghcr.io/hacs/action:main`, "
                          "`Data.children/reports/moments/badges`, `.github/workflows/ci.yml`, "
                          "`lib/a.py`")
        self.assertEqual(checklist.named_paths(text), [".github/workflows/ci.yml", "lib/a.py"])

    def test_bare_name_short_for_a_plan_path_is_dropped(self):
        for mark in (" ", "x"):
            with self.subTest(mark=mark):
                text = self._plan(f"- [{mark}] **1. A**", "  - Files: `pkg/const.py` (new)",
                                  "- [ ] **2. B**", "  - Uses: `const.py`, `tests/common.py`",
                                  "- [ ] **3. C**", "  - Uses: `common.py`, `other.py`")
                self.assertEqual(checklist.named_paths(text), ["other.py", "tests/common.py"])

    def test_created_paths(self):
        text = self._plan("- [x] **1. A**", "  - Files: `lib/a.py` (new), `lib/z.py`",
                          "- [ ] **2. B**", "  - Files: `lib/b.py` (new)", "  - Check: `t.py` (new)")
        self.assertEqual(checklist.created_paths(text), {"lib/a.py", "lib/b.py"})
        self.assertEqual(checklist.created_paths("## Context\nx"), set())


class LayoutProblemsTest(unittest.TestCase):
    HEAD = f"## Developer Plan\n\nWritten against: {SHA}\n\n### Verification\n`make`\n\n"

    def body(self, *tasks):
        return self.HEAD + "".join(tasks) + "\n## Decisions\n- kept\n"

    def test_correct_plan(self):
        body = self.body(_dev_task(1, "One"), _dev_task(2, "Two"))
        self.assertEqual(checklist.layout_problems(body), [])

    def test_no_developer_plan(self):
        self.assertEqual(checklist.layout_problems("## Plan\n- [ ] **1. Old**\n"), [])
        self.assertEqual(checklist.layout_problems(""), [])

    def test_old_task_line(self):
        old = _dev_task(2, "Two").replace("Task 2: Two", "**2. Two**")
        problems = checklist.layout_problems(self.body(_dev_task(1, "One"), old))
        self.assertEqual(len(problems), 1)
        self.assertIn("task 2", problems[0])

    def test_missing_details(self):
        problems = checklist.layout_problems(self.body(_dev_task(1, "One"),
                                                       "- [ ] Task 2: Two\n  - Files: `x`\n"))
        self.assertEqual(len(problems), 1)
        self.assertIn("task 2", problems[0])

    def test_wrong_summary(self):
        bad = _dev_task(1, "One").replace("Click to see plan details", "Details")
        problems = checklist.layout_problems(self.body(bad))
        self.assertEqual(len(problems), 1)
        self.assertIn("task 1", problems[0])

    def test_unclosed_block(self):
        bad = _dev_task(1, "One").replace("  </details>\n", "")
        problems = checklist.layout_problems(self.body(bad, _dev_task(2, "Two")))
        self.assertEqual(len(problems), 1)
        self.assertIn("task 1", problems[0])


def _section(n=2, extra=""):
    return (f"## Developer Plan\n\nWritten against: {SHA}\n\n### Verification\n`make`\n\n"
            + "".join(_dev_task(i, f"T{i}") for i in range(1, n + 1)) + extra)



class LineAnchorProblemsTest(unittest.TestCase):
    HEAD = f"## Developer Plan\n\nWritten against: {SHA}\n\n### Verification\n`make`\n\n"

    def body(self, *tasks):
        return self.HEAD + "".join(tasks) + "\n## Decisions\n- kept\n"

    def problems(self, uses, ticked=False):
        task = _dev_task(1, "One", uses)
        if ticked:
            task = task.replace("[ ]", "[x]", 1)
        return checklist.line_anchor_problems(self.body(task))

    def test_correct_plan(self):
        self.assertEqual(checklist.line_anchor_problems(self.body(_dev_task(1, "One"))), [])

    def test_line_suffix(self):
        problems = self.problems("  - Uses: `f(x)` (`lib/a.py:12`)\n")
        self.assertEqual(len(problems), 1)
        self.assertIn("task 1", problems[0])
        self.assertIn("lib/a.py:12", problems[0])

    def test_line_range(self):
        self.assertEqual(len(self.problems("  - Port from: `lib/a.py:10-20`\n")), 1)

    def test_line_words(self):
        self.assertEqual(len(self.problems("  - Uses: see lines 40-60\n")), 1)

    def test_positional_index(self):
        self.assertEqual(len(self.problems("  - Uses: `shots[1]`\n")), 1)

    def test_symbol_anchor_is_fine(self):
        self.assertEqual(self.problems("  - Uses: `lib/a.py::helper`\n"), [])

    def test_url_with_port_is_fine(self):
        self.assertEqual(self.problems("  - Uses: `https://host:8080/x`\n"), [])

    def test_ticked_task_is_skipped(self):
        self.assertEqual(self.problems("  - Uses: `lib/a.py:12`\n", ticked=True), [])

    def test_no_developer_plan(self):
        self.assertEqual(checklist.line_anchor_problems("## Plan\n- [ ] **1. a.py:3**\n"), [])
        self.assertEqual(checklist.line_anchor_problems(""), [])

class SetPlanTest(unittest.TestCase):
    def test_replaces_section_and_keeps_surroundings(self):
        body = "## Context\nx\n\n## Developer Plan\nold\n\n## Decisions\n- kept\n"
        new = checklist.set_plan(body, _section())
        self.assertIn("## Context\nx\n", new)
        self.assertNotIn("old", new)
        self.assertIn("Task 2: T2", new)
        self.assertTrue(new.endswith("## Decisions\n- kept\n"))

    def test_replaces_legacy_plan_and_drops_verification_and_link(self):
        body = ("Plan: [p.md](https://x/blob/b/p.md)\n\n## Context\nx\n\n## Plan\nold\n\n"
                "## Verification\n`old`\n\n## Decisions\n- d\n")
        new = checklist.set_plan(body, _section())
        self.assertFalse(new.startswith("Plan:"))
        self.assertNotIn("old", new)
        self.assertEqual(new.count("Verification"), 1)

    def test_inserts_before_decisions(self):
        new = checklist.set_plan("## Context\nx\n\n## Decisions\n- d\n", _section())
        self.assertLess(new.index("## Developer Plan"), new.index("## Decisions"))

    def test_appends_without_decisions(self):
        new = checklist.set_plan("## Context\nx\n", _section())
        self.assertTrue(new.rstrip().endswith("</details>"))
        self.assertIn("## Context\nx\n\n## Developer Plan", new)

    def test_refusals(self):
        for bad in ("## Plan\n" + _dev_task(1, "A"),
                    _section().replace("  <summary>Click to see plan details</summary>", "  <summary>x</summary>"),
                    "## Developer Plan\n\nno tasks\n",
                    "## Developer Plan\n\n" + _dev_task(1, "A") + _dev_task(3, "C")):
            with self.assertRaises(checklist.TaskError):
                checklist.set_plan("## Context\nx\n", bad)

    def test_issue_level_writes_body(self):
        runner = issue_runner("## Context\nx\n")
        found = checklist.set_issue_plan(cfg(), runner, 7, _section(), [])
        self.assertEqual(len(found["tasks"]), 2)
        self.assertTrue(any("issue edit" in line for line in runner.lines()))

    def test_issue_level_refusals_send_nothing(self):
        link = "Plan: [p.md](https://github.com/o/r/blob/issue-7-x/docs/baton/plans/p.md)\n\nx\n"
        cases = [("## Context\nx\n", _section().replace("`make`", "host " + ".".join(["192", "168", "1", "20"]))),
                 (link, _section()),
                 ("## Context\nx\n", _section(extra="y" * 70000))]
        for body, text in cases:
            runner = issue_runner(body)
            with self.assertRaises(checklist.TaskError):
                checklist.set_issue_plan(cfg(), runner, 7, text, [])
            self.assertFalse(any("issue edit" in line for line in runner.lines()))


class BodyPlanTest(unittest.TestCase):
    NEW = "e" * 40

    def run_with(self, fn):
        runner = issue_runner(DEV_BODY)
        written = []
        original = runner.__call__

        def capture(argv, cwd=None):
            if argv[:3] == ["gh", "issue", "edit"]:
                written.append(pathlib.Path(argv[argv.index("--body-file") + 1]).read_text())
            return original(argv, cwd)

        result = fn(capture)
        return result, written

    def test_against_replaces_the_sha_and_writes_once(self):
        found, written = self.run_with(
            lambda r: checklist.against_issue_plan(cfg(), r, 7, self.NEW))
        self.assertEqual(written, [DEV_BODY.replace(SHA, self.NEW)])
        self.assertEqual(found["written_against"], self.NEW)

    def test_tick_with_as_built_is_one_write(self):
        changed, written = self.run_with(
            lambda r: checklist.tick_issue(r, 7, "2", as_built="`g(x)`"))
        self.assertTrue(changed)
        self.assertEqual(len(written), 1)
        self.assertIn("- [x] Task 2: Second step", written[0])
        self.assertIn("  - Provides: `g()`\n  - Provides (as built): `g(x)`\n", written[0])

    def test_already_ticked_with_as_built_writes_nothing(self):
        changed, written = self.run_with(
            lambda r: checklist.tick_issue(r, 7, "1", as_built="x"))
        self.assertFalse(changed)
        self.assertEqual(written, [])

    def test_issue_plan_lists_the_tasks(self):
        found = checklist.issue_plan(issue_runner(DEV_BODY), 7)
        self.assertEqual([t["id"] for t in found["tasks"]], ["1", "2"])
        self.assertEqual(found["source"], "body")

    def test_issue_plan_error_names_developer_plan(self):
        with self.assertRaisesRegex(checklist.TaskError, "## Developer Plan"):
            checklist.issue_plan(issue_runner("## Context\nx\n"), 7)


def _comment(first, extra="", login="maintainer", url="u"):
    return {"author": {"login": login}, "url": url, "body": f"{first}\n{extra}"}


REPLAN_C = "<!-- baton:developer:status -->"
DECISION_C = "<!-- baton:orchestrator:decision -->"


class ReplanPendingTest(unittest.TestCase):
    trusted = ["maintainer"]

    def test_refuses_the_task_and_later_ones(self):
        comments = [_comment(REPLAN_C, "REPLAN from task 3\n", url="u1")]
        self.assertEqual(checklist.replan_pending(comments, "3", self.trusted),
                         {"from": "3", "url": "u1"})
        self.assertEqual(checklist.replan_pending(comments, "4", self.trusted)["from"], "3")
        self.assertIsNone(checklist.replan_pending(comments, "2", self.trusted))

    def test_later_decision_clears(self):
        comments = [_comment(REPLAN_C, "REPLAN from task 3"), _comment(DECISION_C, "ok")]
        self.assertIsNone(checklist.replan_pending(comments, "3", self.trusted))

    def test_untrusted_replan_is_ignored(self):
        comments = [_comment(REPLAN_C, "REPLAN from task 3", login="stranger")]
        self.assertIsNone(checklist.replan_pending(comments, "3", self.trusted))

    def test_older_decision_does_not_clear(self):
        comments = [_comment(DECISION_C, "old"), _comment(REPLAN_C, "REPLAN from task 3")]
        self.assertIsNotNone(checklist.replan_pending(comments, "3", self.trusted))

    def test_no_comments(self):
        self.assertIsNone(checklist.replan_pending([], "1", self.trusted))
        self.assertIsNone(checklist.replan_pending(None, "1", self.trusted))


class HandCheckTest(unittest.TestCase):
    HEAD = f"## Developer Plan\n\nWritten against: {SHA}\n\n### Verification\n`make`\n\n"
    CHECK = "  - Hand check: run it on the box; expect ok\n"
    RESULT = "  - Result: PR body section\n"

    def body(self, *tasks):
        return self.HEAD + "".join(tasks) + "\n## Decisions\n- kept\n"

    def test_map_has_one_entry(self):
        body = self.body(_dev_task(1, "One"), _dev_task(2, "Two", self.CHECK))
        self.assertEqual(checklist.hand_checks(body), {"2": "run it on the box; expect ok"})

    def test_with_result_has_no_problems(self):
        body = self.body(_dev_task(1, "One", self.CHECK + self.RESULT))
        self.assertEqual(checklist.hand_check_problems(body), [])

    def test_without_result_is_one_problem(self):
        problems = checklist.hand_check_problems(self.body(_dev_task(1, "One", self.CHECK)))
        self.assertEqual(len(problems), 1)
        self.assertIn("task 1", problems[0])
        self.assertIn("needs a Result line", problems[0])

    def test_empty_hand_check(self):
        problems = checklist.hand_check_problems(
            self.body(_dev_task(1, "One", "  - Hand check:\n" + self.RESULT)))
        self.assertEqual(problems, ["task 1: the Hand check line is empty"])

    def test_ticked_task_is_not_checked(self):
        task = _dev_task(1, "One", self.CHECK).replace("[ ]", "[x]", 1)
        self.assertEqual(checklist.hand_check_problems(self.body(task)), [])

    def test_no_plan(self):
        self.assertEqual(checklist.hand_checks("## Context\nx\n"), {})
        self.assertEqual(checklist.hand_check_problems("## Context\nx\n"), [])
