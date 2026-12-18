"""Task checklists: an issue's plan and a review's fix list.

Design spec, sections 4 ("The plan"), 6 and 7a. Only Baton's commands tick a box
or replace open tasks; agents never edit a checklist by hand.
"""
import os
import re
import shutil
import tempfile

from . import forge, gate, scan
from .config import has_login

_HEADING = re.compile(r"(#{1,6})\s+(.+?)\s*$")
_TASK = re.compile(r"^[-*] \[([ xX])\] \*\*(\d+(?:\.\d+)?)\.?\s+(.+?)\*\*\s*$")
_TASK_NEW = re.compile(r"^[-*] \[([ xX])\] Task (\d+(?:\.\d+)?):\s+(.+?)\s*$")
_AGAINST = re.compile(r"^\s*Written against:\s*([0-9a-f]{40})\b", re.M)


class TaskError(Exception):
    pass


def _headings(text):
    """(level, lower-cased name, line start, line end) for each heading outside code fences."""
    found, fenced, offset = [], False, 0
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            fenced = not fenced
        elif not fenced:
            match = _HEADING.match(line.rstrip("\r\n"))
            if match:
                found.append((len(match.group(1)), match.group(2).lower(),
                              offset, offset + len(line)))
        offset += len(line)
    return found


def span(text, heading):
    """(start, end) of the text under `heading`, up to the next heading of its level or higher."""
    text = text or ""
    found = _headings(text)
    wanted = {heading.lower()}
    if heading.lower() == "plan":
        wanted.add("developer plan")
    for index, (level, name, _, line_end) in enumerate(found):
        if name in wanted:
            end = next((start for lvl, _, start, _ in found[index + 1:] if lvl <= level),
                       len(text))
            return line_end, end
    return None


def _match(line):
    line = line.rstrip("\r\n")
    return _TASK.match(line) or _TASK_NEW.match(line)


def parse(section):
    tasks = []
    for line in (section or "").splitlines():
        match = _match(line)
        if match:
            tasks.append({"id": match.group(2), "title": match.group(3),
                          "done": match.group(1) != " "})
    return tasks


def task_line(text, task_id):
    """1-based line number of task `task_id`'s box in the `## Plan` section of `text`, or None."""
    text = text or ""
    where = span(text, "plan")
    if where is None:
        return None
    number = text.count("\n", 0, where[0]) + 1
    for line in text[where[0]:where[1]].splitlines():
        match = _match(line)
        if match and match.group(2) == task_id:
            return number
        number += 1
    return None


def tasks_under(text, heading):
    where = span(text, heading)
    return parse(text[where[0]:where[1]]) if where else []


def progress(tasks):
    return {"done": sum(1 for task in tasks if task["done"]), "total": len(tasks),
            "next": next((task["id"] for task in tasks if not task["done"]), None)}


def plan(body):
    where = span(body, "plan")
    if where is None:
        return None
    section = body[where[0]:where[1]]
    against = _AGAINST.search(section)
    tasks = parse(section)
    return {"written_against": against.group(1) if against else None, "tasks": tasks,
            "next": progress(tasks)["next"]}


def tick(text, heading, task_id):
    """`text` with task `task_id` ticked under `heading`, and whether anything changed."""
    where = span(text, heading)
    if where is None:
        raise TaskError(f"no '{heading}' section")
    start, end = where
    lines = text[start:end].splitlines(keepends=True)
    for index, line in enumerate(lines):
        match = _match(line)
        if match and match.group(2) == task_id:
            if match.group(1) != " ":
                return text, False
            lines[index] = line.replace("[ ]", "[x]", 1)
            return text[:start] + "".join(lines) + text[end:], True
    raise TaskError(f"no task {task_id} under '{heading}'")


def add_as_built(text, heading, task_id, note):
    """`text` with a `Provides (as built): <note>` line under task `task_id`'s `Provides:` line.

    An existing as-built line of that task is replaced; the original `Provides:` line stays.
    """
    where = span(text, heading)
    if where is None:
        raise TaskError(f"no '{heading}' section")
    start, end = where
    lines = text[start:end].splitlines(keepends=True)
    found = False
    for index, line in enumerate(lines):
        match = _match(line)
        if match:
            if found:
                break
            found = match.group(2) == task_id
        elif found and "Provides:" in line and "(as built)" not in line:
            indent = line[:len(line) - len(line.lstrip())]
            bullet = "- " if line.lstrip().startswith("- ") else ""
            new = f"{indent}{bullet}Provides (as built): {note.strip()}\n"
            after = index + 1
            if after < len(lines) and "Provides (as built):" in lines[after]:
                lines[after] = new
            else:
                lines.insert(after, new)
            return text[:start] + "".join(lines) + text[end:]
    if not found:
        raise TaskError(f"no task {task_id} under '{heading}'")
    raise TaskError(f"task {task_id} has no 'Provides:' line to add an as-built line under")


def _blocks(section):
    head, blocks = [], []
    for line in section.splitlines(keepends=True):
        match = _match(line)
        if match:
            blocks.append({"id": match.group(2), "done": match.group(1) != " ", "lines": [line]})
        elif blocks:
            blocks[-1]["lines"].append(line)
        else:
            head.append(line)
    return head, blocks


def layout_problems(body):
    """Messages for each task of a body `## Developer Plan` that breaks the layout; [] when fine."""
    text = body or ""
    if not any(name == "developer plan" for _, name, _, _ in _headings(text)):
        return []
    where = span(text, "developer plan")
    problems = []
    for block in _blocks(text[where[0]:where[1]])[1]:
        first, rest = block["lines"][0].rstrip("\r\n"), block["lines"][1:]
        task_id = block["id"]
        if not _TASK_NEW.match(first):
            problems.append(f"task {task_id}: the line must be '- [ ] Task {task_id}: <title>'")
        lines = [line.rstrip("\r\n") for line in rest]
        if not lines or lines[0] != "  <details>":
            problems.append(f"task {task_id}: the line after the task must be an indented "
                            "'<details>'")
        elif len(lines) < 2 or lines[1] != "  <summary>Click to see plan details</summary>":
            problems.append(f"task {task_id}: the <summary> line must be "
                            "'<summary>Click to see plan details</summary>'")
        elif "  </details>" not in lines[2:]:
            problems.append(f"task {task_id}: the <details> block is not closed with '</details>'")
    return problems


_BACKTICKED = re.compile(r"`([^`]+)`")
_LINE_WORDS = re.compile(r"\blines?\s+\d+(?:\s*-\s*\d+)?", re.I)
_POSITIONAL = re.compile(r"^[A-Za-z_][\w.]*\[\d+\]$")


def line_anchor_problems(body):
    """Messages for line-number pointers in the open tasks of a body `## Developer Plan`."""
    text = body or ""
    if not any(name == "developer plan" for _, name, _, _ in _headings(text)):
        return []
    where = span(text, "developer plan")
    problems = []
    for block in _blocks(text[where[0]:where[1]])[1]:
        if block["done"]:
            continue
        found = []
        for line in block["lines"][1:]:
            for token in _BACKTICKED.findall(line):
                token = token.strip()
                if "//" in token:
                    continue
                if _LINE_SUFFIX.search(token) or _POSITIONAL.match(token):
                    found.append(token)
            found.extend(match.group(0) for match in _LINE_WORDS.finditer(line))
        for match in found:
            problems.append(f"task {block['id']}: points at code by line number or index "
                            f"('{match}'); name the module, function, class or test instead")
    return problems


_HAND_CHECK = re.compile(r"^\s*[-*]\s*Hand check:(.*)$", re.I)
_RESULT_LINE = re.compile(r"^\s*[-*]\s*Result:", re.I)


def _hand_check_text(block):
    """The stripped text of the block's `- Hand check:` line, or None when it has none."""
    for line in block["lines"][1:]:
        match = _HAND_CHECK.match(line.rstrip("\r\n"))
        if match:
            return match.group(1).strip()
    return None


def hand_checks(text):
    """Task id to the text of its `- Hand check:` line, for the plan section of `text`."""
    text = text or ""
    where = span(text, "plan")
    if not where:
        return {}
    found = {}
    for block in _blocks(text[where[0]:where[1]])[1]:
        check = _hand_check_text(block)
        if check is not None:
            found[block["id"]] = check
    return found


def hand_check_problems(body):
    """Messages for open tasks of a body `## Developer Plan` whose Hand check is unusable."""
    text = body or ""
    if not any(name == "developer plan" for _, name, _, _ in _headings(text)):
        return []
    where = span(text, "developer plan")
    problems = []
    for block in _blocks(text[where[0]:where[1]])[1]:
        if block["done"]:
            continue
        check = _hand_check_text(block)
        if check is None:
            continue
        if not check:
            problems.append(f"task {block['id']}: the Hand check line is empty")
        if not any(_RESULT_LINE.match(line) for line in block["lines"][1:]):
            problems.append(f"task {block['id']}: a task with a Hand check needs a Result line "
                            "naming where its result is written")
    return problems


_PATH_LINE = re.compile(r"^\s*[-*]?\s*(?:Files|Uses|Port from):", re.I)
_TICKED = re.compile(r"`([^`]+)`(\s*\(new\b)?")
_PATH_EXT = (".py", ".md", ".rs", ".toml", ".yml", ".yaml", ".json", ".sh", ".js", ".ts")
_LINE_SUFFIX = re.compile(r":\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*$")


_REF_PATH = re.compile(r"^refs/[^\s:]+:[^\s:]+$")


def _path_tokens(block):
    """(token, is_new) for each path-like token on the path lines of a task block."""
    for line in block["lines"][1:]:
        if not _PATH_LINE.match(line):
            continue
        for token, is_new in _TICKED.findall(line):
            token = token.strip().split("::", 1)[0]
            if token.startswith("${CLAUDE_PLUGIN_ROOT}/"):
                token = token[len("${CLAUDE_PLUGIN_ROOT}/"):]
            token = _LINE_SUFFIX.sub("", token)
            if _REF_PATH.match(token):
                yield token, bool(is_new)  # a file on a spike ref, kept as is
                continue
            token = token.split("#", 1)[0]  # a link anchor is not part of the path
            if not token:
                continue
            if " " in token or "<" in token or ":" in token:
                continue  # prose, placeholders, images and URLs
            if any("." in part.lstrip(".") for part in token.split("/")[:-1]):
                continue  # a host name or dotted code reference, not a directory
            if "." not in token.rsplit("/", 1)[-1] and token.count("/") < 2:
                continue
            if "/" in token or token.endswith(_PATH_EXT):
                yield token, bool(is_new)


def created_paths(text):
    """Paths marked '(new' on the Files, Uses and Port from lines of any task, ticked or not."""
    where = span(text, "plan")
    if where is None:
        return set()
    return {token for block in _blocks(text[where[0]:where[1]])[1]
            for token, is_new in _path_tokens(block) if is_new}


def named_paths(text):
    """Sorted, unique paths named on the Files, Uses and Port from lines of unticked tasks.

    A path marked '(new' in the same or an earlier task (ticked or not) is not reported, nor is
    a bare file name that is short for a longer path the plan names anywhere.
    """
    where = span(text, "plan")
    if where is None:
        return []
    found, created, full = set(), set(), set()
    for block in _blocks(text[where[0]:where[1]])[1]:
        tokens = list(_path_tokens(block))
        created.update(token for token, is_new in tokens if is_new)
        full.update(token for token, _ in tokens if "/" in token)
        if block["done"]:
            continue
        found.update(token for token, is_new in tokens if not is_new and token not in created)
    return sorted(p for p in found
                  if "/" in p or not any(f.endswith("/" + p) for f in full))


_BUMPS_LINE = re.compile(r"^\s*[-*]?\s*Bumps:(.*)$", re.I)


def bumps(text):
    """Sorted, unique names on the `Bumps:` lines of any task in the plan, ticked or not."""
    where = span(text, "plan")
    if where is None:
        return []
    found = set()
    for block in _blocks(text[where[0]:where[1]])[1]:
        for line in block["lines"][1:]:
            match = _BUMPS_LINE.match(line.rstrip("\r\n"))
            if not match:
                continue
            for name in match.group(1).split(","):
                name = name.strip().strip("`").strip()
                if name and "<" not in name:
                    found.add(name)
    return sorted(found)


def _title(block):
    match = _match(block["lines"][0])
    return match.group(3) if match else ""


_NUM = r"\d+(?!\d|\.\d)"
# "task 3", "tasks 2 and 3", "tasks 1, 2 and 4": the number after the word and any listed after it.
_TASK_REF = re.compile(rf"\b[Tt]asks? {_NUM}(?:(?:,\s*|,?\s+and\s+){_NUM})*")
_NUM_RE = re.compile(_NUM)


def _shift_refs(line, before, k):
    def shift_num(m):
        n = int(m.group(0))
        return str(n + k) if n >= before else m.group(0)

    def shift_ref(m):
        word, _, rest = m.group(0).partition(" ")
        return f"{word} {_NUM_RE.sub(shift_num, rest)}"

    return _TASK_REF.sub(shift_ref, line)


def _renumber(line, number):
    """The task line with its id set to `number`, in either task-line form."""
    line, count = re.subn(r"(Task )\d+", rf"\g<1>{number}", line, count=1)
    if count:
        return line
    return re.sub(r"\*\*\d+", f"**{number}", line, count=1)


def insert_text(text, before, new_text):
    """The tasks text that inserts `new_text`'s tasks before task `before` of `text`'s plan.

    The new tasks come first, numbered from `before`; the old tasks from `before` on follow,
    renumbered, with `task <n>` references to tasks at or after `before` shifted in their bodies.
    Hand the result to `replace_plan` from `before`, which refuses done tasks. References in the
    inserted text are the author's and are left alone.
    """
    where = span(text, "plan")
    if where is None:
        raise TaskError("the issue has no '## Plan' section")
    if not str(before).isdigit() or int(before) < 1:
        raise TaskError("plan tasks are numbered 1, 2, 3 ...")
    before = int(before)
    _, blocks = _blocks(text[where[0]:where[1]])
    if any(not block["id"].isdigit() for block in blocks):
        raise TaskError("the plan has a task that is not numbered 1, 2, 3 ...")
    if before > len(blocks) + 1:
        raise TaskError(f"the plan has {len(blocks)} task(s); insert before task "
                        f"{len(blocks) + 1} at most")
    new_head, new_blocks = _blocks(new_text.replace("\r\n", "\n").strip("\n") + "\n")
    if any(line.strip() for line in new_head) or not new_blocks:
        raise TaskError("the new text must start with a task line: - [ ] Task <n>: <title>")
    k = len(new_blocks)
    out = []
    for offset, block in enumerate(new_blocks):
        lines = list(block["lines"])
        lines[0] = _renumber(lines[0], before + offset)
        out.extend(lines)
    for block in blocks:
        if int(block["id"]) < before:
            continue
        lines = [_shift_refs(line, before, k) for line in block["lines"]]
        lines[0] = _renumber(lines[0], int(block["id"]) + k)
        out.extend(lines)
    return "".join(out)


def plan_changes(text, from_id, new_text, insert=False):
    """(replaced, written): `(id, title)` of the tasks from `from_id` on, and of the new ones."""
    if insert:
        new_text = insert_text(text, from_id, new_text)
    where = span(text, "plan")
    if where is None:
        raise TaskError("the issue has no '## Plan' section")
    if not str(from_id).isdigit():
        raise TaskError("plan tasks are numbered 1, 2, 3 ...")
    _, blocks = _blocks(text[where[0]:where[1]])
    _, new_blocks = _blocks(new_text.replace("\r\n", "\n"))
    replaced = [(b["id"], _title(b)) for b in blocks
                if b["id"].isdigit() and int(b["id"]) >= int(from_id)]
    return replaced, [(b["id"], _title(b)) for b in new_blocks]


def _describe(tasks):
    return ", ".join(f"{task_id} ({title})" for task_id, title in tasks)


def replace_plan(body, from_id, new_text, drop=False, insert=False):
    """`body` with the plan's tasks from `from_id` on replaced by `new_text`'s tasks.

    Refused when the new text has fewer tasks than it replaces, unless `drop`: the tasks
    that no longer exist would otherwise vanish silently.
    """
    where = span(body, "plan")
    if where is None:
        raise TaskError("the issue has no '## Plan' section")
    if not str(from_id).isdigit():
        raise TaskError("plan tasks are numbered 1, 2, 3 ...")
    if insert:
        new_text = insert_text(body, from_id, new_text)
    first = int(from_id)
    start, end = where
    head, blocks = _blocks(body[start:end])
    if any(not block["id"].isdigit() for block in blocks):
        raise TaskError("the plan has a task that is not numbered 1, 2, 3 ...")
    done = [block["id"] for block in blocks if int(block["id"]) >= first and block["done"]]
    if done:
        raise TaskError(f"task {done[0]} is done; replace from a later task")
    newline = "\r\n" if "\r\n" in body else "\n"
    new_text = new_text.replace("\r\n", "\n").strip("\n").replace("\n", newline) + newline
    new_head, new_blocks = _blocks(new_text)
    if any(line.strip() for line in new_head) or not new_blocks:
        raise TaskError("the new text must start with a task line: - [ ] Task <n>: <title>")
    for offset, block in enumerate(new_blocks):
        if block["done"] or block["id"] != str(first + offset):
            raise TaskError(f"the new tasks must be open and numbered from {first}")
    replaced, _ = plan_changes(body, from_id, new_text)
    dropped = replaced[len(new_blocks):]
    if dropped and not drop:
        raise TaskError(f"the new text has {len(new_blocks)} task(s) for {len(replaced)} replaced; "
                        f"it would drop task {_describe(dropped)}; "
                        "write them again or pass --drop to drop them")
    kept = [line for block in blocks if int(block["id"]) < first for line in block["lines"]]
    if kept and not kept[-1].strip():
        kept = kept[:-1]
    section = "".join(head + kept + [line for block in new_blocks for line in block["lines"]])
    if end < len(body):
        section += newline
    return body[:start] + section + body[end:]


def issue_body(runner, number):
    return forge.for_repo(runner=runner).issue_view(number, "body")["body"] or ""


def refuse_ref_plan(number, link=None):
    """Raise the TaskError for an issue whose `Plan:` link is on `refs/plans/<N>`.

    `number` may be None when `link` (from `planfile.parse_link`) names the ref.
    """
    if number is None and link is not None:
        number = link["ref"].rsplit("/", 1)[-1]
    raise TaskError(f"issue #{number} still links its plan on refs/plans/{number}; "
                    f"run 'baton plan migrate {number}' first")


def plan_source(runner, body, cache=None, docs_dir=None):
    """(text holding the plan, link or None): the linked file's text, else the body itself.

    `cache` maps (ref, path) to text so one branch is fetched once.
    """
    from . import planfile  # planfile imports this module
    link = planfile.parse_link(body, docs_dir)
    if link is None:
        return body, None
    if link["kind"] == "ref":
        refuse_ref_plan(None, link)
    key = (link["ref"], link["path"])
    if cache is not None and key in cache:
        return cache[key], link
    text = planfile.read(runner, link["ref"], link["path"])
    if cache is not None:
        cache[key] = text
    return text, link


def issue_plan(runner, number, docs_dir=None):
    text, link = plan_source(runner, issue_body(runner, number), docs_dir=docs_dir)
    found = plan(text)
    if found is None:
        raise TaskError(f"issue #{number} has no '## Developer Plan' section"
                        + (f" in {link['path']}" if link else ""))
    found["source"] = "file" if link else "body"
    found["hand_checks"] = hand_checks(text)
    if link:
        found["ref"], found["path"] = link["ref"], link["path"]
    return found


MAX_BODY = 65536


def _save_issue(runner, number, body):
    if not body.strip():
        raise TaskError("refusing to write an empty description")
    if len(body) > MAX_BODY:
        raise TaskError(f"description is {len(body)} characters; "
                        f"GitHub allows {MAX_BODY}; split the issue")
    handle, path = tempfile.mkstemp(suffix=".md")
    try:
        with os.fdopen(handle, "w", newline="") as out:
            out.write(body)
        forge.for_repo(runner=runner).issue_edit_body(number, path)
    finally:
        os.unlink(path)


def _linked(runner, number, docs_dir=None):
    """(body, link or None) for the issue; a pinned link has no file left to edit and a
    ref link is refused."""
    from . import planfile
    body = issue_body(runner, number)
    link = planfile.parse_link(body, docs_dir)
    if link is not None and link["kind"] == "ref":
        refuse_ref_plan(number, link)
    if link is not None and link["pinned"]:
        raise TaskError(f"issue #{number}'s plan is pinned to a commit; its file was retired")
    return body, link


def tick_issue(runner, number, task_id, cwd=".", docs_dir=None, as_built=None,
               terms=None, allow=(), trusted=None):
    """Tick a plan task. False when it was already ticked (nothing is written).

    A plan file on a branch is ticked in
    its file under `cwd` (the developer's checkout) and the issue is not edited; the developer
    commits the file with the task's code. A plan in the issue body is ticked in the issue.
    """
    if as_built:
        findings = scan.scan_text(as_built, terms or [], allow)
        if findings:
            raise TaskError("plan not changed; privacy scan found: "
                            + "; ".join(scan.describe(findings)))
    body, link = _linked(runner, number, docs_dir)
    if trusted is not None:
        data = forge.for_repo(runner=runner).issue_view(number, "comments", empty={})
        pending = replan_pending(data.get("comments") or [], task_id, trusted)
        if pending:
            raise TaskError(
                f"task {task_id} has an open REPLAN from task {pending['from']} "
                f"({pending['url']}); replace the plan with 'baton plan replace' and post an "
                "orchestrator decision comment first")
    if link is None:
        new, changed = tick(body, "plan", str(task_id))
        if changed:
            if as_built:
                new = add_as_built(new, "plan", str(task_id), as_built)
            _save_issue(runner, number, new)
        return changed
    if as_built:
        raise TaskError("--as-built needs a plan in the issue body; "
                        "edit the plan file by hand for this plan")
    from . import planfile
    planfile.check_write(cwd, link["path"])
    path = os.path.join(cwd, link["path"])
    try:
        with open(path, newline="") as handle:
            text = handle.read()
    except OSError as error:
        raise TaskError(f"plan file {link['path']} not found in {cwd}: {error}")
    new, changed = tick(text, "plan", str(task_id))
    if changed:
        with open(path, "w", newline="") as handle:
            handle.write(new)
        print(f"ticked in {link['path']}; commit it with the task's code")
    return changed


def _message(from_id, new_text, insert):
    if not insert:
        return f"Replan from task {from_id}"
    k = len(_blocks(new_text.replace("\r\n", "\n"))[1])
    return f"Insert {k} task{'' if k == 1 else 's'} before task {from_id}"


def _replace_in_file(runner, number, link, from_id, new_text, drop=False, insert=False):
    """Commit the replaced tasks to the linked branch from a temporary detached worktree."""
    from . import planfile
    branch, path = link["ref"], link["path"]
    planfile.check_branch(number, branch)
    runner(["git", "fetch", "--quiet", "--end-of-options", "origin", branch])
    tree = tempfile.mkdtemp(prefix="baton-plan-")
    try:
        runner(["git", "worktree", "add", "--detach", tree, f"origin/{branch}"])
        try:
            target = os.path.join(tree, path)
            planfile.check_write(tree, path)
            with open(target, newline="") as handle:
                text = handle.read()
            changes = plan_changes(text, from_id, new_text, insert)
            new = replace_plan(text, str(from_id), new_text, drop, insert)
            dropped = changes[0][len(changes[1]):]
            message = _message(from_id, new_text, insert)
            if dropped:
                message += f"\n\nDropped: {_describe(dropped)}"
            with open(target, "w", newline="") as handle:
                handle.write(new)
            runner(["git", "add", "--", path], cwd=tree)
            runner(["git", "commit", "-q", "-m", message], cwd=tree)
            runner(["git", "push", "origin", f"HEAD:{branch}"], cwd=tree)
        finally:
            runner(["git", "worktree", "remove", "--force", tree])
    finally:
        if os.path.isdir(tree):
            shutil.rmtree(tree, ignore_errors=True)
    return new, changes


_AGAINST_LINE = re.compile(r"^([ \t]*Written against:[ \t]*)\S.*$", re.M)
_FULL_SHA = re.compile(r"^[0-9a-f]{40}$")


def set_written_against(text, sha):
    """`text` with the `Written against:` line inside `## Plan` pointing at `sha`."""
    if not _FULL_SHA.match(sha or ""):
        raise TaskError(f"written-against needs a full 40-character commit sha, got {sha!r}")
    found = span(text, "plan")
    if found is None:
        raise TaskError("the plan has no '## Plan' section")
    start, end = found
    match = _AGAINST_LINE.search(text, start, end)
    if match is None:
        raise TaskError("the plan has no 'Written against:' line under '## Plan'")
    return text[:match.start()] + match.group(1) + sha + text[match.end():]


def against_issue_plan(cfg, runner, number, sha):
    """Set `Written against:` on the plan in the issue body."""
    body, link = _linked(runner, number, cfg.data["docs"]["dir"])
    if link is None:
        new = set_written_against(body, sha)
        _save_issue(runner, number, new)
        return plan(new)
    raise TaskError(f"issue #{number}'s plan is not in the body")


def replace_issue_plan(cfg, runner, number, from_id, new_text, terms, drop=False,
                       insert=False):
    """Replace the plan's open tasks from `from_id` on; the new text is scanned first."""
    findings = scan.scan_text(new_text, terms, cfg.data["privacy_allow"])
    if findings:
        raise TaskError("plan not changed; privacy scan found: "
                        + "; ".join(scan.describe(findings)))
    body, link = _linked(runner, number, cfg.data["docs"]["dir"])
    if link is not None:
        new, changes = _replace_in_file(runner, number, link, from_id, new_text, drop,
                                        insert)
    else:
        changes = plan_changes(body, from_id, new_text, insert)
        new = replace_plan(body, str(from_id), new_text, drop, insert)
        _save_issue(runner, number, new)
    found = plan(new)
    found["replaced"], found["written"] = changes
    found["dropped"] = changes[0][len(changes[1]):]
    return found


def _section_start(text, found):
    return next(s for _, _, s, e in _headings(text) if e == found[0])


def set_plan(body, section_text):
    """`body` with its plan replaced by `section_text`, a whole `## Developer Plan` section."""
    section = section_text if section_text.endswith("\n") else section_text + "\n"
    first = section.lstrip().splitlines()[0].strip() if section.strip() else ""
    if first.lower() != "## developer plan":
        raise TaskError("the plan must start with the heading '## Developer Plan'")
    problems = layout_problems(section)
    if problems:
        raise TaskError("plan not in the task layout: " + "; ".join(problems))
    where = span(section, "developer plan")
    tasks = _blocks(section[where[0]:where[1]])[1]
    if not tasks:
        raise TaskError("the plan has no task ('- [ ] Task <n>: <title>')")
    ids = [task["id"] for task in tasks]
    if ids != [str(n) for n in range(1, len(ids) + 1)]:
        raise TaskError("tasks must be numbered 1, 2, 3 in order; found " + ", ".join(ids))
    text = body or ""
    lines = text.splitlines(keepends=True)
    if lines and re.match(r"^Plan:", lines[0]):
        text = "".join(lines[1:]).lstrip("\n")
    old = span(text, "plan")
    if old is not None:
        text = text[:_section_start(text, old)] + text[old[1]:]
    top = [s for lvl, name, s, e in _headings(text) if lvl == 2 and name == "verification"]
    for start in reversed(top):
        end = next((s for lvl, _, s, _ in _headings(text) if s > start and lvl <= 2), len(text))
        text = text[:start] + text[end:]
    decisions = [s for lvl, name, s, e in _headings(text) if lvl == 2 and name == "decisions"]
    if decisions:
        at = decisions[0]
        return text[:at] + section.rstrip("\n") + "\n\n" + text[at:]
    return text.rstrip("\n") + ("\n\n" if text.strip() else "") + section


def set_issue_plan(cfg, runner, number, section_text, terms):
    """Write a `## Developer Plan` into the issue body (privacy scan first)."""
    findings = scan.scan_text(section_text, terms, cfg.data["privacy_allow"])
    if findings:
        raise TaskError("plan not changed; privacy scan found: "
                        + "; ".join(scan.describe(findings)))
    body, link = _linked(runner, number, cfg.data["docs"]["dir"])
    if link is not None:
        raise TaskError(f"issue #{number} still has a 'Plan:' link; "
                        f"run 'baton plan migrate {number}' first")
    new = set_plan(body, section_text)
    _save_issue(runner, number, new)
    return plan(new)


_REPLAN_LINE = re.compile(r"^\s*REPLAN from task (\d+(?:\.\d+)?)\s*$", re.M)


def _task_key(task_id):
    return tuple(int(part) for part in str(task_id).split("."))


def replan_pending(comments, task_id, trusted):
    """The open REPLAN that refuses ticking `task_id`, or None.

    Among comments by `trusted` logins, the newest one that is a developer status comment
    holding a `REPLAN from task <m>` line or an orchestrator decision comment decides: a
    REPLAN refuses task `m` and later ones, a decision clears it."""
    replan = f"{gate.MARKER}developer:status -->"
    decision = f"{gate.MARKER}orchestrator:decision -->"
    trusted = list(trusted)
    for item in reversed(list(comments or [])):
        if not has_login(item.get("author"), trusted):
            continue
        body = item.get("body") or ""
        first = body.lstrip().split("\n", 1)[0].strip()
        if first == decision:
            return None
        if first == replan:
            found = _REPLAN_LINE.search(body)
            if found:
                if _task_key(task_id) >= _task_key(found.group(1)):
                    return {"from": found.group(1), "url": item.get("url")}
                return None
    return None
