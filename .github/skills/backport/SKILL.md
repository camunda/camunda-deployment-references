---
name: backport
description: 'Backport a pull request (open or merged) to one or more stable/X.Y branches by hand. Cherry-pick in a dedicated worktree, push a backport branch, and open a PR titled `[Backport stable/X.Y] <title>`. Resolve conflicts. Keep review findings in sync across sibling backports. USE WHEN: the user says "backport", "backport #N to stable/8.9", "cherry-pick to the stable branches". DO NOT USE FOR: merging PRs, or driving a backport to review-ready (use review-loop after the PRs exist).'
argument-hint: '<pr-number|pr-url> <stable/X.Y> [<stable/X.Y> ...]'
---

# Backport a PR

No automation creates backports in this repository. An agent or a person does it
with the steps below. Never merge the result: a human merges on GitHub.

## Inputs

- The source PR number `N`, open or merged, based on `main` or another stable branch.
  Open the backports while the source PR is still open (see `AGENTS.md`,
  "Companion PRs"), so that they are reviewed in the same context.
- One or more target branches `stable/X.Y`. If the user gives none, ask. Do not guess.

Read the PR first:

```bash
gh pr view N --json title,state,mergeCommit,commits,labels,baseRefName
```

If the PR is open, cherry-pick its listed commits in order. If the source PR
gets new commits later, cherry-pick them to each backport too. If the PR is
merged, use `mergeCommit` for a squash or merge commit, and the listed commits
for a rebase merge. The `git fetch origin
pull/N/head` command below keeps those commits available when you delete the
source branch.

## Steps, once per target branch

Use one worktree per target. Never reuse one worktree across branches
(see `AGENTS.md`, "Session worktrees").

```bash
git fetch origin pull/N/head
git fetch origin
git worktree add -b backport-N-to-stable/X.Y debug/wt-bpN-X.Y origin/stable/X.Y
git -C debug/wt-bpN-X.Y cherry-pick -x <sha1> <sha2>   # open PR: list each commit in order; merged: the squash commit (add -m 1 for a merge commit)
```

Run every later command for this target in `debug/wt-bpN-X.Y` (open a subshell or use
`git -C`). Return to the main checkout before you start the next target, so each
worktree lands next to the others under `debug/`.

1. **Branch name**: `backport-N-to-stable/X.Y`. The review tooling finds sibling
   backports through the PR body (below), not through the branch name.
2. **Cherry-pick** with `-x` so the source SHA stays in the commit message.
   For several commits, pick them in order.
3. **Conflicts**: resolve them in the worktree. Check that the target branch
   really has the code: a stable branch can differ from `main` in versions,
   paths, or missing files. Adapt the change to the target, do not copy `main`
   blindly. Delete every conflict marker. `git cherry-pick --continue`.
   If the change does not apply at all (the feature does not exist on that
   branch), stop and report it. Do not force it.
4. **Check**: run `pre-commit run --all-files` and the checks that cover the
   touched paths, as in a normal PR.
5. **Push** and open the PR against the target branch:

   ```bash
   git push -u origin backport-N-to-stable/X.Y
   gh pr create --base stable/X.Y \
     --title "[Backport stable/X.Y] <source title>" \
     --body "$(cat <<'BODY'
   # Description
   Backport of #N to `stable/X.Y`.

   relates to #N
   BODY
   )"
   ```

   - Title: `[Backport stable/X.Y] ` followed by the source title. **Delete a
     trailing ` [ready]`** from the source title: a backport nobody reviewed
     must not claim to be ready.
   - Body: keep the exact sentence ``Backport of #N to `stable/X.Y`.`` The
     `ci-feedback-loop review` tooling searches for `Backport of #N` to find
     siblings. Add `relates to #N` and any issue the source PR closes or references.
   - Copy the source PR assignees. Apply the `skip_` labels that suit the
     diff (see `AGENTS.md`, "CI cost and skip labels").
   - If you left conflicts you could not resolve, do not push them silently:
     open the PR as a draft and list the open points in the body.

## After the PRs exist

- Run the `review-loop` skill on the source PR while it is open: the loop finds
  its open backports through `Backport of #N`. If the source PR is already
  merged, run it on the backport PR numbers only: the loop edits labels and
  titles and requests reviews, which a merged PR rejects.
- A valid review finding on one backport is valid on every sibling that has the
  same code. Fix it on each branch (cherry-pick the fix commit with `-x`), and
  reply on each thread.
- Add ` [ready]` to a backport title only after its own review is clean and CI
  is green, as in `AGENTS.md`, "PR review rules".
- A `stable/X.Y` branch can need extra work that `main` does not: a release-notes
  entry (`RELEASE-NOTES.md`) or a different version pin. Check both.

## Clean up

After a maintainer merges the backport PR, or you abandon it, run this from the main checkout:

```bash
git worktree remove debug/wt-bpN-X.Y && git worktree prune
```
