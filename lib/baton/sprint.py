"""One read of the forge that tells the orchestrator where the sprint stands.

The orchestrator keeps no memory between passes (design spec, section 6);
`snapshot` rebuilds everything it needs from the milestone, labels, pull
requests, comments and the default branch's checks.
"""
import collections
import fnmatch
import json
import math
import os
import pathlib
import re
import time
from datetime import datetime, timezone

from . import checklist, comment, config, forge, identity, inflight, issue as issue_fields, merge, review
from .run import RunError

_FAILED = {"failure", "timed_out", "startup_failure", "action_required"}
_ORDER = re.compile(r"^\s*Order:(.*)$", re.M | re.I)
_PARALLEL = re.compile(r"^\s*Parallel:\s*(\d+)\s*$", re.M | re.I)
PUSH_RUN_GRACE_SECONDS = 300
STALE_MISSING_PATHS = 2  # hold a ready issue whose plan names at least this many missing paths
BEHIND_LIMIT = 15  # default-branch commits behind that count as far behind
_ON_LINE = re.compile(r"""^["']?on["']?\s*:(.*)$""")
_PUSH_WORD = re.compile(r"(?<![\w-])push(?![\w-])")
ISSUE_FIELDS = "number,title,state,labels,body,author,comments,assignees"
PR_FIELDS = ("number,headRefName,headRefOid,isDraft,mergeable,closingIssuesReferences,"
             "statusCheckRollup,comments,reviewRequests")


class SnapshotError(Exception):
    """Forge data could not be read; the snapshot must not look valid."""


def _load(text, what):
    """Check a forge read that must answer with a JSON list; never turn a bad reply into []."""
    if not (text or "").strip():
        raise SnapshotError(f"could not read {what}: empty reply")
    try:
        data = json.loads(text)
    except ValueError as error:
        raise SnapshotError(f"could not read {what}: invalid JSON ({error})") from error
    if not isinstance(data, list):
        raise SnapshotError(f"could not read {what}: expected a list")
    return data


def branch_state(runs):
    """green, red, pending or none, judged on the newest commit's workflow runs."""
    if not runs:
        return "none"
    latest = [run for run in runs if run.get("headSha") == runs[0].get("headSha")]
    if any((run.get("conclusion") or "").lower() in _FAILED for run in latest):
        return "red"
    if any((run.get("status") or "").lower() != "completed" for run in latest):
        return "pending"
    return "green"


def triggers_on_push(workflow_text):
    """True when a workflow file's `on:` section mentions push (inline, list or block form)."""
    lines = (workflow_text or "").splitlines()
    for index, line in enumerate(lines):
        found = _ON_LINE.match(line)
        if not found:
            continue
        inline = found.group(1).split("#", 1)[0].strip()
        if inline:
            return bool(_PUSH_WORD.search(inline))
        block = []
        for follow in lines[index + 1:]:
            content = follow.split("#", 1)[0].rstrip()
            if not content.strip():
                continue
            if not follow[0].isspace() and not content.lstrip().startswith("-"):
                break
            block.append(content)
        if not block:
            return False
        level = min(len(item) - len(item.lstrip()) for item in block)
        for item in block:
            if len(item) - len(item.lstrip()) != level:
                continue
            key = item.strip().lstrip("-").strip()
            if re.match(r"^[\"']?push[\"']?\s*(:|$)", key):
                return True
        return False
    return False


def push_workflow_exists(runner, owner, repo, sha):
    """True when a workflow file at this commit triggers on push; a missing directory means no."""
    try:
        entries = _load(forge.for_repo(runner=runner).workflow_entries_text(owner, repo, sha),
                        "workflow files")
    except RunError as error:
        if "404" in str(error) or "Not Found" in str(error):
            return False
        raise
    for entry in entries:
        name = entry.get("name", "") if isinstance(entry, dict) else ""
        if not name.endswith((".yml", ".yaml")):
            continue
        text = forge.for_repo(runner=runner).workflow_file_text(owner, repo, name, sha)
        if triggers_on_push(text):
            return True
    return False


def _commit_age(committed, now):
    when = datetime.fromisoformat(committed.replace("Z", "+00:00"))
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return ((now or datetime.now(timezone.utc)) - when).total_seconds()


def actions_enabled(runner, owner, repo):
    """False only when the forge says Actions is disabled; an unreadable reply counts as enabled."""
    try:
        text = forge.for_repo(runner=runner).actions_permissions_text(owner, repo)
    except RunError as error:
        if "404" in str(error) or "Not Found" in str(error):
            return True
        raise
    try:
        data = json.loads(text) if (text or "").strip() else {}
    except ValueError:
        return True
    return not (isinstance(data, dict) and data.get("enabled") is False)


def default_branch_status(runner, owner, repo, branch, now=None):
    """(state, grace_left_seconds) for the default branch's head commit, push runs only.

    state is green, red, pending or none; grace_left is an integer only while pending means
    "no run yet, inside the grace period", otherwise None."""
    try:
        head = forge.for_repo(runner=runner).branch_head(owner, repo, branch)
        sha = head["sha"]
        committed = head["commit"]["committer"]["date"]
    except (ValueError, KeyError, TypeError) as error:
        raise SnapshotError(f"could not read the head commit of {branch}: {error}") from error
    runs = _load(forge.for_repo(runner=runner).run_list_text(
        branch, sha, "push", 20, "status,conclusion,headSha,workflowName"), "workflow runs")
    if runs:
        return branch_state(runs), None
    try:
        age = _commit_age(committed, now)
    except ValueError as error:
        raise SnapshotError(f"could not read the head commit date: {error}") from error
    if age < PUSH_RUN_GRACE_SECONDS:
        # GitLab has no Actions permission or workflow file to read: wait out the grace period
        if (getattr(forge.for_repo(runner=runner), "kind", None) == "gitlab"
                or (actions_enabled(runner, owner, repo)
                    and push_workflow_exists(runner, owner, repo, sha))):
            return "pending", max(1, int(PUSH_RUN_GRACE_SECONDS - age))
    return "none", None


def default_branch_state(runner, owner, repo, branch, now=None):
    """green, red, pending or none for the default branch's head commit, push runs only."""
    return default_branch_status(runner, owner, repo, branch, now)[0]


def _pr_ci(pr, cfg, runner=None):
    if not pr.get("statusCheckRollup"):
        return "none" if cfg.data["merge"]["allow_no_ci"] else "pending"
    problems = merge._check_ci(pr, cfg, runner)
    if any("not finished" in problem or "every check was skipped" in problem
           for problem in problems):
        return "pending"
    if problems and all(problem.endswith(" concluded CANCELLED") for problem in problems):
        return "cancelled"
    return "red" if problems else "green"


PR_STATE_FIELDS = "number,isDraft,statusCheckRollup,headRefOid,comments"  # headRefOid lets _settle settle lagging runs


def _pr_verify(pr, cfg, runner, owner, reviewers=()):
    """The verification state recorded by the latest review of the pull request's head."""
    if not cfg.data["verify"]["command"] or not cfg.data["review"]["required"]:
        return "none"
    if owner is None:
        owner = forge.for_repo(runner=runner).repo_view("owner")["owner"]["login"]
    return review.verify_state(cfg, pr.get("comments"), list(cfg.maintainers(owner)) + sorted(reviewers),
                              pr.get("headRefOid"))


def pr_state(pr, cfg, runner=None, owner=None, reviewers=()):
    """The draft, CI and verify state of one pull request, as sprint-status reads them."""
    return {"draft": bool(pr["isDraft"]), "ci": _pr_ci(pr, cfg, runner),
            "problems": merge._check_ci(pr, cfg, runner),
            "verify": _pr_verify(pr, cfg, runner, owner, reviewers)}


def _pick_sprint(milestones, wanted):
    sprints = sorted((m for m in milestones if m["title"].startswith("Sprint")),
                     key=lambda m: m["number"])
    if wanted:
        named = [m for m in milestones if m["title"] == wanted]
        return (named[0] if named else None), [m["title"] for m in sprints]
    return (sprints[0] if sprints else None), [m["title"] for m in sprints]


def _blocker_open(number, by_number, runner):
    if number in by_number:
        return by_number[number]["state"] == "OPEN"
    try:
        return forge.for_repo(runner=runner).issue_view(number, "state")["state"] == "OPEN"
    except (ValueError, KeyError):
        return True


def _next_task_url(owner, name, link, text, found):
    """Link to the next open task's box in a plan kept on a ref, else None."""
    if not link or link.get("kind") != "ref" or not found or not found["next"]:
        return None
    line = checklist.task_line(text, found["next"])
    if line is None:
        return None
    return (f"https://github.com/{owner}/{name}/blob/{link['ref']}/{link['path']}"
            f"?plain=1#L{line}")


def spikes_first(entries, spike_flags, cap):
    """Put the first `cap` spikes of `entries` ahead of the others; list the spikes left out."""
    spikes = [n for n in entries if spike_flags.get(n)]
    return {"order": spikes[:cap] + [n for n in entries if not spike_flags.get(n)],
            "spikes": spikes[:cap], "left_out": spikes[cap:], "cap": cap}


def _review_requested(pr, runner, machine, maintainers, bots, latest_at):
    """True when a maintainer's open review request for `machine` is newer than the latest review."""
    if not issue_fields.has_login({"login": machine},
                                  [r.get("login") for r in pr.get("reviewRequests") or []]):
        return False
    asked = issue_fields.review_request(
        issue_fields.timeline(runner, pr["number"]) or [], machine)
    if not issue_fields._assignment_counts(asked, maintainers, bots):
        return False
    return not latest_at or (asked.get("at") or "") > latest_at


def snapshot(cfg, runner, milestone=None, bots=(), reviewers=(), machine=None, now=None):
    now = now or datetime.now(timezone.utc)
    backend = forge.for_repo(runner=runner)
    repo = backend.repo_view("owner,name,defaultBranchRef")
    owner, branch = repo["owner"]["login"], repo["defaultBranchRef"]["name"]
    maintainers = cfg.maintainers(owner)
    trusted = list(maintainers) + sorted(reviewers)
    milestones = _load(backend.milestones_text(owner, repo["name"], "open"), "milestones")
    chosen, open_sprints = _pick_sprint(milestones, milestone)
    state, grace_left = default_branch_status(runner, owner, repo["name"], branch)
    result = {
        "sprint": None, "open_sprints": open_sprints,
        "default_branch": {"name": branch, "state": state, "grace_ends_in_seconds": grace_left},
        "repair_issue": None, "parallel": 0, "free_slots": 0, "in_dev": [], "in_review": [],
        "verification": [], "re_refine": [], "answered": [], "waiting_on_maintainer": [],
        "dispatchable": [], "held": [], "blockers_outside": [], "finished": False, "issues": [], "progress": {},
        "waiting_links": {}, "in_flight": [], "bump_conflicts": [],
    }
    if chosen is None:
        return result
    result["sprint"] = {"number": chosen["number"], "title": chosen["title"],
                        "description": chosen.get("description") or "", "due": chosen.get("due_on")}

    issues = _load(backend.issue_list_text(ISSUE_FIELDS, "all", 300, milestone=chosen["title"]),
                   "issues")
    prs = _load(backend.pr_list_text(PR_FIELDS, "open", 200), "pull requests")
    for item in issues:
        item["comments"] = identity.mark_authors(runner, item["number"], item.get("comments"))
    for item in prs:
        item["comments"] = review.pr_comments(runner, item["number"], item.get("comments"))
    pr_for = {ref["number"]: pr for pr in prs for ref in pr.get("closingIssuesReferences") or []}
    by_number = {item["number"]: item for item in issues}
    status_of = {cfg.label(name): name for name in config.STATUSES}
    repair_label = cfg.label("broken-default-branch")
    order = [int(n) for line in _ORDER.findall(result["sprint"]["description"])
             for n in re.findall(r"#(\d+)", line)]
    parallel = _PARALLEL.search(result["sprint"]["description"])
    result["parallel"] = (int(parallel.group(1)) if parallel
                          else cfg.data["developer"]["max_parallel"])

    ready, waiting = [], set()
    plan_cache = {}
    tracked = []  # the default branch's (files, reason it could not be listed), fetched once and only when a plan needs them

    def default_branch_files():
        if not tracked:
            try:
                files = tracked_paths(runner, branch)
                reason = None if files else "the default branch listing is empty"
            except RunError as err:
                files, reason = set(), f"listing the default branch failed: {err}"
            tracked.append((files, reason))
        return tracked[0]

    def blocker_created(item):
        """Paths that the plans of this issue's open blockers, and of their open blockers in
        turn, mark (new."""
        created, seen = set(), {item["number"]}
        todo = list(issue_fields.blocked_by(item.get("body")))
        while todo:
            blocker = todo.pop(0)
            if blocker in seen:
                continue
            seen.add(blocker)
            if not _blocker_open(blocker, by_number, runner):
                continue
            try:
                if blocker in by_number:
                    body = by_number[blocker].get("body")
                else:
                    body = backend.issue_view(blocker, "body")["body"]
                todo.extend(issue_fields.blocked_by(body))
                text, _ = checklist.plan_source(runner, body or "", plan_cache,
                                                cfg.data["docs"]["dir"])
                created |= checklist.created_paths(text)
            except (ValueError, KeyError, TypeError, RunError, checklist.TaskError):
                continue
        return created

    ref_cache = {}

    def staleness(text, found, item):
        if not found or not found["tasks"]:
            return None
        files, skipped = default_branch_files()
        named = checklist.named_paths(text)
        base = found.get("written_against")
        ambiguous = None
        if skipped:
            missing = None
        else:
            created = blocker_created(item) if named else set()
            basenames = collections.Counter(f.rsplit("/", 1)[-1] for f in files)

            def ending(path, names):
                return sorted(f for f in names if f == path or f.endswith("/" + path))

            def present(path):
                ref = _REF_TOKEN.match(path)
                if ref:
                    if ref.group(1) not in ref_cache:
                        ref_cache[ref.group(1)] = ref_paths(runner, ref.group(1))
                    return ref.group(2) in ref_cache[ref.group(1)]
                if path in files or path in created:
                    return True
                if any(c in path for c in "*?["):
                    return glob_matches(path, files | created)
                if path.endswith("/"):
                    return any(f.startswith(path) for f in files | created)
                if "/" in path:
                    return len(ending(path, files)) == 1 or bool(ending(path, created))
                return basenames[path] == 1 or any(f.endswith("/" + path) for f in created)
            missing = [p for p in named if not present(p)]
            ambiguous = {}
            for p in missing:
                if _REF_TOKEN.match(p) or any(c in p for c in "*?[") or p.endswith("/") or p in created:
                    continue
                hits = ending(p, files)
                if len(hits) > 1:
                    ambiguous[p] = hits
        return {"missing_paths": missing,
                "ambiguous_paths": ambiguous,
                "path_check_skipped": skipped,
                "plan_behind": commits_behind(runner, base, branch) if base else None}

    def behind_default(pr):
        """Default-branch commits missing from the pull request's branch, or None."""
        if not pr or not pr.get("headRefName"):
            return None
        return branch_behind(runner, branch, pr["headRefName"])

    def in_flight(item, found, pr):
        """The issue's open in-flight record with its `stale` flag, or None."""
        record = inflight.current(item.get("comments"), (found or {}).get("tasks"),
                                  list(maintainers) + sorted(bots))
        if record is None:
            return None
        limit = cfg.data["developer"]["in_flight_minutes"]
        try:
            stale = inflight.is_stale(record, None, now, limit)
            if stale and pr and pr.get("headRefName"):
                try:
                    pushed = backend.last_push(owner, repo["name"], pr["headRefName"])
                except (RunError, ValueError, KeyError, TypeError):
                    pushed = None
                stale = inflight.is_stale(record, pushed, now, limit)
        except (ValueError, AttributeError):
            stale = True
        return {**record, "stale": stale}

    assignments = {}
    for item in sorted(issues, key=lambda entry: entry["number"]):
        number = item["number"]
        labels = {label["name"] for label in item.get("labels") or []}
        status = next((status_of[name] for name in labels if name in status_of), None)
        tier = ("deliverable" if cfg.label("deliverable") in labels
                else "stretch" if cfg.label("stretch") in labels else None)
        files = issue_fields.expected_files(item.get("body"))
        repair = repair_label in labels
        entry = {"number": number, "title": item["title"], "status": status,
                 "tier": tier, "state": item["state"], "repair": repair}
        if machine:
            assigned = None
            if item["state"] == "OPEN" and issue_fields.has_login(
                    {"login": machine}, [a.get("login") for a in item.get("assignees") or []]):
                assigned = issue_fields.assignment(
                    issue_fields.timeline(runner, number) or [], machine)
            assignments[number] = assigned
            entry["assigned_to_baton"] = bool(
                assigned and issue_fields._assignment_counts(assigned, maintainers, bots))
        result["issues"].append(entry)
        if repair and item["state"] == "OPEN":
            result["repair_issue"] = number
        if cfg.label("needs-maintainer") in labels and status != "status:complete":
            waiting.add(number)
        if status in ("status:ready", "status:in-dev", "status:blocked", "status:in-review") \
                and item["state"] == "OPEN":
            pr = pr_for.get(number)
            try:
                text, link = checklist.plan_source(runner, item.get("body") or "", plan_cache,
                                                  cfg.data["docs"]["dir"])
            except checklist.TaskError:
                text, link = "", None
            found = checklist.plan(text)
            fixes = review.review_tasks(pr, trusted) if pr else None
            spike = cfg.label("type:spike") in labels
            behind = behind_default(pr) if status in ("status:in-dev", "status:in-review") else None
            flight = in_flight(item, found, pr)
            if flight:
                result["in_flight"].append({"number": number, "task": flight["task"],
                                            "since": flight["since"], "stale": flight["stale"],
                                            "url": flight["url"]})
            result["progress"][str(number)] = {
                "pr": pr["number"] if pr else None,
                "spike": spike,
                "unplanned": not spike and not (found and found["tasks"]),
                "plan": checklist.progress(found["tasks"]) if found else None,
                "next_task_url": _next_task_url(owner, repo["name"], link, text, found),
                "review": ({key: fixes[key] for key in ("round", "done", "total", "next")}
                           if fixes and fixes["total"] else None),
                "review_without_tasks": bool(fixes and fixes["review"] and not fixes["total"]),
                "stale": staleness(text, found, item),
                "branch_behind": behind,
                "merge_first": behind is not None and behind >= BEHIND_LIMIT,
                "in_flight": flight,
                "bumps": checklist.bumps(text),
            }
        if status == "status:in-dev":
            result["in_dev"].append(number)
        elif status == "status:in-review":
            pr = pr_for.get(number)
            latest_at = None
            if pr and cfg.data["review"]["required"]:
                found = review.current(pr, trusted, cfg, runner, branch,
                                       list(maintainers) + sorted(bots))
                review_state, rounds = found["state"], found["rounds"]
                latest_at = (found.get("review") or {}).get("at")
            else:
                review_state, rounds = "not-required", 0
            entry = {
                "number": number, "pr": pr["number"] if pr else None,
                "draft": pr["isDraft"] if pr else None,
                "ci": _pr_ci(pr, cfg, runner) if pr else "none",
                "mergeable": pr["mergeable"] if pr else None,
                "review": review_state, "rounds": rounds,
                "verify": _pr_verify(pr, cfg, runner, owner, reviewers) if pr else "none"}
            if machine:
                entry["review_requested"] = bool(
                    pr and cfg.data["review"]["required"]
                    and _review_requested(pr, runner, machine, maintainers, bots, latest_at))
            result["in_review"].append(entry)
        elif status == "status:verification":
            result["verification"].append(number)
        elif status == "status:refinement" and item["state"] == "OPEN":
            pr = pr_for.get(number)
            if pr and cfg.label("needs-maintainer") not in labels:
                result["re_refine"].append({"number": number, "pr": pr["number"],
                                            "draft": pr["isDraft"]})
        elif status == "status:blocked":
            pending = comment.pending_answers(item, maintainers, bots)
            if pending["answers"]:
                result["answered"].append({"number": number, **pending})
            else:
                waiting.add(number)
        elif status == "status:ready" and item["state"] == "OPEN":
            ready.append((item, tier, files, repair))

    bumped = {}
    for key, entry in result["progress"].items():
        for name in entry["bumps"]:
            bumped.setdefault(name, []).append(int(key))
    result["bump_conflicts"] = [{"name": name, "issues": sorted(numbers)}
                                for name, numbers in sorted(bumped.items()) if len(numbers) > 1]

    def rank(entry):
        item, tier, _, repair = entry
        number = item["number"]
        spike = cfg.label("type:spike") in {label["name"] for label in item.get("labels") or []}
        return (0 if repair else 1, 0 if spike else 1, {"deliverable": 0, "stretch": 1}.get(tier, 2),
                order.index(number) if number in order else len(order), number)

    def missing_count(number):
        stale = (result["progress"].get(str(number)) or {}).get("stale")
        return len(stale["missing_paths"] or []) if stale else 0

    red = result["default_branch"]["state"] == "red"
    slots = max(result["parallel"] - len(result["in_dev"]), 0)
    result["free_slots"] = slots
    for item, tier, files, repair in sorted(ready, key=rank):
        number = item["number"]
        open_blockers = [n for n in issue_fields.blocked_by(item.get("body"))
                         if _blocker_open(n, by_number, runner)]
        problem = None
        if issue_fields.is_outside(item, maintainers, bots):
            if "edits" not in item:
                item["edits"] = issue_fields.body_edits(runner, number)
            problem = issue_fields.approval_problem(item, maintainers, bots,
                                                      assigned=assignments.get(number))
        if problem is not None:
            reason = f"outside issue: {problem}"
        elif red and not repair:
            reason = "default branch is red; only the repair issue may proceed"
        elif missing_count(number) >= STALE_MISSING_PATHS:
            reason = f"plan names {missing_count(number)} missing paths; re-refine"
            ambiguous = (result["progress"][str(number)]["stale"].get("ambiguous_paths") or {})
            for name in sorted(ambiguous):
                reason += f"; {name} matches {', '.join(ambiguous[name])}"
        elif ((result["progress"].get(str(number)) or {}).get("in_flight") or {}).get("stale") is False:
            flight = result["progress"][str(number)]["in_flight"]
            reason = f"task {flight['task']} in flight since {flight['since']}"
        elif open_blockers:
            reason = "blocked by " + ", ".join(f"#{n}" for n in open_blockers)
        elif len(result["dispatchable"]) >= slots:
            reason = "no free developer slot"
        else:
            result["dispatchable"].append(number)
            continue
        result["held"].append({"number": number, "reason": reason})

    for item in sorted(issues, key=lambda entry: entry["number"]):
        labels = {label["name"] for label in item.get("labels") or []}
        if item["state"] != "OPEN" or cfg.label("status:complete") in labels:
            continue
        outside = [n for n in issue_fields.blocked_by(item.get("body"))
                   if n not in by_number and _blocker_open(n, by_number, runner)]
        if outside:
            result["blockers_outside"].append({"number": item["number"], "blockers": outside})

    result["waiting_on_maintainer"] = sorted(waiting)
    for number in result["waiting_on_maintainer"]:
        pending = comment.pending_answers(by_number[number], maintainers, bots)
        result["waiting_links"][str(number)] = (
            pending["question"] if pending["question"] and not pending["answers"] else None)
    result["finished"] = bool(issues) and all(
        entry["status"] == "status:complete" or entry["number"] in waiting
        for entry in result["issues"])
    return result


def lock_acquire(path, holder, ttl_hours):
    """Take the run lock. False when another run holds a lock younger than the limit."""
    path = str(path)
    for _ in range(2):
        try:
            handle = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(path) < ttl_hours * 3600:
                    return False
                os.unlink(path)
            except FileNotFoundError:
                pass
            continue
        with os.fdopen(handle, "w") as out:
            out.write(f"{holder}\n{time.strftime('%Y-%m-%dT%H:%M:%S%z')}\n")
        return True
    return False


def lock_release(path):
    try:
        os.unlink(str(path))
    except FileNotFoundError:
        pass


_REF_TOKEN = re.compile(r"^(refs/[^\s:]+):([^\s:]+)$")


def tracked_paths(runner, branch):
    """The files tracked on origin/<branch>, after fetching it."""
    runner(["git", "fetch", "--quiet", "origin", branch])
    out = runner(["git", "ls-tree", "-r", "--name-only", f"origin/{branch}"])
    return {line for line in (out or "").splitlines() if line}


def ref_paths(runner, ref):
    """The files on origin's <ref>, after fetching it; empty when git cannot say."""
    try:
        runner(["git", "fetch", "--quiet", "origin", ref])
        out = runner(["git", "ls-tree", "-r", "--name-only", "FETCH_HEAD"])
    except RunError:
        return set()
    return {line for line in (out or "").splitlines() if line}


def glob_matches(pattern, paths):
    """True when a path matches the glob, segment by segment (`*` never crosses a `/`)."""
    parts = pattern.split("/")
    return any(len(f.split("/")) == len(parts)
               and all(fnmatch.fnmatchcase(a, b) for a, b in zip(f.split("/"), parts))
               for f in paths)


def commits_behind(runner, base, branch):
    """How many commits origin/<branch> has that <base> does not; None when git cannot say."""
    try:
        return int(runner(["git", "rev-list", "--count", f"{base}..origin/{branch}"]).strip())
    except (RunError, ValueError):
        return None


def branch_behind(runner, default, branch):
    """Default-branch commits that origin/<branch> lacks; None when git cannot say."""
    try:
        runner(["git", "fetch", "--quiet", "origin", default])
        runner(["git", "fetch", "--quiet", "origin",
                f"+refs/heads/{branch}:refs/baton/branches/{branch}"])
    except RunError:
        return None
    return commits_behind(runner, f"refs/baton/branches/{branch}", default)


METRIC_KEYS = ("duration_days", "issues_worked", "issues_completed", "issues_missed",
               "plan_tasks_done", "spikes", "tokens")
_ISSUE_JSON = "number,title,state,labels,body"


def _names(issue):
    return {label["name"] for label in issue.get("labels", [])}


def _missed_line(body, title):
    return re.search(r"^Missed sprint: \[" + re.escape(title) + r"\]\(", body or "", re.M) is not None


def _parse_time(text):
    when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def sprint_metrics(cfg, runner, milestone, tokens):
    """The seven numbers a retro records for one sprint (see METRIC_KEYS)."""
    backend = forge.for_repo(runner=runner)
    repo = backend.repo_view("owner,name")
    found = [m for m in _load(backend.milestones_text(repo["owner"]["login"], repo["name"], "all"),
                              "milestones") if m.get("title") == milestone]
    if not found:
        raise SnapshotError(f"milestone not found: {milestone}")
    start = _parse_time(found[0]["created_at"])
    end = _parse_time(found[0]["closed_at"]) if found[0].get("closed_at") else datetime.now(timezone.utc)

    def listing(what, milestone=None, label=None):
        return _load(backend.issue_list_text(_ISSUE_JSON, "all", 300, milestone=milestone,
                                             label=label), what)

    worked = {i["number"]: i for i in listing("milestone issues", milestone=milestone)}
    for i in listing("missed-sprint issues", label=cfg.label("missed-sprint")):
        if _missed_line(i.get("body"), milestone):
            worked.setdefault(i["number"], i)
    for i in listing("legacy missed issues", label=f"missed:{milestone}"):
        worked.setdefault(i["number"], i)
    complete = cfg.label("status:complete")
    spike = cfg.label("type:spike")
    done = tasks = spikes = 0
    for i in worked.values():
        missed = _missed_line(i.get("body"), milestone) or f"missed:{milestone}" in _names(i)
        if not missed and (i.get("state", "").upper() == "CLOSED" or complete in _names(i)):
            done += 1
        found_plan = checklist.plan(i.get("body") or "")
        if found_plan:
            tasks += checklist.progress(found_plan["tasks"])["done"]
        spikes += spike in _names(i)
    return {"duration_days": round((end - start).total_seconds() / 86400, 1),
            "issues_worked": len(worked), "issues_completed": done,
            "issues_missed": len(worked) - done, "plan_tasks_done": tasks,
            "spikes": spikes, "tokens": int(tokens)}


def format_metrics(metrics):
    return "\n".join(f"{key}: {metrics[key]}" for key in METRIC_KEYS)


def parse_metrics(text):
    """Read the `## Metrics` section of a retro; numbers become int or float, blanks None."""
    match = re.search(r"^## Metrics[ \t]*$(.*?)(?=^## |\Z)", text or "", re.M | re.S)
    if not match:
        raise ValueError("no '## Metrics' section")
    values = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if not sep or key not in METRIC_KEYS:
            continue
        if not value:
            values[key] = None
            continue
        try:
            values[key] = float(value) if "." in value else int(value)
        except ValueError as error:
            raise ValueError(f"bad value for {key}: {value}") from error
    missing = [k for k in METRIC_KEYS if k not in values]
    if missing:
        raise ValueError("missing metrics: " + ", ".join(missing))
    return {k: values[k] for k in METRIC_KEYS}


RETRO_COUNT = 3
BUFFER = 0.8


def recent_metrics(root, docs_dir, count=RETRO_COUNT):
    """Usable metrics of the newest `count` retro files, newest first."""
    folder = pathlib.Path(root) / docs_dir / "retros"
    if not folder.is_dir():
        return []
    found = []
    for path in sorted(folder.glob("*.md"), key=lambda p: p.name, reverse=True)[:count]:
        try:
            metrics = parse_metrics(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        days = metrics["duration_days"]
        if (days is None or days <= 0 or metrics["issues_completed"] is None
                or metrics["plan_tasks_done"] is None):
            continue
        found.append(metrics)
    return found


def _proposal(average, buffer):
    return max(math.floor(average * buffer), 1) if average > 0 else 0


def capacity(metrics, days, buffer=BUFFER):
    """Issues and plan tasks to propose for `days`, somewhat below the recent average."""
    if not metrics:
        return {"retros": 0, "days": days, "note": "no past retros"}
    total = sum(m["duration_days"] for m in metrics)
    # Spikes count toward capacity but not toward throughput.
    issues_rate = sum(max(m["issues_completed"] - (m.get("spikes") or 0), 0)
                      for m in metrics) / total
    tasks_rate = sum(m["plan_tasks_done"] for m in metrics) / total
    timed = [m for m in metrics if m.get("tokens") is not None]
    timed_days = sum(m["duration_days"] for m in timed)
    average_issues = issues_rate * days
    average_tasks = tasks_rate * days
    return {"retros": len(metrics), "days": days,
            "issues_per_day": round(issues_rate, 2), "tasks_per_day": round(tasks_rate, 2),
            "average_issues": round(average_issues, 1), "average_tasks": round(average_tasks, 1),
            "buffer": buffer,
            "issues": _proposal(average_issues, buffer), "tasks": _proposal(average_tasks, buffer),
            "tokens_per_day": round(sum(m["tokens"] for m in timed) / timed_days) if timed else None}
