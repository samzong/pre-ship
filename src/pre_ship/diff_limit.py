import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from .config import load_config
from .events import GateError

DESIGN_TARGET = 200
REVIEW_THRESHOLD = 250
ADDITIONS_LIMIT = 400
LARGE_DIFF_AGE = 300
LOCKFILES = {'package-lock.json', 'npm-shrinkwrap.json', 'pnpm-lock.yaml', 'bun.lockb', 'packages.lock.json', 'Package.resolved', 'go.sum', 'go.work.sum', 'gradle.lockfile', '.terraform.lock.hcl'}


def is_lockfile(path):
    return path.suffix == '.lock' or path.name in LOCKFILES


def is_test_path(path):
    name = path.name.lower()
    return (
        any(part.lower() in {'test', 'tests', '__tests__', 'fixtures'} for part in path.parts)
        or name.startswith('test_')
        or bool(re.search(r'[._](test|spec)\.', name))
    )


def large_diff_receipt_path(root):
    digest = hashlib.sha256(str(root).encode()).hexdigest()[:16]
    return Path.home() / '.cache' / 'pre-ship' / f'{digest}-large-diff.json'


def staged_binding(cwd, git):
    root = Path(os.fsdecode(git(cwd, 'rev-parse', '--show-toplevel')).strip()).resolve()
    resolved = subprocess.run(['git', '-C', str(root), 'rev-parse', '--verify', 'HEAD'], capture_output=True)
    head = resolved.stdout.decode().strip() if resolved.returncode == 0 else 'UNBORN'
    index = hashlib.sha256(git(root, 'ls-files', '--stage', '-z')).hexdigest()
    diff_options = ['--binary', '--no-ext-diff', '--no-textconv', '--ignore-submodules=none', '--no-relative']
    args = ['diff', '--cached', *diff_options] + ([] if head == 'UNBORN' else ['HEAD'])
    fingerprint = hashlib.sha256(git(root, *args)).hexdigest()
    return {'root': str(root), 'mode': 'large-diff-staged', 'head': head, 'index': index, 'fingerprint': fingerprint}


def push_binding(cwd, git, local_oid, remote_ref, base):
    root = Path(os.fsdecode(git(cwd, 'rev-parse', '--show-toplevel')).strip()).resolve()
    return {'root': str(root), 'mode': 'large-diff-push', 'ref': remote_ref, 'base': base, 'oid': local_oid}


def has_large_diff_receipt(binding):
    if not binding:
        return False
    try:
        value = json.loads(large_diff_receipt_path(binding['root']).read_text())
        if not isinstance(value, dict):
            return False
        scope, created_at = value.get('scope'), value.get('created_at')
        valid = value.get('version') == 1 and value.get('verdict') == 'PASS'
        valid = valid and isinstance(scope, str) and 0 < len(scope.strip()) <= 2000
        valid = valid and type(created_at) in {int, float} and 0 <= time.time() - created_at <= LARGE_DIFF_AGE
        return valid and all(value.get(key) == item for key, item in binding.items())
    except (OSError, ValueError, TypeError, KeyError):
        return False


def local_exclusions(cwd, git, paths, attribute):
    if not paths:
        return set()
    root = os.fsdecode(git(cwd, 'rev-parse', '--show-toplevel')).strip()
    names = b'\0'.join(str(path).encode(errors='surrogateescape') for path in paths) + b'\0'
    empty_tree = git(root, 'hash-object', '-t', 'tree', '/dev/null').decode().strip()
    result = subprocess.run(['git', '-C', root, '-c', 'core.attributesFile=', 'check-attr', f'--source={empty_tree}', '-z', '--stdin', attribute], input=names, capture_output=True, check=True)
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


def counted_additions(cwd, git, entries):
    if not entries:
        return [], 0, 0
    exclusions = local_exclusions(cwd, git, list(entries), 'pre-ship-large-diff')
    counted = [(path, added) for path, added in entries.items() if not is_lockfile(path) and str(path) not in exclusions]
    total = sum(added for _, added in counted)
    test_total = sum(added for path, added in counted if is_test_path(path))
    return counted, total, test_total


def check_entries(cwd, git, entries, scope, *, binding=None, mode='staged'):
    counted, total, test_total = counted_additions(cwd, git, entries)
    if not counted:
        return
    pct = round(test_total * 100 / total) if total else 0
    if REVIEW_THRESHOLD < total <= ADDITIONS_LIMIT:
        print(
            f'pre-ship: note: {scope} adds {total:,} lines ({test_total:,} in tests, {pct}%), above {REVIEW_THRESHOLD} (target <= {DESIGN_TARGET}). '
            'Revisit the design to see if a simpler approach needs fewer lines. State the acceptance boundary and split cost for independent review.',
            file=sys.stderr,
        )
        return
    if total > ADDITIONS_LIMIT:
        resolved = binding() if callable(binding) else binding
        if has_large_diff_receipt(resolved):
            return
        top = ', '.join(f'{path} (+{added})' for path, added in sorted(counted, key=lambda item: (-item[1], str(item[0])))[:5])
        local = git(cwd, 'rev-parse', '--path-format=absolute', '--git-path', 'info/attributes').decode().strip()
        raise GateError(
            'diff_size',
            f'{scope} adds {total:,} lines ({test_total:,} in tests, {pct}%), exceeding the default limit of {ADDITIONS_LIMIT} '
            f'(target <= {DESIGN_TARGET}, {REVIEW_THRESHOLD + 1}-{ADDITIONS_LIMIT} triggers design and split-cost review). Largest files: {top}. '
            'Revisit the design before splitting. Preserve readability and tests. Do not compress code, trim tests, or pack multiple near-400-line pull requests to stay under the limit. '
            f'If one pull request is better, get explicit owner authorization even when a split is possible. '
            f'Run pre-ship record-large-diff {mode} --scope "<acceptance boundary and why one change is better>". '
            f'Do not use --no-verify. For an unsplittable generated file, add "<path> pre-ship-large-diff" to {local}. Never commit it to .gitattributes.',
        )


def staged_entries(cwd, git):
    merge_head = Path(cwd) / git(cwd, 'rev-parse', '--git-path', 'MERGE_HEAD').decode(errors='surrogateescape').strip()
    if merge_head.exists():
        heads = merge_head.read_text().splitlines()
        if not heads or any(not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', head) for head in heads):
            raise GateError('diff_size', 'Cannot resolve merge parents for the staged diff additions check.')
        maps = [numstat_additions(cwd, git, ['--cached', parent]) for parent in ['HEAD', *heads]]
        return {path: v for path in maps[0] if (v := min(m.get(path, 0) for m in maps)) > 0}
    return numstat_additions(cwd, git, ['--cached'])


def diff_additions_gate(cwd, git, diff_args, scope, *, binding=None, mode='staged'):
    if diff_args == ['--cached']:
        check_entries(cwd, git, staged_entries(cwd, git), scope, binding=binding or (lambda: staged_binding(cwd, git)), mode='staged')
        return
    check_entries(cwd, git, numstat_additions(cwd, git, diff_args), scope, binding=binding, mode=mode)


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


def push_additions_base(cwd, git, local_oid, remote_ref, remote_oid, arguments, contains):
    branch = remote_ref.removeprefix('refs/heads/')
    if branch in (set(load_config()['push']['protected_branches']) | {'main', 'master'}) and _has_commit(cwd, remote_oid):
        return remote_oid
    tips = peer_remote_tips(cwd, git, remote_ref, remote_oid, arguments, contains)
    if tips:
        rev_lines = git(cwd, 'rev-list', '--boundary', local_oid, '--not', *tips).decode().splitlines()
        if not rev_lines:
            return None
        boundaries = [line[1:] for line in rev_lines if line.startswith('-')]
        if boundaries:
            return min(boundaries, key=lambda oid: int(git(cwd, 'rev-list', '--count', f'{oid}..{local_oid}').decode().strip()))
    return git(cwd, 'hash-object', '-t', 'tree', '/dev/null').decode().strip()


def push_additions_gate(cwd, git, local_oid, remote_ref, remote_oid, arguments, published, contains):
    if set(local_oid) == {'0'} or not remote_ref.startswith('refs/heads/') or published(cwd, git, local_oid, remote_ref, remote_oid, arguments):
        return
    base = push_additions_base(cwd, git, local_oid, remote_ref, remote_oid, arguments, contains)
    if base is None:
        return
    binding = push_binding(cwd, git, local_oid, remote_ref, base)
    diff_additions_gate(cwd, git, [base, local_oid], f'Push to {remote_ref}', binding=binding, mode='push')


def push_additions_refs(cwd, git, data, arguments, published, contains):
    for parts in (line.split() for line in data.splitlines()):
        if len(parts) == 4 and re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', parts[1]):
            push_additions_gate(cwd, git, parts[1], parts[2], parts[3], arguments, published, contains)


def record_large_diff(cwd, git, mode, scope, *, remote='origin', ref=None, base=None, contains=None):
    if mode not in {'staged', 'push'}:
        raise ValueError('Large-diff mode must be staged or push.')
    if not isinstance(scope, str) or not scope.strip() or len(scope.strip()) > 2000:
        raise ValueError('Large-diff authorization requires a nonempty --scope of at most 2,000 characters without secrets.')
    cwd = Path(os.fsdecode(git(cwd, 'rev-parse', '--show-toplevel')).strip()).resolve()
    if mode == 'staged':
        if ref is not None or base is not None:
            raise ValueError('--ref and --base are only valid for record-large-diff push.')
        binding = staged_binding(cwd, git)
        _, total, test_total = counted_additions(cwd, git, staged_entries(cwd, git))
    else:
        local_oid = git(cwd, 'rev-parse', '--verify', 'HEAD').decode().strip()
        if ref is None:
            try:
                remote_ref = git(cwd, 'symbolic-ref', '--quiet', 'HEAD').decode().strip()
            except subprocess.CalledProcessError as error:
                raise ValueError('Detached HEAD requires --ref refs/heads/<branch> for record-large-diff push.') from error
        else:
            if not ref.startswith('refs/heads/'):
                raise ValueError('--ref must be a full branch ref starting with refs/heads/.')
            git(cwd, 'check-ref-format', ref)
            remote_ref = ref
        if base is not None:
            resolved_base = git(cwd, 'rev-parse', '--verify', f'{base}^{{commit}}').decode().strip()
        else:
            branch = remote_ref.removeprefix('refs/heads/')
            remote_probe = subprocess.run(['git', '-C', str(cwd), 'rev-parse', '--verify', '--quiet', f'refs/remotes/{remote}/{branch}^{{commit}}'], capture_output=True)
            remote_oid = remote_probe.stdout.decode().strip() if remote_probe.returncode == 0 else '0' * len(local_oid)
            resolved_base = push_additions_base(cwd, git, local_oid, remote_ref, remote_oid, (remote,) if remote else (), contains)
            if resolved_base is None:
                raise ValueError('No unpublished commits found to authorize for push.')
        binding = push_binding(cwd, git, local_oid, remote_ref, resolved_base)
        _, total, test_total = counted_additions(cwd, git, numstat_additions(cwd, git, [resolved_base, local_oid]))
    if total <= ADDITIONS_LIMIT:
        raise ValueError(f'Large-diff authorization is only needed above {ADDITIONS_LIMIT} counted lines (current: {total:,}).')
    value = dict(binding, version=1, verdict='PASS', scope=scope.strip(), additions=total, test_additions=test_total, created_at=time.time())
    path = large_diff_receipt_path(binding['root'])
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name, dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as output:
            json.dump(value, output)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return path
