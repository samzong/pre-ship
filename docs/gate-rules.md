# Gate rules

Receipts and agent push rules apply only to [identified agent processes](configuration.md#agent-detection).
Human commits, with all configured markers empty, still run all content checks, and human branch pushes still run the diff additions gate without receipts or agent push policy.
Lint and tests remain the responsibility of the repository and configured reviewer.

## Commit checks

Every commit requires valid whitespace, acceptable file sizes, a passing enabled secret scan, and sign-off.
Agent commits also require a current [receipt](reviewer.md#receipt-lifecycle).
`git commit -s` supplies the `Signed-off-by` trailer.
An exemption never disables these mechanical checks.
The `commit-msg` hook rejects co-author trailers with an exact known agent email address or any `+copilot@users.noreply.github.com` address, regardless of agent markers.
Human co-author emails pass unchanged; the error gives the line number and commit message repair commands.

New or growing staged files above approximately 5,000 tokens (`bytes / 4`) block.
Lockfiles are excluded.
For a local file exception, add `<path> pre-ship-large-file` to the repository's `.git/info/attributes`.
The gate deliberately ignores `.gitattributes` for this exception.
Split code by responsibility and tests by the unit under test.

Staged commits and pushed branch layers follow a tiered diff additions policy (design target `<= 200`, normal delivery `<= 250`, design and split-cost review notice at `251-400`, default block above `400`) for both agents and humans.
Ordinary review exemptions never bypass this gate.
Tests and fixtures stay counted in total additions, with test-file share reported separately in diagnostics.
Lockfiles (`*.lock`, `pnpm-lock.yaml`, `package-lock.json`, `go.sum`, `go.work.sum`, and related lockfiles) are excluded.
For a physically unsplittable generated file, add `<path> pre-ship-large-diff` to the repository's local `.git/info/attributes`. The gate ignores `.gitattributes`.
Do not compress code, trim tests, or slice one change across multiple near-400-line pull requests to stay under 400 lines.
Revisit the design first. If one pull request is better, get explicit owner authorization even when a split is possible. Run `pre-ship record-large-diff staged --scope "..."` (or `push`) for that exact target.
Stacked branch pushes measure additions relative to the nearest peer remote branch tip so earlier published layers are not recounted.

## Secret scanning

Install [gitleaks](https://github.com/gitleaks/gitleaks) separately if you use secret scanning.
The [`gitleaks.mode`](configuration.md#fields) field accepts three values:

- `optional`: Run gitleaks when installed. If it is missing, continue with an explicit warning. This is the default.
- `required`: Block commits when gitleaks is missing or fails.
- `off`: Do not run gitleaks.

An installed gitleaks that reports findings or fails blocks both `optional` and `required` modes.
pre-ship never prints the scanner's raw output or detected secrets.

## Push and tag rules

Agent pushes permit one ref from the current branch at the reviewed HEAD.
Protected branch pushes block unless `push.allow_protected` is true.
`push.protected_branches` contains short branch names and defaults to `main` and `master`.
A fast-forward already contained in another remote's same-named tracking branch can pass without a receipt, including protected branches.

A single new annotated SemVer tag can pass without a receipt.
The tag name is `vMAJOR.MINOR.PATCH[-PRERELEASE]`, optionally after a lowercase kebab-case name and a hyphen, such as `v1.2.0` or `agent-v1.2.0`.
Its commit must be an ancestor of the live remote main tip, or master when main is absent.
If the tag is an unprefixed stable version, a [configured maintenance release](configuration.md#stable-maintenance-releases) can also prove its ancestry from the live remote `release/MAJOR.MINOR` tip.
The maintenance release must match the exact push URL and the tag's major and minor versions.
Configured maintenance branch names also block direct agent pushes, unless `push.allow_protected` is true, and block agent branch deletion.
Release ancestry uses the actual commit parents, independent of local replacement objects and graft files.
The remote tip must exist locally.
Moving tags, deleting tags, and pushing multiple refs block.
URL rewrites that prevent remote ancestry proof block tag pushes.

A single branch deletion requires a current [deletion receipt](reviewer.md#branch-deletion-receipts) for the exact target.
Protected branches and the live remote default branch cannot be deleted, even when `push.allow_protected` is true.
Deletion receipts do not replace commit or push receipts for code changes.

## Merge and replay operations

For an agent merge or cherry-pick, apply with `--no-commit`, review the index, then commit.
After a replay stops, review the applied index, obtain a receipt, and commit with sign-off.
For rebase, continue after that commit.
`git am` uses `pre-applypatch` to check its applied index.
A fast-forward creates no commit and runs no commit hook.
Human merges, reverts, cherry-picks, rebases, and patch applications also need sign-off, for example `git merge --signoff`, `git pull --signoff`, `git revert -s`, `git cherry-pick -s`, `git rebase --signoff`, or `git am -s`.
Add the trailer through these flags; the commit hook checks it before the editor opens.
A merge commit runs the size and secret checks on everything new relative to `HEAD`, including content the other parent already contains.
The diff additions gate counts only lines newly added beyond all merge parents so merging upstream trunk does not charge pre-existing commits.
Use `.git/info/attributes` when an existing large file blocks a merge.
