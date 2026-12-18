import pathlib
import json
import unittest
from baton import config, frontmatter, sprint, triage

ROOT = pathlib.Path(__file__).resolve().parent.parent

DENIED_LINE = ("A denied command is reported, and that line of work stops. "
               "Never get the same result another way.")


def sprint_text():
    """The sprint skill followed by its references/sprint-*.md files."""
    parts = [(ROOT / "skills/sprint/SKILL.md").read_text()]
    for path in sorted((ROOT / "references").glob("sprint-*.md")):
        parts.append(path.read_text())
    return "\n".join(parts)


def develop_text():
    """The develop skill followed by its references/develop-*.md files."""
    parts = [(ROOT / "skills/develop/SKILL.md").read_text()]
    for path in sorted((ROOT / "references").glob("develop-*.md")):
        parts.append(path.read_text())
    return "\n".join(parts)


class TemplateTest(unittest.TestCase):
    def test_template_front_matter_equals_defaults(self):
        meta, body = frontmatter.split((ROOT / "templates" / "brief.md").read_text())
        self.assertEqual(frontmatter.parse(meta), config.DEFAULTS)
        self.assertIn("## Verification", body)
        table = {"triager": "haiku", "refiner": "opus", "researcher": "opus",
                 "developer": "sonnet", "reviewer": "opus"}
        for role, model in table.items():
            self.assertEqual(config.DEFAULTS[role]["model"], model)
            self.assertEqual(config.DEFAULTS[role]["effort"], "medium")

    def test_retro_template_metrics_parse_blank(self):
        text = (ROOT / "templates" / "retro.md").read_text()
        got = sprint.parse_metrics(text)
        self.assertEqual(tuple(got), sprint.METRIC_KEYS)
        self.assertTrue(all(v is None for v in got.values()))

    def test_plan_template_describes_as_built_line(self):
        text = (ROOT / "templates" / "plan.md").read_text()
        self.assertIn("Provides (as built):", text)
        self.assertLess(text.index("  - Provides:"), text.index("  - Provides (as built):"))
        self.assertLess(text.index("  - Provides (as built):"), text.index("  - Check:"))

    def test_plans_anchor_on_symbols_not_lines(self):
        plan = (ROOT / "templates" / "plan.md").read_text()
        self.assertNotIn("file:line", plan)
        self.assertNotIn("path:first-last", plan)
        self.assertIn("path::", plan)
        self.assertIn("never by line number", plan)
        refine = (ROOT / "skills" / "refine" / "SKILL.md").read_text()
        self.assertNotIn("(`path:line`)", refine)
        self.assertNotIn("path:first-last", refine)
        self.assertIn("never line numbers", refine)
        self.assertIn("re-locate anchors", refine)
        agent = (ROOT / "agents" / "baton-refiner.md").read_text()
        self.assertIn("never line numbers", agent)

    def test_plan_has_result_line_for_measurement_tasks(self):
        text = (ROOT / "templates" / "plan.md").read_text()
        self.assertLess(text.index("  - Port from:"), text.index("  - Result:"))
        self.assertLess(text.index("  - Result:"), text.index("  - Check:"))
        refine = " ".join((ROOT / "skills" / "refine" / "SKILL.md").read_text().split())
        self.assertIn("- Result:", refine)
        self.assertIn("changes no code", refine)

    def test_refine_skill_keeps_every_commit_green(self):
        refine = " ".join((ROOT / "skills" / "refine" / "SKILL.md").read_text().split())
        self.assertIn("preparatory task comes first", refine)
        self.assertIn("only the tasks before it", refine)

    def test_develop_replans_when_check_needs_later_task(self):
        cases = " ".join((ROOT / "references" / "develop-cases.md").read_text().split())
        self.assertIn("later task", cases)
        self.assertIn("leaves the branch red", cases)
        develop = " ".join((ROOT / "skills" / "develop" / "SKILL.md").read_text().split())
        self.assertIn("later task", develop)

    def test_plan_has_facts_line_for_documentation_tasks(self):
        text = (ROOT / "templates" / "plan.md").read_text()
        self.assertLess(text.index("  - Result:"), text.index("  - Facts:"))
        self.assertLess(text.index("  - Facts:"), text.index("  - Check:"))
        refine = " ".join((ROOT / "skills" / "refine" / "SKILL.md").read_text().split())
        self.assertIn("- Facts:", refine)
        self.assertIn("documentation", refine)
        self.assertIn("where in the code", refine)

    def test_issue_template_has_no_plan_line_or_checkbox_criteria(self):
        text = (ROOT / "templates" / "issue.md").read_text()
        self.assertNotIn("Plan:", text)
        self.assertNotIn("[ ]", text)
        self.assertIn("- A result that can be checked objectively", text)

    def test_plan_template_is_developer_plan_section(self):
        text = (ROOT / "templates" / "plan.md").read_text()
        for needle in ("## Developer Plan", "- [ ] Task 1:", "Click to see plan details",
                       "baton plan set", "### Verification", "### Pattern",
                       "### Design notes", "Written against:"):
            self.assertIn(needle, text)
        self.assertNotIn("baton plan commit", text)

    def test_develop_skill_limits_outgrows_decline(self):
        text = " ".join(develop_text().split())
        self.assertIn("cannot be declined as \"outgrows the issue\"", text)
        self.assertIn("name the evidence", text)

    def test_plan_template_and_refine_skill_describe_hand_check(self):
        plan = (ROOT / "templates" / "plan.md").read_text()
        self.assertIn("- Hand check:", plan)
        refine = " ".join((ROOT / "skills" / "refine" / "SKILL.md").read_text().split())
        self.assertIn("- Hand check:", refine)
        self.assertIn("carries a `Hand check:` line and a `Result:` line", refine)

    def test_develop_skill_writes_result_line(self):
        text = " ".join(develop_text().split())
        self.assertIn("Result: none | <where it was written>", text)
        self.assertIn("baton pr edit <P> --body-file", text)
        self.assertIn("Port from, Result and Check", text)

    def test_develop_skill_handles_hand_check_prompt(self):
        text = " ".join(develop_text().split())
        self.assertIn("Hand-check pull request <P> (issue <N>).", text)
        self.assertIn("## A hand check", text)
        self.assertIn("CHECKED <full head sha>", text)
        agent = (ROOT / "agents" / "baton-developer.md").read_text()
        self.assertIn("Hand-check pull request <P> (issue <N>).", agent)

    def test_sprint_dispatches_hand_checks_to_a_subagent(self):
        text = " ".join(sprint_text().split())
        self.assertIn("Hand-check pull request <P> (issue <N>).", text)
        self.assertIn("CHECKED <sha>", text)
        parent = " ".join((ROOT / "references" / "sprint-parent.md").read_text().split())
        self.assertIn("never runs a hand check", parent)

    def test_develop_skill_reports_merge_first(self):
        text = " ".join(develop_text().split())
        self.assertIn(
            "Merged: <full sha of the merge commit> (origin/<default> at <full sha>) | "
            "not needed (branch already contains origin/<default> at <full sha>) | not asked",
            text,
        )
        self.assertIn("git rev-parse origin/<default>", text)

    def test_develop_skill_ticks_after_check(self):
        text = " ".join(develop_text().split())
        self.assertIn("Tick only after the check passed.", text)
        self.assertIn("Check: <command> → pass: <one-line summary> | none", text)
        self.assertIn("REPLAN from task <n>", text)
        skill = " ".join((ROOT / "skills/develop/SKILL.md").read_text().split())
        self.assertGreater(
            skill.index("baton task done issue <N> <n>"),
            skill.index("**Run the task's `Check:`**"),
        )

    def test_develop_skill_has_scratch_file_rule(self):
        text = develop_text()
        self.assertIn("\n## Scratch files\n", text)
        self.assertIn("root-owned", text)
        self.assertLess(text.index("## Scratch files"), text.index("\n## Return\n"))

    def test_manifest_has_no_version(self):
        plugin = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
        self.assertNotIn("version", plugin)
        market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
        for entry in market["plugins"]:
            self.assertNotIn("version", entry, entry.get("name"))

    def test_plugin_files_exist(self):
        for path in (".claude-plugin/plugin.json", "hooks/hooks.json",
                     "skills/init/SKILL.md", "skills/review/SKILL.md",
                     "skills/open-questions/SKILL.md", "agents/baton-developer.md",
                     "agents/baton-reviewer.md",
                     "agents/baton-refiner.md", "agents/baton-researcher.md",
                     "agents/baton-triager.md", "agents/baton-orchestrator.md",
                     "skills/research/SKILL.md", "skills/triage/SKILL.md",
                     "bin/baton"):
            self.assertTrue((ROOT / path).is_file(), path)

    def test_agents_run_at_medium_effort(self):
        for name in ("baton-developer", "baton-reviewer", "baton-refiner",
                     "baton-researcher", "baton-triager"):
            meta, _ = frontmatter.split((ROOT / "agents" / f"{name}.md").read_text())
            self.assertIn("\neffort: medium\n", f"\n{meta}\n", name)

    def test_orchestrator_agent_sets_compact_window(self):
        meta, body = frontmatter.split((ROOT / "agents" / "baton-orchestrator.md").read_text())
        lines = meta.splitlines()
        self.assertIn("name: baton-orchestrator", lines)
        self.assertIn("autoCompactWindow: 250000", lines)
        self.assertIn("  - baton:sprint", lines)
        self.assertIn("tools: Agent, SendMessage, Skill, Bash, Read, Grep, Glob, Write", lines)
        for key in ("isolation:", "model:", "effort:"):
            self.assertFalse(any(l.startswith(key) for l in lines), key)
        for phrase in ("baton sprint-status", "compaction", "Talking to the maintainer",
                       'to: "main"', "The coordinator sent a message"):
            self.assertIn(phrase, body)

    def test_researcher_agent_and_skill(self):
        meta, _ = frontmatter.split((ROOT / "agents" / "baton-researcher.md").read_text())
        lines = meta.splitlines()
        self.assertIn("isolation: worktree", lines)
        self.assertIn("model: opus", lines)
        self.assertIn("  - baton:research", lines)
        skill = (ROOT / "skills" / "research" / "SKILL.md").read_text()
        self.assertIn("refs/spikes/", skill)
        self.assertIn("Prototype:", skill)

    def test_research_skill_keeps_timebox(self):
        text = " ".join((ROOT / "skills" / "research" / "SKILL.md").read_text().split())
        for needle in ("Timebox reached", "Started:", "Timebox:",
                       "Token budget reached", "baton budget"):
            self.assertIn(needle, text)

    def test_research_findings_are_posted_from_a_file(self):
        text = " ".join((ROOT / "skills" / "research" / "SKILL.md").read_text().split())
        self.assertIn("baton comment issue <N> researcher findings .baton-scratch/comment.txt",
                      text)
        self.assertIn("`git fetch origin refs/spikes/<N>`", text)
        self.assertNotIn("no file is needed", text)
        for path in ("references/commands.md", "references/develop-cases.md"):
            body = " ".join((ROOT / path).read_text().split())
            self.assertIn("names a `git` command", body, path)

    def test_refine_skill_sets_timebox(self):
        text = " ".join((ROOT / "skills" / "refine" / "SKILL.md").read_text().split())
        for needle in ("Timebox: <tokens> tokens, <minutes> min", "spike.tokens",
                       "spike.minutes"):
            self.assertIn(needle, text)

    def test_research_findings_end_with_outcome(self):
        text = " ".join((ROOT / "skills" / "research" / "SKILL.md").read_text().split())
        self.assertIn("Outcome: infeasible|single|multiple|partial", text)
        for word in ("`infeasible`:", "`single`:", "`multiple`:", "`partial`:"):
            self.assertIn(word, text)

    def test_refiner_runs_in_own_worktree(self):
        meta, _ = frontmatter.split((ROOT / "agents" / "baton-refiner.md").read_text())
        self.assertIn("isolation: worktree", meta.splitlines())

    def test_refine_skill_allows_running_code(self):
        text = (ROOT / "skills" / "refine" / "SKILL.md").read_text()
        self.assertIn("throwaway", text)
        self.assertIn("log file", text)

    def test_refine_skill_and_template_cover_bug_diagnosis(self):
        skill = (ROOT / "skills" / "refine" / "SKILL.md").read_text()
        self.assertIn("## Diagnosing a bug", skill)
        issue = (ROOT / "templates" / "issue.md").read_text()
        self.assertIn("## Diagnosis", issue)

    def test_refine_skill_covers_triaged_bug_reproduction(self):
        skill = (ROOT / "skills" / "refine" / "SKILL.md").read_text()
        for needle in ("## Reproducing a triaged bug", "baton sandbox check",
                       "baton sandbox run",
                       "reproduction skipped: no sandbox configured",
                       "baton notify", "awaiting-feedback", "baton issue read",
                       "Needs information",
                       "A bug written by a maintainer follows this section even when it has a `## Triage summary`."):
            self.assertIn(needle, skill)
        self.assertNotIn("its body has `## Triage summary` (scheduled", skill)

    def test_refine_skill_and_agent_cover_re_refine(self):
        skill = (ROOT / "skills" / "refine" / "SKILL.md").read_text()
        self.assertIn("## Re-refining after a review", skill)
        self.assertIn("Re-refine issue", skill)
        self.assertIn("baton plan against", skill)
        agent = (ROOT / "agents" / "baton-refiner.md").read_text()
        self.assertIn("Re-refine issue", agent)
        self.assertIn("baton plan replace", skill)
        self.assertIn("Developer Plan", skill)

    def test_refine_skill_writes_plan_into_body(self):
        skill = (ROOT / "skills" / "refine" / "SKILL.md").read_text()
        self.assertIn("baton plan set", skill)
        self.assertIn("Click to see plan details", skill)
        self.assertIn("baton plan migrate", skill)
        for gone in ("baton plan commit", "baton plan link"):
            self.assertNotIn(gone, skill)
        self.assertEqual(skill.count("refs/plans"), 1)
        agent = (ROOT / "agents" / "baton-refiner.md").read_text()
        self.assertIn("baton plan set", agent)
        self.assertNotIn("baton plan commit", agent)
        self.assertNotIn("refs/plans", agent)

    def test_agents_declare_restricted_tools(self):
        expected = {
            "baton-developer": "tools: Read, Grep, Glob, Bash, Edit, Write",
            "baton-reviewer": "tools: Read, Grep, Glob, Bash",
            "baton-refiner": "tools: Read, Grep, Glob, Bash, Write, WebSearch, WebFetch",
            "baton-researcher": "tools: Read, Grep, Glob, Bash, Edit, Write, WebSearch, WebFetch",
            "baton-triager": "tools: Bash, Write",
        }
        for name, line in expected.items():
            meta, _ = frontmatter.split((ROOT / "agents" / f"{name}.md").read_text())
            self.assertIn(line, meta.splitlines(), name)
            tools = [t.strip() for t in line.split(":", 1)[1].split(",")]
            for banned in ("Agent", "Skill"):
                self.assertNotIn(banned, tools, name)
            self.assertFalse([t for t in tools if t.startswith("mcp__")], name)
            for web in ("WebSearch", "WebFetch"):
                if name in ("baton-refiner", "baton-researcher"):
                    self.assertIn(web, tools, name)
                else:
                    self.assertNotIn(web, tools, name)

    def test_triager_defaults_and_commands(self):
        text = (ROOT / "agents/baton-triager.md").read_text()
        meta, body = frontmatter.split(text)
        self.assertIn("model: haiku", meta.splitlines())
        self.assertIn("baton:triage", meta)
        self.assertIn("baton triage apply", body)
        for banned in ("gh issue edit", "gh issue close", "gh issue comment"):
            self.assertNotIn(banned, text)

    def test_triage_skill_covers_screen_and_apply(self):
        text = (ROOT / "skills/triage/SKILL.md").read_text()
        for needed in ("credentials", "curl | sh", "outside the repository",
                       "encoded", "hooks", "baton triage apply",
                       "baton issue list", "triager.model"):
            self.assertIn(needed, text)
        for banned in ("Edit", "gh issue edit", "gh issue close"):
            self.assertNotIn(banned, text)
        agent = (ROOT / "agents/baton-triager.md").read_text()
        for cmd in ("baton repo view", "baton issue list", "baton triage read",
                    "baton config", "baton triage apply"):
            self.assertIn(cmd, text, cmd)
            self.assertIn(cmd, agent, cmd)
        self.assertNotIn("ready-check", agent)

    def test_triage_skill_states_field_limits(self):
        text = (ROOT / "skills/triage/SKILL.md").read_text()
        for name, limit in triage.FIELD_MAX.items():
            self.assertIn(f"`{name}` {limit}", text)
        for word in triage.SHELL_WORDS:
            self.assertIn(f"`{word}`", text)

    def test_triage_skill_covers_scheduled_runs(self):
        text = (ROOT / "skills/triage/SKILL.md").read_text()
        for needed in ("## Scheduled runs", "baton lock acquire",
                       "baton triage queue", "baton notify",
                       "--reason wont-do", "baton lock release", "skipped"):
            self.assertIn(needed, text)
        doc = (ROOT / "docs/scheduling.md").read_text()
        for needed in ("## Triage on a schedule", "triage.since",
                       "triage.max_per_run", "triage.stale_days", "skipped"):
            self.assertIn(needed, doc)

    def test_triage_skill_hands_bugs_to_refiner(self):
        text = (ROOT / "skills/triage/SKILL.md").read_text()
        for needed in ("repro-handoff", "baton:baton-refiner",
                       "triage.max_reproductions_per_day"):
            self.assertIn(needed, text)
        doc = (ROOT / "docs/scheduling.md").read_text()
        self.assertIn("triage.max_reproductions_per_day", doc)

    def test_refiner_handles_re_refine_after_spike(self):
        skill = (ROOT / "skills/refine/SKILL.md").read_text()
        self.assertIn("Re-refine issue <N> after spike #<S>.", skill)
        self.assertIn("## Re-refining after a spike", skill)
        agent = (ROOT / "agents/baton-refiner.md").read_text()
        self.assertIn("after spike", agent)

    def test_developer_has_no_spikes(self):
        skill = develop_text()
        self.assertNotIn("## Spikes", skill)
        agent = (ROOT / "agents/baton-developer.md").read_text()
        self.assertNotIn("spike", agent.lower())

    def test_developer_instructions_forbid_ticking_review_tasks(self):
        for path in ("skills/develop/SKILL.md", "agents/baton-developer.md"):
            text = (develop_text() if path.startswith("skills") else (ROOT / path).read_text()).lower()
            self.assertIn("never run `baton task done pr`", text, path)

    def test_local_brief_template_has_local_data_section(self):
        text = (ROOT / "templates" / "brief.local.md").read_text()
        self.assertIn("## Local data", text)
        self.assertIn("## Credentials", text)

    def test_local_brief_template_has_sandbox_section(self):
        text = (ROOT / "templates" / "brief.local.md").read_text()
        self.assertIn("## Sandbox", text)

    def test_local_brief_template_has_hand_checks_section(self):
        text = (ROOT / "templates" / "brief.local.md").read_text()
        self.assertIn("## Hand checks", text)

    def test_develop_skill_handles_hand_checks(self):
        text = " ".join(develop_text().split())
        for phrase in ("Hand check: pass on <full sha>: <one line> | none",
                       "## Hand checks", "never `DONE`"):
            self.assertIn(phrase, text)

    def test_brief_template_has_responsibilities_section(self):
        text = " ".join((ROOT / "templates" / "brief.md").read_text().split())
        self.assertIn("## Responsibilities", text)
        for phrase in ("sandbox", "incoming issues", "sensitive information",
                       "guardrail", "remain the maintainer's"):
            self.assertIn(phrase, text)

    def test_repo_brief_has_responsibilities_section(self):
        text = (ROOT / ".baton" / "brief.md").read_text()
        self.assertIn("## Responsibilities", text)

    def test_developer_instructions_forbid_copying_secret_files(self):
        for path in ("skills/develop/SKILL.md", "agents/baton-developer.md"):
            text = develop_text() if path.startswith("skills") else (ROOT / path).read_text()
            self.assertIn("never copy or link `.env`", text.lower(), path)
            self.assertIn("## Local data", text, path)

    def test_refine_skill_creates_linked_blocking_spikes(self):
        text = " ".join((ROOT / "skills/refine/SKILL.md").read_text().split())
        for needle in ("[SPIKE]", "Spike for: #", "Origin: outside", "Blocked by: #<spike>"):
            self.assertIn(needle, text)
        tmpl = (ROOT / "templates" / "issue.md").read_text()
        self.assertIn("Spike for:", tmpl)
        self.assertIn("Origin: outside", tmpl)

    def test_developer_texts_keep_chaining_habit(self):
        def flat(text):
            return " ".join(text.split())
        texts = {
            "agents/baton-developer.md": flat((ROOT / "agents/baton-developer.md").read_text()),
            "references/habits.md": flat((ROOT / "references/habits.md").read_text()),
            "develop_text()": flat(develop_text()),
        }
        for path, text in texts.items():
            for phrase in ("one command per", "one command at a time", "do not chain",
                           "don't chain", "never chain"):
                self.assertNotIn(phrase, text.lower(), path)
        for path in ("references/habits.md", "skills/develop/SKILL.md"):
            text = flat((ROOT / path).read_text())
            self.assertIn("Baton has no one-command-per-call rule", text, path)
            self.assertIn("permission", text, path)

    def test_agents_keep_scratch_in_their_own_folder(self):
        def flat(path):
            return " ".join((ROOT / path).read_text().split())
        for path in ("agents/baton-developer.md", "agents/baton-refiner.md",
                     "agents/baton-reviewer.md", "agents/baton-researcher.md",
                     "skills/develop/SKILL.md", "skills/research/SKILL.md",
                     "skills/refine/SKILL.md", "skills/review/SKILL.md", "references/habits.md"):
            text = flat(path)
            self.assertIn("`.baton-scratch/`", text, path)
            self.assertIn("remove only", text.lower(), path)
        for path in ("agents/baton-triager.md", "skills/triage/SKILL.md"):
            text = flat(path)
            self.assertIn("baton-triager-<N>", text, path)
            self.assertIn("remove only", text.lower(), path)
        self.assertNotIn("/tmp/", flat("skills/review/SKILL.md"))

    def test_habits_hold_the_denied_command_rule(self):
        text = " ".join((ROOT / "references/habits.md").read_text().split())
        self.assertIn(DENIED_LINE, text)
        self.assertIn("Denied: none |", text)

    def test_every_agent_holds_the_denied_command_rule(self):
        for path in sorted((ROOT / "agents").glob("*.md")):
            text = " ".join(path.read_text().split())
            self.assertIn(DENIED_LINE, text, path.name)

    def test_docs_say_where_scratch_files_go(self):
        doc = " ".join((ROOT / "docs/scratch-files.md").read_text().split())
        for needle in ("`.baton-scratch/`", "baton-triager-<N>", "scratchpad"):
            self.assertIn(needle, doc)
        self.assertIn("docs/scratch-files.md", (ROOT / "README.md").read_text())

    def test_refine_skill_sets_outcome_of_created_spikes(self):
        text = " ".join((ROOT / "skills/refine/SKILL.md").read_text().split())
        self.assertTrue("run `baton ready-check <spike>` and set its outcome as in step 7" in text)
        self.assertTrue("each spike you created and its status" in text)
        agent = " ".join((ROOT / "agents/baton-refiner.md").read_text().split())
        self.assertTrue("each spike you created and its status" in agent)

    def test_sprint_skill_reconnects_orchestrator(self):
        text = " ".join((ROOT / "references/sprint-parent.md").read_text().split())
        for needle in ("baton orchestrator-agent", "SendMessage", "partial"):
            self.assertIn(needle, text)
        self.assertNotIn("#248", text)

    def test_orchestrator_waits_for_returns(self):
        # Issue #326: the orchestrator handed back right after dispatching developers.
        agent = " ".join((ROOT / "agents/baton-orchestrator.md").read_text().split())
        self.assertIn("without calling `SubagentHandback`", agent)
        self.assertIn("has not returned", agent)
        skill = " ".join((ROOT / "skills/sprint/SKILL.md").read_text().split())
        self.assertIn("without calling `SubagentHandback`", skill)
        self.assertIn("has not returned", skill)
        parent = " ".join((ROOT / "references/sprint-parent.md").read_text().split())
        for needle in ("hand-back", "task-notification",
                       "MAINTAINER: an agent you dispatched returned; run baton sprint-status first."):
            self.assertIn(needle, parent)

    def test_sprint_skill_names_orchestrator_role_variable(self):
        text = sprint_text()
        self.assertIn("BATON_ROLE", text)

    def test_sprint_skill_redrafts_on_changes(self):
        # The skill wraps lines, so compare with whitespace collapsed.
        text = " ".join(sprint_text().split())
        self.assertIn("baton pr ready <PR> --undo", text)

    def test_sprint_skill_dispatches_orchestrator(self):
        text = " ".join(sprint_text().split())
        self.assertIn("## Who runs the sprint", text)
        self.assertIn("baton:baton-orchestrator", text)
        self.assertIn("Run the sprint.", text)
        self.assertIn("autoCompactWindow", text)
        for needle in (
            "SendMessage",
            'to: "main"',
            "The coordinator sent a message",
            "run_in_background",
        ):
            self.assertIn(needle, text)
        self.assertNotIn("suggest starting a fresh session", text)

    def test_sprint_skill_files_follow_ups_by_severity(self):
        text = " ".join(sprint_text().split())
        self.assertIn("Place each by its severity", text)
        self.assertIn("`follow_ups` from `baton config`", text)
        self.assertIn("`follow_ups.scheduled` in a scheduled run", text)
        for placement in ("deliverable", "stretch", "goal", "backlog", "skip"):
            self.assertIn(f"`{placement}`", text)
        self.assertIn("`needs-maintainer` label", text)

    def test_sprint_skill_runs_clean_at_close(self):
        text = " ".join(sprint_text().split())
        start = text.index("### 9. Close the sprint")
        end = text.index(" ## Scheduled runs", start)
        close = text[start:end]
        self.assertIn("baton clean", close)
        self.assertGreater(
            close.index("baton clean"), close.index("open a pull request for it")
        )

    def test_review_skill_reads_state_from_pr_state(self):
        text = (ROOT / "skills/review/SKILL.md").read_text()
        self.assertIn("baton pr-state", text)

    def test_review_skill_never_sets_aside_hand_checks(self):
        text = " ".join(
            (ROOT / "skills" / "review" / "SKILL.md").read_text().split()
        )
        self.assertIn("Repeat the hand check of task <n> on <head sha>", text)
        self.assertIn("names a hand check is never set aside", text)

    def test_review_skill_fixes_goal_gaps_here(self):
        text = " ".join((ROOT / "skills/review/SKILL.md").read_text().split())
        self.assertIn("defeats the issue's goal", text)
        self.assertIn("never proposed as a follow-up", text)
        self.assertIn("`critical` security and privacy problems", text)
        self.assertIn("does not test what it claims", text)

    def test_review_skill_sets_aside_minor(self):
        text = " ".join((ROOT / "skills/review/SKILL.md").read_text().split())
        self.assertIn("**Set aside** any other `minor` problem", text)
        self.assertIn("one line under `## Set aside`", text)
        self.assertIn("**[critical|important]** <title>", text)
        self.assertIn("- [<severity>] <title>", text)
        self.assertNotIn("**[minor]**", text)

    def test_retro_counts_follow_ups_by_severity(self):
        retro = (ROOT / "templates/retro.md").read_text()
        self.assertIn("Follow-up issues filed (critical / important)", retro)
        self.assertIn("Problems fixed in review instead of filed", retro)
        text = " ".join(sprint_text().split())
        self.assertIn("Fill the two follow-up rows from the sprint's review comments", text)

    def test_retro_lists_spike_outcomes(self):
        retro = (ROOT / "templates/retro.md").read_text()
        self.assertIn("## Spike outcomes", retro)
        self.assertIn("| Outcome |", retro)
        self.assertLess(retro.index("## Spike outcomes"), retro.index("## Spike prototypes"))
        text = " ".join(sprint_text().split())
        self.assertIn("List each spike with its outcome", text)

    def test_develop_skill_uses_body_plan(self):
        text = develop_text()
        self.assertIn("## Developer Plan", text)
        self.assertIn("Task <n>:", text)
        self.assertIn("Click to see plan details", text)
        older = text.index("## Older issues")
        self.assertEqual(text[:older].count("refs/plans"), 0)
        self.assertNotIn("refs/plans", (ROOT / "agents/baton-developer.md").read_text())

    def test_review_and_sprint_skills_use_body_plan(self):
        sprint = sprint_text()
        review = (ROOT / "skills/review/SKILL.md").read_text()
        self.assertIn("baton plan migrate", sprint)
        self.assertIn("## Developer Plan", sprint)
        for text in (sprint, review):
            for gone in ("baton plan commit", "baton plan link", "baton plan pin"):
                self.assertNotIn(gone, text)

    def test_sprint_dispatches_spikes_to_researcher(self):
        sprint = " ".join(sprint_text().split())
        self.assertIn("baton:baton-researcher", sprint)
        self.assertIn("researcher.model", sprint)
        section = sprint[sprint.index("#### Dispatching a researcher"):sprint.index("#### Dispatching a reviewer")]
        self.assertIn("Timebox:", section)
        self.assertIn("/baton:research", (ROOT / "README.md").read_text())

    def test_sprint_follows_spike_outcome(self):
        text = " ".join(sprint_text().split())
        for want in ("Outcome:", "infeasible", "single", "multiple", "partial",
                     "Re-refine issue <O> after spike #<S>.", "Spike for:", "Origin: outside"):
            self.assertIn(want, text)

    def test_spikes_first_in_plan_and_sprint(self):
        plan = " ".join((ROOT / "skills/sprint-plan/SKILL.md").read_text().split())
        self.assertIn("baton sprint-order", plan)
        self.assertIn("spike.max_per_sprint", plan)
        sprint = " ".join(sprint_text().split())
        self.assertIn("spikes before", sprint)

    def test_review_skill_requires_security_note_dispositions(self):
        text = " ".join((ROOT / "skills" / "review" / "SKILL.md").read_text().split())
        for phrase in ("## Responsibilities", "## Security notes", "fix task",
                       "follow-up", "set aside", "baton:orchestrator:status"):
            self.assertIn(phrase, text)

    def test_refine_skill_judges_security_findings_against_responsibilities(self):
        text = " ".join((ROOT / "skills" / "refine" / "SKILL.md").read_text().split())
        self.assertIn("## Responsibilities", text)
        self.assertIn("security finding", text)

    def test_skills_read_issues_through_baton_issue_read(self):
        for name in ("refine", "research", "develop", "review", "sprint", "open-questions"):
            if name == "sprint":
                text = sprint_text()
            elif name == "develop":
                text = develop_text()
            else:
                text = (ROOT / "skills" / name / "SKILL.md").read_text()
            flat = " ".join(text.split())
            self.assertIn("baton issue read", flat, name)
            self.assertIn("withheld; see Triage summary", flat, name)
            # `gh issue view` may appear only where the line names the replacement.
            for line in text.splitlines():
                if "gh issue view" in line:
                    self.assertIn("baton issue read", line, name)

    def test_scheduling_doc_names_orchestrator_subagent(self):
        text = (ROOT / "docs" / "scheduling.md").read_text()
        for phrase in ("baton-orchestrator", "CLAUDE_CODE_FORK_SUBAGENT",
                       "CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0"):
            self.assertIn(phrase, text)
        self.assertIn("in the background", text)
        self.assertNotIn("in the foreground", text)

    def test_sprint_skill_verifies_merge_first(self):
        text = " ".join(sprint_text().split())
        for phrase in (
            "git merge-base --is-ancestor <reported default sha> origin/<default>",
            "git merge-base --is-ancestor <reported default sha> <sha>",
            "git rev-list --count <sha>..origin/<default>",
            "the branch did not contain origin/<default>",
        ):
            self.assertIn(phrase, text)

    def test_readme_documents_hand_checks(self):
        text = (ROOT / "README.md").read_text()
        self.assertIn("### Hand checks", text)
        self.assertIn("## Hand checks", text)

    def test_readme_documents_hand_check_dispatch(self):
        text = (ROOT / "README.md").read_text()
        self.assertIn("Hand-check pull request <P> (issue <N>).", text)
        self.assertIn("`hand-check`", text)

    def test_in_flight_documented(self):
        def read(p):
            return (ROOT / p).read_text()
        develop = read("skills/develop/SKILL.md")
        self.assertIn("baton task start issue", develop)
        self.assertIn("baton task release issue", develop)
        for path in ("skills/sprint/SKILL.md", "references/sprint-dispatch.md"):
            self.assertIn("in_flight", read(path))
            self.assertIn("stale", read(path))
        for path in ("README.md", "references/commands.md"):
            self.assertIn("baton task start", read(path))

    def test_bumps_documented(self):
        def read(path):
            return (ROOT / path).read_text()
        for path in ("skills/refine/SKILL.md", "templates/plan.md"):
            self.assertIn("Bumps: <name>", read(path))
        for path in ("references/sprint-dispatch.md", "skills/sprint/SKILL.md", "README.md"):
            self.assertIn("bump_conflicts", read(path))

    def test_triage_skill_covers_repair(self):
        for path in ("skills/triage/SKILL.md", "references/commands-triager.md", "README.md"):
            text = (ROOT / path).read_text()
            self.assertIn("`repair`", text, path)
            self.assertIn("broken-default-branch", text, path)
        self.assertIn("priority 1", (ROOT / "skills/triage/SKILL.md").read_text())

    def test_return_forms_have_a_place_for_denied_commands(self):
        def flat(path):
            return " ".join((ROOT / path).read_text().split())
        for path in ("skills/develop/SKILL.md", "references/develop-cases.md",
                     "skills/research/SKILL.md", "skills/review/SKILL.md"):
            self.assertIn("Denied: none |", flat(path), path)
        for path in ("skills/refine/SKILL.md", "skills/triage/SKILL.md",
                     "agents/baton-triager.md"):
            self.assertIn("denied command", flat(path), path)
        for path in ("references/sprint-returns.md", "skills/sprint/SKILL.md"):
            self.assertIn("Denied", flat(path), path)
