from pathlib import Path
import re
import subprocess

from .events import GateError

ADDITIONS_LIMIT = 250
LOCKFILES = {
    'package-lock.json', 'npm-shrinkwrap.json', 'pnpm-lock.yaml', 'bun.lockb',
    'packages.lock.json', 'Package.resolved', 'go.sum', 'go.work.sum',
    'gradle.lockfile', '.terraform.lock.hcl',
}


def is_lockfile(path):
    return path.suffix == '.lock' or path.name in LOCKFILES


def local_exclusions(cwd, git, paths, attribute):
    if not paths:
        return set()
    names = b'\0'.join(str(path).encode(errors='surrogateescape') for path in paths) + b'\0'
    empty_tree = git(cwd, 'hash-object', '-t', 'tree', '/dev/null').decode().strip()
    result = subprocess.run(
        ['git', '-C', str(cwd), '-c', 'core.attributesFile=', 'check-attr', f'--source={empty_tree}', '-z', '--stdin', attribute],
        input=names,
        capture_output=True,
        check=True,
    )
    attributes = result.stdout.split(b'\0')
    return {attributes[i].decode(errors='surrogateescape') for i in range(0, len(attributes) - 1, 3) if attributes[i + 2] == b'set'}


def diff_additions_gate(cwd, git, diff_args, scope):
    raw = git(cwd, 'diff', '--numstat', '-z', '--find-renames', '--no-ext-diff', '--no-textconv', '--ignore-submodules=none', '--no-relative', *diff_args)
    if not raw:
        return
    tokens = raw.split(b'\0')
    entries = []
    i = 0
    while i < len(tokens) - 1:
        added_raw, _, rest = tokens[i].partition(b'\t')
        _, _, path_bytes = rest.partition(b'\t')
        if not path_bytes:
            if i + 2 >= len(tokens) - 1:
                break
            path_bytes = tokens[i + 2]
            i += 3
        else:
            i += 1
        if added_raw == b'-':
            continue
        added = int(added_raw)
        if added > 0:
            entries.append((Path(path_bytes.decode(errors='surrogateescape')), added))
    if not entries:
        return
    exclusions = local_exclusions(cwd, git, [path for path, _ in entries], 'pre-ship-large-diff')
    counted = [(path, added) for path, added in entries if not is_lockfile(path) and str(path) not in exclusions]
    total = sum(added for _, added in counted)
    if total > ADDITIONS_LIMIT:
        top = ', '.join(f'{path} (+{added})' for path, added in sorted(counted, key=lambda item: (-item[1], str(item[0])))[:5])
        local = git(cwd, 'rev-parse', '--path-format=absolute', '--git-path', 'info/attributes').decode().strip()
        raise GateError(
            'diff_size',
            f'{scope} adds {total:,} lines, exceeding the hard limit of {ADDITIONS_LIMIT} (target <= 200). '
            f'Largest files: {top}. Split into smaller PRs or commits. Exemptions are not accepted. '
            f'Do not use --no-verify. For a physically unsplittable generated file, add "<path> pre-ship-large-diff" to {local}. Never commit it to .gitattributes.',
        )


def peer_remote_tips(cwd, git, remote_ref, arguments):
    branch_name = remote_ref.removeprefix('refs/heads/')
    remotes = set(git(cwd, 'remote').decode(errors='surrogateescape').split())
    remote = arguments[0] if arguments and arguments[0] in remotes else None
    tips = []
    if remote:
        prefix = f'refs/remotes/{remote}/'
        own = f'{prefix}{branch_name}'
        rows = git(cwd, 'for-each-ref', '--format=%(refname) %(objectname)', prefix).decode(errors='surrogateescape').splitlines()
        for row in rows:
            ref, _, oid = row.partition(' ')
            if ref != own and not ref.endswith('/HEAD') and oid:
                tips.append(oid)
    if not tips:
        for default in ('main', 'master'):
            if default == branch_name:
                continue
            resolved = subprocess.run(['git', '-C', str(cwd), 'rev-parse', '--verify', '--quiet', f'refs/heads/{default}^{{commit}}'], capture_output=True)
            if resolved.returncode == 0:
                tips.append(resolved.stdout.decode().strip())
    return tips


def push_additions_gate(cwd, git, local_oid, remote_ref, remote_oid, arguments, published):
    if set(local_oid) == {'0'} or not remote_ref.startswith('refs/heads/'):
        return
    if published(cwd, git, local_oid, remote_ref, remote_oid, arguments):
        return
    tips = peer_remote_tips(cwd, git, remote_ref, arguments)
    if tips:
        rev_lines = git(cwd, 'rev-list', '--boundary', local_oid, '--not', *tips).decode().splitlines()
        if not rev_lines:
            return
        boundaries = [line[1:] for line in rev_lines if line.startswith('-')]
        if boundaries:
            base = min(boundaries, key=lambda oid: int(git(cwd, 'rev-list', '--count', f'{oid}..{local_oid}').decode().strip()))
            diff_additions_gate(cwd, git, [base, local_oid], f'Push to {remote_ref}')
            return
    empty_tree = git(cwd, 'hash-object', '-t', 'tree', '/dev/null').decode().strip()
    diff_additions_gate(cwd, git, [empty_tree, local_oid], f'Push to {remote_ref}')


def push_additions_refs(cwd, git, data, arguments, published):
    for raw_line in data.splitlines():
        parts = raw_line.split()
        if len(parts) != 4:
            continue
        local_ref, local_oid, remote_ref, remote_oid = parts
        if not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', local_oid):
            continue
        push_additions_gate(cwd, git, local_oid, remote_ref, remote_oid, arguments, published)
