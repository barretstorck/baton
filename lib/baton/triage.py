"""Triage decisions: parsed and checked before anything is written."""
import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
import pathlib

from . import comment as commentmod
from . import forge
from . import gate
from . import identity
from . import issue as issuemod
from . import labels
from . import run as runmod
from . import scan
from . import state
from . import verify
from .comment import CommentError
from .config import has_login

CATEGORIES = ("spam", "duplicate", "support", "unclear", "feature", "bug",
              "maintenance", "spike", "unsure")
REAL = ("feature", "bug", "maintenance", "spike")
SUMMARY_KEYS = ("symptom", "expected", "actual", "area", "version", "type")
KEYS = ("category", "duplicate_of", "priority", "severity", "repair", "comment", "summary")
COMMENT_MAX = 2000
FIELD_MAX = {"symptom": 300, "expected": 300, "actual": 300, "area": 80,
             "version": 40, "type": 40}
SHELL_WORDS = {"curl", "wget", "sudo", "rm", "sh", "bash", "git", "gh", "baton",
               "pip", "npm", "python", "python3"}


class TriageError(CommentError):
    pass


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _field_problems(name, value, repo=None):
    if not isinstance(value, str) or not value.strip():
        return [f"summary.{name} must be a non-empty string"]
    problems = []
    if "\n" in value or "\r" in value:
        problems.append(f"summary.{name} must be a single line")
    if len(value) > FIELD_MAX[name]:
        problems.append(f"summary.{name} is over {FIELD_MAX[name]} characters")
    if "`" in value:
        problems.append(f"summary.{name} holds a backtick or code fence")
    for bad in ("://", "www.", "]("):
        if bad in value:
            problems.append(f"summary.{name} holds a link ({bad!r})")
    stripped = value.strip()
    if stripped.startswith("$") or stripped.startswith("#!"):
        problems.append(f"summary.{name} starts like a command line")
    first = stripped.split()[0].lower()
    if first in SHELL_WORDS and first != (repo or "").lower():
        problems.append(f"summary.{name} starts with a shell command")
    return problems


def _summary_problems(summary, category, repo=None):
    if not isinstance(summary, dict):
        return [f"summary must have exactly the keys {list(SUMMARY_KEYS)}"]
    problems = []
    if set(summary) != set(SUMMARY_KEYS):
        problems.append(f"summary must have exactly the keys {list(SUMMARY_KEYS)}")
    for name in SUMMARY_KEYS:
        if name in summary:
            problems.extend(_field_problems(name, summary[name], repo))
    if "type" in summary and summary["type"] != category:
        problems.append("summary.type must equal category")
    return problems


def parse_decision(text, repo=None):
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise TriageError(f"the decision is not valid JSON: {exc}")
    if not isinstance(data, dict):
        raise TriageError("the decision must be a JSON object")
    problems = []
    for key in data:
        if key not in KEYS:
            problems.append(f"unknown key {key!r}")
    decision = {key: data.get(key) for key in KEYS}
    category = decision["category"]
    valid_category = isinstance(category, str) and category in CATEGORIES
    if not valid_category:
        problems.append(f"category must be one of {list(CATEGORIES)}")
    for key in ("duplicate_of", "priority", "severity"):
        value = decision[key]
        if value is not None and not _is_int(value):
            problems.append(f"{key} must be an integer")
    for key in ("priority", "severity"):
        value = decision[key]
        if _is_int(value) and not 1 <= value <= 4:
            problems.append(f"{key} must be 1 to 4")
    if decision["repair"] is not None and not isinstance(decision["repair"], bool):
        problems.append("repair must be true or false")
    comment = decision["comment"]
    if comment is not None:
        if not isinstance(comment, str):
            problems.append("comment must be a string")
        elif len(comment) > COMMENT_MAX:
            problems.append(f"comment is over {COMMENT_MAX} characters")
    if valid_category:
        if category == "duplicate" and decision["duplicate_of"] is None:
            problems.append("duplicate_of is required for a duplicate")
        if category != "duplicate" and decision["duplicate_of"] is not None:
            problems.append("duplicate_of applies to a duplicate only")
        if decision["severity"] is not None and category != "bug":
            problems.append("severity applies to bugs only")
        if decision["repair"] is not None and category != "bug":
            problems.append("repair applies to bugs only")
        if decision["priority"] is not None and category not in REAL:
            problems.append("priority applies to feature, bug, maintenance and spike only")
        if category in ("support", "unclear"):
            if not isinstance(comment, str) or not comment.strip():
                problems.append(f"comment is required for {category}")
        elif comment is not None and category != "unsure":
            problems.append(f"comment is not used for {category}")
        if category in REAL:
            if decision["summary"] is None:
                problems.append(f"summary is required for {category}")
            else:
                problems.extend(_summary_problems(decision["summary"], category, repo))
        elif decision["summary"] is not None:
            problems.append(f"summary is not used for {category}")
    if len(problems) == 1:
        raise TriageError(problems[0])
    if problems:
        raise TriageError(f"the decision has {len(problems)} problems: "
                          + "; ".join(problems))
    return decision


_URL = re.compile(r"https?://[^\s<>()\[\]\"'`]+", re.I)
_SUMMARY_HEADING = re.compile(r"^## Triage summary[ \t]*$", re.M)
_NEXT_HEADING = re.compile(r"^## ", re.M)


def _allowed_url(url, owner, repo):
    lowered = url.lower().rstrip(".,;:!")
    for base in (f"https://github.com/{owner}/{repo}",
                 f"https://{owner}.github.io/{repo}"):
        base = base.lower()
        if lowered.startswith(base) and (
                len(lowered) == len(base) or lowered[len(base)] in "/?#"):
            return True
    return False


def check_comment(cfg, text, terms, owner, repo):
    """Refuse a comment the privacy scan flags or that links outside the repository."""
    findings = scan.scan_text(text, terms, cfg.data.get("privacy_allow", []))
    if findings:
        raise TriageError("privacy scan found: " + ", ".join(scan.describe(findings)))
    for match in _URL.finditer(text):
        if not _allowed_url(match.group(0), owner, repo):
            raise TriageError(f"comment links outside the repository: {match.group(0)}")


def render_summary(summary, author, maintainers):
    """The `## Triage summary` section text for a decision's summary."""
    lines = ["## Triage summary", ""]
    for key in SUMMARY_KEYS:
        lines.append(f"{key.capitalize()}: {summary[key]}")
    if author.lower() not in {name.lower() for name in maintainers}:
        lines.append(f"Origin: outside (@{author})")
    return "\n".join(lines)


def with_summary(body, section):
    """Replace the `## Triage summary` section of body, or append it."""
    body = body or ""
    found = _SUMMARY_HEADING.search(body)
    if not found:
        if not body.strip():
            return section + "\n"
        return body.rstrip("\n") + "\n\n" + section + "\n"
    after = _NEXT_HEADING.search(body, found.end())
    if not after:
        return body[:found.start()] + section + "\n"
    return body[:found.start()] + section + "\n\n" + body[after.start():]


CLOSING = ("spam", "duplicate", "support")


def load_issue(runner, number):
    """The issue as the forge reports it, or TriageError when it does not exist."""
    try:
        reply = forge.for_repo(runner=runner).issue_view_text(
            number, "number,author,body,labels,state")
    except runmod.RunError as err:
        raise TriageError(f"issue #{number} could not be read: {err}")
    if not reply or not reply.strip():
        raise TriageError(f"issue #{number} does not exist")
    try:
        issue = json.loads(reply)
    except ValueError:
        raise TriageError(f"issue #{number} could not be read")
    if not isinstance(issue, dict):
        raise TriageError(f"issue #{number} could not be read")
    return issue


def _exists(runner, number):
    return forge.for_repo(runner=runner).issue_exists(number)


def check(cfg, runner, number, decision, issue, maintainers, terms, owner, repo):
    """Refuse a decision that does not fit the issue. Runs no write command."""
    if str(issue.get("state", "")).upper() == "CLOSED":
        raise TriageError(f"issue #{number} is closed")
    category = decision["category"]
    author = ((issue.get("author") or {}).get("login") or "").lower()
    if category in CLOSING and author in {name.lower() for name in maintainers}:
        raise TriageError("never closes an issue written by a maintainer")
    spiked = cfg.label("type:spike") in {
        item["name"] for item in issue.get("labels") or []}
    if spiked and category in ("feature", "bug", "maintenance"):
        raise TriageError(f"issue #{number} is labelled {cfg.label('type:spike')}; "
                          "use category spike")
    if category == "spike" and not spiked:
        raise TriageError(f"category spike needs an issue already labelled "
                          f"{cfg.label('type:spike')}")
    original = decision.get("duplicate_of")
    if category == "duplicate":
        if original == number:
            raise TriageError("duplicate_of is the issue itself")
        if not _exists(runner, original):
            raise TriageError(f"duplicate_of #{original} does not exist")
    if decision.get("comment"):
        check_comment(cfg, decision["comment"], terms, owner, repo)


UNSURE_TEXT = "Triage could not decide; please look at this issue."


def apply(cfg, runner, number, decision, maintainers, terms, owner, repo):
    """Check a decision against the issue, then act on it. Returns what was done."""
    issue = load_issue(runner, number)
    check(cfg, runner, number, decision, issue, maintainers, terms, owner, repo)
    category = decision["category"]
    if category == "spam":
        state.change(cfg, runner, "close", "issue", number, "orchestrator",
                     "Closed as spam.", terms, close_reason="spam", lock=True)
        return f"closed #{number} as spam and locked it"
    if category == "duplicate":
        original = decision["duplicate_of"]
        state.change(cfg, runner, "close", "issue", number, "orchestrator",
                     f"Closed as a duplicate of #{original}.", terms,
                     close_reason="duplicate", duplicate_of=original)
        return f"closed #{number} as a duplicate of #{original}"
    if category == "support":
        commentmod.post(cfg, runner, "issue", number, "orchestrator", "status",
                        decision["comment"], terms)
        state.change(cfg, runner, "close", "issue", number, "orchestrator",
                     "Closed as a support question; see the comment above.", terms,
                     close_reason="support")
        return f"commented on #{number} and closed it as support"
    if category == "unclear":
        commentmod.post(cfg, runner, "issue", number, "orchestrator", "status",
                        decision["comment"], terms)
        forge.for_repo(runner=runner).issue_edit_labels(
            number, [cfg.label("awaiting-feedback")], role="orchestrator")
        return f"commented on #{number} and marked it awaiting-feedback"
    if category == "unsure":
        url = commentmod.notify(cfg, runner, number, "triage-unsure",
                                decision.get("comment") or UNSURE_TEXT,
                                maintainers, terms,
                                bots=identity.bot_logins())
        if url in (commentmod.ALREADY_NOTIFIED, commentmod.ALREADY_LABELLED):
            return f"#{number}: {url}"
        return f"notified the maintainers about #{number}"
    return _apply_real(cfg, runner, number, decision, issue, maintainers)


def _apply_real(cfg, runner, number, decision, issue, maintainers):
    category = decision["category"]
    author = (issue.get("author") or {}).get("login", "")
    section = render_summary(decision["summary"], author, maintainers)
    body = with_summary(issue.get("body") or "", section)
    handle, path = tempfile.mkstemp(suffix=".md")
    try:
        with os.fdopen(handle, "w") as out:
            out.write(body)
        forge.for_repo(runner=runner).issue_edit_body(number, path, role="orchestrator")
    finally:
        os.unlink(path)
    present = {item["name"] for item in issue.get("labels") or []}
    target = cfg.label(f"type:{category}")
    removed = []
    for other in REAL:
        name = cfg.label(f"type:{other}")
        if name != target and name in present:
            removed.append(name)
    repair = bool(decision.get("repair"))
    added = [target, cfg.label("broken-default-branch")] if repair else [target]
    forge.for_repo(runner=runner).issue_edit_labels(number, added, removed,
                                                    role="orchestrator")
    priority = 1 if repair else decision.get("priority")
    if priority is not None:
        labels.set_group(cfg, runner, number, "priority", priority)
    if decision.get("severity") is not None:
        labels.set_group(cfg, runner, number, "severity", decision["severity"])
    labels.set_status(cfg, runner, number, "status:refinement")
    kind = f"{category} (default-branch repair)" if repair else category
    return f"triaged #{number} as {kind} and moved it to refinement"


# Scheduled runs: which issues a run triages, and which it closes as stale.

HANDLED = ("closed:spam", "closed:duplicate", "closed:support", "closed:wont-do",
           "awaiting-feedback", "needs-maintainer")


def _parse(stamp):
    when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _names(item):
    return {label["name"] for label in item.get("labels") or []}


def since_path(owner, repo, home=None):
    return verify.repo_dir(owner, repo, home) / "triage-since"


def resolve_since(cfg, owner, repo, now, home=None):
    """(start time, wrote): the brief's triage.since, else the recorded time, else `now`."""
    brief = cfg.data["triage"]["since"]
    if brief:
        return _parse(brief), False
    path = since_path(owner, repo, home)
    if path.exists():
        return _parse(path.read_text().strip()), False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(now.astimezone(timezone.utc).isoformat() + "\n")
    return now, True


def _untriaged(issues, cfg):
    """Open issues that carry none of the labels triage skips."""
    skip = set(cfg.status_labels()) | {cfg.label(name) for name in HANDLED}
    return [item for item in issues
            if item.get("state") == "OPEN" and not _names(item) & skip]


def _oldest_first(found):
    return sorted(found, key=lambda item: (_parse(item["createdAt"]), item["number"]))


def pending(issues, cfg, since):
    """Open issues created after `since` that triage has not acted on, oldest first."""
    return _oldest_first(item for item in _untriaged(issues, cfg)
                         if _parse(item["createdAt"]) > since)


def skipped(issues, cfg, since):
    """Untriaged open issues created at or before `since`, oldest first."""
    return _oldest_first(item for item in _untriaged(issues, cfg)
                         if _parse(item["createdAt"]) <= since)


def split_batch(pending_issues, max_per_run):
    return list(pending_issues[:max_per_run]), list(pending_issues[max_per_run:])


def overdue(waiting, now):
    """The first waiting issue created at least 24 hours before `now`, else None."""
    for item in waiting:
        if now - _parse(item["createdAt"]) >= timedelta(hours=24):
            return item
    return None


def stale(issues, cfg, now, stale_days, maintainers):
    """Numbers of open awaiting-feedback issues quiet for `stale_days`, ascending."""
    label = cfg.label("awaiting-feedback")
    found = []
    for item in issues:
        if item.get("state") != "OPEN" or label not in _names(item):
            continue
        if (item.get("author") or {}).get("login") in maintainers:
            continue
        stamps = [c["createdAt"] for c in item.get("comments") or [] if c.get("createdAt")]
        last = max((_parse(s) for s in stamps), default=_parse(item["createdAt"]))
        if now - last >= timedelta(days=stale_days):
            found.append(item["number"])
    return sorted(found)


# Hand-off of triaged bugs to the refiner for reproduction.

REPRO_MARK = "<!-- baton:repro-handoff -->"


def _handed_off(item, trusted):
    """The item's hand-off comments: posted by a trusted login, status header first, marker in the body."""
    header = f"{gate.MARKER}orchestrator:status -->"
    trusted = list(trusted)
    return [c for c in item.get("comments") or []
            if has_login(c.get("author"), trusted)
            and commentmod._first_line(c.get("body")) == header
            and REPRO_MARK in (c.get("body") or "")]


def handoffs_last_day(issues, now, trusted):
    """Hand-off comments created within 24 hours of `now`, across the given issues, open or closed.

    Only hand-offs posted by a maintainer or Baton login (`trusted`) count."""
    count = 0
    for item in issues:
        for comment in _handed_off(item, trusted):
            if comment.get("createdAt") and now - _parse(comment["createdAt"]) < timedelta(hours=24):
                count += 1
    return count


def reproduce_candidates(issues, cfg, now, limit, trusted, closed=(), maintainers=(), bots=()):
    """Numbers of triaged open bugs to hand to the refiner, oldest first.

    Only hand-offs by a maintainer or Baton login (`trusted`) count, both for
    skipping an issue and for the limit. At most `limit` minus the hand-offs of the last 24 hours, never negative.
    The hand-offs are counted over `issues` plus `closed` (recently closed
    issues), each issue number once, the entry in `issues` winning. Only open
    entries of `issues` are candidates, and only those from outside (author not a
    maintainer or Baton login, or an `Origin: outside (@login)` line); a
    maintainer's bug is refined by worktree reproduction.
    """
    seen = {item.get("number") for item in issues}
    counted = list(issues) + [item for item in closed if item.get("number") not in seen]
    room = max(0, limit - handoffs_last_day(counted, now, trusted))
    bug, refine = cfg.label("type:bug"), cfg.label("status:refinement")
    skip = cfg.label("awaiting-feedback")
    found = [item for item in issues
             if item.get("state") == "OPEN"
             and {bug, refine} <= _names(item) and skip not in _names(item)
             and _SUMMARY_HEADING.search(item.get("body") or "")
             and not _handed_off(item, trusted)
             and issuemod.is_outside(item, maintainers, bots)]
    found.sort(key=lambda item: (_parse(item["createdAt"]), item["number"]))
    return [item["number"] for item in found[:room]]
