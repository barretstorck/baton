# Forgejo end-to-end run

Baton's full workflow was run on a self-hosted Forgejo instance, over three sprints between 2026-11-28 and 2026-12-17. This record says how it was set up, what ran and what went wrong. It closes the last criterion of [#347](https://github.com/barretstorck/baton/issues/347).

## Instance

- Forgejo 17.0.2. The instance's API description served `17.0.2+gitea-1.22.0` on 2026-12-18, read at the end of the run.
- The instance requires sign-in for its API, including its version endpoint.
- The run was at tier 0: no bot users were set up, so every write used the maintainer's token.

## Setup

The steps are the README's "Forgejo" steps, in order.

1. Name the forge. The committed brief left `forge:` empty. The forge was named by a `forge: forgejo https://forgejo.example` line under `## Hosts` in the local brief (`~/.baton/<owner>-<repo>/brief.local.md`), as the README says for a private host.
2. Give Baton the maintainer's token. It came from the `forgejo-token` file, the third source in the README's order. `FORGEJO_TOKEN` and `identity.toml` were not used.
3. Run `baton doctor`. It printed `forge: FAIL: ... (request failed: HTTP 403) ...`. The instance requires sign-in for its API, and the probe of `/api/forgejo/v1/version` sends only an `Accept` header, no token. See [#456](https://github.com/barretstorck/baton/issues/456).
4. Run `/baton:init`. It worked as written. Baton was set up on 2026-11-28 and its brief pull request merged on 2026-11-29.
5. Bot users were not used, which is why the run was at tier 0.

## Workflow

Every stage of the workflow ran on the instance.

| Stage | Result |
| --- | --- |
| Triage | Ran. |
| Refine | Ran. |
| Sprint plan | Ran. |
| Sprint: develop | Ran. |
| Sprint: review | Ran. |
| Sprint: merge | Ran. Every merge had a green `baton verify` on its head; no sprint had push CI. |
| Retrospective | Ran. Each sprint ended with a retrospective committed through a pull request, on 2026-12-05, 2026-12-07 and 2026-12-17. |

The sprints in numbers:

| Sprint | Period | Issues completed of worked | Pull requests merged | Carried over | Spikes | Plan tasks done |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 2026-11-29 to 2026-12-05 | 166 of 170 | 141 | 4 | 28 | 814 |
| 2 | 2026-12-06 to 2026-12-07 | 6 of 6 | 3 | 0 | 3 | 12 |
| 3 | 2026-12-10 to 2026-12-17 | 88 of 91 | 65 | 3 | 19 | 363 |

## Problems

Problems specific to Forgejo:

- `baton push` refused the Forgejo origin with `origin is not a GitHub repository`, from `identity.origin_problem` at tier 0. See [#455](https://github.com/barretstorck/baton/issues/455).
- Forgejo's `"pull_request": null` made plain issues read as pull requests. See [#443](https://github.com/barretstorck/baton/issues/443).
- Both were worked around with local patches to the installed plugin. A second account that ran an unpatched copy had its pushes refused until it got the same patches.
- `baton doctor` failed its `forge:` line with HTTP 403 on an instance that requires sign-in. See [#456](https://github.com/barretstorck/baton/issues/456).

Observations from the retrospectives that are not specific to Forgejo:

- Developers chained commands although the repository's prompts asked for one command per call. See [#444](https://github.com/barretstorck/baton/issues/444).
- A denied command was worked around instead of reported. See [#445](https://github.com/barretstorck/baton/issues/445).
- A plan ordered tasks so that one commit would fail a test. See [#446](https://github.com/barretstorck/baton/issues/446).
- The parent and orchestrator sessions relayed every update, the parent reached 967K tokens of context, and an interrupted orchestrator session stopped its running agents. See [#448](https://github.com/barretstorck/baton/issues/448).
