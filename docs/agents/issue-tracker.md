# Issue tracker: GitHub

Use GitHub Issues for work that needs tracking across sessions. Reuse the existing issue when one covers the work. Routine changes can be delivered under [AGENTS.md](../../AGENTS.md) with a commit and a delivery summary.

## Conventions

- Read the live issue and its comments with `gh issue view <number> --comments`. Use `gh issue list --state open --label ready` when picking up queued work. The [label mapping](triage-labels.md) defines `ready` and the existing lifecycle states.
- With authorization, use `gh issue create`, `gh issue comment`, `gh issue edit` and `gh issue close` as needed. Pass multiline text through `--body-file` where supported. Record claims when they prevent duplicate work, and consolidate decisions, blockers and verification evidence in the existing issue. Record actionable reviewer feedback when available; an independent reviewer is not a prerequisite for personal maintenance. Close only when the acceptance criteria are met and closure is authorized.
- Treat GitHub as the current task state. Use local snapshots to recover context. A commit or PR link plus verification evidence is sufficient for a handoff when the issue already has the details.

Infer the repo from `git remote -v`; `gh` does this automatically when run inside a clone.

## Pull requests as a triage surface

**PRs as a request surface: no.** This flag applies to issue triage. For contribution and review branches, follow the [contribution guide](../CONTRIBUTING.md).

GitHub shares one number space across issues and PRs, so a bare `#42` may be either: resolve with `gh pr view 42` and fall back to `gh issue view 42`.

## When a skill says "publish to the issue tracker"

When requested and authorized, create or update the issue that tracks the work.

## When a skill says "fetch the relevant ticket"

Run `gh issue view <number> --comments`.
