# Agent CI review/fix loop

This optional loop reviews a pull request after CI finishes, asks a fixer
agent to patch blockers, and then stops for a human merge. Neither workflow
merges a pull request. The loop is independent of any product-phase pipeline
work.

## End-to-end flow

1. A developer opens or updates a pull request.
2. The `CI` workflow runs `lint-test`.
3. When `CI` completes on a `pull_request` event, **Agent Review** inspects
   the diff and any failed CI logs.
4. If the reviewer finds blockers, it adds the `needs-agent-fix` label.
5. **Agent Fix** runs only for that label on a same-repo pull request,
   applies a minimal fix plus regression tests, and pushes to the pull
   request branch.
6. The push re-triggers `CI`, then Agent Review again.
7. When CI is green and the reviewer finds no blockers, the loop posts a
   ready-to-merge summary. A human still merges.

```text
Developer -> CI -> Reviewer -> Fixer -> CI -> Human merge gate
```

The workflows live on `main`. GitHub runs `workflow_run` from the default
branch, so Agent Review starts only after these files are merged.

## Shiftwise-specific gotchas

- This repository uses Git SHA-256 object IDs. Both agent workflows check
  out with `git init --object-format=sha256`. Do not switch those steps to
  the default checkout action; it initializes a SHA-1 repository and fetch
  fails with an algorithm mismatch.
- Pushes and labels made with the default `GITHUB_TOKEN` do not start a new
  workflow run. Agent Review labels with `AGENT_LOOP_TOKEN`, and Agent Fix
  authenticates checkout and `git push` with the same token, so the fixer
  starts and the fix commit re-triggers `CI` and then Agent Review.
- `AGENT_LOOP_TOKEN` should be a fine-grained personal access token with
  contents, pull requests, issues, and actions read access. Store it only
  as a GitHub Secret.

## Required secrets

| Secret | Purpose |
| --- | --- |
| `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN` | Authenticates `anthropics/claude-code-action@v1` |
| `AGENT_LOOP_TOKEN` | Fine-grained PAT so labels and fixer pushes chain workflows |

If `AGENT_LOOP_TOKEN` is unset, or if both Anthropic credentials are unset,
both workflows print a notice and exit 0. The repository stays green until
those secrets exist.

Store the values only in GitHub Secrets. Never commit them.

## Required labels

| Label | Meaning |
| --- | --- |
| `needs-agent-fix` | Reviewer found blockers; Agent Fix may run |
| `agent-loop-stopped` | The loop hit the 3-round cap and handed off to a human |

The workflows create these labels if they are missing.

## Branch protection and the human merge gate

On `main`, require the `CI` checks and at least one human review before
merge. Leave merge permissions with people. The agent workflows never call
`gh pr merge` and never enable auto-merge.

## Guardrails

- Hard cap of 3 review rounds. Each reviewer summary comment contains
  `<!-- agent-review-round -->`. When 3 such comments already exist, Agent
  Review adds `agent-loop-stopped`, removes `needs-agent-fix` if present,
  posts a handoff note, and exits without starting another fix round.
- Agent Review has `contents: read`. It can comment and label, and it
  cannot push code. The reviewer agent is limited to read-only code tools
  plus the `gh` CLI.
- Agent Fix runs only when `github.event.label.name == 'needs-agent-fix'`
  and `github.event.pull_request.head.repo.full_name == github.repository`.
  Fork pull requests cannot run the write-capable fixer.
- Agent Review also skips fork pull requests.
- Agent Fix skips when the pull request already has `agent-loop-stopped`
  or 3 review rounds.
- Agent Review times out after 15 minutes. Agent Fix times out after 20
  minutes. Each Claude run is capped at 12 turns.

## Zero-YAML alternative

If you do not want these workflows, Grok Build Bugbot Autofix can close a
review/fix loop with no repository workflow YAML. Connect the repository in
Grok Build Automations, turn Bugbot on, and set Autofix to commit to the
existing pull request branch (capped at 3 attempts per PR). Optional
repository config:

```yaml
# .cursor/config/bugbot.yaml
autofix:
  mode: existingBranch
```

That mode writes fixes onto the existing pull request branch. Keep the same
human merge gate on `main`. Bugbot Autofix is billed as Cloud Agent usage
and does not replace required `CI` checks.
