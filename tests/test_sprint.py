import copy
import json
import pathlib
import unittest
from datetime import datetime, timezone
from baton import config, review, sprint
from baton import run as run_module
from tests.fakes import FakeRunner

OWNER = "octo"
Q = "<!-- baton:developer:question -->\n**Baton developer: question**\n\nWhich?"


def cfg(**developer):
    data = copy.deepcopy(config.DEFAULTS)
    data["developer"].update(developer)
    return config.Config(root=pathlib.Path("."), data=data)


def issue(number, status, *labels, files="", blocked="", state="OPEN", comments=(), author=OWNER):
    body = "## Context\nx\n"
    if files:
        body += f"Expected files: {files}\n"
    if blocked:
        body += f"Blocked by: {blocked}\n"
    names = ([f"status:{status}"] if status else []) + list(labels)
    return {"number": number, "title": f"Issue {number}", "state": state, "body": body,
            "author": {"login": author}, "labels": [{"name": n} for n in names],
            "comments": list(comments)}


def comment(login, body, n):
    return {"author": {"login": login}, "body": body, "url": f"https://example.com/c/{n}"}


def run(conclusion="success", status="completed", sha="aaa"):
    return {"status": status, "conclusion": conclusion, "headSha": sha, "workflowName": "test"}


def commit_reply(date="2020-01-01T00:00:00Z", sha="aaa"):
    return json.dumps({"sha": sha, "commit": {"committer": {"date": date}}})


def replies(issues, prs=(), runs=(run(),), milestones=None, extra=None):
    milestones = milestones if milestones is not None else [
        {"number": 3, "title": "Sprint 2026-10-01-1", "description": "Goal: speed\nOrder: #5, #2",
         "due_on": "2026-10-02T00:00:00Z"}]
    out = {
        "gh repo view": json.dumps({"owner": {"login": OWNER}, "name": "proj",
                                    "defaultBranchRef": {"name": "main"}}),
        "gh api repos/octo/proj/milestones": json.dumps(milestones),
        "gh issue list": json.dumps(list(issues)),
        "gh pr list": json.dumps(list(prs)),
        "gh run list": json.dumps(list(runs)),
        "gh api repos/octo/proj/commits/main": commit_reply(),
        "gh api repos/octo/proj/contents/.github/workflows?ref=": "[]",
    }
    out.update(extra or {})
    return out


def snap(issues, config_=None, **kwargs):
    return sprint.snapshot(config_ or cfg(), FakeRunner(replies(issues, **kwargs)))


class SpikesFirstTest(unittest.TestCase):
    FLAGS = {1: True, 2: False, 3: True, 4: True, 5: False}

    def test_cap_keeps_first_spikes_and_leaves_out_the_rest(self):
        found = sprint.spikes_first([5, 1, 2, 3, 4], self.FLAGS, 2)
        self.assertEqual(found, {"order": [1, 3, 5, 2], "spikes": [1, 3], "left_out": [4], "cap": 2})

    def test_cap_zero_leaves_all_out(self):
        found = sprint.spikes_first([1, 2, 3], self.FLAGS, 0)
        self.assertEqual((found["order"], found["spikes"], found["left_out"]), ([2], [], [1, 3]))

    def test_no_spikes_keeps_the_input_order(self):
        self.assertEqual(sprint.spikes_first([5, 2], self.FLAGS, 2)["order"], [5, 2])


class SprintOrderCommandTest(unittest.TestCase):
    def drive(self, args, max_per_sprint=2):
        import io
        from unittest import mock
        from baton import cli
        config_ = cfg()
        config_.data["spike"]["max_per_sprint"] = max_per_sprint
        listing = json.dumps([
            {"number": 1, "labels": [{"name": "type:spike"}]},
            {"number": 2, "labels": [{"name": "type:feature"}]},
            {"number": 3, "labels": [{"name": "type:spike"}]},
            {"number": 4, "labels": [{"name": "type:spike"}]}])
        runner = FakeRunner({"gh issue list": listing})
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "_require_config", return_value=config_), \
                mock.patch.object(cli.run, "run", runner), \
                mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            code = cli.main(["sprint-order"] + args)
        return code, out.getvalue(), err.getvalue()

    def test_spikes_first(self):
        code, out, _ = self.drive(["2", "1", "3"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"order": [1, 3, 2], "spikes": [1, 3],
                                           "left_out": [], "cap": 2})

    def test_more_spikes_than_cap_are_left_out(self):
        code, out, _ = self.drive(["1", "3", "4", "2"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["left_out"], [4])

    def test_no_argument_or_unknown_issue_exits_64(self):
        for args in ([], ["x"], ["99"]):
            code, _, err = self.drive(args)
            self.assertEqual(code, 64)
            self.assertIn("usage: baton sprint-order <issue>...", err)


class StrictReadsTest(unittest.TestCase):
    def broken(self, key, reply):
        data = replies([issue(1, "ready")])
        data[key] = reply
        return sprint.snapshot(cfg(), FakeRunner(data))

    def test_empty_replies_raise(self):
        for key, what in (("gh issue list", "issues"), ("gh pr list", "pull requests"),
                          ("gh api repos/octo/proj/milestones", "milestones"),
                          ("gh run list", "workflow runs")):
            with self.assertRaises(sprint.SnapshotError) as caught:
                self.broken(key, "")
            self.assertIn(f"could not read {what}", str(caught.exception))

    def test_invalid_json_and_non_list_raise(self):
        with self.assertRaises(sprint.SnapshotError):
            self.broken("gh issue list", "{oops")
        with self.assertRaises(sprint.SnapshotError):
            self.broken("gh pr list", "{}")

    def test_real_empty_lists_are_valid(self):
        result = snap([], prs=[])
        self.assertEqual(result["dispatchable"], [])
        self.assertEqual(result["sprint"]["number"], 3)

    def test_runner_error_propagates(self):
        class Boom:
            def __call__(self, argv, cwd=None):
                raise run_module.RunError("gh failed")
        with self.assertRaises(run_module.RunError):
            sprint.snapshot(cfg(), Boom())


class BranchStateTest(unittest.TestCase):
    def test_states(self):
        self.assertEqual(sprint.branch_state([]), "none")
        self.assertEqual(sprint.branch_state([run()]), "green")
        self.assertEqual(sprint.branch_state([run("failure")]), "red")
        self.assertEqual(sprint.branch_state([run("", "in_progress")]), "pending")

    def test_only_the_latest_commit_counts(self):
        self.assertEqual(sprint.branch_state([run(sha="new"), run("failure", sha="old")]), "green")
        self.assertEqual(sprint.branch_state([run(sha="new"), run("failure", sha="new")]), "red")


class SnapshotTest(unittest.TestCase):
    def test_spikes_are_dispatched_first(self):
        ms = [{"number": 3, "title": "Sprint 2026-10-01-1",
               "description": "Goal: x\nOrder: #1\nParallel: 1", "due_on": None}]
        items = [issue(1, "ready", "deliverable"), issue(2, "ready", "type:spike")]
        self.assertEqual(snap(items, milestones=ms)["dispatchable"], [2])
        ms[0]["description"] = "Goal: x\nOrder: #1\nParallel: 2"
        self.assertEqual(snap(items, milestones=ms)["dispatchable"], [2, 1])

    def test_repair_outranks_a_spike(self):
        ms = [{"number": 3, "title": "Sprint 2026-10-01-1", "description": "Goal: x\nParallel: 1",
               "due_on": None}]
        items = [issue(1, "ready", "type:spike"),
                 issue(2, "ready", cfg().label("broken-default-branch"))]
        self.assertEqual(snap(items, milestones=ms)["dispatchable"][:1], [2])

    def test_no_open_sprint(self):
        result = sprint.snapshot(cfg(), FakeRunner(replies([], milestones=[])))
        self.assertIsNone(result["sprint"])
        self.assertEqual(result["dispatchable"], [])

    def test_basic_shape_and_order_line(self):
        result = snap([issue(2, "ready", "deliverable", files="a.py"),
                       issue(5, "ready", "deliverable", files="b.py"),
                       issue(7, "ready", "stretch", files="c.py")], config_=cfg(max_parallel=4))
        self.assertEqual(result["sprint"]["title"], "Sprint 2026-10-01-1")
        self.assertEqual(result["default_branch"], {"name": "main", "state": "green", "grace_ends_in_seconds": None})
        self.assertEqual(result["dispatchable"], [5, 2, 7])
        self.assertEqual(result["free_slots"], 4)
        self.assertFalse(result["finished"])

    def test_slots_account_for_work_in_flight(self):
        result = snap([issue(1, "in-dev", "deliverable", files="z.py"),
                       issue(2, "ready", "deliverable", files="a.py"),
                       issue(3, "ready", "deliverable", files="b.py")], config_=cfg(max_parallel=2))
        self.assertEqual(result["free_slots"], 1)
        self.assertEqual(result["dispatchable"], [2])
        self.assertEqual(result["in_dev"], [1])

    def test_open_blockers_are_skipped_and_overlap_is_not(self):
        result = snap([issue(1, "in-review", "deliverable", files="a.py"),
                       issue(2, "ready", "deliverable", files="a.py"),
                       issue(3, "ready", "deliverable", files="b.py", blocked="#1"),
                       issue(4, "ready", "deliverable", files="c.py", blocked="#9"),
                       issue(5, "ready", "deliverable", files="d.py"),
                       issue(6, "ready", "deliverable", files="d.py")],
                      config_=cfg(max_parallel=5),
                      extra={"gh issue view 9": json.dumps({"state": "CLOSED"})})
        self.assertEqual(result["dispatchable"], [5, 2, 4, 6])
        skipped = {item["number"]: item["reason"] for item in result["held"]}
        self.assertIn("#1", skipped[3])
        self.assertFalse(any("overlap" in r for r in skipped.values()))

    def test_open_blocker_outside_the_milestone_is_flagged(self):
        result = snap([issue(3, "ready", "deliverable", files="b.py", blocked="#9")],
                      extra={"gh issue view 9": json.dumps({"state": "OPEN"})})
        self.assertEqual(result["blockers_outside"], [{"number": 3, "blockers": [9]}])

    def test_closed_or_sprint_blocker_is_not_flagged(self):
        result = snap([issue(1, "ready", "deliverable", files="a.py"),
                       issue(2, "ready", "deliverable", files="b.py", blocked="#9"),
                       issue(3, "ready", "deliverable", files="c.py", blocked="#1")],
                      extra={"gh issue view 9": json.dumps({"state": "CLOSED"})})
        self.assertEqual(result["blockers_outside"], [])

    def test_complete_issue_is_not_flagged(self):
        result = snap([issue(3, "complete", "deliverable", files="b.py", blocked="#9")],
                      extra={"gh issue view 9": json.dumps({"state": "OPEN"})})
        self.assertEqual(result["blockers_outside"], [])

    def test_overlapping_issues_fill_every_slot(self):
        result = snap([issue(1, "in-dev", "deliverable", files="a.py"),
                       issue(2, "ready", "deliverable", files="a.py"),
                       issue(3, "ready", "deliverable", files="a.py"),
                       issue(4, "ready", "deliverable", files="a.py")],
                      config_=cfg(max_parallel=4))
        self.assertEqual(sorted(result["dispatchable"]), [2, 3, 4])
        self.assertEqual(result["held"], [])

    def test_blocked_issue_with_an_answer_is_listed_as_answered(self):
        result = snap([issue(1, "blocked", "deliverable",
                             comments=[comment(OWNER, Q, 1), comment(OWNER, "Use A.", 2)]),
                       issue(2, "blocked", "deliverable", comments=[comment(OWNER, Q, 3)])])
        self.assertEqual([item["number"] for item in result["answered"]], [1])
        self.assertEqual(result["answered"][0]["answers"][0]["url"], "https://example.com/c/2")
        self.assertEqual(result["waiting_on_maintainer"], [2])

    def test_second_maintainer_answer_is_counted(self):
        data = copy.deepcopy(config.DEFAULTS)
        data["maintainers"] = [OWNER, "pat"]
        config_ = config.Config(root=pathlib.Path("."), data=data)
        result = snap([issue(1, "blocked", "deliverable",
                             comments=[comment(OWNER, Q, 1), comment("pat", "Use A.", 2)])],
                      config_=config_)
        self.assertEqual([item["number"] for item in result["answered"]], [1])
        stranger = snap([issue(1, "blocked", "deliverable",
                               comments=[comment(OWNER, Q, 1), comment("pat", "Use A.", 2)])])
        self.assertEqual(stranger["answered"], [])

    def test_pull_requests_are_attached_to_their_issue(self):
        head = "f" * 40
        approved = {"author": {"login": OWNER}, "body": review.compose("approve", head, "ok")}
        prs = [{"number": 30, "headRefName": "issue-1-x", "isDraft": False, "mergeable": "MERGEABLE",
                "headRefOid": head, "comments": [approved],
                "closingIssuesReferences": [{"number": 1}],
                "statusCheckRollup": [{"__typename": "CheckRun", "name": "t",
                                       "status": "COMPLETED", "conclusion": "SUCCESS"}]}]
        result = snap([issue(1, "in-review", "deliverable")], prs=prs)
        self.assertEqual(result["in_review"], [{"number": 1, "pr": 30, "draft": False,
                                                "ci": "green", "mergeable": "MERGEABLE",
                                                "review": "approved", "rounds": 0,
                                                "verify": "none"}])

    def _review_entry(self, bodies):
        head = "f" * 40
        comments = [{"author": {"login": OWNER}, "body": review.compose(verdict, head, text)}
                    for verdict, text in bodies]
        prs = [{"number": 30, "headRefName": "issue-1-x", "isDraft": False, "mergeable": "MERGEABLE",
                "headRefOid": head, "comments": comments, "closingIssuesReferences": [{"number": 1}],
                "statusCheckRollup": []}]
        return snap([issue(1, "in-review", "deliverable")], prs=prs)["in_review"][0]

    def test_blocked_review_is_reported_and_is_no_round(self):
        entry = self._review_entry([("changes", "x"),
                                    ("blocked", "Cause: environment\n\n## Reason\nno network")])
        self.assertEqual((entry["review"], entry["rounds"]), ("blocked", 1))

    def test_replan_review_is_reported_and_counts_as_a_round(self):
        entry = self._review_entry([("changes", "## Tasks\n- [ ] r1.1 x\n"),
                                    ("replan", "## Feedback\nThe plan is wrong.")])
        self.assertEqual((entry["review"], entry["rounds"]), ("replan", 2))

    def test_replan_followed_by_the_refiner_reply_is_replied(self):
        head = "f" * 40
        comments = [{"author": {"login": OWNER},
                     "body": review.compose("replan", head, "## Feedback\nThe plan is wrong.")},
                    {"author": {"login": OWNER}, "body": "<!-- baton:refine:reply -->\nreplanned"}]
        prs = [{"number": 30, "headRefName": "issue-1-x", "isDraft": False, "mergeable": "MERGEABLE",
                "headRefOid": head, "comments": comments, "closingIssuesReferences": [{"number": 1}],
                "statusCheckRollup": []}]
        entry = snap([issue(1, "in-review", "deliverable")], prs=prs)["in_review"][0]
        self.assertEqual((entry["review"], entry["rounds"]), ("replied", 1))

    def test_re_refine_lists_refinement_issues_with_an_open_pull_request(self):
        def pr(number, issue_number, draft):
            return {"number": number, "headRefName": f"issue-{issue_number}-x", "isDraft": draft,
                    "mergeable": "MERGEABLE", "headRefOid": "f" * 40, "comments": [],
                    "closingIssuesReferences": [{"number": issue_number}], "statusCheckRollup": []}
        found = snap([issue(9, "refinement", "deliverable"),
                      issue(4, "refinement", "deliverable"),
                      issue(5, "refinement", "deliverable"),
                      issue(6, "refinement", "deliverable", "needs-maintainer"),
                      issue(7, "refinement", "deliverable", state="CLOSED")],
                     prs=[pr(40, 4, True), pr(41, 6, False), pr(42, 7, False), pr(43, 9, False)])
        self.assertEqual(found["re_refine"], [{"number": 4, "pr": 40, "draft": True},
                                              {"number": 9, "pr": 43, "draft": False}])

    def test_re_refine_key_is_present_without_a_sprint(self):
        result = sprint.snapshot(cfg(), FakeRunner(replies([], milestones=[])))
        self.assertEqual(result["re_refine"], [])

    def test_repeated_failure_is_reported(self):
        failing = "## Failures\n- t1: caused\n"
        entry = self._review_entry([("changes", failing), ("changes", failing)])
        self.assertEqual((entry["review"], entry["rounds"]), ("repeated", 2))

    def test_lagging_check_run_on_a_finished_workflow_run_is_green(self):
        head = "f" * 40
        prs = [{"number": 30, "headRefName": "issue-1-x", "isDraft": False, "mergeable": "MERGEABLE",
                "headRefOid": head, "comments": [], "closingIssuesReferences": [{"number": 1}],
                "statusCheckRollup": [{"__typename": "CheckRun", "name": "build",
                                       "status": "IN_PROGRESS", "conclusion": "",
                                       "detailsUrl": "https://github.com/octo/proj/actions/runs/123/job/4"}]}]
        run_view = json.dumps({"status": "completed", "conclusion": "success", "workflowName": "ci",
                               "headSha": head,
                               "url": "https://github.com/octo/proj/actions/runs/123"})
        result = snap([issue(1, "in-review", "deliverable")], prs=prs,
                      extra={"gh run view 123": run_view})
        self.assertEqual(result["in_review"][0]["ci"], "green")

    def test_review_state_none_and_not_required(self):
        pr = {"number": 20, "headRefName": "issue-1-x", "headRefOid": "f" * 40, "isDraft": True,
              "mergeable": "MERGEABLE", "statusCheckRollup": [], "comments": [],
              "closingIssuesReferences": [{"number": 1}]}
        entry = snap([issue(1, "in-review")], prs=[pr])["in_review"][0]
        self.assertEqual((entry["review"], entry["rounds"]), ("none", 0))
        off = cfg()
        off.data["review"]["required"] = False
        entry = snap([issue(1, "in-review")], config_=off, prs=[pr])["in_review"][0]
        self.assertEqual(entry["review"], "not-required")

    def test_parallel_line_sets_the_slots(self):
        ms = [{"number": 3, "title": "Sprint 2026-10-01-1", "description": "Goal: x\nParallel: 1",
               "due_on": None}]
        result = snap([issue(1, "ready"), issue(2, "ready")], milestones=ms)
        self.assertEqual((result["parallel"], result["free_slots"]), (1, 1))
        self.assertEqual(result["dispatchable"], [1])

    def test_without_a_parallel_line_the_brief_sets_the_slots(self):
        result = snap([issue(1, "ready"), issue(2, "ready"), issue(3, "ready")],
                      config_=cfg(max_parallel=2))
        self.assertEqual((result["parallel"], result["free_slots"]), (2, 2))

    def test_red_default_branch_only_lets_the_repair_issue_through(self):
        result = snap([issue(1, "ready", "deliverable", files="a.py"),
                       issue(8, "ready", "deliverable", "broken-default-branch", files="ci.yml")],
                      runs=[run("failure")])
        self.assertEqual(result["default_branch"]["state"], "red")
        self.assertEqual(result["repair_issue"], 8)
        self.assertEqual(result["dispatchable"], [8])

    def test_red_default_branch_without_a_repair_issue(self):
        result = snap([issue(1, "ready", "deliverable", files="a.py")], runs=[run("failure")])
        self.assertIsNone(result["repair_issue"])
        self.assertEqual(result["dispatchable"], [])

    def test_issue_by_someone_else_is_never_dispatchable(self):
        result = snap([issue(1, "ready", "deliverable", files="a.py", author="mallory")])
        self.assertEqual(result["dispatchable"], [])
        self.assertIn("maintainer", result["held"][0]["reason"])

    def test_finished_when_everything_is_complete_or_waiting(self):
        result = snap([issue(1, "complete", "deliverable", state="CLOSED"),
                       issue(2, "blocked", "deliverable", comments=[comment(OWNER, Q, 3)]),
                       issue(3, "refinement", "deliverable", "needs-maintainer")])
        self.assertTrue(result["finished"])
        self.assertEqual(result["waiting_on_maintainer"], [2, 3])

    def test_mapped_status_labels_are_understood(self):
        config_ = cfg()
        config_.data["labels"]["map"]["status:in-dev"] = "In Progress"
        one = issue(1, None, "In Progress", "deliverable")
        result = sprint.snapshot(config_, FakeRunner(replies([one])))
        self.assertEqual(result["in_dev"], [1])

    def test_named_milestone_is_used(self):
        milestones = [{"number": 3, "title": "Sprint A", "description": "", "due_on": None},
                      {"number": 4, "title": "Sprint B", "description": "", "due_on": None}]
        runner = FakeRunner(replies([], milestones=milestones))
        self.assertEqual(sprint.snapshot(cfg(), runner, "Sprint B")["sprint"]["title"], "Sprint B")
        self.assertEqual(sprint.snapshot(cfg(), FakeRunner(replies([], milestones=milestones)))
                         ["open_sprints"], ["Sprint A", "Sprint B"])


    def test_progress_for_in_dev_and_in_review(self):
        plan = ("## Plan\nWritten against: " + "c" * 40 +
                "\n\n- [x] **1. A**\n- [ ] **2. B**\n")
        dev = issue(4, "in-dev")
        dev["body"] += plan
        pr = {"number": 40, "headRefName": "issue-4-a", "headRefOid": "d" * 40,
              "isDraft": True, "mergeable": "MERGEABLE", "statusCheckRollup": [],
              "closingIssuesReferences": [{"number": 4}],
              "comments": [{"author": {"login": OWNER}, "url": "u#issuecomment-1",
                            "body": review.compose("changes", "d" * 40,
                                                   "## Tasks\n- [ ] **1.1 Fix**\n")}]}
        found = sprint.snapshot(cfg(), FakeRunner(replies(
            [dev, issue(5, "ready")], prs=[pr], extra={"git rev-list": "2\n"})))
        self.assertEqual(found["progress"]["4"],
                         {"pr": 40, "spike": False, "unplanned": False,
                          "plan": {"done": 1, "total": 2, "next": "2"},
                          "next_task_url": None,
                          "review": {"round": 1, "done": 0, "total": 1, "next": "1.1"},
                          "review_without_tasks": False,
                          "stale": {"missing_paths": None, "ambiguous_paths": None,
                                    "path_check_skipped": "the default branch listing is empty",
                                    "plan_behind": 2},
                          "branch_behind": 2, "merge_first": False, "in_flight": None, "bumps": []})
        self.assertEqual(found["progress"]["5"]["plan"], None)
        self.assertIsNone(found["progress"]["5"]["stale"])
        self.assertTrue(found["progress"]["5"]["unplanned"])
        self.assertFalse(found["progress"]["4"]["unplanned"])

    def test_progress_does_not_read_a_ref_plan(self):
        dev = issue(4, "in-dev")
        dev["body"] = ("Plan: [docs/baton/plans/4-a.md]"
                       "(https://github.com/octo/proj/commits/refs/plans/4)\n\n" + dev["body"])
        runner = FakeRunner(replies([dev]))
        found = sprint.snapshot(cfg(), runner)["progress"]["4"]
        self.assertIsNone(found["plan"])
        self.assertTrue(found["unplanned"])
        self.assertIsNone(found["next_task_url"])
        self.assertFalse(any(l.startswith(("git fetch", "git ls-remote", "git show"))
                             for l in runner.lines()))

    def test_next_task_url_is_null_for_an_issue_body_plan(self):
        dev = issue(4, "in-dev")
        dev["body"] += "## Plan\nWritten against: " + "c" * 40 + "\n\n- [ ] **1. A**\n"
        self.assertIsNone(snap([dev])["progress"]["4"]["next_task_url"])

    def test_waiting_links_point_at_the_open_question(self):
        result = snap([issue(2, "blocked", "deliverable", comments=[comment(OWNER, Q, 3)])])
        self.assertEqual(result["waiting_links"], {"2": "https://example.com/c/3"})

    def test_waiting_links_are_null_without_a_question(self):
        result = snap([issue(3, "refinement", "deliverable", "needs-maintainer")])
        self.assertEqual(result["waiting_on_maintainer"], [3])
        self.assertEqual(result["waiting_links"], {"3": None})

    def test_waiting_links_are_null_for_an_answered_question(self):
        answered = [comment(OWNER, Q, 3), comment(OWNER, "Use the second.", 4)]
        result = snap([issue(2, "refinement", "needs-maintainer", comments=answered)])
        self.assertEqual(result["waiting_links"], {"2": None})

    def test_waiting_links_cover_needs_maintainer_outside_blocked(self):
        result = snap([issue(5, "in-dev", "needs-maintainer", comments=[comment(OWNER, Q, 7)])])
        self.assertEqual(result["waiting_links"], {"5": "https://example.com/c/7"})

    def test_resumed_ready_issue_reports_its_next_task(self):
        ready = issue(6, "ready")
        ready["body"] += ("## Plan\nWritten against: " + "c" * 40 +
                          "\n\n- [x] **1. A**\n- [x] **2. B**\n- [ ] **3. C**\n")
        found = snap([ready])
        self.assertEqual(found["progress"]["6"]["plan"]["next"], "3")

    def test_spikes_are_never_unplanned(self):
        found = snap([issue(7, "in-dev", "type:spike")])
        self.assertFalse(found["progress"]["7"]["unplanned"])
        self.assertTrue(found["progress"]["7"]["spike"])

    def test_review_without_tasks_is_flagged(self):
        dev = issue(4, "in-review")
        pr = {"number": 40, "headRefName": "issue-4-a", "headRefOid": "d" * 40,
              "isDraft": True, "mergeable": "MERGEABLE", "statusCheckRollup": [],
              "closingIssuesReferences": [{"number": 4}],
              "comments": [{"author": {"login": OWNER}, "url": "u#issuecomment-1",
                            "body": review.compose("changes", "d" * 40, "1. Fix the thing.")}]}
        found = snap([dev], prs=[pr], extra={"git ": ""})
        self.assertTrue(found["progress"]["4"]["review_without_tasks"])


class LinkedPlanSnapshotTest(unittest.TestCase):
    LINK = ("Plan: [docs/baton/plans/4-x.md]"
            "(https://github.com/o/r/blob/issue-4-x/docs/baton/plans/4-x.md)")

    def test_progress_reads_the_linked_file(self):
        one = issue(4, "in-dev")
        one["body"] = self.LINK + "\n\n" + one["body"]
        two = issue(5, "in-dev")
        two["body"] = self.LINK.replace("4-x", "5-x") + "\n\n" + two["body"]
        file_text = "## Plan\n\n- [x] **1. A**\n- [ ] **2. B**\n"
        extra = {"git show --end-of-options origin/issue-4-x:docs/baton/plans/4-x.md": file_text}
        runner = FakeRunner(replies([one, two], extra=extra))
        found = sprint.snapshot(cfg(), runner)
        self.assertEqual(found["progress"]["4"]["plan"], {"done": 1, "total": 2, "next": "2"})
        self.assertFalse(found["progress"]["4"]["unplanned"])
        self.assertEqual(sum(1 for c in runner.lines() if c == "git fetch --quiet --end-of-options origin issue-4-x"), 1)
        self.assertTrue(found["progress"]["5"]["unplanned"])


class LockTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.path = pathlib.Path(tempfile.mkdtemp()) / "sprint.lock"

    def test_second_acquire_fails_until_release(self):
        self.assertTrue(sprint.lock_acquire(self.path, "run-1", ttl_hours=6))
        self.assertFalse(sprint.lock_acquire(self.path, "run-2", ttl_hours=6))
        sprint.lock_release(self.path)
        self.assertTrue(sprint.lock_acquire(self.path, "run-2", ttl_hours=6))

    def test_stale_lock_is_taken_over(self):
        import os
        self.assertTrue(sprint.lock_acquire(self.path, "run-1", ttl_hours=6))
        old = self.path.stat().st_mtime - 7 * 3600
        os.utime(self.path, (old, old))
        self.assertTrue(sprint.lock_acquire(self.path, "run-2", ttl_hours=6))
        self.assertIn("run-2", self.path.read_text())

    def test_release_without_lock_is_harmless(self):
        sprint.lock_release(self.path)


class PrCiTests(unittest.TestCase):
    def ci(self, rollup, allow_no_ci=False):
        c = cfg()
        c.data["merge"]["allow_no_ci"] = allow_no_ci
        return sprint._pr_ci({"statusCheckRollup": rollup}, c)

    @staticmethod
    def check(conclusion, status="COMPLETED", started="2026-10-22T10:00:00Z"):
        return {"__typename": "CheckRun", "name": "t", "workflowName": "ci", "status": status,
                "conclusion": conclusion, "startedAt": started}

    def test_empty_rollup_is_pending_unless_no_ci_is_allowed(self):
        self.assertEqual(self.ci([]), "pending")
        self.assertEqual(self.ci([], allow_no_ci=True), "none")

    def test_only_a_skipped_run_is_pending(self):
        self.assertEqual(self.ci([self.check("SKIPPED")]), "pending")

    def test_skipped_then_success_is_green(self):
        rollup = [self.check("SKIPPED"), self.check("SUCCESS", started="2026-10-22T11:00:00Z")]
        self.assertEqual(self.ci(rollup), "green")

    def test_failed_run_is_red(self):
        self.assertEqual(self.ci([self.check("FAILURE")]), "red")

    def test_unfinished_run_is_pending(self):
        self.assertEqual(self.ci([self.check("", status="IN_PROGRESS")]), "pending")

    def named(self, name, conclusion, status="COMPLETED"):
        return {**self.check(conclusion, status=status), "name": name}

    def test_only_cancelled_runs_are_cancelled(self):
        self.assertEqual(self.ci([self.check("CANCELLED")]), "cancelled")
        self.assertEqual(self.ci([self.named("a", "CANCELLED"), self.named("b", "CANCELLED")]),
                         "cancelled")

    def test_cancelled_with_another_failure_is_red(self):
        self.assertEqual(self.ci([self.named("a", "CANCELLED"), self.named("b", "FAILURE")]), "red")
        self.assertEqual(self.ci([self.named("a", "CANCELLED"), self.named("b", "TIMED_OUT")]), "red")

    def test_cancelled_with_an_unfinished_run_is_pending(self):
        rollup = [self.named("a", "CANCELLED"), self.named("b", "", status="IN_PROGRESS")]
        self.assertEqual(self.ci(rollup), "pending")

    def test_cancelled_then_a_later_success_is_green(self):
        rollup = [self.check("CANCELLED"), self.check("SUCCESS", started="2026-10-22T11:00:00Z")]
        self.assertEqual(self.ci(rollup), "green")


def vcfg(command="make test", required=True):
    out = cfg()
    out.data["verify"]["command"] = command
    out.data["review"]["required"] = required
    return out


HEAD = "f" * 40


def reviewed(verify, commit=HEAD):
    return {"author": {"login": OWNER}, "body": review.compose("approve", commit, "ok", verify)}


class VerifyStateTests(unittest.TestCase):
    def state(self, comments, config_=None, owner=OWNER, runner=None):
        pr = {"isDraft": False, "statusCheckRollup": [], "headRefOid": HEAD, "comments": comments}
        return sprint.pr_state(pr, config_ or vcfg(), runner or FakeRunner({}), owner)["verify"]

    def test_none_without_a_command_or_when_reviews_are_off(self):
        self.assertEqual(self.state([reviewed("green")], vcfg("")), "none")
        self.assertEqual(self.state([reviewed("green")], vcfg(required=False)), "none")

    def test_missing_without_a_review_or_for_another_head(self):
        self.assertEqual(self.state([]), "missing")
        self.assertEqual(self.state([reviewed("green", "a" * 40)]), "missing")

    def test_marker_result_is_read(self):
        for value in ("green", "red", "timeout"):
            self.assertEqual(self.state([reviewed(value)]), value)

    def test_owner_is_looked_up_only_when_needed(self):
        runner = FakeRunner({"gh repo view --json owner": json.dumps({"owner": {"login": OWNER}})})
        self.assertEqual(self.state([reviewed("red")], owner=None, runner=runner), "red")
        self.assertEqual(self.state([reviewed("red")], vcfg(""), owner=None), "none")

    def test_bot_review_counts_only_with_bots(self):
        item = {"author": {"login": "baton-reviewer", "__typename": "Bot"}, "body": review.compose("approve", HEAD, "ok", "green")}
        pr = {"isDraft": False, "statusCheckRollup": [], "headRefOid": HEAD, "comments": [item]}
        runner = FakeRunner({})
        self.assertEqual(sprint.pr_state(pr, vcfg(), runner, OWNER)["verify"], "missing")
        self.assertEqual(sprint.pr_state(pr, vcfg(), runner, OWNER,
                                         reviewers={"baton-reviewer[bot]"})["verify"], "green")
        self.assertEqual(sprint.pr_state(pr, vcfg(), runner, OWNER,
                                         reviewers={"baton[bot]"})["verify"], "missing")

    def test_in_review_entry_carries_verify(self):
        pr = {"number": 30, "headRefName": "issue-1-x", "isDraft": False, "mergeable": "MERGEABLE",
              "headRefOid": HEAD, "comments": [reviewed("timeout")],
              "closingIssuesReferences": [{"number": 1}], "statusCheckRollup": []}
        entry = snap([issue(1, "in-review")], config_=vcfg(), prs=[pr])["in_review"][0]
        self.assertEqual(entry["verify"], "timeout")


class PrStateTests(unittest.TestCase):
    check = staticmethod(PrCiTests.check)

    def state(self, rollup, draft=False, runner=None, **extra):
        pr = {"isDraft": draft, "statusCheckRollup": rollup, **extra}
        return sprint.pr_state(pr, cfg(), runner)

    def test_replaced_skipped_run_is_ignored_on_a_ready_pull_request(self):
        rollup = [self.check("SKIPPED"), self.check("SUCCESS", started="2026-10-22T11:00:00Z")]
        result = self.state(rollup)
        self.assertFalse(result["draft"])
        self.assertEqual(result["ci"], "green")
        self.assertEqual(result["problems"], [])

    def test_draft_with_only_a_skipped_check_is_pending(self):
        result = self.state([self.check("SKIPPED")], draft=True)
        self.assertTrue(result["draft"])
        self.assertEqual(result["ci"], "pending")
        self.assertTrue(any("skipped" in problem for problem in result["problems"]))

    def test_cancelled_check_shows_as_cancelled(self):
        result = self.state([self.check("CANCELLED")])
        self.assertEqual(result["ci"], "cancelled")
        self.assertTrue(result["problems"])

    def test_draft_with_a_passing_check_is_still_a_draft(self):
        result = self.state([self.check("SUCCESS")], draft=True)
        self.assertTrue(result["draft"])
        self.assertEqual(result["ci"], "green")

    def test_lagging_check_run_is_settled_from_its_workflow_run(self):
        head = "f" * 40
        rollup = [{"__typename": "CheckRun", "name": "build", "status": "IN_PROGRESS",
                   "conclusion": "",
                   "detailsUrl": "https://github.com/octo/proj/actions/runs/123/job/1"}]
        run_view = json.dumps({"status": "completed", "conclusion": "success",
                               "workflowName": "ci", "headSha": head,
                               "url": "https://github.com/octo/proj/actions/runs/123"})
        result = self.state(rollup, runner=FakeRunner({"gh run view 123": run_view}),
                            headRefOid=head)
        self.assertEqual(result["ci"], "green")


class PrStateCommandTests(unittest.TestCase):
    def test_no_number_exits_64(self):
        from baton import cli
        self.assertEqual(cli.cmd_pr_state([]), 64)

    def test_prints_draft_and_ci(self):
        import io
        from contextlib import redirect_stdout
        from unittest import mock
        from baton import cli
        pr = {"isDraft": False, "statusCheckRollup": [PrCiTests.check("SUCCESS")]}
        runner = FakeRunner({"gh pr view 13": json.dumps(pr)})
        out = io.StringIO()
        with mock.patch.object(cli, "_require_config", return_value=cfg()), \
                mock.patch.object(cli.run, "run", runner), redirect_stdout(out):
            self.assertEqual(cli.cmd_pr_state(["13"]), 0)
        printed = json.loads(out.getvalue())
        self.assertEqual((printed["draft"], printed["ci"]), (False, "green"))

    def test_command_fetches_head_sha_so_a_lagging_run_is_green(self):
        import io
        from contextlib import redirect_stdout
        from unittest import mock
        from baton import cli
        head = "f" * 40
        pr = {"isDraft": False, "headRefOid": head,
              "statusCheckRollup": [{"__typename": "CheckRun", "name": "build",
                                     "status": "IN_PROGRESS", "conclusion": "",
                                     "detailsUrl": "https://github.com/octo/proj/actions/runs/123/job/1"}]}
        run_view = json.dumps({"status": "completed", "conclusion": "success",
                               "workflowName": "ci", "headSha": head,
                               "url": "https://github.com/octo/proj/actions/runs/123"})
        runner = FakeRunner({
            "gh pr view 13 --json number,isDraft,statusCheckRollup,headRefOid": json.dumps(pr),
            "gh run view 123": run_view})
        out = io.StringIO()
        with mock.patch.object(cli, "_require_config", return_value=cfg()), \
                mock.patch.object(cli.run, "run", runner), redirect_stdout(out):
            self.assertEqual(cli.cmd_pr_state(["13"]), 0)
        self.assertEqual(json.loads(out.getvalue())["ci"], "green")


NOW = datetime(2026, 10, 22, 12, 0, 0, tzinfo=timezone.utc)
CI_ON_PUSH = "name: ci\non:\n  pull_request:\n  push:\n    branches: [main]\njobs: {}\n"
WORKFLOWS = "gh api repos/octo/proj/contents/.github/workflows?ref=aaa"
CI_FILE = "gh api repos/octo/proj/contents/.github/workflows/ci.yml?ref=aaa"


class DefaultBranchStateTest(unittest.TestCase):
    def state(self, runs=(), date="2026-10-22T11:59:00Z", workflows="ci.yml", text=CI_ON_PUSH):
        data = replies([], runs=runs)
        data["gh api repos/octo/proj/commits/main"] = commit_reply(date)
        data[WORKFLOWS] = json.dumps([{"name": workflows}] if workflows else [])
        data[CI_FILE] = text
        runner = FakeRunner(data)
        return sprint.default_branch_state(runner, OWNER, "proj", "main", now=NOW), runner

    def test_push_run_in_progress_is_pending(self):
        state, runner = self.state(runs=[run("", "in_progress")], date="2020-01-01T00:00:00Z")
        self.assertEqual(state, "pending")
        listing = [line for line in runner.lines() if line.startswith("gh run list")][0]
        self.assertIn("--commit aaa --event push", listing)

    def test_failed_run_is_red(self):
        self.assertEqual(self.state(runs=[run("failure")])[0], "red")

    def test_finished_run_is_green(self):
        self.assertEqual(self.state(runs=[run()])[0], "green")

    def test_no_push_workflow_is_none(self):
        self.assertEqual(self.state(text="on: pull_request\n")[0], "none")
        self.assertEqual(self.state(workflows="")[0], "none")

    def test_missing_workflows_directory_is_none(self):
        class NotFound(FakeRunner):
            def __call__(self, argv, cwd=None):
                if "contents/.github/workflows" in " ".join(argv):
                    raise run_module.RunError("gh api failed: HTTP 404: Not Found")
                return super().__call__(argv, cwd)
        data = replies([], runs=[])
        data["gh api repos/octo/proj/commits/main"] = commit_reply("2026-10-22T11:59:00Z")
        self.assertEqual(
            sprint.default_branch_state(NotFound(data), OWNER, "proj", "main", now=NOW), "none")

    def test_other_api_errors_are_not_swallowed(self):
        class Broken(FakeRunner):
            def __call__(self, argv, cwd=None):
                if "contents/.github/workflows" in " ".join(argv):
                    raise run_module.RunError("gh api failed: HTTP 500")
                return super().__call__(argv, cwd)
        data = replies([], runs=[])
        data["gh api repos/octo/proj/commits/main"] = commit_reply("2026-10-22T11:59:00Z")
        with self.assertRaises(run_module.RunError):
            sprint.default_branch_state(Broken(data), OWNER, "proj", "main", now=NOW)

    def test_no_run_on_an_old_commit_is_none(self):
        self.assertEqual(self.state(date="2026-10-22T11:50:00Z")[0], "none")

    def test_no_run_on_a_young_commit_is_pending(self):
        self.assertEqual(self.state(date="2026-10-22T11:57:00Z")[0], "pending")

    def test_unreadable_head_commit_raises(self):
        data = replies([], runs=[])
        data["gh api repos/octo/proj/commits/main"] = ""
        with self.assertRaises(sprint.SnapshotError):
            sprint.default_branch_state(FakeRunner(data), OWNER, "proj", "main", now=NOW)

    def test_snapshot_reports_pending(self):
        data = replies([issue(1, "ready")], runs=[run("", "queued")])
        result = sprint.snapshot(cfg(), FakeRunner(data))
        self.assertEqual(result["default_branch"]["state"], "pending")

    def status(self, date, runs=(), enabled=None):
        data = replies([], runs=runs)
        data["gh api repos/octo/proj/commits/main"] = commit_reply(date)
        data[WORKFLOWS] = json.dumps([{"name": "ci.yml"}])
        data[CI_FILE] = CI_ON_PUSH
        if enabled is not None:
            data["gh api repos/octo/proj/actions/permissions"] = json.dumps({"enabled": enabled})
        return sprint.default_branch_status(FakeRunner(data), OWNER, "proj", "main", now=NOW)

    def test_young_commit_without_runs_reports_the_grace_left(self):
        state, grace = self.status("2026-10-22T11:57:00Z")
        self.assertEqual((state, grace), ("pending", 120))

    def test_old_commit_has_no_grace(self):
        self.assertEqual(self.status("2026-10-22T11:50:00Z"), ("none", None))

    def test_a_run_has_no_grace(self):
        self.assertEqual(self.status("2026-10-22T11:59:00Z", runs=[run("", "queued")]),
                         ("pending", None))

    def test_disabled_actions_is_none_without_grace(self):
        self.assertEqual(self.status("2026-10-22T11:59:00Z", enabled=False), ("none", None))
        self.assertEqual(self.status("2026-10-22T11:59:00Z", enabled=True)[0], "pending")

    def test_actions_enabled_defaults_to_true(self):
        for reply in ("", "{}", "not json"):
            runner = FakeRunner({"gh api repos/octo/proj/actions/permissions": reply})
            self.assertTrue(sprint.actions_enabled(runner, OWNER, "proj"), reply)

    def test_actions_permissions_errors_other_than_404_are_raised(self):
        class Broken(FakeRunner):
            def __call__(self, argv, cwd=None):
                raise run_module.RunError("gh api failed: HTTP 500")
        with self.assertRaises(run_module.RunError):
            sprint.actions_enabled(Broken({}), OWNER, "proj")

    def _outside(self, comments=()):
        return snap([issue(5, "ready", "deliverable", author="stranger", comments=list(comments))])

    def test_outside_issue_without_approval_is_held(self):
        result = self._outside()
        self.assertEqual(result["dispatchable"], [])
        self.assertEqual(result["held"], [{"number": 5, "reason":
                         "outside issue: it needs a comment '/baton ready' from a maintainer"}])

    def test_outside_issue_edited_after_approval_is_held(self):
        ready = dict(comment(OWNER, "/baton ready", 1), createdAt="2026-11-01T10:00:00Z")
        edit = "2026-11-01T11:00:00Z\tstranger\tUser\n"
        runner = FakeRunner(replies(
            [issue(5, "ready", "deliverable", author="stranger", comments=[ready])],
            extra={"gh api graphql": edit}))
        result = sprint.snapshot(cfg(), runner)
        self.assertEqual(result["dispatchable"], [])
        self.assertEqual(result["held"], [{"number": 5, "reason":
                         "outside issue: @stranger edited the body at 2026-11-01T11:00:00Z, "
                         "after the '/baton ready' comment of 2026-11-01T10:00:00Z; "
                         "a maintainer must post '/baton ready' again"}])

    def _hashed(self, digest):
        item = issue(5, "ready", "deliverable", author="stranger",
                     comments=[comment(OWNER, f"/baton ready {digest}", 1)])
        runner = FakeRunner(replies([item], extra={"gh api graphql": ""}))
        return item, sprint.snapshot(cfg(), runner)

    def test_outside_issue_with_hashed_approval_is_dispatchable(self):
        from baton import issue as issue_mod
        body = issue(5, "ready", "deliverable")["body"]
        _, result = self._hashed(issue_mod.body_hash(body))
        self.assertEqual(result["dispatchable"], [5])

    def test_outside_issue_with_other_hash_is_held(self):
        _, result = self._hashed("0123456789abcdef0123456789abcdef")
        self.assertEqual(result["dispatchable"], [])
        self.assertIn("approved a different description", result["held"][0]["reason"])

    def test_outside_issue_with_maintainer_approval_is_dispatchable(self):
        result = self._outside([comment(OWNER, "/baton ready", 1)])
        self.assertEqual(result["dispatchable"], [5])
        self.assertEqual(result["held"], [])

    def _assigned(self, by, machine="baton-bot", assignees=("baton-bot",)):
        item = issue(5, "ready", "deliverable", author="stranger")
        item["assignees"] = [{"login": n} for n in assignees]
        line = f"assigned\t{by}\t{machine}\t2026-11-01T10:00:00Z\n"
        runner = FakeRunner(replies(
            [item], extra={"gh api --paginate repos/{owner}/{repo}/issues/5/timeline": line,
                   "gh api graphql": ""}))
        return sprint.snapshot(cfg(), runner, machine=machine), runner

    def test_maintainer_assignment_makes_outside_issue_dispatchable(self):
        result, _ = self._assigned(OWNER)
        self.assertEqual(result["dispatchable"], [5])
        self.assertTrue(result["issues"][0]["assigned_to_baton"])

    def test_outside_assignment_leaves_outside_issue_held(self):
        result, _ = self._assigned("stranger")
        self.assertEqual(result["dispatchable"], [])
        self.assertEqual(result["held"], [{"number": 5, "reason":
                         "outside issue: it needs a comment '/baton ready' from a maintainer"}])
        self.assertFalse(result["issues"][0]["assigned_to_baton"])

    def test_no_machine_adds_no_key_and_reads_no_timeline(self):
        item = issue(5, "ready", "deliverable", author="stranger")
        item["assignees"] = [{"login": "baton-bot"}]
        runner = FakeRunner(replies([item]))
        result = sprint.snapshot(cfg(), runner)
        self.assertNotIn("assigned_to_baton", result["issues"][0])
        self.assertFalse([c for c in runner.calls if "timeline" in " ".join(c)])

    def _requested(self, by, at, machine="baton-bot", requests=("baton-bot",), mach=True):
        head = "f" * 40
        approved = dict(comment(OWNER, review.compose("approve", head, "ok"), 1),
                        createdAt="2026-11-01T10:00:00Z")
        prs = [{"number": 30, "headRefName": "issue-1-x", "isDraft": False,
                "mergeable": "MERGEABLE", "headRefOid": head, "comments": [approved],
                "closingIssuesReferences": [{"number": 1}], "statusCheckRollup": [],
                "reviewRequests": [{"login": n} for n in requests]}]
        line = f"review_requested\t{by}\t{machine}\t{at}\n"
        runner = FakeRunner(replies(
            [issue(1, "in-review", "deliverable")], prs=prs,
            extra={"gh api --paginate repos/{owner}/{repo}/issues/30/timeline": line}))
        result = sprint.snapshot(cfg(), runner, machine="baton-bot" if mach else None)
        return result["in_review"][0], runner

    def test_maintainer_review_request_after_a_review_is_flagged(self):
        entry, _ = self._requested(OWNER, "2026-11-02T10:00:00Z")
        self.assertTrue(entry["review_requested"])

    def test_old_or_outside_review_request_is_not_flagged(self):
        entry, _ = self._requested(OWNER, "2026-10-31T10:00:00Z")
        self.assertFalse(entry["review_requested"])
        entry, _ = self._requested("stranger", "2026-11-02T10:00:00Z")
        self.assertFalse(entry["review_requested"])
        entry, _ = self._requested(OWNER, "2026-11-02T10:00:00Z", requests=())
        self.assertFalse(entry["review_requested"])

    def test_no_machine_adds_no_review_requested_and_reads_no_timeline(self):
        entry, runner = self._requested(OWNER, "2026-11-02T10:00:00Z", mach=False)
        self.assertNotIn("review_requested", entry)
        self.assertFalse([c for c in runner.calls if "timeline" in " ".join(c)])

    def test_issue_by_a_baton_login_is_not_outside(self):
        item = issue(5, "ready", "deliverable", author="app/baton")
        held = sprint.snapshot(cfg(), FakeRunner(replies([item])))
        self.assertEqual(held["dispatchable"], [])
        found = sprint.snapshot(cfg(), FakeRunner(replies([item])), bots={"baton[bot]"})
        self.assertEqual(found["dispatchable"], [5])
        self.assertEqual(found["held"], [])

    def test_marker_or_non_maintainer_approval_leaves_outside_issue_held(self):
        for item in (comment(OWNER, "<!-- baton:refine:status -->\n/baton ready", 1),
                     comment("stranger", "/baton ready", 2)):
            result = self._outside([item])
            self.assertEqual(result["dispatchable"], [])
            self.assertEqual(len(result["held"]), 1)

    def test_snapshot_contains_the_grace_field(self):
        data = replies([issue(1, "ready")], runs=[])
        data["gh api repos/octo/proj/commits/main"] = commit_reply("2026-10-22T11:57:00Z")
        data[WORKFLOWS] = json.dumps([{"name": "ci.yml"}])
        data[CI_FILE] = CI_ON_PUSH
        branch = sprint.snapshot(cfg(), FakeRunner(data))["default_branch"]
        self.assertIn("grace_ends_in_seconds", branch)
        self.assertEqual(snap([issue(1, "ready")])["default_branch"]["grace_ends_in_seconds"], None)

    def _stale_snap(self, files_line, status="ready", behind="4\n", tracked="lib/keep.py\n",
                    blocker=None, blocker_state="OPEN", blocked_line=None):
        body = ("## Plan\nWritten against: " + "c" * 40 + "\n\n- [ ] **1. A**\n"
                f"  - Files: {files_line}\n")
        item = issue(7, status, "deliverable")
        item["body"] += body
        if blocked_line:
            item["body"] += "\n" + blocked_line + "\n"
        extra = {"git ls-tree": tracked, "git rev-list": behind}
        items = [item]
        if blocker:
            other = issue(8, "ready", "deliverable")
            other["body"] += ("## Plan\nWritten against: " + "c" * 40 + "\n\n- [ ] **1. B**\n"
                              f"  - Files: {blocker}\n")
            other["state"] = blocker_state
            items.append(other)
        runner = FakeRunner(replies(items, extra=extra))
        return sprint.snapshot(cfg(), runner), runner

    def test_plan_naming_two_missing_paths_is_held(self):
        result, _ = self._stale_snap("`lib/gone.py`, `lib/also_gone.py`, `lib/keep.py`")
        self.assertEqual(result["progress"]["7"]["stale"],
                         {"missing_paths": ["lib/also_gone.py", "lib/gone.py"],
                          "ambiguous_paths": {},
                          "path_check_skipped": None, "plan_behind": 4})
        self.assertEqual(result["dispatchable"], [])
        self.assertEqual(result["held"],
                         [{"number": 7, "reason": "plan names 2 missing paths; re-refine"}])

    def test_new_files_are_not_counted_missing(self):
        result, _ = self._stale_snap("`lib/new_a.py` (new), `lib/new_b.py` (new), `lib/keep.py`")
        self.assertEqual(result["progress"]["7"]["stale"]["missing_paths"], [])
        self.assertEqual(result["dispatchable"], [7])

    def test_one_missing_path_is_only_reported(self):
        result, _ = self._stale_snap("`lib/gone.py`, `lib/keep.py`")
        self.assertEqual(result["progress"]["7"]["stale"]["missing_paths"], ["lib/gone.py"])
        self.assertEqual(result["dispatchable"], [7])

    def test_bare_name_with_one_tracked_match_is_present(self):
        result, _ = self._stale_snap("`sprint.py`, `other.py`", tracked="lib/sprint.py\nlib/other.py\n")
        self.assertEqual(result["progress"]["7"]["stale"]["missing_paths"], [])

    def test_bare_name_with_no_or_several_matches_is_missing(self):
        result, _ = self._stale_snap("`sprint.py`, `other.py`",
                                     tracked="lib/other.py\ntests/other.py\nlib/keep.py\n")
        self.assertEqual(result["progress"]["7"]["stale"]["missing_paths"], ["other.py", "sprint.py"])
        self.assertEqual(result["progress"]["7"]["stale"]["ambiguous_paths"],
                         {"other.py": ["lib/other.py", "tests/other.py"]})
        self.assertEqual(result["dispatchable"], [])

    def test_hold_reason_names_the_matches_of_an_ambiguous_name(self):
        result, _ = self._stale_snap("`other.py`, `sprint.py`",
                                     tracked="lib/other.py\ntests/other.py\nlib/keep.py\n")
        self.assertEqual(result["held"],
                         [{"number": 7, "reason": "plan names 2 missing paths; re-refine; "
                                                  "other.py matches lib/other.py, tests/other.py"}])

    def test_path_with_test_suffix_is_present(self):
        result, _ = self._stale_snap("`lib/keep.py::test_x`")
        self.assertEqual(result["progress"]["7"]["stale"]["missing_paths"], [])

    def test_path_a_blocker_creates_is_not_missing(self):
        result, _ = self._stale_snap("`lib/new_b.py`, `lib/gone.py`", blocker="`lib/new_b.py` (new)",
                                     blocked_line="Blocked by: #8")
        self.assertEqual(result["progress"]["7"]["stale"]["missing_paths"], ["lib/gone.py"])

    def test_path_a_closed_blocker_creates_is_missing(self):
        result, _ = self._stale_snap("`lib/new_b.py`, `lib/gone.py`", blocker="`lib/new_b.py` (new)",
                                     blocked_line="Blocked by: #8", blocker_state="CLOSED")
        self.assertEqual(result["progress"]["7"]["stale"]["missing_paths"],
                         ["lib/gone.py", "lib/new_b.py"])

    def _chain_snap(self, files_line, middle_state="OPEN", tracked="lib/keep.py\n"):
        """Issue 7 blocked by 8, blocked by 9; 9 creates lib/root.py and tests/fixtures/a.json."""
        def planned(number, files, blocked):
            item = issue(number, "ready", "deliverable", blocked=blocked)
            item["body"] += ("## Plan\nWritten against: " + "c" * 40 + "\n\n- [ ] **1. A**\n"
                             f"  - Files: {files}\n")
            return item
        items = [planned(7, files_line, "#8"), planned(8, "`lib/mid.py` (new)", "#9"),
                 planned(9, "`lib/root.py` (new), `tests/fixtures/a.json` (new)", "")]
        items[1]["state"] = middle_state
        runner = FakeRunner(replies(items, extra={"git ls-tree": tracked, "git rev-list": "0\n"}))
        return sprint.snapshot(cfg(), runner)

    def test_path_a_blocker_of_a_blocker_creates_is_not_missing(self):
        result = self._chain_snap("`lib/root.py`, `lib/mid.py`, `lib/gone.py`")
        self.assertEqual(result["progress"]["7"]["stale"]["missing_paths"], ["lib/gone.py"])

    def test_closed_blocker_stops_the_walk(self):
        result = self._chain_snap("`lib/root.py`, `lib/mid.py`", middle_state="CLOSED")
        self.assertEqual(result["progress"]["7"]["stale"]["missing_paths"],
                         ["lib/mid.py", "lib/root.py"])

    def test_bare_name_a_blocker_creates_is_not_missing(self):
        result = self._chain_snap("`a.json`, `root.py`, `gone.json`")
        self.assertEqual(result["progress"]["7"]["stale"]["missing_paths"], ["gone.json"])

    def test_directory_is_present_when_a_path_starts_with_it(self):
        result = self._chain_snap("`tests/fixtures/`, `lib/sub/`, `lib/none/`",
                                  tracked="lib/sub/x.py\n")
        self.assertEqual(result["progress"]["7"]["stale"]["missing_paths"], ["lib/none/"])

    def test_deleted_and_moved_files_are_still_held(self):
        result, _ = self._stale_snap("`lib/old_name.py`, `lib/removed.py`, `lib/keep.py`",
                                     tracked="lib/keep.py\nlib/new_name.py\n",
                                     blocker="`lib/other.py` (new)", blocked_line="Blocked by: #8")
        self.assertEqual(result["progress"]["7"]["stale"]["missing_paths"],
                         ["lib/old_name.py", "lib/removed.py"])
        self.assertEqual(result["held"],
                         [{"number": 7, "reason": "plan names 2 missing paths; re-refine"}])

    def _plan_item(self):
        item = issue(7, "ready", "deliverable")
        item["body"] += ("## Plan\nWritten against: " + "c" * 40 + "\n\n- [ ] **1. A**\n"
                         "  - Files: `lib/gone.py`, `lib/also_gone.py`\n")
        return item

    def test_failed_listing_says_the_check_did_not_run(self):
        class Failing(FakeRunner):
            def __call__(self, argv, cwd=None, input=None):
                if argv[:2] == ["git", "ls-tree"]:
                    raise run_module.RunError("fatal: not a tree object")
                return super().__call__(argv, cwd=cwd, input=input)
        runner = Failing(replies([self._plan_item()], extra={"git rev-list": "4\n"}))
        result = sprint.snapshot(cfg(), runner)
        stale = result["progress"]["7"]["stale"]
        self.assertIsNone(stale["missing_paths"])
        self.assertTrue(stale["path_check_skipped"].startswith("listing the default branch failed"))
        self.assertEqual(stale["plan_behind"], 4)
        self.assertEqual(result["dispatchable"], [7])
        self.assertEqual(result["held"], [])

    def test_empty_listing_says_the_check_did_not_run(self):
        runner = FakeRunner(replies([self._plan_item()],
                                    extra={"git ls-tree": "", "git rev-list": "4\n"}))
        result = sprint.snapshot(cfg(), runner)
        self.assertEqual(result["progress"]["7"]["stale"],
                         {"missing_paths": None, "ambiguous_paths": None,
                          "path_check_skipped": "the default branch listing is empty",
                          "plan_behind": 4})
        self.assertEqual(result["dispatchable"], [7])

    def test_in_dev_issue_with_missing_paths_is_reported_not_held(self):
        result, _ = self._stale_snap("`lib/gone.py`, `lib/also_gone.py`", status="in-dev")
        self.assertEqual(len(result["progress"]["7"]["stale"]["missing_paths"]), 2)
        self.assertEqual(result["held"], [])

    def test_default_branch_files_are_fetched_once_and_only_for_plans(self):
        _, runner = self._stale_snap("`lib/keep.py`")
        self.assertEqual(sum(l.startswith("git ls-tree") for l in runner.lines()), 1)
        runner = FakeRunner(replies([issue(1, "ready")]))
        sprint.snapshot(cfg(), runner)
        self.assertFalse([l for l in runner.lines() if l.startswith("git ls-tree")])

    def test_tracked_paths_fetches_then_lists(self):
        runner = FakeRunner({"git ls-tree": "a/b.py\nREADME.md\n\n"})
        self.assertEqual(sprint.tracked_paths(runner, "main"), {"a/b.py", "README.md"})
        self.assertEqual(runner.lines(), [
            "git fetch --quiet origin main",
            "git ls-tree -r --name-only origin/main"])

    def test_commits_behind_counts(self):
        runner = FakeRunner({"git rev-list": "7\n"})
        self.assertEqual(sprint.commits_behind(runner, "abc123", "main"), 7)
        self.assertEqual(runner.lines(), ["git rev-list --count abc123..origin/main"])

    def test_commits_behind_none_on_failure(self):
        class Failing(FakeRunner):
            def __call__(self, argv, cwd=None, input=None):
                raise run_module.RunError("unknown revision")
        self.assertIsNone(sprint.commits_behind(Failing(), "bad", "main"))
        self.assertIsNone(sprint.commits_behind(FakeRunner({"git rev-list": "oops"}), "a", "main"))

    def _behind_snap(self, count, with_pr=True):
        item = issue(7, "in-dev", "deliverable")
        prs = [{"number": 70, "headRefName": "issue-7-x", "headRefOid": "d" * 40,
                "isDraft": True, "mergeable": "MERGEABLE", "statusCheckRollup": [],
                "closingIssuesReferences": [{"number": 7}], "comments": []}] if with_pr else []
        runner = FakeRunner(replies([item], prs=prs, extra={"git rev-list": f"{count}\n"}))
        return sprint.snapshot(cfg(), runner)["progress"]["7"], runner

    def test_fifteen_behind_sets_merge_first(self):
        found, runner = self._behind_snap(15)
        self.assertEqual((found["branch_behind"], found["merge_first"]), (15, True))
        self.assertIn("git rev-list --count refs/baton/branches/issue-7-x..origin/main",
                      runner.lines())
        self.assertIn("git fetch --quiet origin +refs/heads/issue-7-x:refs/baton/branches/issue-7-x",
                      runner.lines())

    def test_three_behind_does_not(self):
        found, _ = self._behind_snap(3)
        self.assertEqual((found["branch_behind"], found["merge_first"]), (3, False))

    def test_no_pull_request_gives_none(self):
        found, _ = self._behind_snap(20, with_pr=False)
        self.assertEqual((found["branch_behind"], found["merge_first"]), (None, False))

    def test_triggers_on_push(self):
        yes = ["on: push\n", "on: [pull_request, push]\n", "on:\n  push:\n    branches: [main]\n",
               "on:\n  - push\n", "'on':\n  push:\n", "on: {push: {branches: [main]}}\n"]
        no = ["on:\n  pull_request:\n    branches: [main]\n", "on: pull_request\n",
              "on:\n  workflow_dispatch:\n  pull_request:\n    paths: [push.txt]\n", "", "name: x\n"]
        for text in yes:
            self.assertTrue(sprint.triggers_on_push(text), text)
        for text in no:
            self.assertFalse(sprint.triggers_on_push(text), text)


class GitLabDefaultBranchTest(unittest.TestCase):
    PROJ = "/api/v4/projects/octo%2Fproj"

    def status(self, date, pipelines=()):
        from unittest import mock
        from baton import forge as forge_module
        from baton.forge.gitlab import GitLab
        from tests.fakes import FakeTransport
        transport = FakeTransport({
            f"GET {self.PROJ}/repository/branches/main":
                (200, {"commit": {"id": "aaa", "committed_date": date}}),
            f"GET {self.PROJ}/pipelines": (200, list(pipelines))})
        backend = GitLab("https://g.example/", "octo", "proj", token="t", transport=transport)
        with mock.patch.object(forge_module, "for_repo", lambda **kwargs: backend):
            result = sprint.default_branch_status(FakeRunner({}), "octo", "proj", "main", now=NOW)
        return result, transport

    def test_recent_head_without_pipeline_is_pending(self):
        result, transport = self.status("2026-10-22T11:59:00Z")
        self.assertEqual(result, ("pending", 240))
        for line in transport.lines():
            self.assertNotIn("workflows", line)
            self.assertNotIn("actions", line)

    def test_old_head_without_pipeline_is_none(self):
        self.assertEqual(self.status("2026-10-22T10:00:00Z")[0], ("none", None))

    def test_push_pipeline_decides(self):
        result, _ = self.status("2026-10-22T11:59:00Z", [
            {"id": 1, "status": "success", "source": "push", "sha": "aaa", "ref": "main"}])
        self.assertEqual(result, ("green", None))


class SprintMetricsTest(unittest.TestCase):
    TITLE = "Sprint 2026-10-01-1"

    def issue(self, number, labels=(), state="OPEN", body="x"):
        return {"number": number, "title": f"I{number}", "state": state, "body": body,
                "labels": [{"name": n} for n in labels]}

    def runner(self, closed_at="2026-10-04T12:00:00Z", milestones=None):
        plan = "## Developer Plan\n\n- [x] Task 1: a\n- [x] Task 2: b\n- [ ] Task 3: c\n"
        mine = [self.issue(1, state="CLOSED", body=plan),
                self.issue(2, ["status:complete", "type:spike"], state="CLOSED"),
                self.issue(3, ["status:in-dev"])]
        line = f"x\nMissed sprint: [{self.TITLE}](https://e/1)\n"
        other = "x\nMissed sprint: [Sprint other](https://e/2)\n"
        flagged = [self.issue(4, ["missed-sprint"], body=line),
                   self.issue(5, ["missed-sprint"], body=other)]
        legacy = [self.issue(6, [f"missed:{self.TITLE}"])]
        ms = milestones if milestones is not None else [
            {"number": 3, "title": self.TITLE, "created_at": "2026-10-01T00:00:00Z",
             "closed_at": closed_at}]
        return FakeRunner(replies([], milestones=ms, extra={
            "gh issue list --milestone": json.dumps(mine),
            "gh issue list --label missed-sprint": json.dumps(flagged),
            "gh issue list --label missed:": json.dumps(legacy)}))

    def test_numbers(self):
        got = sprint.sprint_metrics(cfg(), self.runner(), self.TITLE, 1234.5)
        self.assertEqual(got, {"duration_days": 3.5, "issues_worked": 5, "issues_completed": 2,
                               "issues_missed": 3, "plan_tasks_done": 2, "spikes": 1,
                               "tokens": 1234})

    def test_open_milestone_uses_now(self):
        got = sprint.sprint_metrics(cfg(), self.runner(closed_at=None), self.TITLE, 0)
        self.assertGreater(got["duration_days"], 3.5)

    def test_milestone_not_found(self):
        with self.assertRaises(sprint.SnapshotError):
            sprint.sprint_metrics(cfg(), self.runner(milestones=[]), self.TITLE, 0)

    def test_round_trip(self):
        metrics = {"duration_days": 3.5, "issues_worked": 5, "issues_completed": 2,
                   "issues_missed": 3, "plan_tasks_done": 2, "spikes": 1, "tokens": 99}
        text = "# Retro\n\n## Metrics\n" + sprint.format_metrics(metrics) + "\n\n## Next\nz\n"
        self.assertEqual(sprint.parse_metrics(text), metrics)
        self.assertEqual(len(sprint.format_metrics(metrics).splitlines()), 7)

    def test_parse_blank_and_missing(self):
        blank = "## Metrics\n" + "\n".join(f"{k}:" for k in sprint.METRIC_KEYS) + "\n"
        self.assertTrue(all(v is None for v in sprint.parse_metrics(blank).values()))
        with self.assertRaises(ValueError):
            sprint.parse_metrics("## Outcome\nx\n")
        with self.assertRaises(ValueError):
            sprint.parse_metrics("## Metrics\ntokens: 1\n")


class SprintMetricsForgejoTest(unittest.TestCase):
    TITLE = SprintMetricsTest.TITLE

    def item(self, number, labels=(), state="open", body="x", milestone=None):
        return {"number": number, "title": f"I{number}", "state": state, "body": body,
                "labels": [{"name": n} for n in labels], "milestone": milestone}

    def transport(self):
        from tests.fakes import FakeTransport
        ms = {"id": 3, "title": self.TITLE}
        plan = "## Developer Plan\n\n- [x] Task 1: a\n- [x] Task 2: b\n- [ ] Task 3: c\n"
        line = f"x\nMissed sprint: [{self.TITLE}](https://e/1)\n"
        other = "x\nMissed sprint: [Sprint other](https://e/2)\n"
        issues = [self.item(1, state="closed", body=plan, milestone=ms),
                  self.item(2, ["status:complete", "type:spike"], state="closed", milestone=ms),
                  self.item(3, ["status:in-dev"], milestone=ms),
                  self.item(4, ["missed-sprint"], body=line),
                  self.item(5, ["missed-sprint"], body=other),
                  self.item(6, [f"missed:{self.TITLE}"]),
                  self.item(7)]
        return FakeTransport({
            "GET /api/v1/repos/o/r/milestones": (200, [
                {"id": 3, "title": self.TITLE, "created_at": "2026-10-01T00:00:00Z",
                 "closed_at": "2026-10-04T12:00:00Z"}]),
            "GET /api/v1/repos/o/r/issues": (200, issues),
            "GET /api/v1/repos/o/r": (200, {"name": "r", "owner": {"login": "o"},
                                            "full_name": "o/r", "default_branch": "main"})})

    def test_numbers(self):
        from unittest import mock
        from baton.forge.forgejo import Forgejo
        backend = Forgejo("https://f.example", "o", "r", token="t", transport=self.transport())
        with mock.patch("baton.forge.for_repo", return_value=backend):
            got = sprint.sprint_metrics(cfg(), FakeRunner({}), self.TITLE, 1234.5)
        self.assertEqual(got, {"duration_days": 3.5, "issues_worked": 5, "issues_completed": 2,
                               "issues_missed": 3, "plan_tasks_done": 2, "spikes": 1,
                               "tokens": 1234})


class SprintMetricsCommandTest(unittest.TestCase):
    def call(self, args, runner=None):
        import io
        from contextlib import redirect_stderr, redirect_stdout
        from unittest import mock
        from baton import cli
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "_require_config", return_value=cfg()), \
                mock.patch.object(cli.run, "run", runner or SprintMetricsTest().runner()), \
                mock.patch.object(cli.usage, "report", return_value={"rows": [{"weighted": 7.9}]}), \
                redirect_stdout(out), redirect_stderr(err):
            code = cli.cmd_sprint_metrics(args)
        return code, out.getvalue(), err.getvalue()

    def test_usage_without_milestone(self):
        code, _, err = self.call([])
        self.assertEqual(code, 64)
        self.assertIn("usage: baton sprint-metrics", err)

    def test_prints_seven_lines(self):
        code, out, _ = self.call([SprintMetricsTest.TITLE, "--since", "2026-10-01T00:00:00Z"])
        self.assertEqual(code, 0)
        self.assertEqual(sprint.parse_metrics("## Metrics\n" + out)["tokens"], 7)
        self.assertEqual(len(out.strip().splitlines()), 7)

    def test_unknown_milestone_exits_1(self):
        code, _, err = self.call(["nope"], SprintMetricsTest().runner(milestones=[]))
        self.assertEqual(code, 1)
        self.assertIn("milestone not found", err)


def _retro_text(days, done, tasks, tokens="1000", spikes="0"):
    return (f"# Sprint\n\n## Metrics\n\nduration_days: {days}\nissues_worked: {done}\n"
            f"issues_completed: {done}\nissues_missed: 0\nplan_tasks_done: {tasks}\nspikes: {spikes}\n"
            f"tokens: {tokens}\n\n## Other\nx\n")


class CapacityTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        (self.root / "docs" / "retros").mkdir(parents=True)

    def put(self, name, text):
        (self.root / "docs" / "retros" / name).write_text(text, encoding="utf-8")

    def recent(self, **kw):
        return sprint.recent_metrics(self.root, "docs", **kw)

    def test_three_usable_retros_pool(self):
        self.put("Sprint 2026-01-01-1.md", _retro_text(5, 4, 10))
        self.put("Sprint 2026-01-02-1.md", _retro_text(5, 6, 14))
        self.put("Sprint 2026-01-03-1.md", _retro_text(10, 10, 16))
        result = sprint.capacity(self.recent(), 10)
        self.assertEqual(result["retros"], 3)
        self.assertEqual(result["issues_per_day"], 1.0)
        self.assertEqual(result["tasks_per_day"], 2.0)
        self.assertEqual(result["average_issues"], 10.0)
        self.assertEqual(result["average_tasks"], 20.0)
        self.assertEqual((result["buffer"], result["issues"], result["tasks"]), (0.8, 8, 16))
        self.assertEqual(result["tokens_per_day"], 150)

    def test_skips_unusable(self):
        self.put("Sprint 2026-01-01-1.md", "# no metrics\n")
        self.put("Sprint 2026-01-02-1.md", _retro_text(5, "", 3))
        self.put("Sprint 2026-01-03-1.md", _retro_text(5, 5, 5))
        self.assertEqual(len(self.recent()), 1)

    def test_only_newest_three(self):
        for i in range(1, 6):
            self.put(f"Sprint 2026-01-0{i}-1.md", _retro_text(5, i, i))
        self.assertEqual([m["issues_completed"] for m in self.recent()], [5, 4, 3])

    def test_no_retros(self):
        self.assertEqual(sprint.capacity([], 7), {"retros": 0, "days": 7, "note": "no past retros"})
        self.assertEqual(sprint.recent_metrics(self.root, "missing"), [])

    def test_spikes_leave_throughput(self):
        self.put("Sprint 2026-01-01-1.md", _retro_text(7, 6, 6, spikes=2))
        self.put("Sprint 2026-01-02-1.md", _retro_text(7, 6, 6, spikes=2))
        result = sprint.capacity(self.recent(), 7)
        self.assertEqual(result["issues_per_day"], 0.57)
        self.assertEqual(result["tasks_per_day"], 0.86)

    def test_blank_spikes_count_all_issues(self):
        self.put("Sprint 2026-01-01-1.md", _retro_text(7, 7, 7, spikes=""))
        self.assertEqual(sprint.capacity(self.recent(), 7)["issues_per_day"], 1.0)

    def test_spikes_above_completed_count_zero(self):
        self.put("Sprint 2026-01-01-1.md", _retro_text(7, 2, 2, spikes=5))
        self.assertEqual(sprint.capacity(self.recent(), 7)["issues_per_day"], 0.0)

    def test_low_throughput_proposes_one(self):
        self.put("Sprint 2026-01-01-1.md", _retro_text(30, 1, 1))
        result = sprint.capacity(self.recent(), 7)
        self.assertEqual((result["issues"], result["tasks"]), (1, 1))


class SprintCapacityCommandTest(unittest.TestCase):
    def call(self, args, retros=()):
        import io
        import tempfile
        from contextlib import redirect_stderr, redirect_stdout
        from types import SimpleNamespace
        from unittest import mock
        from baton import cli
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "docs" / "retros").mkdir(parents=True)
            for name, text in retros:
                (root / "docs" / "retros" / name).write_text(text, encoding="utf-8")
            fake = SimpleNamespace(root=root, data={"docs": {"dir": "docs"}})
            with mock.patch.object(cli, "_require_config", return_value=fake), \
                    redirect_stdout(out), redirect_stderr(err):
                code = cli.main(["sprint-capacity"] + args)
        return code, out.getvalue(), err.getvalue()

    def test_usage_cases_exit_64(self):
        for args in ([], ["0"], ["abc"], ["-3"], ["5", "--retros", "0"],
                     ["5", "--retros", "x"], ["5", "--retros"]):
            code, _, err = self.call(args)
            self.assertEqual(code, 64, args)
            self.assertIn("usage: baton sprint-capacity", err)

    def test_prints_json(self):
        code, out, _ = self.call(["10"], [("Sprint 2026-01-01-1.md", _retro_text(10, 10, 20))])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual((data["retros"], data["issues"], data["tasks"]), (1, 8, 16))

    def test_no_retros(self):
        code, out, _ = self.call(["10"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["note"], "no past retros")


class InFlightTest(unittest.TestCase):
    NOW = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)
    PLAN = ("## Developer Plan\n\nWritten against: " + "a" * 40 + "\n\n"
            "- [x] Task 1: a\n- [ ] Task 2: b\n")
    HEAD = "d" * 40

    def stamp(self, minutes_old):
        when = self.NOW.timestamp() - minutes_old * 60
        return datetime.fromtimestamp(when, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def record(self, minutes_old, kind="In flight", run_id="abcd1234"):
        body = (f"<!-- baton:developer:status -->\n**Baton developer: status**\n\n"
                f"{kind}: task 2 (run {run_id})")
        return {"author": {"login": OWNER}, "body": body, "createdAt": self.stamp(minutes_old),
                "url": "https://example.com/c/1"}

    def snap(self, status, comments, pr_age=None, push_age=None, activity=None):
        item = issue(7, status, "deliverable", comments=comments)
        item["body"] += self.PLAN
        prs, extra = [], {}
        if pr_age is not None:
            prs = [{"number": 70, "headRefName": "issue-7-x", "headRefOid": self.HEAD,
                    "isDraft": True, "mergeable": "MERGEABLE", "statusCheckRollup": [],
                    "closingIssuesReferences": [{"number": 7}], "comments": []}]
            extra[f"gh api repos/octo/proj/commits/{self.HEAD}"] = commit_reply(
                self.stamp(pr_age), self.HEAD)
            if push_age is not None:
                activity = [{"activity_type": "branch_deletion", "timestamp": self.stamp(1)},
                            {"activity_type": "push", "timestamp": self.stamp(push_age)}]
            if activity is not None:
                extra["gh api repos/octo/proj/activity?ref=refs/heads/issue-7-x"] = \
                    json.dumps(activity)
        runner = FakeRunner(replies([item], prs=prs, extra=extra))
        return sprint.snapshot(cfg(), runner, now=self.NOW)

    def test_fresh_record_is_reported(self):
        found = self.snap("in-dev", [self.record(10)])
        flight = found["progress"]["7"]["in_flight"]
        self.assertEqual((flight["task"], flight["run"], flight["stale"]), ("2", "abcd1234", False))
        self.assertEqual([(e["number"], e["task"], e["stale"]) for e in found["in_flight"]],
                         [(7, "2", False)])

    def test_old_record_without_pull_request_is_stale(self):
        found = self.snap("in-dev", [self.record(180)])
        self.assertTrue(found["progress"]["7"]["in_flight"]["stale"])
        self.assertTrue(found["in_flight"][0]["stale"])

    def test_recent_push_keeps_old_record_fresh(self):
        found = self.snap("in-dev", [self.record(180)], pr_age=180, push_age=5)
        self.assertFalse(found["progress"]["7"]["in_flight"]["stale"])

    def test_future_committer_date_with_old_push_is_stale(self):
        found = self.snap("in-dev", [self.record(180)], pr_age=-24 * 60, push_age=180)
        self.assertTrue(found["progress"]["7"]["in_flight"]["stale"])

    def test_no_push_activity_is_stale(self):
        found = self.snap("in-dev", [self.record(180)], pr_age=5, activity=[])
        self.assertTrue(found["progress"]["7"]["in_flight"]["stale"])

    def test_future_committer_date_does_not_keep_old_record_fresh(self):
        found = self.snap("in-dev", [self.record(180)], pr_age=-24 * 60)
        self.assertTrue(found["progress"]["7"]["in_flight"]["stale"])

    def test_past_committer_date_does_not_make_fresh_record_stale(self):
        found = self.snap("in-dev", [self.record(10)], pr_age=7 * 24 * 60)
        self.assertFalse(found["progress"]["7"]["in_flight"]["stale"])

    def test_released_record_is_none(self):
        found = self.snap("in-dev", [self.record(30), self.record(5, "Released")])
        self.assertIsNone(found["progress"]["7"]["in_flight"])
        self.assertEqual(found["in_flight"], [])

    def test_ready_issue_with_fresh_record_is_held(self):
        record = self.record(10)
        found = self.snap("ready", [record])
        self.assertEqual(found["held"], [{"number": 7, "reason":
                                          f"task 2 in flight since {record['createdAt']}"}])
        self.assertEqual(found["dispatchable"], [])

    def test_ready_issue_with_stale_record_is_dispatchable(self):
        found = self.snap("ready", [self.record(180)])
        self.assertEqual(found["dispatchable"], [7])


class BumpConflictTest(unittest.TestCase):
    def _snap(self, specs, milestones=None):
        items = []
        for number, status, bumps, state in specs:
            item = issue(number, status, "deliverable", state=state)
            item["body"] += ("## Developer Plan\nWritten against: " + "c" * 40
                             + "\n\n- [ ] Task 1: A\n  <details>\n\n  - Files: `lib/keep.py`\n"
                             + (f"  - Bumps: {bumps}\n" if bumps else "") + "\n  </details>\n")
            items.append(item)
        extra = {"git ls-tree": "lib/keep.py\n", "git rev-list": "0\n"}
        return sprint.snapshot(cfg(), FakeRunner(replies(items, milestones=milestones, extra=extra)))

    def test_two_open_issues_bumping_one_name_conflict(self):
        result = self._snap([(7, "in-dev", "`schema`", "OPEN"), (8, "ready", "`schema`", "OPEN")])
        self.assertEqual(result["bump_conflicts"], [{"name": "schema", "issues": [7, 8]}])
        self.assertEqual(result["progress"]["7"]["bumps"], ["schema"])

    def test_closed_issue_does_not_conflict(self):
        result = self._snap([(7, "in-dev", "`schema`", "OPEN"), (8, "ready", "`schema`", "CLOSED")])
        self.assertEqual(result["bump_conflicts"], [])

    def test_different_names_do_not_conflict(self):
        result = self._snap([(7, "in-dev", "`schema`", "OPEN"), (8, "ready", "`format`", "OPEN")])
        self.assertEqual(result["bump_conflicts"], [])
        self.assertEqual(result["progress"]["8"]["bumps"], ["format"])

    def test_no_open_milestone_has_empty_list(self):
        self.assertEqual(self._snap([], milestones=[])["bump_conflicts"], [])


class PlanPathFormsTest(unittest.TestCase):
    """Globs, anchors, task-created files, short paths and spike refs in a plan (#346)."""

    def _snap(self, plan, tracked="lib/keep.py\n", extra=None):
        item = issue(7, "ready", "deliverable")
        item["body"] += "## Plan\nWritten against: " + "c" * 40 + "\n\n" + plan + "\n"
        data = {"git ls-tree": tracked, "git rev-list": "0\n"}
        data.update(extra or {})
        runner = FakeRunner(replies([item], extra=data))
        return sprint.snapshot(cfg(), runner), runner

    def _missing(self, result):
        return result["progress"]["7"]["stale"]["missing_paths"]

    def test_glob_matching_a_file_is_present(self):
        result, _ = self._snap("- [ ] **1. A**\n  - Files: `lib/*.py`, `src/*/gen*.rs`, `src/*.rs`",
                               tracked="lib/keep.py\nsrc/a/gen_x.rs\n")
        self.assertEqual(self._missing(result), ["src/*.rs"])

    def test_anchor_on_a_present_or_created_file_is_present(self):
        result, _ = self._snap("- [ ] **1. A**\n  - Files: `docs/new.md` (new), `lib/keep.py#top`\n"
                               "- [ ] **2. B**\n  - Uses: `docs/new.md#usage`, `docs/gone.md#x`")
        self.assertEqual(self._missing(result), ["docs/gone.md"])

    def test_short_path_with_one_match_is_present(self):
        result, _ = self._snap("- [ ] **1. A**\n  - Files: `detect/tests.rs`, `src/x.rs`, `gone/y.rs`",
                               tracked="crates/t/src/ocr/detect/tests.rs\na/src/x.rs\nb/src/x.rs\n")
        stale = result["progress"]["7"]["stale"]
        self.assertEqual(stale["missing_paths"], ["gone/y.rs", "src/x.rs"])
        self.assertEqual(stale["ambiguous_paths"], {"src/x.rs": ["a/src/x.rs", "b/src/x.rs"]})

    def test_spike_ref_path_is_checked_on_the_ref(self):
        result, runner = self._snap(
            "- [ ] **1. A**\n  - Uses: `refs/spikes/304:spike/policy.py`, "
            "`refs/spikes/304:spike/gone.py`",
            tracked="lib/keep.py\nspike/gone.py\n",
            extra={"git ls-tree -r --name-only FETCH_HEAD": "spike/policy.py\n"})
        self.assertEqual(self._missing(result), ["refs/spikes/304:spike/gone.py"])
        self.assertIn("git fetch --quiet origin refs/spikes/304", runner.lines())

    def test_really_missing_paths_are_still_held(self):
        result, _ = self._snap("- [ ] **1. A**\n  - Files: `lib/gone.py`, `src/*.rs`",
                               tracked="lib/keep.py\n")
        self.assertEqual(result["held"],
                         [{"number": 7, "reason": "plan names 2 missing paths; re-refine"}])
