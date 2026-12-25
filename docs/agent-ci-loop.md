# Agent CI review/fix loop

This optional loop reviews a pull request after CI finishes, asks a fixer
agent to patch blockers, and then stops for a human merge. Neither workflow
merges a pull request.

## End-to-end flow

1. A developer opens or updates a pull request.
2. The `CI` workflow runs `lint-test` and `secret-scan`.
3. When `CI` completes on a `pull_request` event, **Agent Review** inspects
   the diff and any failed CI logs.
4. If the reviewer finds blockers, it adds the `needs-agent-fix` label.
5. **Agent Fix** runs only for that label on a same-repo pull request,
   applies a minimal fix, and pushes to the pull request branch.
6. The push re-triggers `CI`, then Agent Review again.
7. When CI is green and the reviewer finds no blockers, the loop posts a
   ready-to-merge summary. A human still merges.

```text
Developer -> CI -> Reviewer -> Fixer -> CI -> Human merge gate
```

## Shiftwise-specific gotchas

- This repository uses Git SHA-256 object IDs. Both agent workflows check
  out with `git init --object-format=sha256`. Do not use `actions/checkout`;
  it initializes a SHA-1 repository and fetch fails with an algorithm
  mismatch.
- Pushes made with the default `GITHUB_TOKEN` do not start a new workflow
  run. Agent Fix authenticates checkout and `git push` with
  `AGENT_LOOP_TOKEN`, a fine-grained personal access token, so the fix
  commit re-triggers `CI` and then Agent Review.

## Required secrets

| Secret | Purpose |
| --- | --- |
| `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN` | Authenticates `anthropics/claude-code-action@v1` |
| `AGENT_LOOP_TOKEN` | Fine-grained PAT with contents and pull-request write access so fixer pushes chain workflows |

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
  Review adds `agent-loop-stopped`, removes `needs-agent-fix`, posts a
  handoff note for Syed, and exits without starting another fix round.
- Agent Review has `contents: read`. It can comment and label, and it
  cannot push code.
- Agent Fix runs only when `github.event.label.name == 'needs-agent-fix'`
  and `github.event.pull_request.head.repo.full_name == github.repository`.
  Fork pull requests cannot run the write-capable fixer.
- Agent Fix also skips when the pull request already has
  `agent-loop-stopped` or 3 review rounds.

## Zero-YAML alternative

If you do not want these workflows, Grok Build Bugbot Autofix can run with
no repository YAML beyond `bugbot.yaml`:

```yaml
autofix:
  mode: existingBranch
```

That mode writes fixes onto the existing pull request branch. Pair it with
Grok Build Automations for the review side. Keep the same human merge gate
on `main`.
