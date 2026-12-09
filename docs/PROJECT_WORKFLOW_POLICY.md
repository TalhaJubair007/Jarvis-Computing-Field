# Canonical Project Baseline Policy

## Main is the source of truth

- The repository's default stable branch (normally `main`) is the canonical latest verified state.
- Start every new task from the current HEAD of that branch. Never begin from an older commit, an abandoned feature branch, or an outdated packaged source snapshot when newer merged work exists.
- Work on an isolated task branch. Keep implementation commits there while editing and validating; do not push directly to the default branch.

## Completion means promotion, not merely a PR

- Run the relevant validation against the exact latest task-branch commit.
- Inspect failures, fix the causes, and rerun the checks. Do not report completion while required checks are failing, skipped, or pending.
- After the user-requested task is complete and the latest PR head is verified, update the PR summary, mark it ready, and merge it into the default branch using the supported merge workflow. Do not leave completed work stranded on an unmerged branch unless branch protection, required review, or access genuinely blocks the merge.
- Verify that the default branch HEAD contains the merged result before declaring completion.

## Build and release inputs

- Build workflows should use source corresponding to the latest merged default-branch state.
- If a build requires a packaged source snapshot, regenerate that snapshot from the merged source, record its originating commit and checksum, and make the workflow restore that snapshot as its baseline.
- Older snapshots and patch chains may remain for reproducibility or historical comparison, but must not silently remain the starting point for future upgrades after a newer baseline has been promoted.
- Versioned build artifacts must identify the source baseline and must never replace a newer baseline with an older one.

## Device validation

For this project, the user has confirmed that the Android application executes correctly on their POCO F7. Do not make repeat physical-device testing a completion gate. The user will report device-side issues; respond to those reports with targeted diagnosis and fixes. Continue to run repository CI, static checks, unit tests, APK assembly, and artifact verification as appropriate.
