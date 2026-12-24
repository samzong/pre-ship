from pathlib import Path
import re
import subprocess

from .config import load_config
from .events import GateError

ADDITIONS_LIMIT = 250
LOCKFILES = {'package-lock.json', 'npm-shrinkwrap.json', 'pnpm-lock.yaml', 'bun.lockb', 'packages.lock.json', 'Package.resolved', 'go.sum', 'go.work.sum', 'gradle.lockfile', '.terraform.lock.hcl'}


def is_lockfile(path):
    return path.suffix == '.lock' or path.name in LOCKFILES


def local_exclusions(cwd, git, paths, attribute):
    if not paths:
        return set()
    names = b'\0'.join(str(path).encode(errors='surrogateescape') for path in paths) + b'\0'
    empty_tree = git(cwd, 'hash-object', '-t', 'tree', '/dev/null').decode().strip()
    result = subprocess.run(['git', '-C', str(cwd), '-c', 'core.attributesFile=', 'check-attr', f'--source={empty_tree}', '-z', '--stdin', attribute], input=names, capture_output=True, check=True)
    attributes = result.stdout.split(b'\0')
    return {attributes[i].decode(errors='surrogateescape') for i in range(0, len(attributes) - 1, 3) if attributes[i + 2] == b'set'}


def numstat_additions(cwd, git, diff_args):
    raw = git(cwd, 'diff', '--numstat', '-z', '--find-renames', '--no-ext-diff', '--no-textconv', '--ignore-submodules=none', '--no-relative', *diff_args)
    if not raw:
        return {}
    tokens, result, i = raw.split(b'\0'), {}, 0
    while i < len(tokens) - 1:
        added_raw, _, rest = tokens[i].partition(b'\t')
        _, _, path_bytes = rest.partition(b'\t')
        if not path_bytes:
            if i + 2 >= len(tokens) - 1:
                break
            path_bytes, i = tokens[i + 2], i + 3
        else:
            i += 1
        if added_raw != b'-' and int(added_raw) > 0:
            path = Path(path_bytes.decode(errors='surrogateescape'))
            result[path] = result.get(path, 0) + int(added_raw)
    return result


def check_entries(cwd, git, entries, scope):
    if not entries:
        return
    exclusions = local_exclusions(cwd, git, list(entries), 'pre-ship-large-diff')
    counted = [(path, added) for path, added in entries.items() if not is_lockfile(path) and str(path) not in exclusions]
    total = sum(added for _, added in counted)
    if total > ADDITIONS_LIMIT:
        top = ', '.join(f'{path} (+{added})' for path, added in sorted(counted, key=lambda item: (-item[1], str(item[0])))[:5])
        local = git(cwd, 'rev-parse', '--path-format=absolute', '--git-path', 'info/attributes').decode().strip()
        raise GateError('diff_size', f'{scope} adds {total:,} lines, exceeding the hard limit of {ADDITIONS_LIMIT} (target <= 200). Largest files: {top}. Split into smaller PRs or commits. Exemptions are not accepted. Do not use --no-verify. For a physically unsplittable generated file, add "<path> pre-ship-large-diff" to {local}. Never commit it to .gitattributes.')


def diff_additions_gate(cwd, git, diff_args, scope):
    if diff_args == ['--cached']:
        merge_head = Path(cwd) / git(cwd, 'rev-parse', '--git-path', 'MERGE_HEAD').decode(errors='surrogateescape').strip()
        if merge_head.exists():
            heads = merge_head.read_text().splitlines()
            if not heads or any(not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', head) for head in heads):
                raise GateError('diff_size', 'Cannot resolve merge parents for the staged diff additions check.')
            maps = [numstat_additions(cwd, git, ['--cached', parent]) for parent in ['HEAD', *heads]]
            entries = {path: v for path in maps[0] if (v := min(m.get(path, 0) for m in maps)) > 0}
            check_entries(cwd, git, entries, scope)
            return
    check_entries(cwd, git, numstat_additions(cwd, git, diff_args), scope)


def _has_commit(cwd, oid):
    return set(oid) != {'0'} and subprocess.run(['git', '-C', str(cwd), '--no-replace-objects', 'cat-file', '-t', oid], capture_output=True).stdout.strip() == b'commit'


def peer_remote_tips(cwd, git, remote_ref, remote_oid, arguments, contains):
    branch = remote_ref.removeprefix('refs/heads/')
    remotes = set(git(cwd, 'remote').decode(errors='surrogateescape').split())
    remote = arguments[0] if arguments and arguments[0] in remotes else None
    has_old, tips = _has_commit(cwd, remote_oid), []
    if remote:
        prefix = f'refs/remotes/{remote}/'
        for row in git(cwd, 'for-each-ref', '--format=%(refname) %(objectname)', prefix).decode(errors='surrogateescape').splitlines():
            ref, _, oid = row.partition(' ')
            if ref != f'{prefix}{branch}' and not ref.endswith('/HEAD') and oid and not (has_old and contains(cwd, remote_oid, oid)):
                tips.append(oid)
    if not tips:
        for default in ('main', 'master'):
            if default == branch:
                continue
            resolved = subprocess.run(['git', '-C', str(cwd), 'rev-parse', '--verify', '--quiet', f'refs/heads/{default}^{{commit}}'], capture_output=True)
            if resolved.returncode == 0:
                oid = resolved.stdout.decode().strip()
                if not (has_old and contains(cwd, remote_oid, oid)):
                    tips.append(oid)
    return tips


def push_additions_gate(cwd, git, local_oid, remote_ref, remote_oid, arguments, published, contains):
    if set(local_oid) == {'0'} or not remote_ref.startswith('refs/heads/') or published(cwd, git, local_oid, remote_ref, remote_oid, arguments):
        return
    branch = remote_ref.removeprefix('refs/heads/')
    if branch in (set(load_config()['push']['protected_branches']) | {'main', 'master'}) and _has_commit(cwd, remote_oid):
        diff_additions_gate(cwd, git, [remote_oid, local_oid], f'Push to {remote_ref}')
        return
    tips = peer_remote_tips(cwd, git, remote_ref, remote_oid, arguments, contains)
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


def push_additions_refs(cwd, git, data, arguments, published, contains):
    for parts in (line.split() for line in data.splitlines()):
        if len(parts) == 4 and re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', parts[1]):
            push_additions_gate(cwd, git, parts[1], parts[2], parts[3], arguments, published, contains)
