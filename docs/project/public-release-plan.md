# Public repository plan (clean history)

Status: **plan only; nothing in it has been executed.** Every destructive or outward-facing step needs the
owner's explicit go-ahead at the time it runs (DECISIONS D-013).

## Goals

1. The public SkyDive repository starts with one genuine initial commit: the project as it is at first release.
2. No upstream commits, branches, tags or PR refs are pushed to it.
3. Provenance stays transparent:
   - the upstream repository and commit are named;
   - the MIT notice is preserved;
   - inherited components and every upstream contributor whose work is included are credited.
4. No commit dates, authors or activity are invented. Later commits are real SkyDive development.
5. The current working repository, with its full local history, is kept intact as a private backup.

## What exists today (audited 2026-12-15)

| Item | State |
|---|---|
| Local clone | `/Users/abi/Desktop/skydive/freefall` |
| Remotes | **none** (repository rebuilt 2026-12-15, D-015) |
| Local branches | `skydive/develop` only |
| Upstream refs | **none**. The first commit is a plain snapshot of upstream `736c837`, with no upstream history |
| Our commits | One per task (T2.1, T2.2, T3.3, T2.5, T2.6) plus docs, by the owner's git identity, with `Co-authored-by:` trailers for upstream contributors |
| SkyDive public repository | **Not created.** Owner to supply the target. |

## Attribution in a squashed initial commit

A single initial commit erases per-commit authorship. The original author and the contributors whose commits
were cherry-picked (#417 @Oshikaka, #665 @myselfshravan, #402 @frieddeli, #607 @Yoosuf01), or whose ideas were
used (#479 @yokshith09, #615 @TinkeringDao), would no longer appear in `git log`. So, before the initial commit:

- **`NOTICE`:**
  - names "Freefall" by Walid Boulanouar and contributors, `https://github.com/walidboulanouar/freefall`, commit
    `736c837`;
  - carries the MIT copyright line verbatim;
  - states that SkyDive is derived from it.
- **`LICENSE`:** keeps the upstream MIT text verbatim. A SkyDive copyright line is added, not substituted.
- **`docs/PROVENANCE.md`:**
  - which directories are inherited and which are original SkyDive work;
  - a link to `docs/reports/baseline-audit/upstream-review.md`;
  - every included upstream contribution with its author (generated from `docs/upstream-integrations.md`).
- **`CONTRIBUTORS.md`:** upstream authors whose code is included, with links to their PRs.
- **The initial commit message** says the commit is based on Freefall at `736c837` (MIT) plus SkyDive changes,
  and points to NOTICE and PROVENANCE. It is authored by the person actually making it, at the actual date.

## Pre-release checklist (all must pass)

1. **Backup.**
   - `git bundle create ../skydive-dev-backup-<date>.bundle --all` from the working clone;
   - verify with `git bundle verify`;
   - keep the bundle and the working clone. Nothing is deleted.
2. **Tree audit.**
   - Licences of all dependencies: pip pins and lock, crates, vendored assets.
   - No secrets: gitleaks over the working tree, and over the history of the export directory.
   - No personal data in fixtures.
   - No upstream-only identities, such as the MCP registry `server.json`, CODEOWNERS naming the upstream owner,
     update keys, the release-signing team ID, or the Homebrew tap.
   - Website files rebranded or removed.
3. **Name check.** The public name is chosen (D-001); public surfaces are renamed (M1).
4. **Build and tests.** The full Python, Swift and Rust suites are green, and the results are recorded in
   progress.md.
5. **Repository independence.** The target repository is:
   - created by the owner, empty, not a GitHub fork (a fork links to upstream and shares its network);
   - checked with the owner for branch protection and the default branch.

## Steps to create the public repository (to run only after approval)

```bash
# 1. Export the tree of the release commit, without any git metadata.
git -C freefall archive --format=tar <release-commit> | tar -x -C ../skydive-public

# 2. Fresh repository with its own history.
cd ../skydive-public
git init -b main
git add -A
git commit            # the genuine initial commit; message per "Attribution" above

# 3. Verify independence before pushing.
git log --all --oneline          # exactly one commit
git tag -l                       # empty
git for-each-ref                 # only refs/heads/main
git remote -v                    # empty until the owner adds the SkyDive remote

# 4. Owner adds the remote and pushes (outward-facing: owner approval at that moment).
git remote add origin <owner-supplied SkyDive URL>
git push -u origin main
```

`git archive` exports only tracked files at one commit. Upstream branches, tags, PR refs and the reflog cannot
leak this way.

## After publication

- **Development** continues in the public repository with normal, real commits.
- **The private working clone** remains the archive of the pre-release history. It is never pushed to the public
  repository.
- **Upstream fixes** are imported by applying patches (`git format-patch` from upstream, then `git am` in the
  public repository) or by re-implementing them. Contributor credit follows DECISIONS D-006 (cherry-pick keeps the
  author; re-implementations credit with `Co-authored-by:` or "Based on").
