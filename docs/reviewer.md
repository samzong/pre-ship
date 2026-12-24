# Reviewer contract

The reviewer owns review quality, independent reviewer selection, tests, and verdict interpretation.
pre-ship owns command execution and target binding.
It does not interpret model prose or convert findings into a verdict.

## Command input and result

Configure [`review.command`](configuration.md#fields) as an argument array.
pre-ship executes it without a shell from the repository root.
The command must exit zero only when its review passes. A command that always exits zero defeats this workflow.

The reviewer receives one JSON object on stdin:

```json
{"root":"/path/to/repository","head":"<commit SHA or UNBORN>","tree":"<tree SHA>","mode":"staged","fingerprint":"<SHA-256 of the binary diff>"}
```

| JSON field | Environment variable | Meaning |
| --- | --- | --- |
| `root` | `PRE_SHIP_ROOT` | Canonical worktree root. |
| `head` | `PRE_SHIP_HEAD` | HEAD commit SHA, or `UNBORN` before the first commit. |
| `tree` | `PRE_SHIP_TREE` | Tree SHA for the review target. |
| `mode` | `PRE_SHIP_MODE` | `staged` or `committed`. |
| `fingerprint` | `PRE_SHIP_FINGERPRINT` | SHA-256 of the binary diff. |

An adapter can pass these fields to an existing review service.
For `staged`, inspect `git diff --cached --binary`, not unstaged files.
For `committed`, inspect the last commit at the supplied HEAD, including its root diff if it has no parent.

pre-ship discards the command's stdout and stderr to avoid leaking review content.
For diagnostics, run the reviewer directly or configure it to write a private report.
Keep credentials out of the argument array.

## CLI output

Before requesting a staged review, run `pre-ship check` to find content failures that do not depend on review.
It runs the same staged whitespace, size, and secret checks as the commit hooks, with the same configuration.
It does not read or write a review receipt or change the index.
The checks stop at the first failure. Commit hooks run all checks again and still require an agent review receipt.

```sh
pre-ship check --cwd /path/to/repository --json
```

On success, `check --json` prints `{"result":"PASS","mode":"staged","root":"/path/to/repository"}`.
`root` is the canonical repository root. This result is not a review verdict or receipt.
Errors go to stderr and return exit code `1`, without a success object on stdout.

`review` runs the configured reviewer and records a receipt for the exact target.
It defaults to staged. Use `review staged` or `review --mode staged` for the staged target.
Use `review committed` or `review --mode committed` for the last commit.

```sh
pre-ship review staged
pre-ship review --mode committed --json
```

`record` records a receipt after an external review passes for the exact target.
It uses the same target selection as `review` and defaults to staged.
Use `--json` with `review` or `record` to print a receipt object instead of human-readable output.

```sh
pre-ship record staged --json
```

The JSON receipt contains `version`, `root`, `head`, `tree`, `mode`, `fingerprint`, `verdict`, and `created_at`.
`version` is `2`. An `EXEMPTED` receipt also contains `reply` and `reason`.
The `root`, `head`, `tree`, `mode`, and `fingerprint` fields identify the reviewed target.

See the [command output contract](../README.md#output-contract) for stdout, stderr, and exit code behavior.

## Receipt lifecycle

A receipt is a local record bound to a reviewed Git target.
Before review, pre-ship removes the previous receipt for this repository.
After a zero exit, it compares the target again.
It writes a receipt only if HEAD, tree, mode, root, and fingerprint still match.
A failed command or changed target must leave no receipt from that attempt.

SIGTERM and SIGHUP remove the receipt and stop the direct reviewer process, unless the process inherited an ignored signal.
Ignored signals stay ignored in pre-ship and its reviewer, including SIGHUP under `nohup`.
SIGKILL cannot run cleanup.
Unstaged edits do not change a staged target.
The reviewer must explicitly account for runtime inputs outside that target.

Commit entry and push require a receipt no more than five minutes old.
`commit-msg` checks the binding again after message editing without the age limit.
A committed receipt covers the last commit at HEAD, not all commits in a push.

## External review and record

An empty `review.command` is valid and is the default for an external review workflow.
The external workflow owns the review verdict. The `review` command still requires a configured command.
Use `record` after an external review passes for the exact target. `record` works whether `review.command` is empty or configured:

```sh
pre-ship record staged --cwd /path/to/repository
git -C /path/to/repository commit -s -m "Describe the change"
```

Before push, review the committed target and run `pre-ship record committed`.
`record` does not run a review or tests. It is an attestation for an external workflow.
Never call it after a failed review or for content that changed after review.
`record` defaults to staged. `--mode staged` and `--mode committed` also work.

If you run `review` with an empty `review.command`, it fails with `No review command is configured. Set review.command in the global pre-ship configuration.`
The error also says: `For an external review workflow, run pre-ship record {mode} after that review passes.`

The missing-receipt message starts with `No current {mode} PASS receipt or EXEMPTED receipt for {quoted-root}.`
It ends with `Do not use --no-verify.`
`{mode}` is `staged` or `committed`. `{quoted-root}` is the shell-quoted repository root.
When `review.command` is configured, the only next step is `Run pre-ship review {mode} --cwd {quoted-root}.`
When `review.command` is empty, the next step begins `No review command is configured.`
It then says `After an external review passes for this exact target, run pre-ship record {mode} --cwd {quoted-root}.`

## Branch deletion receipts

Before recording a deletion receipt, obtain owner authorization and review the exact remote branch and object ID.
Make sure that the branch has no open PR and that the deletion stays within the authorized scope.
The external workflow owns these decisions. pre-ship does not query a hosting service or authenticate the authorization.

```sh
pre-ship record-deletion --remote origin --ref refs/heads/old --expected-oid <SHA>
git push --force-with-lease=refs/heads/old:<SHA> origin :refs/heads/old
```

Replace `<SHA>` with the reviewed remote object ID.
The named remote must have exactly one push URL, and the live branch must match the expected object ID.
The receipt binds the canonical worktree root, push URL hash, full branch ref, and expected object ID.
Only the latest deletion receipt for a worktree remains valid. It expires after five minutes.
Both recording and pushing reject configured protected branches, non-branch refs, and the live remote default branch.
`push.allow_protected` does not override deletion protection.
A changed target needs a new review and receipt. Dry runs and real pushes use the same checks.
Neither consumes the receipt. The receipt can be reused for the same target within its five-minute lifetime.

`record-deletion --json` prints a version `1` receipt with `root`, `mode`, `remote`, `ref`, `oid`, `verdict`, and `created_at` fields.
`mode` is `deletion`, `remote` is the SHA-256 hash of the push URL, and `verdict` is `PASS`.
Deletion receipts are separate from staged and committed receipts and do not support exemptions.
They use the same private cache directory, with a `-deletion.json` filename suffix.

## Large-diff receipts

Staged commits and pushed branch layers above 400 counted lines block by default for both agents and humans.
Prefer splitting by behavioral boundary at design time without compressing code or dropping tests.
For a genuinely indivisible change above 400 lines, obtain explicit owner authorization first, then record a target-bound receipt:

```sh
pre-ship record-large-diff staged --scope "Describe acceptance boundary and why the diff cannot be split"
pre-ship record-large-diff push --scope "Describe acceptance boundary and why the diff cannot be split"
```

Staged receipts bind the canonical worktree root, HEAD, staged index hash, and staged binary diff fingerprint.
Push receipts bind the canonical worktree root, branch ref, resolved base commit, and HEAD commit OID.
Any change to the staged diff, commit OID, or target branch invalidates the receipt.
Large-diff receipts expire after five minutes, live in `~/.cache/pre-ship` with a `-large-diff.json` suffix, and never replace review receipts.

## Exemptions

If evidence remains unavailable, report that gap to the owner first.
Only after the owner gives the configured literal reply, record an exemption for that exact target:

```sh
pre-ship record staged --verdict EXEMPTED --reply EXEMPT --reason "Describe the missing evidence without secrets"
```

[`exemption_reply`](configuration.md#fields) changes the required literal reply. The default is `EXEMPT`.
The helper cannot authenticate a conversation. The calling workflow must obtain the owner's reply.
An exemption remains `Pre-Ship: UNVERIFIED — EXEMPTED`, never PASS.
It cannot override a failed mechanical check or authorize a different target.

## Receipt storage

Receipts live in `~/.cache/pre-ship`.
They bind the canonical worktree root, HEAD, tree, binary diff fingerprint, mode, verdict, and creation time.
Exemptions also store the literal reply and a missing-evidence summary of at most 2,000 characters.
Keep secrets out of that summary.
