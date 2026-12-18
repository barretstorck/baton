# Baton

A Claude Code plugin that runs software sprints on a forge repository: an orchestrator agent
dispatches developer agents in parallel, has a reviewer agent review each pull request, merges
the approved ones, and writes a retrospective. The forge holds all state, so any session can resume a sprint.

The workflow is adapted from the GitLab handbook's
[Engineering Workflow](https://handbook.gitlab.com/handbook/engineering/workflow/) and
[Product Development Flow](https://handbook.gitlab.com/handbook/product-development/how-we-work/product-development-flow/).

The review loop is adapted from the [superpowers](https://github.com/obra/superpowers) plugin by
Jesse Vincent (MIT): its code-review skills, plans of small tasks from its `writing-plans` skill,
and a fresh developer per task from its plan-execution skills. See
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

- Original design and plans (kept as history): [docs/superpowers/](docs/superpowers/)

## Status

Baton is young and changes quickly; it is developed in its own sprints. It has run sprints on
several real repositories, all on GitHub. Baton has no version number: Claude Code identifies the
installed build by the commit SHA of `main`, shown as `version` in
`~/.claude/plugins/installed_plugins.json` and in the cache folder name.
`claude plugin update baton@baton` installs the newest commit.

## Install

Requirements: [Claude Code](https://docs.claude.com/en/docs/claude-code), `git`, on GitHub the
[GitHub CLI](https://cli.github.com/) (`gh`) signed in to an account that can push to your
repository (Forgejo and GitLab need no forge CLI, see [Forgejo](#forgejo) and [GitLab](#gitlab)), and Python 3.11 or newer (CI tests 3.12). `baton` runs the first Python that is new
enough: `$BATON_PYTHON` when set, then each `python3` on `PATH` in order, then `python3.11` and
later names, so an older system `python3` earlier on `PATH` is skipped. [Forge](#forge) says which
forges Baton knows and how it picks one.

    claude plugin marketplace add barretstorck/baton
    claude plugin install baton@baton

Then, in Claude Code inside your repository, run `/baton:init` to write `.baton/brief.md`, create
the labels and install the git hooks, and `/baton:sprint-plan` to plan a first sprint.

### Forgejo

For a repository on a Forgejo instance, set up in this order:

1. Name the forge. In `.baton/brief.md` set the `forge:` key:

       forge:
         kind: forgejo
         url: https://forgejo.example
         draft_prefix: "WIP:"   # optional

   For a private host, put a `forge: forgejo https://forgejo.example` line under `## Hosts` in
   the local brief `~/.baton/<owner>-<repo>/brief.local.md` instead.
2. Give Baton the maintainer's token, from an account with write access to `owner/repo`. Its
   scopes are `write:issue`, `write:repository`, `read:user` and `read:organization`. Baton reads
   it from `FORGEJO_TOKEN`, then `token_path` in the `[forgejo]` table of
   `~/.baton/<owner>-<repo>/identity.toml`, then the file `~/.baton/<owner>-<repo>/forgejo-token`;
   the first that is set wins. Prefer a file over an exported variable, which agent shells inherit.
3. Run `baton doctor`. Its `forge:` line should pass.
4. Run `/baton:init`. It creates the labels through `baton labels`, as on GitHub.
5. Optionally, give the roles their own bot users (the baton and reviewer bots), set up as in
   [docs/forgejo-identity.md](docs/forgejo-identity.md).

GitHub App identities are not used on Forgejo. [Forge](#forge) lists the behaviours that differ.

### GitLab

For a project on gitlab.com or a self-managed GitLab, set up in this order:

1. Name the forge. On `gitlab.com` there is nothing to do: the `origin` URL decides. On a
   self-managed host (GitLab 17.0 or newer), set the `forge:` key in `.baton/brief.md`:

       forge:
         kind: gitlab
         url: https://gitlab.example

   For a private host, put a `forge: gitlab https://gitlab.example` line under `## Hosts` in
   the local brief `~/.baton/<folder>/brief.local.md` instead. GitLab has no `draft_prefix`
   key: drafts are the `Draft:` title prefix.
2. Give Baton the maintainer's personal access token with scope `api` (`read_api` is read-only
   and cannot write), from an account with at least the Developer role on `group/repo`. Baton
   reads it from `GITLAB_TOKEN`, then `token_path` in the `[gitlab]` table of
   `~/.baton/<folder>/identity.toml`, then the file `~/.baton/<folder>/gitlab-token`; the first
   that is set wins. `<folder>` is the owner with `/` as `-`, then `-`, then the repository, so
   `group/sub` and `repo` give `~/.baton/group-sub-repo/`. Prefer a file over an exported
   variable, which agent shells inherit.
3. Run `baton doctor`. Its `forge:` line should pass once the token is set; with no token it
   warns without failing.
4. Run `/baton:init`. It creates the labels through `baton labels`, at project level.
5. Optionally, give the roles their own bot tokens, set up as in
   [docs/gitlab-identity.md](docs/gitlab-identity.md): project access tokens on self-managed
   GitLab or paid gitlab.com, machine users with personal access tokens on gitlab.com Free.

GitHub App identities are not used on GitLab. [Forge](#forge) lists the behaviours that differ.

## Safety

Baton's agents act with **your** `gh` and `git` credentials: they push branches, comment, label,
and merge pull requests. The publish gate and the git hooks catch mistakes (private details in
published text, state changes without a marker comment), but they are not a sandbox; see
[Rules the gate enforces](#rules-the-gate-enforces-in-a-baton-repository) and
[SECURITY.md](SECURITY.md). Only issues written by a maintainer enter a sprint, and only the
maintainer's comments count as answers. An issue is *outside* when its author is not a maintainer
or its body has a line `Origin: outside (@<author>)`; it enters a sprint only with a comment that
is exactly `/baton ready` or `/baton ready <hash>`, unmarked, from a maintainer; the hash is the one `baton ready-check <N>` prints on its `approve with:` line. A hashed approval holds while the description (task ticks aside) is unchanged, on any forge, and stops counting when the description changes; where the edit history is readable, the edit-history rule below still applies to it too. A plain `/baton ready` stops counting when someone other than a maintainer or Baton edits the body after it, which needs the forge's edit history (on GitLab it comes from the `changed the description` system notes, so a plain `/baton ready` works there as on GitHub); where the forge keeps none (Forgejo), a plain `/baton ready` does not count and the maintainer posts the hashed form. After an edit, a maintainer approves again. At tier 2, a maintainer's assignment of the issue to the machine user approves it like a plain `/baton ready`, under the same edit rule. Agents can only post marker comments
through `baton comment`, but a raw comment an agent writes with `gh` looks like yours, so until
agents have their own login (#150) this rule is only as strong as that interim. Try it on a
repository you can afford to experiment on first. The triager is the only agent that reads outside
text raw; it may only run a short list of commands and writes only through `baton triage apply`. Triaged bugs are reproduced by the refiner in the sandbox only, and an issue from outside still needs a maintainer's `/baton ready` comment.

## Identity tiers

By default (tier 0) every agent write is made with your own `gh` login. At tier 1 writes are made
as two GitHub Apps, so they show as bots. Tier 1 is opt-in: write
`~/.baton/<owner>-<repo>/identity.toml` (mode 0600), and Baton signs a short-lived installation
token for each write (the private key is read only by `openssl`, never by Baton). The file is
absent at tier 0. A file that exists but is malformed fails closed; it is not read as tier 0.

    [baton]
    app_id = 123456
    installation_id = 7890123
    key_path = "~/.baton/keys/baton.pem"
    # login = "baton[bot]"            # optional; must be an App login

    [reviewer]
    app_id = 123457
    installation_id = 7890124
    key_path = "~/.baton/keys/reviewer.pem"
    # login = "baton-reviewer[bot]"   # optional

A `login` must be an App login (`<slug>[bot]`); a plain name is refused.

The `reviewer` role writes as the reviewer App; every other role writes as the `baton` App, with no
fallback to your login. Permissions: `baton[bot]` has issues, pull requests and contents write;
`baton-reviewer[bot]` has pull requests write and contents read, and no issues permission. At tier 1 the
developer's commits are by `baton[bot]` (worktree-local config, set by `baton identity worktree`),
its pushes use the `baton` App token (`baton push`), and the draft pull request is opened by the
`baton` App. Merging stays on your login. At tier 1 or higher `baton review post` posts the verdict as a GitHub review by the reviewer App (approve: Approve; changes and replan: Request changes; blocked: Comment), and at tier 2 it then removes a pending review request for the machine user; at tier 0 it stays a comment. From Claude Code 2.1.290, the gate rewrites a raw `gh` write an agent runs as one command (optionally after `cd <dir> &&`) to `baton exec --role <role> gh ...`, so it is made as the App; other writes (scripts, pipelines, other compound commands, `glab`, `tea`) still use your login. An agent that types `baton exec` itself may only name its own role (`--role` must equal the role the gate derives from the agent type, and is required for every agent but the orchestrator); the gate refuses any other. This is a guardrail against mistakes, not a boundary against deliberate evasion. If your permission rules list `gh` commands, add `Bash(baton:*)` to `permissions.allow`, because the rules see the rewritten command. `baton config` shows the active tier under `identity`. `baton doctor` prints the tier and checks each
App (its login on GitHub, a minted token, and that the installation includes the repository); it
exits non-zero on a failure. At tier 2 it also checks that the machine user can be assigned on the repository, and fails when it cannot. Creating the Apps and checking the setup is #179.

Tier 2 adds a machine user: a plain GitHub account the maintainer invites as a collaborator, so
issues can be assigned to it and reviews requested from it. Baton stores no token for it. It needs
a `[baton]` entry, and `baton config` shows tier 2 under `identity`. Add a `[machine]` table to
`identity.toml`; `login` is its only key:

    [machine]
    login = "baton-user"

A maintainer's assignment of an issue to the machine user approves an outside issue like
`/baton ready` (an assignment by anyone else is ignored), and `baton sprint-status` reports it as
`assigned_to_baton`. A maintainer's review request for the machine user on a pull request sets
`review_requested` in `baton sprint-status`, and the orchestrator dispatches a new review; the new
review clears it.

Keep the keys from agents. The private keys and `identity.toml` sit under `~/.baton/`, readable by
the user the agents run as. Add these two rules to `permissions.deny` in your user settings,
`~/.claude/settings.json` (merge them into an existing `deny` list):

    {
      "permissions": {
        "deny": [
          "Read(~/.baton/**/*.pem)",
          "Read(~/.baton/**/identity.toml)"
        ]
      }
    }

They go in your user settings, not the project's, because the files live under your home directory
and the rules then apply in every project; a project `.claude/settings.json` would cover one
repository only. The rules cover the Read, Grep and Glob tools and the `cat`, `head`, `tail` and
`sed` commands and `< file` redirections in Bash. They do not cover a command that reads a file
without naming it (for example `grep -r` from `~/.baton`) or a script that opens the file itself.
Baton still reads both files, because it does not go through Claude Code's tools. The rules do not
deny the whole directory, since agents may need `sprint.log` and `triage.log` there. See
[SECURITY.md](SECURITY.md) for the residual risk.

## Plans of small tasks

Every tool call sends an agent's whole conversation to the model again, so an agent that works a
whole issue grows large and expensive: in the second sprint, single developers reached 300K to
680K tokens and two of them used a 5-hour quota window in about an hour. So:

- `refine` writes a plan into the issue body (except for spikes) under `## Developer Plan`: one
  checkbox line per task (`- [ ] Task <n>: <title>`) with the brief in a `<details>` block, so the
  issue's progress bar follows the tasks. Acceptance criteria are plain lists. The plan holds
  numbered tasks, each a short brief with the files, the exact signatures it uses and provides,
  the lines to port from, and the check that proves it done. The body is limited to 65536
  characters; a longer one is refused and the issue must be split.
- The sprint gives **each task to a fresh developer**, one after another on the issue's branch.
  No developer's conversation grows large. A developer ticks its task in the issue body
  (`baton task done issue`) and pushes its code; the orchestrator confirms the tick.
- `merge-pr` merges the pull request; the branch holds no plan file. Sprint retrospectives
  go to `<docs.dir>/retros/`. Older issues: a plan on `refs/plans/<N>`, on a branch or in a legacy
  `## Plan` section is moved into the body by `baton plan migrate`.
- The reviewer runs when every task is ticked and the pull request is ready. What it wants fixed is a `## Tasks`
  checklist in its review, worked the same way, one developer per task.
- A spike has a timebox: `spike.tokens` and `spike.minutes` in the brief give the allowed ranges, the refiner writes a `Timebox:` line in the spike, and the researcher stops at either limit. With no range for either part the refiner writes no `Timebox:` line and a spike has no limit; `baton doctor` warns about this.
- `baton usage` measures the result per issue and role from the local transcripts, and the
  retrospective includes its table. Transcripts record output tokens while streaming, so `baton usage` undercounts output: its `Output>=` column and the JSON `output_lower_bound` are lower bounds. Spike budgets (`baton budget`) therefore rest on input and cache tokens. It counts hand-check subagents under the `hand-check` role.

### Hand checks

A hand check is a manual check a task needs that no test can do, such as running a build on a
particular machine. The task carries a `Hand check:` line (what to run, on which machine, and the
expected result) and a `Result:` line.

A repository describes its hand-check machine in the local brief's `## Hand checks` section
(`~/.baton/<owner>-<repo>/brief.local.md`), never in the committed brief.

Baton enforces it:

- `baton ready-check` refuses a hand-check task without a `Result:` line, and `baton tasks issue`
  lists hand-check tasks.
- The developer runs the hand check on the pushed head, returns `BLOCKED` when it cannot run it,
  and restores the machine before reporting.
- The reviewer never sets aside a hand-check criterion and asks for a repeat on the reviewed head.
- Neither the orchestrator nor the parent session runs a hand check. One outside a plan or review
  task goes to a `baton-developer` subagent dispatched with `Hand-check pull request <P> (issue <N>).`;
  it writes the results where the tasks' `Result:` lines name and returns a short `CHECKED` summary.
  `baton usage` counts those subagents under the `hand-check` role.

## How a pull request gets merged

1. Developer agents do the issue's plan, one task each, pushing to the branch; the pull request
   stays a draft.
2. Once the last plan task is ticked, the orchestrator marks the pull request ready, so CI runs
   on the finished work, and dispatches a reviewer agent straight away; it does not wait for CI.
3. The reviewer starts the full verification and a wait for CI in the background, reads the code
   while they run, then waits once for both. It turns every failure (tests, CI, lint) into a fix
   task, and classifies each as caused by the change, flaky, failing on the default branch, or
   environmental. It posts one review: `approve`, or `changes` with a `## Tasks` checklist of
   what to fix in this pull request and follow-up issues for the rest, or `blocked` when the
   only failures are default-branch or environment ones, or `replan` when the plan itself is the
   problem: the issue goes back to refinement, the refiner revises the open tasks against the branch,
   developers continue on the same branch, and a replan counts as a review round. If the same tests fail in two reviews
   in a row, the pull request goes to the maintainer instead of another fix round.
   A `changes` review turns the pull request back into a draft while its fix tasks are worked,
   and it is marked ready again after the developer's reply, so CI runs once per round.
4. On `changes`, one developer per task fixes it or declines it with a reason, the orchestrator
   posts the reply, and the reviewer looks again, up to `review.max_rounds` rounds before the
   maintainer is asked. An approval is refused while any task is open.
5. Once approved, `baton merge-pr` merges it after checking CI and that the approval still
   covers the head commit.

## Custom refs: spike prototypes

Baton keeps some work in custom refs, which no branch or pull request holds. A spike that writes prototype code keeps it in the custom ref `refs/spikes/<N>`, where `<N>` is the
spike's issue number. No pull request and no branch is left behind; the findings comment ends with
a `Prototype:` link to the commit.

- Fetch one with `git fetch origin refs/spikes/<N>`. A normal clone does not fetch these refs, and
  `git push --mirror` from such a clone deletes them on the remote.
- GitHub rulesets cover only branches and tags, so anyone with write access can delete a spike ref.
- **Before making a repository public**, list the refs with `git ls-remote origin 'refs/spikes/*'`
  then review them or delete them with
  `git push origin --delete refs/spikes/<N>`. A deleted ref breaks its
  findings link, but the findings text stays. Deleting a ref does not erase the commits:
  GitHub can still serve them by SHA from cached views, forks and old pull request refs
  (`refs/pull/*`, including earlier spike drafts) until GitHub Support runs a garbage collection.

## Skills

| Skill | Purpose |
|---|---|
| `/baton:init` | Set a repository up: brief, labels, private files, git hooks |
| `/baton:triage <issue>` | Classify one new issue: spam, duplicate, support, unclear or a real bug, feature, maintenance or spike item; used by the `baton-triager` subagent |
| `/baton:refine <issue>` | Bring an issue up to the definition of ready, including its plan |
| `/baton:sprint-plan` | Plan a sprint with the maintainer and create its milestone |
| `/baton:sprint` | Work a sprint: dispatches the orchestrator agent in the background, which reports progress in the session, dispatches developers and reviewers, merges and writes the retrospective |
| `/baton:develop` | Do one task: a plan task or a review task (used by the `baton-developer` subagent) |
| `/baton:research <issue>` | Do one spike and post its findings (used by the `baton-researcher` subagent) |
| `/baton:review <pr>` | Review one pull request and post a verdict (used by the `baton-reviewer` subagent) |

Each of the five roles (triager, refiner, researcher, developer, reviewer) has its own `model`
and `effort` in the brief. The defaults are Haiku for the triager, Opus for the refiner,
researcher and reviewer, and Sonnet for the developer, all at medium effort. The triager (`baton-triager`) runs on Haiku at medium effort, configured by `triager` in the brief. The allowed models
are `opus`, `sonnet`, `fable` and `haiku` (efforts: `low`, `medium`, `high`, `xhigh` or `max`). Medium is the default because a
developer's thinking is about half of its context and every call re-reads that context, so
thinking is the largest single cost of a sprint. The researcher has web access; the developer has no web tools. For bulk refinement, dispatch
`baton-refiner` agents with at most about three issues each.
The refiner runs in its own worktree, where it can build the project and run quick experiments; for a
`type:bug` issue it reproduces the bug and writes a `## Diagnosis` section into the description.

The `follow_ups` setting says where each follow-up goes, by severity (`critical`, `important`,
`minor`). The placements are `deliverable`, `stretch`, `goal` (join as `stretch` only when it
serves the sprint goal, else backlog), `backlog` (`status:refinement`, outside the sprint) and
`skip`. The defaults are `critical: deliverable`, `important: goal`, `minor: skip`.
`follow_ups.scheduled` sets the same for scheduled runs (defaults `critical: deliverable`,
`important: backlog`); a severity missing there uses the interactive value. With no open sprint
everything but `skip` goes to the backlog, and a rule in the milestone description overrides the
brief for that sprint.

Typical use:

    /baton:sprint Pick issues that can be completed within 1 day. Use up to 4 parallel subagents.

Unattended runs are described in [docs/scheduling.md](docs/scheduling.md).

Where agents keep scratch files is described in [docs/scratch-files.md](docs/scratch-files.md).

## Commands

`baton <command> --help` prints a command's usage.

Skills, agents and references call only `baton` subcommands to read from and write to the forge. The references are `references/commands.md` (core), `references/commands-shared.md` and one `references/commands-<role>.md` per role; `references/forge-forgejo.md` holds the Forgejo notes and `references/forge-gitlab.md` the GitLab notes.

| Command | Purpose |
|---|---|
| `baton config` | Print the resolved settings from `.baton/brief.md`, and the `identity` tier |
| `baton identity worktree` | At tier 1, set this linked worktree's commit author to `baton[bot]` (worktree-local git config); no-op at tier 0; on a Forgejo repository it refuses with exit 1 when GitHub Apps are configured (use the machine-user tier) and is still a no-op at tier 0 |
| `baton identity rotate` | On GitLab, rotate each role token in `identity.toml` (`[gitlab.baton]`, `[gitlab.reviewer]`) with GitLab's self-rotate endpoint for its kind, 365 days ahead, and rewrite the token file atomically with its permissions kept; the maintainer's token is never rotated; the tokens need the `api` or `self_rotate` scope; prints `rotated ...` lines, exits 1 if any table fails, and is refused on other forges |
| `baton exec [--role <role>] gh <args...>` | Run `gh` with the role's App token in the child's environment only (tier 1), or unchanged (tier 0) |
| `baton push <source>:refs/heads/<branch>` | Push to `origin` (tier 0) or over HTTPS with the `baton` App token (tier 1). Refuses (exit 1) a destination outside `refs/heads/`, the default branch, a leading `-` or `+`, an empty source, or a refspec containing `*`, `^`, `?`, `[`, `\` or whitespace; the destination must pass `git check-ref-format`, and at tier 0 `origin` must be the repository `gh repo view` resolves |
| `baton doctor` | Print the identity tier and check each App (login, token, repository access); also warns when the brief gives spikes no `tokens` or `minutes` range (the warning does not change the exit code); on a GitLab repository it checks `/api/v4/version` (see `forge:` below) and warns when a role token expires within 30 days, suggesting `baton identity rotate`; on a Forgejo repository it first checks `forge.url`'s scheme and port against the origin, then probes `GET /api/forgejo/v1/version` with the Forgejo token when one is configured (a 401 or 403 without a token fails with a line saying the instance requires sign-in), prints a skipped line for the GitHub-only `app` and `machine` checks, and it refuses an origin on an unknown host; exits 1 on a failure (the skip lines do not change the exit code) |
| `baton labels [--create]` | Check or create the labels Baton uses |
| `baton labels --list` | Print the repository's labels as JSON (`name`, `color`, `description`); needs no `.baton/brief.md`, so it works before `/baton:init` |
| `baton repo view [--json <fields>]` | Print the repository as JSON (default fields `nameWithOwner,owner,name,defaultBranchRef`); needs no `.baton/brief.md` |
| `baton issue list [--state open\|closed\|all] [--search <words>] [--label <l>] [--milestone <title>] [--limit <n>] [--json <fields>]` | Print issues as JSON (defaults: state `open`, limit 30, fields `number,title,state,labels`). Other fields: `author`, `createdAt`, `assignees`; any other field prints the usage and exits 64. Needs no `.baton/brief.md` |
| `baton triage read <issue> [--json <fields>]` | Print an issue as JSON with nothing withheld (default fields `title,body,labels,author,comments`); for the triager only, other agents use `baton issue read` |
| `baton pr list [--state open\|closed\|all] [--head <branch>] [--limit <n>] [--json <fields>]` | Print pull requests as JSON (defaults: state `open`, limit 30, fields `number,title,headRefName,isDraft`) |
| `baton pr view <pr> [--json <fields>]` | Print a pull request as JSON (default fields `number,title,state,isDraft,headRefName,headRefOid,url`) |
| `baton pr checks <pr>` | Print one row per CI check of the pull request as JSON (`[]` when there are none) |
| `baton run log <run-id>` | Print the log of a run's failed steps; not supported on Forgejo or GitLab (exit 2) |
| `baton set-status <issue> <status:name>` | Switch an issue's status label |
| `baton install-hooks` | Install the `pre-commit` and `pre-push` privacy hooks. The hooks find the current install through `installed_plugins.json`, so a plugin update needs no re-install; run it again only when the gate or a hook says the hooks are missing |
| `baton verify <pr> <worktree>` | Run the brief's `verify.command` on the pull request's head; prints the result, the log path and the last 40 lines |
| `baton sandbox run <command...>` | Run a command through the local brief's `## Sandbox` template in a fresh checkout of the default branch; prints the exit status, log path and last 40 lines; an error when no sandbox is configured |
| `baton sandbox check` | Check a sandbox is configured: prints `configured` or `none`; exit 0 for `configured`, 1 for `none` |
| `baton sprint-metrics <milestone> [--since <UTC ISO time>] [--dir <projects dir>]` | Print the seven sprint metrics (`duration_days`, `issues_worked`, `issues_completed`, `issues_missed`, `plan_tasks_done`, `spikes`, `tokens`) for the retro's `## Metrics` section |
| `baton merge-pr <number>` | Check the review, CI and the rest, then merge; suggests `baton clean` when more than `clean.hint_worktrees` (default 10) agent worktrees are under `.claude/worktrees` |
| `baton comment <issue\|pr> <number> <role> <kind> <file \| ->` | Scan, stamp and post an agent comment |
| `baton triage apply <issue> <decision.json>` | Check a triager's decision, then act on it. Keys: `category` (spam, duplicate, support, unclear, feature, bug, maintenance, spike, unsure), `duplicate_of`, `priority`, `severity` (bugs only), `repair` (bugs only, a JSON boolean), `comment`, `summary` (symptom, expected, actual, area, version, type). Refuses a label outside the known set, a missing, same or unknown `duplicate_of`, a severity or `repair` on a non-bug, `spike` for an issue without `type:spike`, or feature, bug or maintenance for one with it, a comment that fails the privacy scan or links outside the repository and its docs, and a summary with code blocks, commands, links or over-long fields. Integers: `priority` and `severity` 1 to 4, `duplicate_of` a JSON integer (a string such as `"2"` is refused). Summary values: one non-empty line, no backtick or link, not starting with `$` or `#!`, first word not `curl`, `wget`, `sudo`, `rm`, `sh`, `bash`, `git`, `gh`, `baton`, `pip`, `npm`, `python` or `python3` unless it is the repository's own name; limits `symptom`, `expected`, `actual` 300, `area` 80, `version`, `type` 40; `comment` 2000. Lists every format problem in one refusal. Spam: `closed:spam` and lock. Duplicate: `closed:duplicate` with back-links. Support: comment, then `closed:support`. Unclear: comment, then `awaiting-feedback`. Feature, bug, maintenance, spike: type label, `priority:`, `severity:` (bugs), `status:refinement`, and a `## Triage summary` section (with `Origin: outside (@author)` for a non-maintainer). A bug with `repair: true` also gets `broken-default-branch` and priority 1, overriding `priority`. Unsure: notifies the maintainers (`triage-unsure`). It never closes a maintainer's issue. |
| `baton issue read <issue>` | Print an issue for an agent: title, labels, body and comments. Text by non-maintainers is replaced by `[untrusted text from @<author> withheld; see Triage summary]`; the `## Triage summary` and `## Developer Plan` of an outside issue are kept. Agents read issue text with this command, never with `gh issue view` |
| `baton issue create\|edit ...` | Create or edit an issue (`--title`, `--label`, `--add-label`, `--remove-label`, `--milestone`, `--body-file`). Agents write issues with it. Scans the text first |
| `baton pr create\|edit\|ready ...` | Create, edit or mark ready a pull request. Agents write pull requests with it. `create` from a detached HEAD finds the pushed branch itself (`--head <branch>` otherwise). Scans the text first |
| `baton milestone create\|edit ...` | Create a milestone, or edit its title, description, due date or state |
| `baton close <issue\|pr> <number> <role> <reason-file \| ->` | Post a `baton:<role>:closed` marker comment with the reason, then close. Agents close with it, giving the reason as a heredoc on standard input; it also takes `--reason`, `--duplicate-of` and `--lock`. On a Forgejo repository `--lock` is refused with exit 1 before anything is written, and a close without `--lock` works. |
| `baton reopen <issue\|pr> <number> <role> <reason-file \| ->` | Post a `baton:<role>:reopened` marker comment with the reason, then reopen. Agents reopen with it, giving the reason as a heredoc on standard input |
| `baton review state <pr>` | The pull request's review state at its head commit |
| `baton review post <pr> <approve\|changes\|blocked\|replan> <sha> <file \| ->` | Post a review of that commit |
| `baton answers <issue>` | The latest agent question and the maintainer's replies |
| `baton triage queue` | List what a scheduled triage run should do. Prints JSON: `first_run`, `since`, `batch` (up to `triage.max_per_run` oldest pending issue numbers), `waiting`, `overdue` (the oldest waiting issue once it has waited 24 hours, else null) and `stale` (`awaiting-feedback` issues quiet for `triage.stale_days`). The first run records the start time in the Baton home folder and triages nothing; on that run `skipped` lists the open issues created at or before the start time that have no status label, `closed:*` label, `awaiting-feedback` or `needs-maintainer`, oldest first (later runs print `[]`). Writes nothing else. |
| `baton notify <issue> <cause> <file \| ->` | Add `needs-maintainer` on every call, also when the comment is skipped, and post one `status` comment mentioning the maintainers, once per issue per cause (only an earlier notify `status` comment by a maintainer or a Baton login counts; an outside comment carrying the marker does not suppress it) (`stuck`, `approval`, `triage-unsure`, `spike-infeasible`, `repro-skipped`, `rule`); prints the URL, `already notified; labelled` (label added now) or `already notified` (label already there). `/baton:open-questions` is unchanged |
| `baton notify --rules` | Run `notify` with cause `rule` for each open issue matching the brief's `notify:` severities or labels; one line per issue |
| `baton open-questions` | List open issues waiting on the maintainer (unanswered question, `status:blocked` or `needs-maintainer`) as JSON, most pressing first |
| `baton ready-check <issue>` | The mechanical half of the definition of ready; at tier 2 it counts a maintainer's assignment to Baton as approval of an outside issue and prints a `note:` line for an assignment by someone else, which is ignored |
| `baton tasks <issue\|pr> <number>` | An issue's plan tasks, or the latest review's tasks, as JSON |
| `baton task start issue <number> <task>` | Mark a plan task as in flight (the developer): posts a status comment and prints the run |
| `baton task release issue <number> <task> <run>` | End that record when the developer returns something other than `DONE` |
| `baton task done <issue\|pr> <number> <task>` | Tick one task: in the issue body's plan for an issue (the developer), in the review for a pull request (the orchestrator) |
| `baton plan replace <issue> <from-task> <file \| -> [--drop]` | Replace a plan's open tasks from that number on |
| `baton plan insert <issue> <before-task> <file \| ->` | Insert new tasks before that task number; later open tasks are renumbered (and their `task <n>` references shifted) |
| `baton plan against <issue> <sha>` | Set the `Written against:` commit of the body plan (the refiner, after a replan) |
| `baton plan set <issue> <file \| ->` | Write the `## Developer Plan` section into the issue body (the refiner); `plan commit`, `link` and `pin` are deprecated no-ops |
| `baton plan migrate <issue>` | Convert an older plan into `## Developer Plan` |
| `baton usage [--repo <owner/repo>] [--since <time>] [--json]` | Quota use per issue and role, from local transcripts; `Output>=` and `output_lower_bound` are lower bounds (transcripts record streaming-time output tokens) |
| `baton orchestrator-agent [--dir <projects dir>]` | The agent ID of the `baton:baton-orchestrator` subagent of the current Claude Code session (from `CLAUDE_CODE_SESSION_ID` and the local transcripts); exit 1 for none |
| `baton hook` | The PreToolUse hook Claude Code runs on every tool call: the publish gate for Bash and MCP calls and the spike token limit (`baton budget`), in one process; not run by hand |
| `baton budget` | Checked through `baton hook`, not run by hand; keeps a per-agent offset file in the temp directory so each call reads only the new transcript lines: blocks a researcher's tools once the `Timebox:` token limit in its prompt is spent, except `baton comment`; the limit rests on input and cache tokens, as output is undercounted |
| `baton compact-reminder` | A SessionStart hook, not run by hand: after any compaction it reminds the sprint orchestrator to run `baton sprint-status` before acting (the hook cannot tell which agent compacted, so the text is conditional) |
| `baton sprint-capacity <days> [--retros <n>]` | Read the last retros' `## Metrics` (3 by default) and propose somewhat less than their average issues and plan tasks for `<days>`, as JSON |
| `baton sprint-order <issue>...` | Put spikes first in the given order, apply `spike.max_per_sprint` and list the spikes it left out (`order`, `spikes`, `left_out`, `cap`), as JSON; exit 64 for no argument or a number that is not an open issue |
| `baton sprint-status [milestone]` | The sprint's state and what may be dispatched now, as JSON; `bump_conflicts` lists names that two or more open issues' plans bump (`Bumps:` lines), with `progress.<N>.bumps`; `waiting_links` gives each `waiting_on_maintainer` issue's question comment URL and `progress.<N>.next_task_url` links the next plan task; `issues[].assigned_to_baton` and `in_review[].review_requested` (tier 2 only) report a maintainer's assignment to, and review request for, Baton; `in_flight` and `progress.<N>.in_flight` (tasks started with no tick or release; stale after `developer.in_flight_minutes`, default 120, with no push); `blockers_outside` lists the open blockers of sprint issues that are not in the milestone; `progress.<N>.stale`, `branch_behind` and `merge_first` report plans naming missing paths (a ready issue with two or more is held for re-refinement) and branches far behind the default branch |
| `baton clean` | Remove leftover agent worktrees (kept: an open issue's branch, a lock held by a live process, unmerged detached work; uncommitted files are removed with the worktree) and the log folders of closed or merged pull requests; exit 1 if a worktree could not be removed |
| `baton lock <acquire\|release>` | Stop two scheduled runs overlapping |

## Full verification

The reviewer runs the repository's full suite with `baton verify`; developers run only each task's `Check:`.
Set `verify.command` (and `verify.timeout_minutes`) in `.baton/brief.md`. Local verification and CI are two
settings, which give four cases:

| `verify.command` | `merge.allow_no_ci` | What a merge needs |
| --- | --- | --- |
| set | false | a green local verification recorded in the review, and green CI |
| set | true | a green local verification recorded in the review; no CI exists |
| empty | false | green CI only |
| empty | true | neither (not recommended) |

Each run writes its log and a result file to `<BATON_HOME or ~/.baton>/<owner>-<repo>/logs/pr-<number>/`, outside
every checkout; `baton merge-pr` deletes the folder after a merge. The result goes into the review's marker
(`baton review post` refuses an approval unless it is `green`), and `baton pr-state` and `baton sprint-status`
show it as `verify`. With `review.required: false` no review carries the result, so `verify` reads `none`.
When an approved pull request's head moves only by merging the default branch in, the reviewer re-approves it briefly: it runs `baton verify` again and posts a new review for the new head.

## Maintainers

`maintainers` in `.baton/brief.md` lists the GitHub logins whose comments, reviews, approvals and
issues Baton trusts (default `[]`, meaning the repository owner alone). At tier 0 agents post
under a maintainer's login, so every login on the list can answer questions, approve a merge with
`/baton approve` and write issues that are ready to develop. Maintainers are matched by exact
login (case-insensitive). Baton logins match only in bot form (`x[bot]`, `app/x`, or the bare slug
reported as a Bot), so a person whose login is an App's slug is never trusted as that App. `gh ... --json comments`
reports an App comment's author as the bare slug with no type, so at tier 1 Baton looks up the
author type of such comments with one REST call per issue or pull request
(`repos/{owner}/{repo}/issues/<n>/comments`) and only then matches them; no call is made at tier 0
or when no author's login is an App's slug. At tier 1
agent comments come from the Baton logins instead. Baton trusts those for marker comments
(questions, decisions, replies) and for issue authorship, but never for answers, `/baton ready` or
`/baton approve`; those stay with the maintainers. Review and verify markers count only from the
maintainers and the reviewer App, never from `baton[bot]`.
`baton config` prints the resolved list. Log folders and API
paths still use the repository owner.

## Forbidden diff patterns

`forbid_added` in `.baton/brief.md` maps a path glob to a regular expression, for example
`"pyproject.toml": "per-file-ignores"` (default `{}`). The `pre-commit` and `pre-push` hooks refuse a
commit or push that adds a line matching the expression in a file matching the glob, and name the
line; `baton merge-pr` repeats the check over the whole pull request diff. A plan that needs such a
line says so with `Allows: forbid_added "<glob>"` (the glob as written in `forbid_added`); only
then is that rule skipped. Inline `# noqa` comments are not judged.

## Forge

`forge:` says which forge hosts the repository. In `.baton/brief.md` it is `kind:` (`github`, `forgejo` or `gitlab`) and `url:` (`https://<host>`), plus on Forgejo an optional `draft_prefix:` (the title prefix that marks a draft pull request, default `WIP:`); in the local brief a `forge: <kind> <url>` line under `## Hosts` does the same for a private host. If both are set and differ, the command refuses. Without the key, the `origin` URL (https, `ssh://` or scp-style) decides: `github.com` is GitHub, `gitlab.com` is GitLab, a host equal to the host of `forge.url` is that forge, and any other host is refused with a message to set `forge:`. Baton never guesses. `baton doctor` first checks that `forge.url` has the same scheme and port as the origin, so the token never goes to a cleartext URL or another port, then confirms a Forgejo host with `GET /api/forgejo/v1/version` (Gitea does not serve it). The probe sends the Forgejo token (from `FORGEJO_TOKEN`, `token_path` in the `[forgejo]` table of `identity.toml`, or the `forgejo-token` file) as an `Authorization: token` header when one is configured, and never follows a redirect. Without a token, an instance that answers 401 or 403 gives a `forge: FAIL:` line saying it requires sign-in; a token it refuses also fails, naming only the HTTP status. `baton doctor` prints `forge: FAIL: ...` and exits 1 when it does not answer or the host is refused. On Forgejo, `baton doctor` also prints `app: skipped` and `machine: skipped` lines for the checks that only exist on GitHub, and the exit code comes only from the forge line. On GitLab the origin may have nested groups (`group/sub/repo`) and an ssh port (`ssh://git@host:2222/group/repo.git`); the local folder is `~/.baton/<owner with / as ->-<repo>/`, so `group/sub` and `repo` give `~/.baton/group-sub-repo/`. `baton doctor` recognises GitLab by the `X-Gitlab-Meta` header, reads version and plan from `/api/v4/version` with the token from `GITLAB_TOKEN`, `[gitlab] token_path` or `gitlab-token`, and refuses versions below 17.0; with no token configured it warns and does not fail the exit code. `baton close --lock` and `baton identity worktree` with GitHub Apps configured refuse on Forgejo, because it has neither the issue lock nor GitHub App identities. On Forgejo the gate also refuses raw writes (see [Rules the gate enforces](#rules-the-gate-enforces-in-a-baton-repository)). On GitLab the gate likewise refuses raw `glab` writes and `curl` or `wget` writes to the forge host (same rules link).

On Forgejo, Baton talks to `/api/v1` itself and needs no forge CLI. It reads its token from the `FORGEJO_TOKEN` environment variable, then `token_path` in a `[forgejo]` table of `~/.baton/<owner>-<repo>/identity.toml`, then the file `~/.baton/<owner>-<repo>/forgejo-token`; the first that is set wins. That token serves reads and writes with no role. Writes made for a role use a bot token: `[forgejo.reviewer] token_path` for the reviewer and `[forgejo.baton] token_path` for every other role, chosen in `identity.toml`. With neither table, role writes use the maintainer's token; once either exists, a role whose table is missing or unreadable fails and never falls back. Setup is in [docs/forgejo-identity.md](docs/forgejo-identity.md). Do not configure GitHub App identities for a Forgejo repository. The `[forgejo]` table and its role tables do not change the tier, and `baton exec` refuses on Forgejo because it runs only `gh`. Agent shells inherit an exported `FORGEJO_TOKEN`, so prefer the identity file or the token file for a token you do not want agents to read. These operations refuse with "not supported on Forgejo": the issue lock and editing a review body. Drafts on Forgejo are a title prefix, `WIP:` unless `forge.draft_prefix` in `.baton/brief.md` names the instance's own prefix; `baton pr ready` removes it and `--undo` adds it. A free-text issue search uses Forgejo's `q=` and Baton ranks the results; GitHub search qualifiers are refused. `merge-pr` works on Forgejo with these meanings: it reads the base branch's required status contexts (`status_check_contexts`, glob patterns) and treats one that has not reported as unfinished; closing references are read from the pull request body and commit messages with the default closing keywords (close, fix, resolve and their forms); it refuses a closing keyword before `owner/repo#N`, `!N` or an issue or pull request URL, and refuses a reference that Forgejo's timeline records as closing with a keyword Baton does not know; the approval is Baton's review marker of the head commit, as on GitHub.

On GitLab, Baton talks to `/api/v4` itself and needs no forge CLI. It sends the token from `GITLAB_TOKEN`, then `[gitlab] token_path` in `identity.toml`, then the `gitlab-token` file, as a `PRIVATE-TOKEN` header. That token serves reads and writes with no role. Writes made for a role use a bot token: `[gitlab.reviewer] token_path` for the reviewer and `[gitlab.baton] token_path` for every other role, chosen in `identity.toml`. With neither table, role writes use the maintainer's token; once either exists, a role whose table is missing or unreadable fails and never falls back. Setup is in [docs/gitlab-identity.md](docs/gitlab-identity.md). `baton doctor` warns 30 days before a role token expires, and `baton identity rotate` renews them (an expired token is renewed by hand). Only editing a review body refuses with "not supported on GitLab". `baton task done pr` ticks review notes on GitLab. A posted review is a note, and Baton reads its URL back as the newest note by the reviewer login that carries the review marker; GitLab has no separate list of formal reviews, so Baton reads none (the review notes are already among the merge request's comments, and reading them again would count each review twice). An approval is sent with the reviewed commit, so GitLab's 409 is reported as a refused, stale approval. Drafts are title prefixes: a draft merge request gets `Draft:` added to its title, and `baton pr ready` removes a leading `Draft:`, `[Draft]` or `(Draft)`. Issue search sends one title query per word and ranks the merged results itself (most query words in the title first, then newest); search qualifiers such as `closed:>=2026-01-01` are not supported. `sprint-status` skips the GitHub Actions permission and workflow-file checks, and waits out the grace period for a push pipeline on a recent head. `merge-pr` on GitLab takes approval only from Baton's review marker on the head commit (native approvals are not read, since they do not reset on push on Free), maps the head pipeline and its jobs onto CI checks (a failed job with `allow_failure` does not block), refuses with the merge request's `detailed_merge_status` when it is not `mergeable`, and names that status when GitLab refuses the merge. Prompts may write a merge request as `!N`. `baton run log` is not supported on Forgejo or GitLab: it exits 2 with "not supported". The edit history the approval rule needs comes from the issue's `changed the description` system notes, so a plain `/baton ready` works on GitLab as on GitHub.

## Publish gate programs

`forge_clis` in `.baton/brief.md` lists the programs the publish gate treats as talking to the forge
(default `gh`, `glab`, `tea`, `fj`, `curl`, `wget`, `http`, `https`, `xh`), and `body_file_flags`
lists the flags that name a file holding the text to publish (default `-F`, `--body-file`,
`--input`, `--description-file`). A list in the brief replaces the default; it does not extend it. `baton config` shows both.

## Work mix

`work_mix` in `.baton/brief.md` is an optional target share of work by type, for example
`{feature: 60, maintenance: 30, bug: 10}` (percentages that add up to 100; default `{}`, no target).
`/baton:sprint-plan` shows the proposed mix next to it and the difference in percentage points. It is
information only and is never enforced.

## Rules the gate enforces in a Baton repository

- The gate is a text scanner over commands that talk to a forge (`FORGE_CLIS`: `gh`, `glab`,
  `tea`, `fj`, `curl`, `wget`, `http`, `https`, `xh`) and over git `commit`, `push` and `tag`. It
  refuses only a privacy finding in their quoted or unquoted title, body and field values,
  heredocs or body files; text it cannot read (a stdin body without a heredoc, piped or not,
  and `--description -`; a missing body file; a variable, command substitution or backticks in
  a title, body or field value); a hook bypass (`--no-verify`, `core.hooksPath`, overriding `HOME` or `GIT_*`); and
  missing git hooks. In addition, a raw `gh issue|pr close|reopen` needs `--comment`: from
  Claude Code 2.1.290 the gate adds the `baton:<role>:closed` (or `reopened`) marker to the
  comment through a rewrite that keeps the permission prompt; otherwise, or for a compound
  command, it refuses and names the marker line to add. In a repository with a brief, a raw
  `gh issue create`, `gh pr create`, `gh issue edit` or `gh pr edit` whose `--body` / `-b` value
  or `--body-file` / `-F` file is empty or only whitespace is refused; write the full text first.
  Every other command is allowed.
  A body file is read relative to the last literal `cd` before it in the same command (else the
  hook's working directory), and a double-quoted body whose only substitutions are
  `$(cat <literal path>)` is scanned by reading those files; any other substitution or backticks,
  or a `cd` to a non-literal target, is still refused as unreadable text.
- What the agent sees after a rewrite (Claude Code 2.1.290 or later): its own command stays in
  its context and transcript, the tool result is the output of the rewritten command, and the
  gate's `additionalContext` note names the command that ran. Permission rules judge the
  rewritten command, not the original. Matching PreToolUse hooks run in parallel on the
  original input and the last `updatedInput` processed wins, so another hook that rewrites Bash
  can drop Baton's rewrite without notice.
- On a Forgejo repository (see `forge:`), the gate refuses raw `tea` and `fj` writes, and
  `curl` or `wget` with a non-GET method (or a body) to the host of `forge.url`, and tells the
  agent to use the `baton` subcommand instead. Reads and commands to other hosts are
  unaffected, and GitHub repositories behave as before.
- On a GitLab repository (see `forge:`), the gate refuses raw `glab` writes, and `curl` or
  `wget` with a non-GET method (or a body) to the host of `forge.url`, and tells the agent to
  use the `baton` subcommand instead. On every repository, `glab issue note` and `glab mr note`
  without `-m`/`--message` that read a pipe or a `<` redirect are refused as a body from
  standard input. Reads, commands to other hosts and GitHub behaviour are unchanged.
- A pull request that touches a protected path needs a maintainer comment
  `/baton approve <commit sha>` (at least 7 characters of the sha), naming the head commit or an
  earlier one with the same changes to the protected paths. Renaming or copying a file out of a
  protected path counts too, and so does a file whose rename source the forge does not report.
- The `baton` write commands scan their text and refuse empty bodies, so a failed edit cannot blank an issue description. The gate applies the same rule to raw `gh` writes (see above).
- The git hooks do not report `private-ip` in Python dependency files (matched by basename:
  `uv.lock`, `poetry.lock`, `pdm.lock`, `Pipfile.lock`, `requirements*.txt`, `requirements*.in`,
  `constraints*.txt`, `pylock*.toml`), where four-part package versions look like addresses. Email,
  host-path, internal-domain and private terms are still checked in those files.

The gate guards against mistakes. It is not a sandbox: it only sees the forge CLIs in `FORGE_CLIS` and `git` commands, and a script that does HTTP itself is outside its view.

## Tests

    scripts/test

`scripts/test` picks Python the same way as `baton` (`$BATON_PYTHON`, then each `python3` on `PATH`, then
`python3.11` and later) and passes extra arguments to `unittest discover`.

## Contributing and licence

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md). Baton is released under the
[MIT License](LICENSE); material adapted from other projects is listed in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
